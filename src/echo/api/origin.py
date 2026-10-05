"""来源判定: 无 token 模式下哪些浏览器 origin 算"可信".

单独成模块是为了避开 deps ↔ state ↔ ws 的循环导入(deps 与 ws 都要用)。
"""
from __future__ import annotations

from urllib.parse import urlsplit

# 桌面壳自身 origin(tauri.localhost / tauri://localhost)。
# 注意: 不含 "null" —— 沙箱 iframe(<iframe sandbox>)的 origin 也是 null,
# 信任它等于任何网页都能嵌个沙箱框免认证读走整份第二大脑。
TRUSTED_ORIGINS = frozenset({
    "tauri://localhost", "http://tauri.localhost", "https://tauri.localhost",
})


def origin_allowed(origin: str, host: str) -> bool:
    """无 Origin 头(非浏览器客户端)、桌面壳、以及严格同源 → 放行.

    同源判定必须拿 Origin 与 Host 的 netloc 全等互证, 不能只看 Origin 主机名
    "是不是本机/内网"(局域网里任何一台设备的 HTTP 页面 origin 主机都是私网 IP),
    也不能靠服务端反查 Origin 域名(DNS rebinding 下攻击者域名可在校验时解析回环)。

    互证为什么安全(即使 DNS rebinding 让两者恒等): Host 是浏览器实际连接的
    地址——Origin 与 Host 恒等意味着页面 URL 的主机名解析到了 Echo 自己,
    页面内容只能由 Echo 返回, 攻击者不可能在这个 origin 下托管恶意脚本。
    而恶意页面若托管在攻击者机器上, 它打 Echo 时 Host 是 Echo 的地址,
    与自己的 Origin 恒不等 → 拒绝。
    """
    if not origin or origin in TRUSTED_ORIGINS:
        return True
    try:
        return urlsplit(origin).netloc.lower() == (host or "").lower()
    except ValueError:
        return False
