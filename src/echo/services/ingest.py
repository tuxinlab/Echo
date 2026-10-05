"""碎片投递: 用户消息里的 URL 自动抓取正文、生成摘要、存为情景记忆.

回环/链路本地/保留段/RFC1918 私网一律默认拒绝(重定向逐跳同判)——否则"贴个链接"
就等于让服务端去读 Echo 自己的 API 或内网服务: Echo 的无 Origin 请求能穿透
自己的免认证守卫, 抓回的内容还会被摘要进记忆、带进后续 prompt(投毒链)。
确实要抓自家 NAS/内网知识库的, 在 config 里显式 ingest.allow_private: true
(回环等保留地址仍然拒绝——那大概率就是 Echo 自己)。
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import socket
from urllib.parse import urljoin, urlparse

import httpx

from ..config import Config
from ..llm import LLMGateway

log = logging.getLogger("echo.ingest")

# 中文里链接常紧跟全角标点("看看 https://a.test/x，还有…"), 不排掉的话标点连同后文被吞进 URL
_URL_STOP = r"\s<>\"'）】\]，。、；：？！”’（《》〈〉〜·"
URL_RE = re.compile(rf"https?://[^{_URL_STOP}]+", re.I)
MAX_BYTES = 3 * 1024 * 1024
MAX_REDIRECTS = 5
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")
_TAG_RE = re.compile(r"<(script|style)[^>]*>.*?</\1>|<[^>]+>", re.S | re.I)


def extract_urls(text: str, limit: int = 2) -> list:
    return [u.rstrip(".,;!?，。；！？") for u in URL_RE.findall(text or "")][:limit]


def _bad_ip(ip: str, allow_private: bool) -> bool:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return True  # 解析不出的地址不要去请求
    if a.is_loopback or a.is_link_local or a.is_reserved \
            or a.is_unspecified or a.is_multicast:
        return True  # 任何配置下都拒绝: 这些地址指向的几乎总是 Echo 自己/网络设施
    if a.is_private:  # RFC1918 等: 默认拒, 显式 allow_private 解禁(抓自家 NAS)
        return not allow_private
    # 非全球可路由的其余段(CGNAT 100.64/10 等, Python 3.12 起 is_private 不含它):
    # 始终拒绝——那是组网内网, 不是"个人设备页"
    return not a.is_global


async def host_allowed(url: str, *, allow_private: bool = False) -> bool:
    """主机名解析后逐地址判定; DNS 失败按不允许处理(宁可不抓, 不去撞内网).

    全部解析地址都必须过检: 多条 A 记录里混一个内网 IP 也算危险
    (攻击者可让连接层自行选到那条)。
    """
    host = (urlparse(url).hostname or "").strip("[]")
    if not host:
        return False
    try:
        ipaddress.ip_address(host)   # 直接写 IP 的 URL 免解析
    except ValueError:
        host_is_ip = False
    else:
        host_is_ip = True
    if host_is_ip:
        return not _bad_ip(host, allow_private)
    try:
        infos = await asyncio.to_thread(socket.getaddrinfo, host, None)
    except OSError as e:  # noqa: BLE001
        log.info("链接域名解析失败, 跳过: %s (%s)", host, e)
        return False
    return not any(_bad_ip(info[4][0], allow_private) for info in infos)


def _naive_text(html: str) -> str:
    return re.sub(r"\s+", " ", _TAG_RE.sub(" ", html)).strip()


async def fetch_link(url: str, *, allow_private: bool = False) -> dict | None:
    """抓取并抽取正文. 返回 {url, title, text} 或 None.

    重定向手动逐跳跟随(每跳都过 host_allowed): httpx 的 follow_redirects=True
    会在校验发生前就把整条链走完——第 2 跳指向内网时, 请求已经带着服务端身份
    打出去了。首跳校验在建立客户端之前完成。
    """
    if not await host_allowed(url, allow_private=allow_private):
        log.info("链接指向本机/内网地址, 已拒绝: %s", url[:120])
        return None
    try:
        async with httpx.AsyncClient(follow_redirects=False, timeout=15,
                                     headers={"User-Agent": UA}) as c:
            for _hop in range(MAX_REDIRECTS + 1):
                async with c.stream("GET", url) as r:
                    if r.status_code not in (301, 302, 303, 307, 308):
                        if r.status_code >= 400:
                            return None
                        buf = bytearray()
                        async for chunk in r.aiter_bytes():
                            buf += chunk
                            if len(buf) > MAX_BYTES:  # 边读边限, 不把大文件整个吸进内存
                                log.info("链接内容超过 %dMB, 放弃: %s",
                                         MAX_BYTES // 1024 // 1024, url[:120])
                                return None
                        encoding = r.encoding or "utf-8"
                        html = bytes(buf).decode(encoding, "replace")
                        break
                    loc = r.headers.get("location", "")
                    if not loc:
                        return None
                    next_url = urljoin(str(r.url), loc)
                    if not next_url.startswith(("http://", "https://")):
                        return None
                    if not await host_allowed(next_url, allow_private=allow_private):
                        log.info("链接重定向到本机/内网, 已丢弃: %s", next_url[:120])
                        return None
                    url = next_url
            else:
                log.info("链接重定向超过 %d 跳, 放弃: %s", MAX_REDIRECTS, url[:120])
                return None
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
                         "用户以后可能需要回忆什么。直接输出摘要。"},
             {"role": "user",
              "content": f"标题: {link['title']}\nURL: {link['url']}\n\n{link['text']}"}],
            temperature=0.2)
    except Exception as e:  # noqa: BLE001
        log.warning("链接摘要失败: %s", e)
        return ""


async def ingest_urls(gw: LLMGateway, user_text: str, limit: int = 2,
                      cfg: Config | None = None) -> list:
    """入口: 返回 [{url,title,summary}] 供对话注入与记忆存储.

    各链接的抓取+摘要互不依赖, 并行跑 —— 串行的话贴两条链接,
    最坏 2×15s 抓取加两次 LLM 摘要全叠在首 token 之前。"""
    urls = extract_urls(user_text, limit)
    if not urls:
        return []
    allow_private = bool(cfg and cfg.ingest.allow_private)

    async def one(u: str) -> dict | None:
        link = await fetch_link(u, allow_private=allow_private)
        if not link:
            return None
        summary = (await summarize_link(gw, link)).strip()
        if not summary:
            return None
        return {"url": u, "title": link["title"], "summary": summary[:400]}

    results = await asyncio.gather(*(one(u) for u in urls))
    return [r for r in results if r]
