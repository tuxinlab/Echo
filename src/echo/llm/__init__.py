"""模型网关层: 所有 LLM/视觉/embedding 调用的唯一出口.

业务代码不直接持有 OpenAI 客户端, 统一经由 LLMGateway:
- thinking 分级注入与不支持端点的自动降级
- 瞬时错误指数退避重试
- 进程内用量统计(设置页展示)
"""
from .gateway import RETRYABLE, LLMGateway, _with_retry

__all__ = ["LLMGateway", "RETRYABLE", "_with_retry"]
