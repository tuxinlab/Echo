"""记忆层: 长期记忆的写入/检索/整理.

对外契约(MemoryBackend 协议, 各后端必须实现):
  写入    add / update_content / deactivate / supersede / confirm
  检索    search(query,k,include_expired)->[(Memory, score)] / similar / profiles
          / recent(kind,include_expired) / stale / top_intentions / trends / chain
          / mark_recalled / by_ref(短 id 解析, 对话内徽章用)
  智能体  agent_remember / agent_recall(include_history) / agent_trends / agent_forget
  管线    extract_from_conversation / reflect
  维护    embedding_mismatch / start_embedding_maintenance(向量指纹巡检+后台重嵌/缺失回填)

检索是混合式(T37): 向量(余弦阈值可配)与 FTS 各取候选, 双路命中融合重排
(仅关键词命中的按名次折算相关度), LIKE 兜底。打分见 scoring: 三因子 × trust × usage。

双时态约定(ADR-010): "现行有效" = active AND valid_until IS NULL;
supersede 取代旧记忆时不删行, 关 valid_until 留档供历史问答。

两个实现, 经 config.memory.backend 切换(工厂是唯一切换点):
- local  MemoryEngine      SQLite+numpy 内置引擎, 零外部依赖
- mem0   Mem0Backend       mem0 语义大脑 + 本地目录账本(需 embedding 配置)
"""
import logging

from ..config import Config
from ..llm import LLMGateway
from .engine import MemoryEngine
from .text import fts_query, ngrams

log = logging.getLogger("echo.memory")

__all__ = ["MemoryEngine", "create_memory_backend", "fts_query", "ngrams"]


def create_memory_backend(cfg: Config, gateway: LLMGateway, sessionmaker):
    """记忆后端工厂: 唯一切换点, 调用方无感知."""
    if cfg.memory.backend == "mem0":
        if not (cfg.embedding_ready and cfg.embedding.model):
            log.warning("memory.backend=mem0 需要 embedding 配置, 已回退 local 引擎")
        else:
            try:
                from .mem0_backend import Mem0Backend

                return Mem0Backend.build(cfg, gateway, sessionmaker)
            except Exception as e:  # noqa: BLE001  mem0 未安装/构建失败 → 可用性优先
                log.warning("mem0 后端构建失败(%s), 已回退 local 引擎", e)
    return MemoryEngine(cfg, gateway, sessionmaker)
