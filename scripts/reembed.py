"""手动重建全部活跃记忆的向量(含从没有过向量的历史记忆).

用法: .venv/Scripts/python.exe scripts/reembed.py [--config config.yaml]
日常无需运行: 服务启动时后台巡检会自动重嵌指纹不符的记忆, 并为缺失向量的现行记忆
补齐(T58, 含关键词时期写入的历史记忆)。本脚本用于想立即完成/不想等后台分批的场景,
或嵌入端点行为怪异需要一次性全量重建时.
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
            # embedding_model 必须一起写: 指纹不符的行会被启动巡检判为待重嵌, 白做一遍;
            # updated_at 钉住原值: 补向量是维护不是活跃度(与服务端 reembed_mismatched 同规)
            for m, v in zip(chunk, vecs, strict=False):
                await s.execute(
                    update(Memory).where(Memory.id == m.id)
                    .values(embedding=v.tobytes(), embedding_model=cfg.embedding.model,
                            updated_at=Memory.updated_at))
        ok += len(chunk)
        print(f"  {ok}/{len(rows)}")

    eng.bump()
    print(f"完成: 成功 {ok}, 失败 {fail}" + ("" if not fail else "(失败项暂无向量, 检索回退关键词)"))
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
