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


async def send_push(cfg: PushCfg, title: str, body: str) -> tuple[bool, str]:
    """推送网关: ntfy / bark, 触发器激活时把摘要推到手机.

    返回 (是否成功, 失败提示): 提示要给得出路, 供送达账本(T61)在设置页展示 ——
    否则用户对着假配置永远无感知。"""
    try:
        if cfg.provider == "ntfy" and cfg.ntfy_url and cfg.ntfy_topic:
            url = cfg.ntfy_url.rstrip("/")
            async with httpx.AsyncClient(timeout=10) as c:
                r = await c.post(f"{url}/{cfg.ntfy_topic}",
                                 content=body.encode("utf-8"),
                                 headers={"Title": _header_safe(title),
                                          "Tags": "sparkles"})
                r.raise_for_status()
            return True, ""
        if cfg.provider == "bark" and cfg.bark_url and cfg.bark_key:
            base = cfg.bark_url.rstrip("/")
            async with httpx.AsyncClient(timeout=10) as c:
                r = await c.post(f"{base}/push",
                                 json={"device_key": cfg.bark_key,
                                       "title": title, "body": body, "group": "echo"})
                r.raise_for_status()
            return True, ""
        return False, "推送方式已选但地址/key 未填全(设置 → 通知与推送)"
    except Exception as e:  # noqa: BLE001
        status = getattr(getattr(e, "response", None), "status_code", None)
        # 4xx 几乎总是配置问题(占位 url/key、设备 key 填错), 给出能落地的出路而不是
        # 让用户面对一句干巴巴的 400 —— 否则每条提醒都失败, 却没人知道去哪里修
        hint = (" —— 4xx 多为 bark_url/bark_key 不对: config.yaml push 段要填真实设备 key,"
                " 不能留示例占位值") if isinstance(status, int) and 400 <= status < 500 else ""
        log.warning("推送失败(%s): %s%s", cfg.provider, e, hint)
        return False, f"{type(e).__name__}: {e}{hint}"
