"""检索打分: 三因子加权(参考斯坦福 Generative Agents) × 可信度 × 使用信号.

score = (0.6*相关度 + 0.25*时近性 + 0.15*重要性) × trust × usage
trust(T33, "永远不让 LLM 相信它知道的一切"):
- confirmed 1.1(确认加权) / corrected 1.0(人工修正过的现行记忆)
- unsure|shelved 0.55(存疑与已放下强降权, 但不消失——可复核)
- unconfirmed 0.9+0.1*confidence(抽取置信度越高越接近直陈), 超 30 天未确认再 ×0.85(久未确认衰减)
usage(T36 使用信号): recall_count 数据源是 mark_recalled——只在记忆真正注入上下文时计数
(配合会话内去重, 不再每轮通胀):
- 近 14 天被召回过 → 复述效应微升(≤ +10%): 越用越准
- 60 天从未被召回且重要度低 → 轻微失活(×0.85): 躺着不用的琐事给召回让路
"""
from __future__ import annotations

import datetime as dt
import math

from ..db import Memory, now

W_RELEVANCE, W_RECENCY, W_IMPORTANCE = 0.6, 0.25, 0.15
HALF_LIFE_HOURS = 168.0  # 7天

_UNCONFIRMED_DECAY_DAYS = 30
_UNCONFIRMED_DECAY = 0.85

# ---- 混合检索(T37): 向量与 FTS 两路的融合参数 -----------------------------
HYBRID_KW_TOP = 0.6      # 仅关键词命中时, FTS 第 1 名折算出的相关度
HYBRID_KW_FLOOR = 0.1    # 同上, 末名; 中间线性递减(相关度信号, 再进三因子重排)
HYBRID_DUAL_BONUS = 0.05  # 双榜命中: 两路独立证据都认为相关, 小幅加分

_REHEARSAL_DAYS = 14      # 最近被召回过才算"在用"
_REHEARSAL_CAP = 0.10     # 复述增益上限
_DORMANT_DAYS = 60        # 从未召回且过了这么多天 → 低重要记忆轻微失活
_DORMANT_DECAY = 0.85
_DORMANT_MAX_IMPORTANCE = 4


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


def usage(m: Memory) -> float:
    """使用信号乘数(T36): 复述效应 + 休眠失活.

    前提: mark_recalled 只在注入时调用(会话内去重修复后, recall_count 不再逐轮通胀)。
    """
    count = m.recall_count or 0
    if m.last_recalled_at is not None:
        if (now() - m.last_recalled_at).days <= _REHEARSAL_DAYS:
            return 1.0 + _REHEARSAL_CAP * min(1.0, math.log2(1 + count) / 3.0)
    elif (m.created_at and (now() - m.created_at).days > _DORMANT_DAYS
          and not count and m.importance <= _DORMANT_MAX_IMPORTANCE):
        return _DORMANT_DECAY
    return 1.0


def kw_rel(rank: int, total: int) -> float:
    """仅 FTS 命中(无向量相关度信号)时, 按名次折算相关度: 第 1 名 HYBRID_KW_TOP,
    线性降到末名 HYBRID_KW_FLOOR。折算值再进三因子重排, 与向量命中同一量纲。"""
    span = HYBRID_KW_TOP - HYBRID_KW_FLOOR
    frac = 1.0 - rank / max(total - 1, 1)
    return HYBRID_KW_FLOOR + span * max(0.0, frac)


def combined(rel: float, m: Memory) -> float:
    base = (W_RELEVANCE * rel + W_RECENCY * recency(m.updated_at)
            + W_IMPORTANCE * (m.importance / 10.0))
    return base * trust(m) * usage(m)
