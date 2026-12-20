"""语言识别与内容判定分派（ADR-0018 §3 / §4）。

``LANGUAGE_CAPABILITY_MATRIX`` 的「判定支持」列必须有消费方：英文按英文策略
判（空白分词 + 小写化 + 英文停用词），中文（简繁）走中文策略，日语等判定
不支持的语言**跳过**槽位级来源校验而不是拿中文规则去判。本文件钉住：

1. 脚本识别：假名 → 日语；汉字 → 简/繁中文；拉丁 → 英文；识别不出 → None。
2. 分派依据是记忆的抽取语言（``metadata['language']`` 优先，缺失时才识别）。
3. 英文策略：停用词不让「the / is / in」把正常英文句子判成未接地；ASCII
   关键字整词匹配（``live`` 不得命中 ``deliver``）。
4. 日语判定支持=否：跳过槽位级来源校验（声明过的缺口，不是静默按中文判）。
5. 简繁各自保持源字形（不做归一化）。
"""

from __future__ import annotations

from typing import Any

from thinkback.domain.attribution import resolve_attribution, salient_tokens, verify_grounding
from thinkback.domain.engine import Language
from thinkback.domain.language import detect_language, judgment_language, judgment_supported
from thinkback.domain.slots.canonical import memory_conflict_slot
from thinkback.domain.slots.extractors import extract_current_location
from thinkback.domain.slots.support import memory_supported_by_source


def _meta(source_text: str, **extra: Any) -> dict[str, Any]:
    return {"source_text": source_text, **extra}


# ── 语言识别 ───────────────────────────────────────────────────────


def test_detect_language_by_script() -> None:
    assert detect_language("我现在住在杭州") is Language.SIMPLIFIED_CHINESE
    assert detect_language("我現在住在臺北") is Language.TRADITIONAL_CHINESE
    assert detect_language("ユーザーは東京に住んでいます") is Language.JAPANESE
    assert detect_language("I live in Shanghai") is Language.ENGLISH
    assert detect_language("12345") is None
    assert detect_language("") is None


def test_judgment_language_prefers_the_recorded_language() -> None:
    """语言标记存在记忆记录上时以它为准（ADR-0018 §3：分派依据是抽取语言）。"""
    assert judgment_language("I live in Shanghai") is Language.ENGLISH
    assert judgment_language("I live in Shanghai", {"language": "ja"}) is Language.JAPANESE
    # 非法/未知语言标记回退到识别，不静默当作支持判定。
    assert judgment_language("我现在住在杭州", {"language": "xx"}) is Language.SIMPLIFIED_CHINESE


def test_judgment_support_comes_from_the_capability_matrix() -> None:
    assert judgment_supported(Language.SIMPLIFIED_CHINESE) is True
    assert judgment_supported(Language.TRADITIONAL_CHINESE) is True
    assert judgment_supported(Language.ENGLISH) is True
    assert judgment_supported(Language.JAPANESE) is False
    assert judgment_supported(None) is False


# ── 英文策略 ───────────────────────────────────────────────────────


def test_english_strategy_drops_stopwords() -> None:
    tokens = salient_tokens("The user prefers coffee in the morning", language=Language.ENGLISH)
    assert "the" not in tokens
    assert "in" not in tokens
    assert tokens == ("user", "prefers", "coffee", "morning")


def test_english_stopwords_do_not_make_a_sentence_ungrounded() -> None:
    """停用词不参与接地判定 —— 否则英文改写多一个 "the" 就被判成编造。"""
    attribution = resolve_attribution([{"role": "user", "content": "User likes coffee in morning"}])

    # 候选比源多一个停用词 "the"：英文策略滤掉停用词后放行。
    english = verify_grounding(
        "The user likes coffee in the morning",
        attribution,
        language=Language.ENGLISH,
    )
    assert english.admitted is True

    fabricated = verify_grounding(
        "The user prefers tea",
        attribution,
        language=Language.ENGLISH,
    )
    assert fabricated.admitted is False
    assert "tea" in fabricated.rejected_tokens


def test_source_markers_match_whole_words_in_english() -> None:
    """``live`` 不得命中 ``deliver``：英文关键字按整词匹配，不是子串。"""
    assert (
        memory_supported_by_source(
            "User lives in Shanghai",
            _meta("I deliver packages every day"),
        )
        is False
    )
    assert (
        memory_supported_by_source(
            "User lives in Shanghai",
            _meta("I live in Shanghai"),
        )
        is True
    )


# ── 日语：声明过的缺口，判定要跳过而非按中文判 ──────────────────────


def test_japanese_memory_skips_slot_level_source_judgement() -> None:
    """日语「判定支持=否」→ 跳过槽位级来源校验（不是拿中文规则去判）。"""
    memory = "User lives in 杭州"  # 若按中文/英文策略判，这份源文本会被拒
    source = _meta("今天天气不错")
    assert memory_supported_by_source(memory, source) is False

    # 同样的记忆文本，只要语言标记是日语，就按「声明过的缺口」跳过判定。
    skipped = _meta("今天天气不错", language="ja")
    assert memory_supported_by_source(memory, skipped) is True


# ── 简繁中文：共用策略，但保持源字形 ────────────────────────────────


def test_traditional_chinese_reuses_the_chinese_strategy() -> None:
    assert (
        memory_supported_by_source(
            "用戶住在臺北市",
            _meta("我現在住在臺北市"),
        )
        is True
    )
    assert (
        memory_supported_by_source(
            "用戶住在臺北市",
            _meta("今天天氣不錯"),
        )
        is False
    )


def test_source_script_is_preserved_without_normalization() -> None:
    """简繁不归一化：输入什么字形，抽取出的槽位值就是什么字形。"""
    assert extract_current_location("用戶住在臺北市") == "臺北市"
    assert extract_current_location("用户住在台北市") == "台北市"
    assert memory_conflict_slot("用戶住在臺北市") == "current_location"
    assert memory_conflict_slot("用户住在台北市") == "current_location"
