"""来源判定: 无 token 模式下哪些浏览器 origin 算"可信".

单独成模块是为了避开 deps ↔ state ↔ ws 的循环导入(deps 与 ws 都要用)。
"""
from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

# 桌面壳自身 origin(tauri.localhost / tauri://localhost)与不透明来源(file:// 等)
TRUSTED_ORIGINS = frozenset({
    "tauri://localhost", "http://tauri.localhost", "https://tauri.localhost", "null",
})

_CGNAT = ipaddress.ip_network("100.64.0.0/10")  # Tailscale 等组网段


def _origin_host_is_local(hostname: str) -> bool:
    """Origin 指向本机/内网才可信.

    不能拿 Origin 与 Host 互证全等: DNS rebinding 攻击者把自己的域名解析到
    127.0.0.1, 受害浏览器里两者完全相等, "同源"检验形同虚设。改查 Origin
    主机名本身——攻击者必须拥有一个公网域名才能发起 rebinding, 而公网域名
    永远不算本地; 127.0.0.1/局域网 IP/localhost/Tailscale 不受影响。
    """
    h = (hostname or "").strip("[]").lower()
    if not h or h == "localhost" or h.endswith(".localhost") or h.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(h)
    except ValueError:
        return False  # 公网域名: 要么配 auth.tokens, 要么部署在可信网络里
    return ip.is_private or ip.is_loopback or ip.is_link_local or ip in _CGNAT


def origin_allowed(origin: str, host: str) -> bool:
    """无 Origin 头(非浏览器客户端)、桌面壳、以及本机/内网来源 → 放行.

    host 参数保留在签名里(HTTP 与 WS 两个调用方都有), 当前策略只看 Origin。
    """
    if not origin or origin in TRUSTED_ORIGINS:
        return True
    try:
        return _origin_host_is_local(urlsplit(origin).hostname or "")
    except ValueError:
        return False
