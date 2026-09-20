"""来源判定: 无 token 模式下哪些浏览器 origin 算"可信".

单独成模块是为了避开 deps ↔ state ↔ ws 的循环导入(deps 与 ws 都要用)。
"""
from __future__ import annotations

from urllib.parse import urlsplit

# 桌面壳自身 origin(tauri.localhost / tauri://localhost)与不透明来源(file:// 等)
TRUSTED_ORIGINS = frozenset({
    "tauri://localhost", "http://tauri.localhost", "https://tauri.localhost", "null",
})


def origin_allowed(origin: str, host: str) -> bool:
    """无 Origin 头(非浏览器客户端)、桌面壳、以及严格同源 → 放行.

    同源比对必须按 netloc 全等: 用"以 host 结尾"判断会被
    `http://x127.0.0.1:8317` 这类域名直接绕过。
    """
    if not origin or origin in TRUSTED_ORIGINS:
        return True
    try:
        return urlsplit(origin).netloc.lower() == host.lower()
    except ValueError:
        return False
