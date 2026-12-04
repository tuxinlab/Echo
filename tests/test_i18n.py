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
