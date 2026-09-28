"""碎片投递: 用户消息里的 URL 自动抓取正文、生成摘要、存为情景记忆.

回环/链路本地/保留段一律拒绝(含重定向后的最终地址)——否则"贴个链接"就等于
让服务端去读 Echo 自己的 API 或云厂商元数据接口, 内容还会被摘要进记忆、
带进后续 prompt。RFC1918 私网段不拦: 个人工具读自家 NAS/路由页是合理需求。
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import socket
from urllib.parse import urlparse

import httpx

from ..llm import LLMGateway

log = logging.getLogger("echo.ingest")

# 中文里链接常紧跟全角标点("看看 https://a.test/x，还有…"), 不排掉的话标点连同后文被吞进 URL
_URL_STOP = r"\s<>\"'）】\]，。、；：？！”’（《》〈〉〜·"
URL_RE = re.compile(rf"https?://[^{_URL_STOP}]+", re.I)
MAX_BYTES = 3 * 1024 * 1024
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")
_TAG_RE = re.compile(r"<(script|style)[^>]*>.*?</\1>|<[^>]+>", re.S | re.I)


def extract_urls(text: str, limit: int = 2) -> list:
    return [u.rstrip(".,;!?，。；！？") for u in URL_RE.findall(text or "")][:limit]


def _dangerous_ip(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return True  # 解析不出的地址不要去请求
    return bool(a.is_loopback or a.is_link_local or a.is_reserved
                or a.is_unspecified or a.is_multicast)


async def host_allowed(url: str) -> bool:
    """主机名解析后逐地址判定; DNS 失败按不允许处理(宁可不抓, 不去撞内网)."""
    host = (urlparse(url).hostname or "").strip("[]")
    if not host:
        return False
    try:
        infos = await asyncio.to_thread(socket.getaddrinfo, host, None)
    except OSError as e:  # noqa: BLE001
        log.info("链接域名解析失败, 跳过: %s (%s)", host, e)
        return False
    return not any(_dangerous_ip(info[4][0]) for info in infos)


def _naive_text(html: str) -> str:
    return re.sub(r"\s+", " ", _TAG_RE.sub(" ", html)).strip()


async def fetch_link(url: str) -> dict | None:
    """抓取并抽取正文. 返回 {url, title, text} 或 None."""
    if not await host_allowed(url):
        log.info("链接指向本机/内网保留地址, 已拒绝: %s", url[:120])
        return None
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=15,
                                     headers={"User-Agent": UA}) as c:
            async with c.stream("GET", url) as r:
                if r.status_code >= 400:
                    return None
                # 重定向可能把人带到 127.0.0.1: 最终地址再判一次
                if str(r.url) != url and not await host_allowed(str(r.url)):
                    log.info("链接重定向到本机/内网, 已丢弃: %s", url[:120])
                    return None
                buf = bytearray()
                async for chunk in r.aiter_bytes():
                    buf += chunk
                    if len(buf) > MAX_BYTES:  # 边读边限, 不把大文件整个吸进内存
                        log.info("链接内容超过 %dMB, 放弃: %s", MAX_BYTES // 1024 // 1024, url[:120])
                        return None
                encoding = r.encoding or "utf-8"
                html = bytes(buf).decode(encoding, "replace")
    except Exception as e:  # noqa: BLE001
        log.info("链接抓取失败 %s: %s", url, e)
        return None
    tm = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
    title = re.sub(r"\s+", " ", tm.group(1)).strip()[:120] if tm else url
    text = None
    try:
        import trafilatura  # 延迟导入, 未安装时走朴素抽取
        text = await asyncio.to_thread(trafilatura.extract, html, include_comments=False)
    except ImportError:
        pass
    except Exception as e:  # noqa: BLE001
        log.info("trafilatura 抽取失败, 走朴素抽取: %s", e)
    text = (text or _naive_text(html))[:4000]
    if len(text) < 40:
        return None
    return {"url": url, "title": title, "text": text}


async def summarize_link(gw: LLMGateway, link: dict) -> str:
    """用低档思考把网页正文压成一段中文摘要(<=150字)."""
    try:
        return await gw.complete(
            [{"role": "system",
              "content": "把网页内容压缩成不超过150字的中文摘要: 它是什么、关键信息、"
                         "用户以后可能需要从中回忆什么。直接输出摘要。"},
             {"role": "user",
              "content": f"标题: {link['title']}\nURL: {link['url']}\n\n{link['text']}"}],
            temperature=0.2)
    except Exception as e:  # noqa: BLE001
        log.warning("链接摘要失败: %s", e)
        return ""


async def ingest_urls(gw: LLMGateway, user_text: str, limit: int = 2) -> list:
    """入口: 返回 [{url,title,summary}] 供对话注入与记忆存储.

    各链接的抓取+摘要互不依赖, 并行跑 —— 串行的话贴两条链接,
    最坏 2×15s 抓取加两次 LLM 摘要全叠在首 token 之前。"""
    urls = extract_urls(user_text, limit)
    if not urls:
        return []

    async def one(u: str) -> dict | None:
        link = await fetch_link(u)
        if not link:
            return None
        summary = (await summarize_link(gw, link)).strip()
        if not summary:
            return None
        return {"url": u, "title": link["title"], "summary": summary[:400]}

    results = await asyncio.gather(*(one(u) for u in urls))
    return [r for r in results if r]
