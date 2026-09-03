"""换 embedding 模型后重建全部记忆向量.

用法: .venv/Scripts/python.exe scripts/reembed.py [--config config.yaml]
场景: embedding 模型/维度变更后(如 GLM embedding-3 2048维 → qwen3-embedding 1024维),
旧向量与新查询维度不匹配会被检索跳过, 运行本脚本用当前配置的模型重嵌所有记忆.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select, update  # noqa: E402

from echo.config import load_config  # noqa: E402
from echo.db import Memory, build_engine, init_db, make_sessionmaker  # noqa: E402
from echo.llm import LLMGateway  # noqa: E402
from echo.memory import MemoryEngine  # noqa: E402


async def main() -> None:
    cfg = load_config("config.yaml")
    if not cfg.embedding_ready:
        print("embedding 未配置, 无需重建")
        return
    engine = build_engine(Path(cfg.storage.data_dir) / "echo.db")
    await init_db(engine)
    sm = make_sessionmaker(engine)
    gw = LLMGateway(cfg)
    eng = MemoryEngine(cfg, gw, sm)

    async with sm() as s:
        rows = (await s.execute(
            select(Memory).where(Memory.active))).scalars().all()
    print(f"待重建记忆: {len(rows)} 条, 模型: {cfg.embedding.model}")

    ok = fail = 0
    batch = 16
    for i in range(0, len(rows), batch):
        chunk = rows[i:i + batch]
        vecs = await gw.embed([m.content for m in chunk])
        if vecs is None:
            fail += len(chunk)
            continue
        async with sm() as s, s.begin():
            for m, v in zip(chunk, vecs, strict=False):
                await s.execute(
                    update(Memory).where(Memory.id == m.id).values(embedding=v.tobytes()))
        ok += len(chunk)
        print(f"  {ok}/{len(rows)}")

    eng.bump()
    print(f"完成: 成功 {ok}, 失败 {fail}" + ("" if not fail else "(失败项暂无向量, 检索回退关键词)"))
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
