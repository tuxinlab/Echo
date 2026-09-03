"""记忆层: 长期记忆的写入/检索/整理.

对外契约(MemoryBackend 协议, 各后端必须实现):
  写入    add / update_content / deactivate
  检索    search(query,k)->[(Memory, score)] / similar / profiles / recent
  智能体  agent_remember / agent_recall / agent_forget
  管线    extract_from_conversation / reflect

内置本地实现 MemoryEngine(SQLite+numpy, 零外部依赖);
工厂 create_memory_backend 是唯一切换点 —— 换后端(如 mem0)不改任何调用方。
"""
from ..config import Config
from ..llm import LLMGateway
from .engine import MemoryEngine
from .text import fts_query, ngrams

__all__ = ["MemoryEngine", "create_memory_backend", "fts_query", "ngrams"]


def create_memory_backend(cfg: Config, gateway: LLMGateway, sessionmaker):
    """记忆后端工厂: 当前唯一实现为本地引擎(P2 接入 mem0 时在此切换)."""
    return MemoryEngine(cfg, gateway, sessionmaker)
