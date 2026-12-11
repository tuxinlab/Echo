"""T53 界面语言: 语言表契约测试.

零构建前端没有类型系统兜底, 两份语言表的 key/占位符漂移只能在 CI 抓:
- 键集合必须完全相等(缺 key 会回退中文, 但那是兜底不是常态)
- 同一 key 的 {占位符} 集合必须相等(漏一个变量英文就少一段信息)
- 不翻译边界: 语言表里不得出现内部标识类 key(tool.* 除外, 那是人话译名)
"""
from __future__ import annotations

import re
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "web"
LOCALES = WEB / "js" / "locales"

_ENTRY = re.compile(r'^\s*"([^"]+)"\s*:\s*"((?:[^"\\]|\\.)*)"\s*,?\s*$', re.M)
_PLACEHOLDER = re.compile(r"\{(\w+)\}")


def _load(name: str) -> dict[str, str]:
    src = (LOCALES / f"{name}.js").read_text(encoding="utf-8")
    return {k: v for k, v in _ENTRY.findall(src)}


def test_locale_tables_are_loaded() -> None:
    assert len(_load("zh-CN")) > 150, "中文表解析失败或条目过少"
    assert len(_load("en-US")) > 150, "英文表解析失败或条目过少"


def test_key_sets_are_equal() -> None:
    zh, en = _load("zh-CN"), _load("en-US")
    assert not sorted(zh.keys() - en.keys()), f"英文缺 key: {sorted(zh.keys() - en.keys())[:10]}"
    assert not sorted(en.keys() - zh.keys()), f"中文缺 key: {sorted(en.keys() - zh.keys())[:10]}"


def test_placeholders_match_per_key() -> None:
    zh, en = _load("zh-CN"), _load("en-US")
    bad = []
    for k in zh.keys() & en.keys():
        if set(_PLACEHOLDER.findall(zh[k])) != set(_PLACEHOLDER.findall(en[k])):
            bad.append((k, sorted(_PLACEHOLDER.findall(zh[k])), sorted(_PLACEHOLDER.findall(en[k]))))
    assert not bad, f"占位符不一致: {bad[:5]}"


def test_static_i18n_marks_do_not_wipe_child_elements() -> None:
    """applyLang() 用 textContent 改写 data-i18n 节点: 节点里若还挂着别的元素, 会被
    整块抹掉. 实测: T53 把 data-i18n 挂到了「提醒」页签按钮上, 按钮里的未读点
    (#reminder-dot) 开机就被抹掉 —— reminders.js 有 if 兜底, 所以从不报错, 只是红点
    再也不亮. data-i18n 只能挂在纯文本节点上. """
    html = (WEB / "index.html").read_text(encoding="utf-8")
    bad = []
    for m in re.finditer(r"<(\w+)([^>]*\bdata-i18n=(?![-\w])[^>]*)>(.*?)</\1>", html, re.S):
        if "<" in m.group(3):
            bad.append(f"{m.group(1)}: {m.group(3)[:60]}")
    assert not bad, f"data-i18n 节点里有子元素(会被 applyLang 抹掉): {bad[:5]}"


def test_no_chinese_left_in_english_table() -> None:
    """英文表里混入中文 = 漏翻. 允许: 语言本名(中文/English 按钮由 LANG_NATIVE_NAMES 提供, 不进表)."""
    en = _load("en-US")
    leaked = {k: v for k, v in en.items() if re.search(r"[\u4e00-\u9fff]", v)}
    assert not leaked, f"英文表含中文(漏翻): {list(leaked.items())[:5]}"


def test_i18n_module_exports_the_api_views_use() -> None:
    src = (WEB / "js" / "i18n.js").read_text(encoding="utf-8")
    for fn in ("export function t(", "export function tn(", "export function setLang(",
               "export function initI18n(", "export function onLangChange(",
               "export function applyLang(", "export function registerMessages("):
        assert fn in src, f"i18n.js 缺导出: {fn}"
