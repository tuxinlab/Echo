"""链接摄取的边界: 默认只放公网 + 重定向逐跳校验 + 超大不全量进内存.

贴个链接就让服务端去 fetch, 等于给模型一条"以你的身份访问你内网"的通道:
打到 127.0.0.1:8317 能把整份记忆读成摘要, 打到 169.254.169.254 能拿云主机凭证,
打到 192.168.x 能读 NAS/路由页——所以 RFC1918 也默认拒绝, 要抓自家内网
需显式 ingest.allow_private: true(回环/保留地址在任何配置下都拒绝)。
"""
import pytest

from echo.services import ingest


@pytest.mark.parametrize("ip,blocked", [
    ("127.0.0.1", True), ("127.9.9.9", True), ("::1", True),
    ("0.0.0.0", True), ("169.254.169.254", True), ("224.0.0.1", True),
    ("example.com", True),          # 非 IP 一律按可疑处理(交给解析后再判)
    ("8.8.8.8", False),
    # 私网默认拒绝(SSRF 主通道); allow_private=True 放行
    ("192.168.1.20", True), ("10.0.0.5", True), ("172.16.0.9", True),
    ("100.64.1.2", True),           # CGNAT(Tailscale 等): 非全球可路由, 始终拒
    ("2001:db8::1", True),          # 文档保留前缀(is_private)
])
def test_bad_ip(ip, blocked):
    assert ingest._bad_ip(ip, allow_private=False) is blocked


PRIVATE_IF_ALLOWED = ("192.168.1.20", "10.0.0.5", "172.16.0.9", "2001:db8::1")


def test_private_passes_only_when_configured():
    for ip in PRIVATE_IF_ALLOWED:
        assert ingest._bad_ip(ip, allow_private=True) is False


def test_loopback_stays_blocked_even_with_allow_private():
    for ip in ("127.0.0.1", "127.9.9.9", "::1", "169.254.169.254", "0.0.0.0",
               "224.0.0.1", "example.com", "100.64.1.2"):
        assert ingest._bad_ip(ip, allow_private=True) is True


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:8317/api/memories",
    "http://localhost/api/memories",
    "http://[::1]:8317/x",
    "http://169.254.169.254/latest/meta-data/",
    "http://192.168.1.5:8317/api/memories",   # 打 Echo 自己的局域网地址
    "http://10.0.0.1/admin",
])
async def test_private_targets_rejected(url):
    assert await ingest.host_allowed(url) is False


async def test_private_allowed_when_configured(monkeypatch):
    def fake_getaddrinfo(host, _port, **kw):
        return [(2, 1, 6, "", ("192.168.1.20", 0))]

    monkeypatch.setattr(ingest.socket, "getaddrinfo", fake_getaddrinfo)
    assert await ingest.host_allowed("http://nas.local/x") is False            # 默认拒绝
    assert await ingest.host_allowed("http://nas.local/x", allow_private=True) is True


async def test_host_allowed_uses_dns(monkeypatch):
    """DNS 指向回环的域名也必须被拒(rebinding 绕不过去)."""
    def fake_getaddrinfo(host, _port, **kw):
        ip = "127.0.0.1" if host == "rebind.test" else "93.184.216.34"
        return [(2, 1, 6, "", (ip, 0))]

    monkeypatch.setattr(ingest.socket, "getaddrinfo", fake_getaddrinfo)
    assert await ingest.host_allowed("http://rebind.test/x") is False
    assert await ingest.host_allowed("https://example.test/x") is True


async def test_mixed_dns_records_blocked(monkeypatch):
    """多条 A 记录里混一个内网 IP 也算危险(连接层可能恰好选到那条)."""
    def fake_getaddrinfo(host, _port, **kw):
        return [(2, 1, 6, "", ("93.184.216.34", 0)), (2, 1, 6, "", ("192.168.0.1", 0))]

    monkeypatch.setattr(ingest.socket, "getaddrinfo", fake_getaddrinfo)
    assert await ingest.host_allowed("http://mixed.test/x") is False


async def test_dns_failure_is_not_fetched(monkeypatch):
    def boom(*a, **kw):
        raise OSError("no dns")

    monkeypatch.setattr(ingest.socket, "getaddrinfo", boom)
    assert await ingest.host_allowed("http://nope.invalid/x") is False


async def test_fetch_link_never_touches_loopback(monkeypatch):
    """守卫必须在发请求之前: 一旦连上, 内容就已经被读走了."""
    calls = []

    class NoClient:
        def __init__(self, *a, **kw):
            calls.append("constructed")

        async def __aenter__(self):
            raise AssertionError("不该发出请求")

        async def __aexit__(self, *a):
            return False

    monkeypatch.setattr(ingest.httpx, "AsyncClient", NoClient)
    assert await ingest.fetch_link("http://127.0.0.1:8317/api/memories") is None
    assert calls == [], "被拒绝的 URL 不应该建立 HTTP 客户端"


async def test_fetch_link_checks_every_redirect_hop(monkeypatch):
    """重定向逐跳校验: 公网页面 302 到 127.0.0.1 时, 请求不许打到回环."""
    hops = {"https://evil.test/go": (302, "http://127.0.0.1:8317/api/memories"),
            "https://a.test/1": (302, "https://b.test/2"),
            "https://b.test/2": (200, None)}

    class FakeStream:
        def __init__(self, url):
            self.url = url
            self.status_code = 200
            self.encoding = "utf-8"
            self.headers = {}

        async def __aenter__(self):
            self.status_code, loc = hops.get(str(self.url), ("404", None))
            self.headers = {"location": loc} if loc else {}
            return self

        async def __aexit__(self, *a):
            return False

        async def aiter_bytes(self, chunk_size=16384):
            body = ("<title>t</title>" + "正文" * 60).encode()
            for i in range(0, len(body), chunk_size):
                yield body[i:i + chunk_size]

    class FakeClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def stream(self, method, url):
            return FakeStream(url)

    async def fake_allowed(url, **kw):
        return "127.0.0.1" not in url

    monkeypatch.setattr(ingest, "host_allowed", fake_allowed)
    monkeypatch.setattr(ingest.httpx, "AsyncClient", FakeClient)
    assert await ingest.fetch_link("https://evil.test/go") is None, "跳向回环必须丢弃"
    got = await ingest.fetch_link("https://a.test/1")   # 两跳都公网: 正常读取
    assert got and got["title"] == "t"


async def test_fetch_link_rejects_oversized_body(monkeypatch, tmp_path):
    """边读边限: 超过 MAX_BYTES 直接放弃, 不把整份响应吸进内存."""
    big = b"<title>t</title><body>" + b"x" * (ingest.MAX_BYTES + 4096) + b"</body>"

    class FakeStream:
        def __init__(self, url):
            self.url = url
            self.status_code = 200
            self.encoding = "utf-8"
            self.headers = {}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def aiter_bytes(self, chunk_size=16384):
            for i in range(0, len(big), chunk_size):
                yield big[i:i + chunk_size]

    class FakeClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def stream(self, method, url):
            assert method == "GET"
            return FakeStream(url)

    async def allow_all(_url, **kw):
        return True

    monkeypatch.setattr(ingest, "host_allowed", allow_all)
    monkeypatch.setattr(ingest.httpx, "AsyncClient", FakeClient)
    assert await ingest.fetch_link("https://example.test/huge") is None


def test_extract_urls_still_stops_at_chinese_punctuation():
    got = ingest.extract_urls("看看 https://a.test/x，还有 https://b.test/y")
    assert got == ["https://a.test/x", "https://b.test/y"]
