"""链接摄取的边界: 只放公网 + 超大不全量进内存.

贴个链接就让服务端去 fetch, 等于给模型一条"以你的身份访问你内网"的通道:
打到 127.0.0.1:8317 能把整份记忆读成摘要, 打到 169.254.169.254 能拿云主机凭证。
私网段(NAS/路由页)不拦——个人工具读自家设备是合理需求。
"""
import pytest

from echo.services import ingest


@pytest.mark.parametrize("ip,blocked", [
    ("127.0.0.1", True), ("127.9.9.9", True), ("::1", True),
    ("0.0.0.0", True), ("169.254.169.254", True), ("224.0.0.1", True),
    ("example.com", True),          # 非 IP 一律按可疑处理(交给解析后再判)
    ("8.8.8.8", False), ("192.168.1.20", False), ("10.0.0.5", False),
    ("2001:db8::1", False),
])
def test_dangerous_ip(ip, blocked):
    assert ingest._dangerous_ip(ip) is blocked


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:8317/api/memories",
    "http://localhost/api/memories",
    "http://[::1]:8317/x",
    "http://169.254.169.254/latest/meta-data/",
])
async def test_private_targets_rejected(url):
    assert await ingest.host_allowed(url) is False


async def test_host_allowed_uses_dns(monkeypatch):
    """DNS 指向回环的域名也必须被拒(rebinding 绕不过去)."""
    def fake_getaddrinfo(host, _port, **kw):
        ip = "127.0.0.1" if host == "rebind.test" else "93.184.216.34"
        return [(2, 1, 6, "", (ip, 0))]

    monkeypatch.setattr(ingest.socket, "getaddrinfo", fake_getaddrinfo)
    assert await ingest.host_allowed("http://rebind.test/x") is False
    assert await ingest.host_allowed("https://example.test/x") is True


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


async def test_fetch_link_rejects_oversized_body(monkeypatch, tmp_path):
    """边读边限: 超过 MAX_BYTES 直接放弃, 不把整份响应吸进内存."""
    big = b"<title>t</title><body>" + b"x" * (ingest.MAX_BYTES + 4096) + b"</body>"

    class FakeStream:
        def __init__(self, url):
            self.url = url
            self.status_code = 200
            self.encoding = "utf-8"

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

    async def allow_all(_url):
        return True

    monkeypatch.setattr(ingest, "host_allowed", allow_all)
    monkeypatch.setattr(ingest.httpx, "AsyncClient", FakeClient)
    assert await ingest.fetch_link("https://example.test/huge") is None


def test_extract_urls_still_stops_at_chinese_punctuation():
    got = ingest.extract_urls("看看 https://a.test/x，还有 https://b.test/y")
    assert got == ["https://a.test/x", "https://b.test/y"]
