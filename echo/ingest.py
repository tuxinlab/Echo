"""碎片投递: 用户消息里的 URL 自动抓取正文、生成摘要、存为情景记忆."""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Optional

import httpx

from .llm import LLMGateway

log = logging.getLogger("echo.ingest")

URL_RE = re.compile(r"https?://[^\s<>\"'）】\]]+", re.I)
MAX_BYTES = 3 * 1024 * 1024
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")
_TAG_RE = re.compile(r"<(script|style)[^>]*>.*?</\1>|<[^>]+>", re.S | re.I)


def extract_urls(text: str, limit: int = 2) -> list:
    return [u.rstrip(".,;!?，。；！？") for u in URL_RE.findall(text or "")][:limit]


def _naive_text(html: str) -> str:
    return re.sub(r"\s+", " ", _TAG_RE.sub(" ", html)).strip()


async def fetch_link(url: str) -> Optional[dict]:
    """抓取并抽取正文. 返回 {url, title, text} 或 None."""
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=15,
                                     headers={"User-Agent": UA}) as c:
            r = await c.get(url)
            if r.status_code >= 400 or len(r.content) > MAX_BYTES:
                return None
            html = r.text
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
    """入口: 返回 [{url,title,summary}] 供对话注入与记忆存储."""
    out = []
    for u in extract_urls(user_text, limit):
        link = await fetch_link(u)
        if not link:
            continue
        summary = (await summarize_link(gw, link)).strip()
        if summary:
            out.append({"url": u, "title": link["title"], "summary": summary[:400]})
    return out
