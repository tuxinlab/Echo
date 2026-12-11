"""Web Push 兜底推送(T21): 浏览器全部离线时, 主动消息经 VAPID 推成系统通知.

- 依赖可选组 `echo-brain[webpush]`(pywebpush); 未安装/未启用/缺密钥时静默跳过。
- 投递时机: _deliver 里 WS 在线客户端数为 0 才发——在线时 WS 已实时送达,
  再推系统通知就是双重打扰(ADR-009 同一哲学: 打扰要预算)。
- 订阅存 `data/webpush_subscriptions.json`(endpoint 去重); 投递中 404/410 的
  死订阅顺手清理(浏览器卸载/权限收回后推送端点会失效)。
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
from pathlib import Path

from ..config import Config
from ..fsio import atomic_write_text

log = logging.getLogger("echo.webpush")

_PYGONE_CODES = (404, 410)  # 推送服务明确表示该订阅已失效
MAX_SUBSCRIPTIONS = 50      # 单用户多设备够了; 订阅来自可写接口, 必须封顶


class SubscriptionStore:
    """浏览器推送订阅的持久化: {endpoint: {p256dh, auth, user_agent, created_at}}."""

    def __init__(self, path: Path):
        self.path = path

    def _load(self) -> dict:
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                return data if isinstance(data, dict) else {}
            except (json.JSONDecodeError, OSError):
                log.warning("订阅文件损坏, 重置: %s", self.path)
        return {}

    def _save(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(self.path, json.dumps(data, ensure_ascii=False, indent=1))

    def all(self) -> dict:
        return self._load()

    def add(self, endpoint: str, p256dh: str, auth: str, user_agent: str = "") -> None:
        import datetime as dt

        data = self._load()
        data[endpoint] = {"p256dh": p256dh, "auth": auth, "user_agent": user_agent[:200],
                          "created_at": f"{dt.datetime.now():%Y-%m-%d %H:%M:%S}"}
        # 条目数封顶: 订阅是可写入口, 不设上限就能被无限堆进文件
        if len(data) > MAX_SUBSCRIPTIONS:
            oldest = sorted(data.items(), key=lambda kv: kv[1].get("created_at", ""))
            for key, _ in oldest[:len(data) - MAX_SUBSCRIPTIONS]:
                data.pop(key, None)
        self._save(data)

    def remove(self, endpoint: str) -> None:
        data = self._load()
        if data.pop(endpoint, None) is not None:
            self._save(data)


def store_for(cfg: Config) -> SubscriptionStore:
    return SubscriptionStore(Path(cfg.storage.data_dir) / "webpush_subscriptions.json")


def generate_vapid_keys() -> tuple[str, str]:
    """生成一对 VAPID 密钥, 返回 (公钥, 私钥), 均为 base64url 无填充.

    与 scripts/gen_vapid_keys.py 同一算法(P-256; 公钥 65 字节未压缩点).
    cryptography 随可选组 `echo-brain[webpush]` 安装, 没装就明确说出来 ——
    设置页「生成密钥」据此给出"请安装依赖"的提示, 而不是一个 500."""
    try:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec
    except ImportError as e:  # 可选依赖未安装
        raise RuntimeError("生成密钥需要可选依赖: uv sync --extra webpush") from e

    def b64url(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    priv = ec.generate_private_key(ec.SECP256R1())
    private_b64 = b64url(priv.private_numbers().private_value.to_bytes(32, "big"))
    public_b64 = b64url(priv.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint))
    return public_b64, private_b64


def _push_one(subscription_info: dict, data: str, private_key: str, claims: dict) -> None:
    """单条投递(阻塞, 调用方放线程池); 独立成函数便于测试替换."""
    from pywebpush import webpush  # 延迟导入: 可选依赖

    webpush(subscription_info=subscription_info, data=data,
            vapid_private_key=private_key, vapid_claims=claims)


async def send_web_push(cfg: Config, store: SubscriptionStore,
                        title: str, body: str, url: str = "/index.html",
                        tag: str = "") -> tuple[int, int]:
    """投递到所有订阅, 返回 (成功条数, 尝试的订阅总数); 死订阅(404/410)自动移除.

    total=0 表示还没有任何浏览器订阅 —— 对送达账本(T61)这是"未配置"不是故障;
    依赖未装但有订阅则算失败路径, 让账本把"开了开关却送不出去"亮出来。"""
    wp = getattr(cfg, "webpush", None)
    if not wp or not wp.enabled or not wp.public_key or not wp.private_key:
        return 0, 0
    try:
        from pywebpush import WebPushException  # 延迟导入: 可选依赖, 未安装则整段跳过
    except ImportError:
        log.debug("pywebpush 未安装, 跳过 Web Push(可选组 echo-brain[webpush])")
        return 0, len(store.all())

    # tag 相同的通知在系统托盘里会互相顶掉。以前不带 tag → 落到 sw.js 的兜底 "echo",
    # 于是离线期间后一条提醒会把还没看的上一条直接吃掉一条不剩。
    # 默认按标题去重: 同一件事反复提醒只留最新一条, 不同事项各自并存。
    payload = json.dumps({"title": title, "body": body, "url": url,
                          "tag": tag or title}, ensure_ascii=False)
    subs = store.all()
    sent, dead = 0, []
    for endpoint, sub in subs.items():
        info = {"endpoint": endpoint, "keys": {"p256dh": sub.get("p256dh", ""),
                                               "auth": sub.get("auth", "")}}
        try:
            await asyncio.to_thread(_push_one, info, payload,
                                    wp.private_key, {"sub": wp.subject})
            sent += 1
        except WebPushException as e:
            status = getattr(getattr(e, "response", None), "status_code", None)
            if status in _PYGONE_CODES:
                dead.append(endpoint)
            else:
                log.warning("Web Push 投递失败(%s…): %s", endpoint[:48], e)
        except Exception as e:  # noqa: BLE001  单订阅故障不影响其它
            log.warning("Web Push 投递异常(%s…): %s", endpoint[:48], e)
    for endpoint in dead:
        store.remove(endpoint)
        log.info("清理失效订阅: %s…", endpoint[:48])
    return sent, len(subs)
