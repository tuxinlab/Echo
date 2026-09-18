"""检索打分: 三因子加权(参考斯坦福 Generative Agents) × 可信度乘数.

score = (0.6*相关度 + 0.25*时近性 + 0.15*重要性) × trust
trust(T33, "永远不让 LLM 相信它知道的一切"):
- confirmed 1.1(确认加权) / corrected 1.0(人工修正过的现行记忆)
- unsure|shelved 0.55(存疑与已放下强降权, 但不消失——可复核)
- unconfirmed 0.9+0.1*confidence(抽取置信度越高越接近直陈), 超 30 天未确认再 ×0.85(久未确认衰减)
"""
from __future__ import annotations

import datetime as dt

from ..db import Memory, now

W_RELEVANCE, W_RECENCY, W_IMPORTANCE = 0.6, 0.25, 0.15
HALF_LIFE_HOURS = 168.0  # 7天

_UNCONFIRMED_DECAY_DAYS = 30
_UNCONFIRMED_DECAY = 0.85


def recency(updated_at: dt.datetime) -> float:
    hours = max((now() - updated_at).total_seconds() / 3600.0, 0.0)
    return 0.5 ** (hours / HALF_LIFE_HOURS)


def trust(m: Memory) -> float:
    """可信度乘数: 状态机 + 置信度 + 久未确认衰减(T33)."""
    status = getattr(m, "status", "unconfirmed") or "unconfirmed"
    if status == "confirmed":
        return 1.1
    if status == "corrected":
        return 1.0
    if status in ("unsure", "shelved"):
        return 0.55
    conf = m.confidence if getattr(m, "confidence", None) is not None else 0.8
    factor = 0.9 + 0.1 * max(0.0, min(1.0, float(conf)))
    if m.created_at and (now() - m.created_at).days > _UNCONFIRMED_DECAY_DAYS:
        factor *= _UNCONFIRMED_DECAY
    return factor


def combined(rel: float, m: Memory) -> float:
    base = (W_RELEVANCE * rel + W_RECENCY * recency(m.updated_at)
            + W_IMPORTANCE * (m.importance / 10.0))
    return base * trust(m)
