"""Echo 入口: python main.py [--config config.yaml] [--host 0.0.0.0] [--port 8317]"""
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
    app = create_app(cfg)
    print(f"Echo v{__version__} → http://{host}:{port}")
    uvicorn.run(app, host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
