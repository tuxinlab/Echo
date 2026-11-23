"""Echo 入口: python main.py [--config config.yaml] [--host 0.0.0.0] [--port 8317] [--token T]"""
from __future__ import annotations

import argparse
import logging
import sys

import uvicorn

from echo import __version__
from echo.api import create_app
from echo.config import load_config


def main() -> None:
    ap = argparse.ArgumentParser(description="Echo - 个人第二大脑")
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--host", default=None)
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--token", default=None,
                    help="注入访问令牌(写入 auth.tokens 并持久化); 桌面 sidecar 模式由壳自动生成传入")
    args = ap.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    try:  # Windows 控制台中文安全输出
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass

    cfg = load_config(args.config)
    host = args.host or cfg.server.host
    port = args.port or cfg.server.port
    # CLI 指定的监听地址必须回写配置: 安全检查(_guard_insecure_exposure)读的是
    # 配置值, 不回写的话 `--host 0.0.0.0` 会在配置仍写 127.0.0.1 的情况下静默对外
    cfg.server.host, cfg.server.port = host, port
    if args.token:
        # sidecar 模式: 壳首启生成随机令牌, 每次启动传入同一令牌。
        # auth 不在可编辑分区(save_to_file 刻意不碰它, 防页面配置吞令牌),
        # 这里直接补写 YAML, 让令牌持久化 —— 手机等其他端从设置页读到的也是它。
        cfg.auth.tokens = [args.token]
        try:
            from pathlib import Path as _Path

            import yaml as _yaml

            from echo.fsio import atomic_write_text

            p = _Path(args.config)
            raw = _yaml.safe_load(p.read_text(encoding="utf-8")) or {}
            raw.setdefault("auth", {})["tokens"] = [args.token]
            atomic_write_text(p, _yaml.safe_dump(raw, allow_unicode=True, sort_keys=False))
        except (OSError, _yaml.YAMLError) as exc:  # noqa: BLE001 落盘失败不挡启动
            print(f"[echo] 令牌写入配置失败(不影响本次运行): {exc}")
    app = create_app(cfg)
    print(f"Echo v{__version__} → http://{host}:{port}")
    uvicorn.run(app, host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
