"""检索文本处理: FTS 索引/查询的中文 bigram 变换."""
from __future__ import annotations

import re

_ASCII_WORD = re.compile(r"[a-z0-9]+")
_CJK_RUN = re.compile(r"[\u4e00-\u9fff]+")


def ngrams(s: str) -> str:
    """FTS 索引文本: 英文按词、中文按二元组, 空格分隔."""
    s = s.lower()
    toks: list[str] = _ASCII_WORD.findall(s)
    for run in _CJK_RUN.findall(s):
        if len(run) == 1:
            toks.append(run)
        else:
            toks.extend(run[i:i + 2] for i in range(len(run) - 1))
    return " ".join(toks)


def fts_query(q: str) -> str:
    """查询词同样 bigram 化, 每个 token 加引号防语法错误.

    ≤3 个 token 用 AND(短查询要精确); 更多用 OR(长句逐词 AND 几乎必然零召回,
    交给 FTS rank 排序兜底, 工程债 T14)。
    """
    toks = ngrams(q).split()
    if not toks:
        return '""'
    op = " AND " if len(toks) <= 3 else " OR "
    return op.join(f'"{t}"' for t in toks[:12])
