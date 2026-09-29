"""原子写文本: 崩溃/断电不会留下半截文件.

直接 write_text 覆盖时若进程中途死掉, 旧内容已被截断、新内容没写完 →
下次读就是解析失败。config.yaml 坏掉等于连 auth.tokens 一起丢且起不来,
账本坏掉等于当日打扰限额清零、"当天已提醒"标记丢失(提醒会重发)。
"""
from __future__ import annotations

import os
from pathlib import Path


def atomic_write_text(path: str | Path, text: str, encoding: str = "utf-8") -> None:
    p = Path(path)
    tmp = p.with_name(p.name + ".tmp")
    with open(tmp, "w", encoding=encoding) as f:
        f.write(text)
        # rename 原子但不管刷盘: 不 fsync 的话断电后 rename 过的文件可能是空/半截,
        # 恰好是本模块声称要防的故障(config.yaml 连 tokens 一起丢)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, p)   # 同一文件系统内的改名: 读者要么看到旧版本, 要么看到新版本
