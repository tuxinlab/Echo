"""检索查询的中文时间词解析(T42): "上周说的那个""三天前聊的" → 时间窗.

纯规则表驱动, 不经 LLM: 检索热路径上多一次 re 扫描的代价, 换回时间维度的排序信号
(occurred_at 自 ADR-010 落库以来一直存而不用, 这里第一次参与排序)。
命中返回半开时间窗 (start, end); 无时间语义返回 None。
记忆侧的对照时间由 engine 选 occurred_at or created_at —— "X时间说的"指的是
这件事被说出口的时候, 事件时间未知就回退到记录时间。
"""
from __future__ import annotations

import datetime as dt
import re


def _midnight(d: dt.datetime) -> dt.datetime:
    return d.replace(hour=0, minute=0, second=0, microsecond=0)


def _monday(d: dt.datetime, weeks_back: int = 0) -> dt.datetime:
    return _midnight(d) - dt.timedelta(days=d.weekday(), weeks=weeks_back)


def _month_start(d: dt.datetime, months_back: int = 0) -> dt.datetime:
    y, m = d.year, d.month - months_back
    while m <= 0:
        m += 12
        y -= 1
    return dt.datetime(y, m, 1)


_CN = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
       "六": 6, "七": 7, "八": 8, "九": 9}


def _cn_num(s: str) -> int:
    """中文/阿拉伯数字: "三"→3, "二十"→20, "5"→5; 解析不动返回 0。"""
    if s.isdigit():
        return int(s)
    if "十" in s:
        a, _, b = s.partition("十")
        return _CN.get(a, 1) * 10 + (_CN.get(b, 0) if b else 0)
    return _CN.get(s, 0)


def _ago(n: dt.datetime, m: re.Match, unit_days: int) -> tuple[dt.datetime, dt.datetime]:
    """N 个单位前: ±50% 模糊窗 —— "三天前"不必精确到第 72 小时。"""
    k = max(_cn_num(m.group(1)), 1) * unit_days
    return n - dt.timedelta(days=k * 1.5), n - dt.timedelta(days=k * 0.5)


# 顺序即优先级: 长词(上上周/上上个月/前年)必须排在对应短词(上周/上个月/去年)前面
_PATTERNS = [
    (re.compile(r"今天|今日"), lambda n, m: (_midnight(n), n)),
    (re.compile(r"昨天|昨日"),
     lambda n, m: (_midnight(n) - dt.timedelta(days=1), _midnight(n))),
    (re.compile(r"前天"),
     lambda n, m: (_midnight(n) - dt.timedelta(days=2), _midnight(n) - dt.timedelta(days=1))),
    (re.compile(r"上上周"), lambda n, m: (_monday(n, 2), _monday(n, 1))),
    (re.compile(r"上周|上个星期|上一周"), lambda n, m: (_monday(n, 1), _monday(n))),
    (re.compile(r"本周|这周|这个星期"), lambda n, m: (_monday(n), n)),
    (re.compile(r"上上个月"), lambda n, m: (_month_start(n, 2), _month_start(n, 1))),
    (re.compile(r"上个月|上月"), lambda n, m: (_month_start(n, 1), _month_start(n))),
    (re.compile(r"这个月|本月"), lambda n, m: (_month_start(n), n)),
    (re.compile(r"前年"),
     lambda n, m: (dt.datetime(n.year - 2, 1, 1), dt.datetime(n.year - 1, 1, 1))),
    (re.compile(r"去年|上一年"),
     lambda n, m: (dt.datetime(n.year - 1, 1, 1), dt.datetime(n.year, 1, 1))),
    (re.compile(r"今年|这一年"), lambda n, m: (dt.datetime(n.year, 1, 1), n)),
    (re.compile(r"(\d+|[一二两三四五六七八九十]+)个?月前"), lambda n, m: _ago(n, m, 30)),
    (re.compile(r"(\d+|[一二两三四五六七八九十]+)个?(?:星期|周)前"), lambda n, m: _ago(n, m, 7)),
    (re.compile(r"(\d+|[一二两三四五六七八九十]+)天前"), lambda n, m: _ago(n, m, 1)),
    (re.compile(r"(\d+|[一二两三四五六七八九十]+)年前"), lambda n, m: _ago(n, m, 365)),
]


def parse_time_hint(query: str, now: dt.datetime | None = None):
    """从查询里解析时间词, 返回半开时间窗 (start, end); 没有时间语义返回 None。

    纯词法匹配: "明天要买牛奶"不含任何模式词, 不会误触发。
    """
    n = now or dt.datetime.now()
    for rx, win in _PATTERNS:
        m = rx.search(query)
        if m:
            start, end = win(n, m)
            if start < end:
                return start, end
    return None
