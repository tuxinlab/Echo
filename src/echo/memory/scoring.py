"""检索打分: 三因子加权(参考斯坦福 Generative Agents).

score = 0.6*相关度 + 0.25*时近性 + 0.15*重要性, 时近性按 7 天半衰期指数衰减。
"""
from __future__ import annotations

import datetime as dt

from ..db import Memory, now

W_RELEVANCE, W_RECENCY, W_IMPORTANCE = 0.6, 0.25, 0.15
HALF_LIFE_HOURS = 168.0  # 7天


def recency(updated_at: dt.datetime) -> float:
    hours = max((now() - updated_at).total_seconds() / 3600.0, 0.0)
    return 0.5 ** (hours / HALF_LIFE_HOURS)


def combined(rel: float, m: Memory) -> float:
    return (W_RELEVANCE * rel + W_RECENCY * recency(m.updated_at)
            + W_IMPORTANCE * (m.importance / 10.0))
