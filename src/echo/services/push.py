"""推送网关: ntfy / bark, 触发器激活时把摘要推到手机."""
from __future__ import annotations

import logging
import urllib.parse

import httpx

from ..config import PushCfg

log = logging.getLogger("echo.push")


def _header_safe(s: str) -> str:
    """HTTP header 仅接受 latin-1; 中文等非 ASCII 按 ntfy 约定 URL 编码."""
    try:
        s.encode("latin-1")
        return s
    except UnicodeEncodeError:
        return urllib.parse.quote(s)


async def send_push(cfg: PushCfg, title: str, body: str) -> bool:
    try:
        if cfg.provider == "ntfy" and cfg.ntfy_url and cfg.ntfy_topic:
            url = cfg.ntfy_url.rstrip("/")
            async with httpx.AsyncClient(timeout=10) as c:
                r = await c.post(f"{url}/{cfg.ntfy_topic}",
                                 content=body.encode("utf-8"),
                                 headers={"Title": _header_safe(title),
                                          "Tags": "sparkles"})
                r.raise_for_status()
            return True
        if cfg.provider == "bark" and cfg.bark_url and cfg.bark_key:
            base = cfg.bark_url.rstrip("/")
            async with httpx.AsyncClient(timeout=10) as c:
                r = await c.post(f"{base}/push",
                                 json={"device_key": cfg.bark_key,
                                       "title": title, "body": body, "group": "echo"})
                r.raise_for_status()
            return True
    except Exception as e:  # noqa: BLE001
        log.warning("推送失败(%s): %s", cfg.provider, e)
    return False
