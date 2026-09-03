"""一次性迁移: 现有 memories 目录 → mem0 语义层(保留 mem0_id 双向映射).

用法: uv run python scripts/migrate_memories_to_mem0.py [--config config.yaml] [--dry-run]
- 自动先备份数据目录(数据安全第一)
- 幂等: 已有 mem0_id 的记忆跳过; 中断重跑安全
- 用 infer=False 原文入库, 保留 kind/importance 为 metadata
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import pathlib
import shutil
import sys

sys.path.insert(0, "src")

from echo.config import load_config  # noqa: E402
from echo.db import Memory, build_engine, init_db, make_sessionmaker  # noqa: E402
from echo.llm import LLMGateway  # noqa: E402
from echo.memory.mem0_backend import USER_ID  # noqa: E402

log = logging.getLogger("echo.migrate_mem0")


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    cfg = load_config(args.config)
    if not (cfg.embedding_ready and cfg.embedding.model):
        raise SystemExit("需要先配置 embedding(本地 Ollama), 否则无法迁移")

    data_dir = cfg.storage.data_dir
    backup = str(pathlib.Path(data_dir)) + "_backup_before_mem0"
    if not args.dry_run and args.config == "config.yaml":
        shutil.copytree(data_dir, backup, dirs_exist_ok=True)
        log.info("已备份数据目录 → %s", backup)

    engine = build_engine(f"{data_dir}/echo.db")
    await init_db(engine)
    sm = make_sessionmaker(engine)
    gw = LLMGateway(cfg)

    from echo.memory.mem0_backend import Mem0Backend
    backend = Mem0Backend.build(cfg, gw, sm)

    from sqlalchemy import select

    async with sm() as s:
        rows = list((await s.execute(
            select(Memory).where(Memory.active)
        )).scalars().all())
    todo = [r for r in rows if not r.mem0_id]
    log.info("待迁移 %d / 共 %d 条活跃记忆", len(todo), len(rows))
    if args.dry_run:
        for r in todo:
            log.info("[dry-run] %s [%s] %s", r.id[:8], r.kind, r.content[:50])
        await engine.dispose()
        return

    ok = fail = 0
    for r in todo:
        try:
            res = await backend.mem0.add(
                [{"role": "user", "content": r.content}], user_id=USER_ID,
                metadata={"kind": r.kind, "importance": r.importance},
                infer=False)
            events = (res or {}).get("results", [])
            mem0_id = events[0]["id"] if events else None
            if not mem0_id:
                raise RuntimeError(f"mem0 未返回 id: {r.id}")
            async with sm() as s, s.begin():
                row = await s.get(Memory, r.id)
                row.mem0_id = mem0_id
            ok += 1
            log.info("✓ %s → %s", r.id[:8], mem0_id[:12])
        except Exception as e:  # noqa: BLE001
            fail += 1
            log.error("✗ %s: %s", r.id[:8], e)

    log.info("迁移完成: 成功 %d, 失败 %d", ok, fail)
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
