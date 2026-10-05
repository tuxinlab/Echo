"""本地免认证模式的边界 + 前后端事件契约.

免 token 是 Echo 的默认体验, 但它的前提一直是"只有你这台机器/这个页面能连";
CORS 又是 `*`, 所以浏览器里任意网页都能对本机端口发请求 —— 这里钉住同源判定。
"""
import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from conftest import FakeGateway, make_test_cfg
from echo.api import create_app
from echo.api import state as api_state
from echo.api.origin import origin_allowed

ROOT = Path(__file__).resolve().parent.parent
LOCAL = "http://127.0.0.1:8317"


@pytest.fixture
def client(tmp_path, monkeypatch):
    cfg = make_test_cfg(tmp_path)
    fake = FakeGateway(cfg)
    monkeypatch.setattr(api_state, "LLMGateway", lambda c: fake)
    # base_url 决定 Host: 同源比对的基准
    with TestClient(create_app(cfg), base_url=LOCAL) as c:
        yield c, cfg


# ---- origin_allowed 纯函数 ----
# 策略: Origin 与 Host 的 netloc 全等互证(桌面壳 origin 白名单除外)。
# 为什么互证防得住 DNS rebinding: 两者恒等意味着页面主机名解析到了 Echo 自己,
# 页面内容只能由 Echo 返回——攻击者无法在该 origin 下托管恶意脚本。

@pytest.mark.parametrize("origin,host,ok", [
    ("", LOCAL, True),                                       # 非浏览器客户端
    (LOCAL, "127.0.0.1:8317", True),                         # 同源页面
    ("http://127.0.0.1:8317", "127.0.0.1:8317", True),
    ("http://localhost:8317", "localhost:8317", True),
    ("http://192.168.1.5:8317", "192.168.1.5:8317", True),   # 局域网地址访问(互证相等)
    ("tauri://localhost", "127.0.0.1:8317", True),          # 桌面壳
    ("http://evil.test:8317", "evil.test:8317", True),       # rebinding 恒等=页面由Echo提供, 合法自定义域名
    ("null", "127.0.0.1:8317", False),                       # 沙箱 iframe 的 origin 也是 null, 必须拒
    ("http://evil.test", LOCAL, False),                      # 公网页面
    ("http://x127.0.0.1:8317.evil.test", LOCAL, False),      # 后缀伪装
    ("http://127.0.0.1:9999", LOCAL, False),                 # 本机其他端口服务上的页面
    ("http://192.168.1.7:8080", "192.168.1.5:8317", False),  # 局域网其他设备的页面
])
def test_origin_allowed_matrix(origin, host, ok):
    assert origin_allowed(origin, host) is ok


# ---- HTTP 守卫 ----

class TestNoTokenOriginGuard:
    def test_same_origin_and_no_origin_pass(self, client):
        c, _ = client
        assert c.get("/api/memories").status_code == 200
        assert c.get("/api/memories", headers={"Origin": LOCAL}).status_code == 200

    def test_cross_origin_denied(self, client):
        c, _ = client
        r = c.get("/api/memories", headers={"Origin": "http://evil.test"})
        assert r.status_code == 403
        assert "auth.tokens" in r.text   # 报错要告诉用户怎么开出去

    def test_write_endpoints_guarded_too(self, client):
        c, _ = client
        r = c.put("/api/config", json={"proactivity": {"level": 3}},
                  headers={"Origin": "http://evil.test"})
        assert r.status_code == 403
        assert c.get("/api/config", headers={"Origin": "http://evil.test"}).status_code == 403

    def test_files_endpoint_guarded(self, client):
        c, _ = client
        r = c.get("/api/files/nonexistent", headers={"Origin": "http://evil.test"})
        assert r.status_code == 403

    def test_token_mode_unchanged(self, tmp_path, monkeypatch):
        """配了 token 就恢复"任何来源都行, 但必须带令牌": 云端部署/手机不被挡."""
        cfg = make_test_cfg(tmp_path)
        cfg.auth.tokens = ["t"]
        monkeypatch.setattr(api_state, "LLMGateway", lambda c: FakeGateway(cfg))
        with TestClient(create_app(cfg), base_url=LOCAL) as c:
            assert c.get("/api/health", headers={"Origin": "http://evil.test"}).status_code == 401
            r = c.get("/api/health", headers={"Origin": "http://evil.test",
                                              "Authorization": "Bearer t"})
            assert r.status_code == 200


# ---- WS 守卫(握手不受 CORS 约束, 更要自己判源) ----

def test_ws_origin_guard_in_local_mode(client):
    """WS 握手不受 CORS 约束, 所以服务端自己判源; 4403 = 免令牌模式拒跨站连接."""
    c, _ = client
    # 互证: TestClient 的 ws scope 默认 host=testserver, Origin 同值才放行
    with c.websocket_connect("/ws", headers={"Origin": "http://testserver"}) as ws:
        assert json.loads(ws.receive_text())["type"] == "hello"
    with c.websocket_connect("/ws") as ws:      # 无 Origin: 非浏览器客户端
        assert json.loads(ws.receive_text())["type"] == "hello"
    with pytest.raises(WebSocketDisconnect) as e:
        with c.websocket_connect("/ws", headers={"Origin": "http://evil.test"}):
            pass
    assert e.value.code == 4403


# ---- 响应头与暴露告警 ----

def test_security_headers_on_api_and_pages(client):
    c, _ = client
    for path in ("/api/health", "/index.html"):
        h = c.get(path).headers
        assert h.get("x-content-type-options") == "nosniff"
        assert h.get("referrer-policy") == "same-origin"   # ?token= 不随 referer 泄给第三方


def test_insecure_exposure_guard(tmp_path, caplog, monkeypatch):
    from echo.api.app import _guard_insecure_exposure
    cfg = make_test_cfg(tmp_path)
    with caplog.at_level("WARNING"):
        _guard_insecure_exposure(cfg)          # 默认 127.0.0.1 + 无 token + MCP 关
    assert caplog.text == ""

    cfg.server.host = "0.0.0.0"
    with pytest.raises(SystemExit) as e:       # 对外监听 + 空 tokens: 拒绝启动
        _guard_insecure_exposure(cfg)
    assert "auth.tokens" in e.value.code
    monkeypatch.setenv("ECHO_INSECURE", "1")
    with caplog.at_level("WARNING"):
        _guard_insecure_exposure(cfg)          # 显式担责: 放行但留警告
    assert "ECHO_INSECURE" in caplog.text
    monkeypatch.delenv("ECHO_INSECURE")

    cfg.server.host = "127.0.0.1"
    cfg.mcp.enabled = True
    with caplog.at_level("WARNING"):
        caplog.clear()
        _guard_insecure_exposure(cfg)          # MCP + 空 tokens: 警告
    assert "auth.tokens" in caplog.text

    with caplog.at_level("WARNING"):
        caplog.clear()
        cfg.auth.tokens = ["t"]
        _guard_insecure_exposure(cfg)          # 有 token 就不必啰嗦
    assert caplog.text == ""


# ---- 前后端事件契约: 后端能发的事件类型, 前端必须都认得 ----

_EMITTERS = ("src/echo/services/chat.py", "src/echo/agent/loop.py",
             "src/echo/llm/gateway.py", "src/echo/api/routes/chat.py")

# SSE 对话协议(README/docs/architecture.md 里写死的那份)
SSE_PROTOCOL = {"session", "delta", "tool", "emotion", "status", "done", "error"}
_INTERNAL = {"final", "end"}   # AgentLoop/网关的内部事件, 不上 wire


def test_frontend_handles_every_sse_event_type():
    emitted: set[str] = set()
    for rel in _EMITTERS:
        src = (ROOT / rel).read_text(encoding="utf-8")
        # 只看真正 yield 出去的事件字面量, 别把 payload 里的 "type": "image_url" 算进来
        emitted |= set(re.findall(r'yield\s+\{\s*"type":\s*"([a-z_]+)"', src, re.S))
        # 路由层是就地序列化成 SSE 帧的(error)
        emitted |= set(re.findall(r'json\.dumps\(\{\s*"type":\s*"([a-z_]+)"', src))
    wire = emitted - _INTERNAL
    assert wire == SSE_PROTOCOL, f"后端事件集与文档协议不一致: {sorted(wire)}"
    handled = set(re.findall(r'ev\.type === "([a-z_]+)"',
                             (ROOT / "web/js/ui/chat.js").read_text(encoding="utf-8")))
    assert not wire - handled, f"前端不认识的事件类型: {sorted(wire - handled)}"


# ---- 第五轮安全回归: CSP / 沙箱 iframe / 令牌恒时比较 ----

def test_sandboxed_iframe_origin_null_denied(client):
    """沙箱 iframe 的 Origin 也是 null: 信任它 = 任何网页都能免认证读走第二大脑."""
    c, _ = client
    assert c.get("/api/memories", headers={"Origin": "null"}).status_code == 403


def test_security_headers_include_csp(client):
    c, _ = client
    h = c.get("/index.html").headers
    csp = h.get("content-security-policy", "")
    assert "script-src 'self'" in csp, "CSP 必须禁内联脚本(XSS 纵深防御)"
    assert "object-src 'none'" in csp
    assert "frame-ancestors 'none'" in csp


def test_no_inline_scripts_in_served_html(client):
    """HTML 里的内联 <script> 会被 CSP 静默挡掉: 引导/分享逻辑必须全部外链."""
    c, _ = client
    for path in ("/index.html", "/share.html", "/pet.html"):
        html = c.get(path).text
        import re
        inline = [m for m in re.findall(r"<script([^>]*)>", html) if "src=" not in m]
        assert not inline, f"{path} 存在内联脚本: {inline}"


def test_token_compare_is_constant_time():
    import inspect

    from echo.api import deps
    src = inspect.getsource(deps.token_matches)
    assert "compare_digest" in src
    assert deps.token_matches("t1", ["t0", "t1"]) is True
    assert deps.token_matches("", ["t0"]) is False


def test_body_size_limit_rejects_early(client):
    """Content-Length 超限在读取前拒绝(413), 不给磁盘灌满的机会."""
    c, _ = client
    r = c.post("/api/attachments",
               headers={"Content-Length": str(200 * 1024 * 1024)},
               files={"file": ("x.txt", b"hi", "text/plain")})
    assert r.status_code == 413


def test_config_api_masks_bark_key(client):
    """bark key 是推送凭据(可向机主发伪造通知): 与 LLM key 同规, 只报告已设置."""
    c, _ = client
    c.put("/api/config", json={"push": {"provider": "bark", "bark_url": "https://api.day.app/x",
                                        "bark_key": "secret-bark"}})
    d = c.get("/api/config").json()["push"]
    assert d["bark_key"] == "" and d["bark_key_set"] is True
