"""纯函数单测: parse_due / ngrams / fts_query / strip_emotion / _header_safe."""
import datetime as dt
import urllib.parse

from echo.agent import strip_emotion
from echo.memory import fts_query, ngrams
from echo.services.push import _header_safe
from echo.services.tasks import parse_due


class TestParseDue:
    def test_datetime(self):
        assert parse_due("2026-09-10 14:30") == dt.datetime(2026, 9, 10, 14, 30)

    def test_iso_t(self):
        assert parse_due("2026-09-10T09:00") == dt.datetime(2026, 9, 10, 9, 0)

    def test_date_only_defaults_9am(self):
        assert parse_due("2026-09-10") == dt.datetime(2026, 9, 10, 9, 0)

    def test_empty_and_none(self):
        assert parse_due("") is None
        assert parse_due(None) is None

    def test_garbage(self):
        assert parse_due("下周三吧") is None
        assert parse_due("2026-13-99") is None


class TestNgrams:
    def test_english_words(self):
        assert ngrams("Hello World 123") == "hello world 123"

    def test_cjk_bigram(self):
        # 北京国际机场 → 相邻二元组
        assert ngrams("北京国际机场") == "北京 京国 国际 际机 机场"

    def test_single_cjk_char(self):
        assert ngrams("饭") == "饭"

    def test_mixed(self):
        toks = ngrams("用python写代码").split()
        assert "python" in toks and "用p" not in toks
        assert "写代" in toks and "代码" in toks


class TestFtsQuery:
    def test_quoted_and_joined(self):
        assert fts_query("北京 旅游") == '"北京" AND "旅游"'

    def test_cjk_bigram_query(self):
        assert fts_query("国际机场") == '"国际" AND "际机" AND "机场"'

    def test_caps_at_12_tokens(self):
        assert len(fts_query("一 二 三 四 五 六 七 八 九 十 十一 十二 十三").split(" OR ")) == 12

    def test_long_query_uses_or_for_recall(self):
        # T14: 长句逐词 AND 几乎必然零召回 → OR + rank 排序兜底
        assert " OR " in fts_query("用户喜欢周末徒步和摄影")
        assert " AND " in fts_query("周末 徒步")

    def test_empty(self):
        assert fts_query("") == '""'


class TestStripEmotion:
    def test_tail_tag(self):
        assert strip_emotion("早上好！[[emotion:happy]]") == ("早上好！", "happy")

    def test_mid_tags_kept_clean(self):
        clean, emo = strip_emotion("第一段[[emotion:playful]]\n第二段[[emotion:happy]]")
        assert clean == "第一段\n第二段"
        assert emo == "happy"  # 取最后一个合法标签

    def test_invalid_tag_falls_back_neutral(self):
        assert strip_emotion("你好[[emotion:angry]]") == ("你好", "neutral")

    def test_no_tag(self):
        assert strip_emotion("普通回复") == ("普通回复", "neutral")

    def test_case_insensitive(self):
        assert strip_emotion("嗯嗯[[emotion:HAPPY]]") == ("嗯嗯", "happy")


class TestHeaderSafe:
    def test_ascii_unchanged(self):
        assert _header_safe("Echo morning") == "Echo morning"

    def test_chinese_urlencoded_and_reversible(self):
        s = _header_safe("Echo · 早安简报")
        s.encode("latin-1")  # 不再抛异常
        assert urllib.parse.unquote(s) == "Echo · 早安简报"
