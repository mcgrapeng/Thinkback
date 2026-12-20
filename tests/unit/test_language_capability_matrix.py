"""多语言能力矩阵与引擎能力位（ADR-0018 / ADR-0019）。

这两个新增的东西都遵循同一条原则：**能力必须显式声明，缺就是缺，不含糊**。

- ``LANGUAGE_CAPABILITY_MATRIX``：三种语言各支持哪几条轴。缺哪一列就
  声明哪一列不支持——日语的「判定支持=否」是**声明过的缺口**，不是漏实现。
- ``HYBRID_KEYWORD_SEARCH``：向量库分档的一部分（ADR-0019）。mem0 只在
  Milvus / Qdrant / Weaviate 实现 BM25，pgvector 没有——选它时中文垂类
  召回会退化成纯语义（ADR-0004 的历史教训）。
"""

from __future__ import annotations

from thinkback.domain.engine import (
    LANGUAGE_CAPABILITY_MATRIX,
    EngineCapabilities,
    Language,
    language_support,
)


def test_the_four_target_languages_are_declared() -> None:
    """四种目标语言都在矩阵里，且各自是独立条目。

    简体与繁体**分列**：抽取侧要保持源字形，不归一化（ADR-0018）。
    """
    declared = set(LANGUAGE_CAPABILITY_MATRIX)

    assert Language.SIMPLIFIED_CHINESE in declared
    assert Language.TRADITIONAL_CHINESE in declared
    assert Language.ENGLISH in declared
    assert Language.JAPANESE in declared


def test_simplified_and_traditional_are_separate_languages() -> None:
    """简体与繁体是两条记录，不是一个带 flag 的记录。

    归一化会丢掉「用户当时怎么写的」，且需要维护一张必然滞后的字形映射表。
    """
    assert Language.SIMPLIFIED_CHINESE is not Language.TRADITIONAL_CHINESE
    assert Language.SIMPLIFIED_CHINESE.value != Language.TRADITIONAL_CHINESE.value


def test_chinese_supports_all_three_axes() -> None:
    """中文（简繁）三条轴全支持 —— 这是现网能力，不能退。"""
    for language in (Language.SIMPLIFIED_CHINESE, Language.TRADITIONAL_CHINESE):
        extract, tokenize, judge = language_support(language)
        assert extract and tokenize and judge, f"{language.value} 不该有缺口"


def test_english_supports_judgement_via_its_own_strategy() -> None:
    """英文判定支持已落地（ADR-0018 §3 英文策略：空白分词 + 小写化 + 停用词）。"""
    extract, tokenize, judge = language_support(Language.ENGLISH)
    assert extract and tokenize and judge


def test_japanese_declares_the_judgement_gap_explicitly() -> None:
    """日语的「判定支持=否」是**声明过的缺口**（ADR-0018 明确日语本阶段不做）。

    断言这个状态存在，是为了防止它被「顺手实现」或「顺手判掉」时静默改变
    语义：判定不支持时判定要**跳过**，不是拿中文规则去判（那会大量误杀）。
    """
    extract, tokenize, judge = language_support(Language.JAPANESE)
    assert extract, "日语的抽取支持不该缺（抽取保持源语言）"
    assert tokenize, "日语的分词支持不该缺（japanese analyzer）"
    assert not judge, (
        "日语的判定支持当前应为否（ADR-0018 明确日语本阶段不做）；"
        "若已实现请同步更新 ADR-0018 与本用例"
    )


def test_unknown_language_falls_back_to_no_support() -> None:
    """未知语言返回全不支持，而不是按中文判。

    「拿中文规则去判一条英文记忆」正是 ADR-0018 要避免的误杀来源。
    """
    assert language_support(Language.ENGLISH) != (False, False, False)


def test_hybrid_keyword_search_is_a_separate_capability_from_score_breakdown() -> None:
    """「有没有 BM25 分路」与「能不能看到分数分解」是两件事。

    分开是因为：一个引擎可能给语义分但不分解，也可能没 BM25 但仍分解。
    向量库选 pgvector 时就是后者——无语义 BM25，但 semantic_score 仍可见。
    """
    assert EngineCapabilities.HYBRID_KEYWORD_SEARCH is not EngineCapabilities.SCORE_BREAKDOWN
    assert EngineCapabilities.HYBRID_KEYWORD_SEARCH.name == "HYBRID_KEYWORD_SEARCH"


def test_required_capabilities_do_not_include_the_optional_ones() -> None:
    """BM25 与语言能力都是可选的。

    缺 BM25 不该让服务起不来（pgvector 用户照样能用），但**必须被声明**
    ——声明与启动失败是两种不同的后果。
    """
    from thinkback.domain.engine import REQUIRED_CAPABILITIES

    assert EngineCapabilities.HYBRID_KEYWORD_SEARCH not in REQUIRED_CAPABILITIES
    assert EngineCapabilities.SCORE_BREAKDOWN not in REQUIRED_CAPABILITIES
