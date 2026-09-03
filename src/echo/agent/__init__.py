"""agent 层: 智能体编排模式(不含业务与持久化决策).

模块职责:
- context.py    上下文组装(system prompt / 历史窗口)
- tools.py      工具 schema 注册 + 依赖注入式执行
- loop.py       AgentLoop: 流式调用 + 工具循环, 产出纯事件流
- compaction.py 滚动压缩(长会话摘要)
- emotion.py    情绪输出协议

设计参考: OpenAI Agents SDK(Agent/Runner 分离、语义化事件、max_turns)、
PydanticAI(依赖注入)、Anthropic compaction。
"""
from .compaction import maybe_compact
from .context import WEEKDAYS, ContextBuilder
from .emotion import EMOTION_RULE, EMOTIONS, strip_emotion
from .loop import MAX_TOOL_ROUNDS, AgentLoop
from .tools import TOOL_DEFS, ToolRegistry

__all__ = [
    "AgentLoop", "ContextBuilder", "ToolRegistry", "maybe_compact",
    "strip_emotion", "TOOL_DEFS", "MAX_TOOL_ROUNDS", "EMOTION_RULE",
    "EMOTIONS", "WEEKDAYS",
]
