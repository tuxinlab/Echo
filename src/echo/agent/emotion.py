"""情绪输出协议: 标签词表、注入规则与解析剥离."""
from __future__ import annotations

import re

EMOTIONS = {"happy", "calm", "excited", "concerned", "playful", "proud", "neutral"}
_EMOTION_ANY_RE = re.compile(r"\[\[emotion:([a-zA-Z_]+)\]\]")

EMOTION_RULE = (
    "【输出协议】每次回复的最后一行必须是情绪标签行，格式: [[emotion:标签]]，"
    "标签只能从 happy, calm, excited, concerned, playful, proud, neutral 中选一个。"
)


def strip_emotion(text: str) -> tuple[str, str]:
    """剥离全部情绪标签(工具循环中间轮次也可能带), 返回 (干净文本, 情绪)."""
    emotion = "neutral"
    for m in _EMOTION_ANY_RE.finditer(text):
        if m.group(1).lower() in EMOTIONS:
            emotion = m.group(1).lower()
    return _EMOTION_ANY_RE.sub("", text).rstrip(), emotion
