"""S1 regression tests: dedupe_and_clip uses Ebbinghaus strength (recency × frequency).

G1 from comparison report: langmem 的 strength 排序是 2026 共识；本仓
``recall_count`` / ``last_recalled_at`` 已落库但 ``dedupe_and_clip`` 不消费。
本测试钉死新的排序优先级 —— 同层按 strength，strength = log1p(recall) × 0.5**(hours/half_life)。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from thinkback.domain.content_quality import intrinsic_quality
from thinkback.domain.recall_policy import _strength, dedupe_and_clip, estimate_tokens
from thinkback.memory.schemas import MemoryItem


def _now() -> datetime:
    return datetime(2026, 10, 5, 12, 0, 0, tzinfo=UTC)


def test_strength_is_zero_baseline_for_non_l3() -> None:
    item_l1 = MemoryItem(layer="L1", content="x")
    item_l2 = MemoryItem(layer="L2", content="x")
    assert _strength(item_l1, now=_now()) == 0.5
    assert _strength(item_l2, now=_now()) == 0.5


def test_strength_is_zero_baseline_for_l3_with_no_recalls() -> None:
    item = MemoryItem(layer="L3", content="x", memory_id="m1", recall_count=0)
    assert _strength(item, now=_now()) == 0.5


def test_strength_favors_recently_recalled_high_frequency() -> None:
    now = _now()
    fresh = MemoryItem(
        layer="L3",
        content="x",
        memory_id="m-fresh",
        recall_count=10,
        last_recalled_at=now - timedelta(hours=1),
    )
    stale = MemoryItem(
        layer="L3",
        content="x",
        memory_id="m-stale",
        recall_count=10,
        last_recalled_at=now - timedelta(days=14),
    )
    assert _strength(fresh, now=now) > _strength(stale, now=now)


def test_strength_favors_high_recall_count_when_recency_equal() -> None:
    now = _now()
    high = MemoryItem(
        layer="L3",
        content="x",
        memory_id="m-high",
        recall_count=10,
        last_recalled_at=now - timedelta(hours=12),
    )
    low = MemoryItem(
        layer="L3",
        content="x",
        memory_id="m-low",
        recall_count=1,
        last_recalled_at=now - timedelta(hours=12),
    )
    assert _strength(high, now=now) > _strength(low, now=now)


def test_dedupe_and_clip_orders_l3_by_strength_within_layer() -> None:
    """同层同内容去重按 strength 仲裁；强度高的胜。"""
    now = _now()
    strong = MemoryItem(
        layer="L3",
        content="User lives in 杭州",
        memory_id="m-strong",
        score=0.5,
        recall_count=20,
        last_recalled_at=now - timedelta(hours=2),
    )
    weak = MemoryItem(
        layer="L3",
        content="User lives in 杭州",
        memory_id="m-weak",
        score=0.9,  # higher score but much weaker signal
        recall_count=1,
        last_recalled_at=now - timedelta(days=30),
    )
    result = dedupe_and_clip([weak, strong], token_budget=1200, now=now)
    assert len(result) == 1
    assert result[0].memory_id == "m-strong"


def test_dedupe_and_clip_keeps_layer_priority_over_strength() -> None:
    """层优先 > 强度：L2 不应被 L3 强度高而反超。"""
    now = _now()
    l3_strong = MemoryItem(
        layer="L3",
        content="User likes 咖啡",
        memory_id="m-l3",
        score=0.9,
        recall_count=20,
        last_recalled_at=now - timedelta(hours=1),
    )
    l2 = MemoryItem(layer="L2", content="User likes 咖啡", source="summary-1")
    result = dedupe_and_clip([l2, l3_strong], token_budget=1200, now=now)
    assert len(result) == 1
    assert result[0].layer == "L3"


# ---------------------------------------------------------------------------
# S6 (G4): L2 summary structured_sections 字段
# ---------------------------------------------------------------------------


def test_summary_entry_defaults_structured_sections_to_empty_dict() -> None:
    """S6: SummaryEntry 默认 structured_sections={}（concat 降级版保持空）。"""
    from thinkback.domain.entities import SummaryEntry
    from thinkback.domain.enums import SummaryState

    entry = SummaryEntry(
        summary_id="s1",
        user_id="u",
        memory_scope_id="sc",
        summary_text="",
        summary_cursor_round=None,
        latest_source_round_id=None,
        latest_source_timestamp=None,
        summary_state=SummaryState.ACTIVE,
    )
    assert entry.structured_sections == {}


def test_sections_to_text_renders_structured_sections_view() -> None:
    """S6: sections_to_text 把 4 段画像拼成向后兼容 summary_text 视图。"""
    from thinkback.domain.summarization import sections_to_text

    sections = {
        "主题": "用户在聊咖啡",
        "进行中事项": "等新品上市",
        "行为偏好": "无",
        "近期状态": "心情不错",
    }
    view = sections_to_text(sections)
    assert "【主题】用户在聊咖啡" in view
    assert "【行为偏好】无" not in view  # "无" 不渲染（视作空段）
    assert "【近期状态】心情不错" in view


def test_strength_handles_naive_datetime_inputs() -> None:
    """S1-P2: asyncpg 默认可能返回 naive datetime；_strength 必须两侧归一化 UTC
    后再做时间差，否则 "can't subtract naive from aware" TypeError。
    """

    naive = _now().replace(tzinfo=None)
    item = MemoryItem(
        layer="L3",
        content="x",
        memory_id="m-naive",
        recall_count=5,
        last_recalled_at=naive,
    )
    # naive now
    result_naive_now = _strength(item, now=_now().replace(tzinfo=None))
    # aware now
    result_aware_now = _strength(item, now=_now())
    assert result_naive_now > 0
    assert result_aware_now > 0
    # 差异应在 ±1s 内（同一 last_recalled_at 与 now 不同 tz 表示）
    assert abs(result_naive_now - result_aware_now) < 0.01


def test_parse_summary_sections_filters_unknown_keys() -> None:
    """S6-P2: parse_summary_sections 必须只接受 4 段 known_keys，其他 key
    一律丢弃（防止 prompt 漂移引入噪声字段污染下游机器消费）。"""
    from thinkback.memory.l2_refresh import parse_summary_sections

    parsed = parse_summary_sections(
        '{"主题": "x", "进行中事项": "y", "行为偏好": "z", "近期状态": "w", '
        '"noise_key": "drop_me", "injected": "drop_me_too"}'
    )
    assert "noise_key" not in parsed
    assert "injected" not in parsed
    assert parsed == {
        "主题": "x",
        "进行中事项": "y",
        "行为偏好": "z",
        "近期状态": "w",
    }


def test_parse_summary_sections_rejects_non_string_values() -> None:
    """S6-P2: 非字符串 value（json 数字/null）必须丢弃，否则下游消费者拿到 "123"/"None" 噪声。"""
    from thinkback.memory.l2_refresh import parse_summary_sections

    parsed = parse_summary_sections('{"主题": 123, "进行中事项": null}')
    assert "主题" not in parsed
    assert "进行中事项" not in parsed


def test_parse_summary_sections_falls_back_to_regex_when_json_only_has_unknown_keys() -> None:
    """S6-P2: JSON 成功但全是噪声字段时，回退到【】regex 而不是丢弃。"""
    from thinkback.memory.l2_refresh import parse_summary_sections

    parsed = parse_summary_sections('{"unknown": "x"}\n【主题】hello\n【行为偏好】foo')
    assert parsed == {"主题": "hello", "行为偏好": "foo"}


def test_touch_recalled_entries_handles_naive_last_recalled_at() -> None:
    """S3-P3: _touch_recalled_entries 接受 naive datetime（asyncpg 默认行为），
    不应抛 can't compare naive/aware。
    """
    from dataclasses import dataclass
    from datetime import UTC, datetime, timedelta

    from thinkback.memory.service import MemoryService

    @dataclass
    class FakeMemory:
        memory_id: str
        last_recalled_at: datetime | None

    # 一些项 naive（来自 PG），一些 aware
    naive = FakeMemory(
        memory_id="m-naive",
        last_recalled_at=(datetime.now(UTC) - timedelta(seconds=7200)).replace(tzinfo=None),
    )
    service = MemoryService(
        repository=__import__(
            "thinkback.memory.repositories", fromlist=["InMemoryMemoryRepository"]
        ).InMemoryMemoryRepository(),
        backend=__import__(
            "thinkback.memory.backends", fromlist=["FakeMemoryBackend"]
        ).FakeMemoryBackend(),
    )
    # 不应抛 TypeError
    service._touch_recalled_entries([naive])  # type: ignore[list-item]


# ---------------------------------------------------------------------------
# 内容质量接入排序键（六维评分落地后）
# ---------------------------------------------------------------------------

LOW_QUALITY = "他最近不太好"
HIGH_QUALITY = "2024 年 3 月我入职了杭州阿里巴巴云智能团队，负责 ToB 业务方向"


def _now() -> datetime:
    return datetime(2026, 10, 5, 12, 0, 0, tzinfo=UTC)


def _l3(content: str, memory_id: str, **kwargs: Any) -> MemoryItem:
    return MemoryItem(layer="L3", content=content, memory_id=memory_id, **kwargs)


def test_same_layer_prefers_higher_content_quality() -> None:
    """同层同强度：内容能被模型接住的先排前面。"""
    low = _l3(LOW_QUALITY, "m-low", recall_count=0)
    high = _l3(HIGH_QUALITY, "m-high", recall_count=0)

    result = dedupe_and_clip([low, high], token_budget=1200, now=_now())

    assert [item.memory_id for item in result] == ["m-high", "m-low"]


def test_layer_priority_still_wins_over_quality() -> None:
    """层优先级不可破：质量差的 L3 仍然压过质量好的 L2。"""
    l2 = MemoryItem(layer="L2", content=HIGH_QUALITY, source="summary-1")
    l3 = _l3(LOW_QUALITY, "m-l3", recall_count=0)

    result = dedupe_and_clip([l2, l3], token_budget=1200, now=_now())

    assert [item.layer for item in result] == ["L3", "L2"]


def test_quality_survives_token_budget_clipping() -> None:
    """预算裁剪发生在排序之后：预算只够一条时，留下的是高质量那条。"""
    low = _l3(LOW_QUALITY, "m-low", recall_count=0)
    high = _l3(HIGH_QUALITY, "m-high", recall_count=0)

    # 预算按分档估算口径取「高质量那条的成本」—— 刚好只够一条。
    result = dedupe_and_clip([low, high], token_budget=estimate_tokens(HIGH_QUALITY), now=_now())

    assert [item.memory_id for item in result] == ["m-high"]


def test_clip_skips_oversized_item_and_keeps_the_rest() -> None:
    """预算裁剪：装不下的单条跳过，后面装得下的仍然注入。

    旧实现遇到第一条超预算就停（取「排名前缀」），结果是一条超长内容
    把整层清空、上下文直接空包。引擎已按相关度排好序，后面的条目同样
    相关，只是更短 —— 跳过它比什么都不注入好。
    """
    first = _l3(HIGH_QUALITY, "m-first", recall_count=0)
    second = _l3(LOW_QUALITY, "m-second", recall_count=0)

    result = dedupe_and_clip(
        [first, second], token_budget=estimate_tokens(HIGH_QUALITY) - 1, now=_now()
    )

    assert [item.memory_id for item in result] == ["m-second"]


def test_estimate_tokens_counts_chinese_as_one_token_per_char() -> None:
    """中文一字约一个 token（旧口径 len//2 对中文低估约 2 倍）。"""
    text = "用户喜欢喝美式咖啡"
    assert estimate_tokens(text) == len(text)


def test_estimate_tokens_counts_ascii_as_four_chars_per_token() -> None:
    """ASCII 约四字符一个 token（旧口径对英文高估约 2.4 倍）。"""
    text = "user likes americano"
    assert estimate_tokens(text) == 5


def test_estimate_tokens_mixes_scripts() -> None:
    assert estimate_tokens("2024 年 3 月") == 4


def test_estimate_tokens_is_never_below_one() -> None:
    assert estimate_tokens("") == 1
    assert estimate_tokens("a") == 1


def test_strength_breaks_tie_when_quality_is_equal() -> None:
    """质量相同则强度高的先排（原有 strength 语义保留）。"""
    now = _now()
    fresh = _l3(
        "2024 年 3 月入职杭州阿里巴巴",
        "m-fresh",
        recall_count=20,
        last_recalled_at=now - timedelta(hours=1),
    )
    stale = _l3(
        "2025 年 4 月入职上海字节跳动",
        "m-stale",
        recall_count=1,
        last_recalled_at=now - timedelta(days=30),
    )

    # 两条内容质量必须严格相等，否则这条用例测的就不是"强度仲裁"。
    assert intrinsic_quality(fresh.content) == intrinsic_quality(stale.content)

    result = dedupe_and_clip([stale, fresh], token_budget=1200, now=now)

    assert [item.memory_id for item in result] == ["m-fresh", "m-stale"]


def test_quality_does_not_change_item_count_or_layers() -> None:
    """排序变化不改变返回条数与层集合（预算充足时）。"""
    items = [
        _l3(LOW_QUALITY, "m-low", recall_count=0),
        _l3(HIGH_QUALITY, "m-high", recall_count=0),
        MemoryItem(layer="L1", content="用户：你今天怎么样？", source="round-1"),
    ]

    result = dedupe_and_clip(items, token_budget=1200, now=_now())

    assert len(result) == 3
    assert {item.layer for item in result} == {"L3", "L1"}


def test_clip_keeps_newest_l1_turns_when_budget_is_tight() -> None:
    """预算紧时保留最近的对话轮次，而不是最旧的。"""
    oldest = MemoryItem(layer="L1", content="第一轮", source="r1")
    middle = MemoryItem(layer="L1", content="第二轮", source="r2")
    newest = MemoryItem(layer="L1", content="第三轮", source="r3")

    result = dedupe_and_clip(
        [oldest, middle, newest], token_budget=estimate_tokens("第一轮"), now=_now()
    )

    assert [item.source for item in result] == ["r3"]


def test_l3_ordering_prefers_the_engine_rerank_score_when_present() -> None:
    """**引擎重排分主导 L3 排序**（ADR-0038）。

    为什么它必须压过引擎综合分：综合分是「语义 + BM25 + entity」的融合分，
    而重排分是「这个候选与**本次查询**更相关」的判断 —— 后者更具体。
    """
    now = _now()
    # 语义分高但重排分低的那条，应该排在重排分高的后面。
    semantically_strong = MemoryItem(
        layer="L3",
        content="fact A",
        memory_id="m-semantic",
        score=0.95,
        rerank_score=0.10,
    )
    reranked_first = MemoryItem(
        layer="L3",
        content="fact B",
        memory_id="m-rerank",
        score=0.20,
        rerank_score=0.90,
    )
    result = dedupe_and_clip([semantically_strong, reranked_first], token_budget=1200, now=now)
    assert [item.memory_id for item in result] == ["m-rerank", "m-semantic"]


def test_l3_ordering_falls_back_to_the_engine_score_without_rerank_scores() -> None:
    """没有重排分 ⇒ 保持原口径（引擎综合分主导），行为零变更。"""
    now = _now()
    high = MemoryItem(layer="L3", content="fact A", memory_id="m-high", score=0.9)
    low = MemoryItem(layer="L3", content="fact B", memory_id="m-low", score=0.2)
    result = dedupe_and_clip([low, high], token_budget=1200, now=now)
    assert [item.memory_id for item in result] == ["m-high", "m-low"]


def test_l3_items_without_a_rerank_score_rank_after_those_with_one() -> None:
    """「没有这个判断」≠「判断为零」—— 缺失的重排分排在最后。"""
    now = _now()
    without = MemoryItem(layer="L3", content="fact A", memory_id="m-none", score=0.99)
    with_low = MemoryItem(
        layer="L3", content="fact B", memory_id="m-low", score=0.10, rerank_score=0.01
    )
    result = dedupe_and_clip([without, with_low], token_budget=1200, now=now)
    assert [item.memory_id for item in result] == ["m-low", "m-none"]


def test_l3_a_zero_rerank_score_still_outranks_having_no_rerank_score() -> None:
    """**重排给 0 分 ≠ 没做重排**（ADR-0038）。

    这条区分两个相近但不同的语义：
    - 引擎**给了一条记忆重排分**（哪怕很低）：它参与过重排器判断；
    - 这条记忆**没有重排分**：它没进重排候选。

    前者必须排在后者前面 —— 否则「重排分都偏低」时会误判成「没做重排」，
    退回按综合分排，把重排器的整体判断丢掉。
    """
    now = _now()
    has_rerank_zero = MemoryItem(
        layer="L3",
        content="fact with zero rerank score",
        memory_id="m-zero",
        score=0.10,
        rerank_score=0.0,
    )
    no_rerank_high_score = MemoryItem(
        layer="L3",
        content="fact without rerank score",
        memory_id="m-absent",
        score=0.99,
    )
    result = dedupe_and_clip([no_rerank_high_score, has_rerank_zero], token_budget=1200, now=now)
    assert [item.memory_id for item in result] == ["m-zero", "m-absent"]


def test_l3_ordering_puts_trusted_facts_before_untrusted_ones() -> None:
    """**信任等级参与 L3 排序**（B7(b)）：可信来源排在不可信来源之前。

    为什么这条排序键存在：导入来源的记忆**没经过本系统的准入校验**
    （没有受众标签、没有归属校验）。把它排在可信来源之前，等于让未经
    治理的数据优先进入上下文 —— 那正是「记忆被投毒」的路径。

    注意：分数**不被改写**（引擎分只在同一次查询内可比，ADR-0003）——
    信任是**排序层面的分组**，不是降权。
    """
    now = _now()
    untrusted = MemoryItem(
        layer="L3",
        content="fact from import",
        memory_id="m-untrusted",
        score=0.95,
        metadata={"trust_level": "untrusted"},
    )
    trusted = MemoryItem(
        layer="L3",
        content="fact from chat",
        memory_id="m-trusted",
        score=0.60,
        metadata={"trust_level": "trusted"},
    )
    result = dedupe_and_clip([untrusted, trusted], token_budget=1200, now=now)
    assert [item.memory_id for item in result] == ["m-trusted", "m-untrusted"]


def test_l3_ordering_keeps_the_relevance_order_inside_a_trust_group() -> None:
    """同一信任组内，**相关性顺序不变**。

    信任是分组，不是降权 —— 组内仍按重排分/综合分排。
    """
    now = _now()
    high = MemoryItem(
        layer="L3",
        content="fact A",
        memory_id="m-high",
        score=0.90,
        metadata={"trust_level": "trusted"},
    )
    low = MemoryItem(
        layer="L3",
        content="fact B",
        memory_id="m-low",
        score=0.30,
        metadata={"trust_level": "trusted"},
    )
    result = dedupe_and_clip([low, high], token_budget=1200, now=now)
    assert [item.memory_id for item in result] == ["m-high", "m-low"]


def test_l3_ordering_treats_a_missing_trust_level_as_trusted() -> None:
    """**缺等级 = 可信**（存量数据不该在切默认后整体靠后）。

    没有 trust_level 的记忆来自旧的写入路径 —— 把它们一律降级是**行为
    突变**，不是治理。
    """
    now = _now()
    without_level = MemoryItem(
        layer="L3",
        content="fact without level",
        memory_id="m-none",
        score=0.40,
    )
    untrusted = MemoryItem(
        layer="L3",
        content="fact from import",
        memory_id="m-untrusted",
        score=0.99,
        metadata={"trust_level": "untrusted"},
    )
    result = dedupe_and_clip([untrusted, without_level], token_budget=1200, now=now)
    assert [item.memory_id for item in result] == ["m-none", "m-untrusted"]
