"""L3 后台巩固：分组判据与观察生成（执行规格 §4 c）。

判据：
1. 按「类型 + 冲突键」分组，够数才巩固；
2. **没有冲突键的事实不进任何组** —— 合并不同键的事实会产生胡话；
3. 观察必须能被读出；模型说「不支持一个观察」时**不硬凑**。
"""

from __future__ import annotations

from thinkback.domain.consolidation import (
    consolidate_group,
    group_consolidation_candidates,
)


def _facts(*pairs: tuple[str, str, str]) -> list[tuple[str, str, str, str]]:
    """``(memory_id, conflict_key, text)`` → 四元组。"""
    return [(mid, "profile", key, text) for mid, key, text in pairs]


def test_enough_facts_with_the_same_key_form_a_group() -> None:
    """同一冲突键达到阈值 ⇒ 成组。"""
    groups = group_consolidation_candidates(
        _facts(
            ("m1", "city", "居住城市：上海"),
            ("m2", "city", "居住城市：浦东"),
            ("m3", "city", "居住城市：陆家嘴"),
        )
    )

    assert len(groups) == 1
    assert groups[0].conflict_key == "city"
    assert groups[0].size == 3


def test_facts_below_the_threshold_are_not_consolidated() -> None:
    """不够数 ⇒ 不巩固（1–2 条不构成「多条」）。"""
    groups = group_consolidation_candidates(
        _facts(("m1", "city", "居住城市：上海"), ("m2", "city", "居住城市：浦东"))
    )

    assert groups == []


def test_facts_with_different_keys_are_not_merged() -> None:
    """不同冲突键的事实不合并 —— 合并「城市」和「宠物」会产生胡话。"""
    groups = group_consolidation_candidates(
        _facts(
            ("m1", "city", "居住城市：上海"),
            ("m2", "pet", "宠物：猫"),
            ("m3", "job", "职业：工程师"),
        )
    )

    assert groups == []


def test_facts_without_a_conflict_key_never_enter_a_group() -> None:
    """**没有冲突键的事实不进任何组** —— 没有键就不知道它们讲的是同一件事。"""
    groups = group_consolidation_candidates(
        _facts(
            ("m1", "", "用户住上海"),
            ("m2", "", "用户养猫"),
            ("m3", "", "用户是工程师"),
        )
    )

    assert groups == []


def test_groups_are_sorted_by_size_descending() -> None:
    """条数多的组先巩固（影响面大的先处理）。"""
    groups = group_consolidation_candidates(
        _facts(
            ("m1", "a", "a1"),
            ("m2", "a", "a2"),
            ("m3", "a", "a3"),
            ("m4", "b", "b1"),
            ("m5", "b", "b2"),
            ("m6", "b", "b3"),
            ("m7", "b", "b4"),
        )
    )

    assert [group.conflict_key for group in groups] == ["b", "a"]


def test_max_facts_caps_a_single_consolidation() -> None:
    """单次最多合并 ``max_facts`` 条 —— 剩下的留给下一轮（可溯源性）。"""
    facts = _facts(*[(f"m{i:02d}", "city", f"居住城市：城市{i}") for i in range(10)])

    groups = group_consolidation_candidates(facts, max_facts=8)

    assert groups[0].size == 8


def test_group_order_is_deterministic_across_insertion_order() -> None:
    """**同一组每次取同一批事实**（与写入顺序无关）。

    巩固结果不可复现的话，「这条观察凭什么这么说」就没法核对。
    """
    forward = _facts(
        ("m3", "city", "c"), ("m1", "city", "a"), ("m2", "city", "b")
    )
    reversed_order = list(reversed(forward))

    g1 = group_consolidation_candidates(forward)[0]
    g2 = group_consolidation_candidates(reversed_order)[0]

    assert g1.memory_ids == g2.memory_ids
    assert g1.memory_texts == g2.memory_texts


# ── 观察生成（LLM 调用）────────────────────────────────────────────────


def test_an_observation_is_written_from_facts() -> None:
    """正常情况：LLM 给出一句观察。"""
    groups = group_consolidation_candidates(
        _facts(("m1", "city", "a"), ("m2", "city", "b"), ("m3", "city", "c"))
    )
    seen: dict[str, str] = {}

    def _complete(system: str, user: str) -> str:
        seen["system"] = system
        seen["user"] = user
        return "用户常住上海"

    observation = consolidate_group(groups[0], complete=_complete)

    assert observation == "用户常住上海"
    assert "a" in seen["user"] and "b" in seen["user"] and "c" in seen["user"]


def test_a_model_saying_none_produces_no_observation() -> None:
    """模型说「不支持一个观察」（``NONE``）⇒ 不硬凑。

    一条没有依据的观察比没有观察更糟 —— 它会作为「事实」被召回。
    """
    groups = group_consolidation_candidates(
        _facts(("m1", "city", "a"), ("m2", "city", "b"), ("m3", "city", "c"))
    )

    assert consolidate_group(groups[0], complete=lambda _s, _u: "NONE") is None


def test_llm_failure_produces_no_observation() -> None:
    """LLM 不可达 ⇒ 不抛异常（巩固失败不影响写入与召回）。"""

    def _boom(_s: str, _u: str) -> str:
        raise RuntimeError("llm down")

    groups = group_consolidation_candidates(
        _facts(("m1", "city", "a"), ("m2", "city", "b"), ("m3", "city", "c"))
    )

    assert consolidate_group(groups[0], complete=_boom) is None


def test_markdown_fences_are_stripped() -> None:
    """模型把观察包进代码块时，取正文。"""
    groups = group_consolidation_candidates(
        _facts(("m1", "city", "a"), ("m2", "city", "b"), ("m3", "city", "c"))
    )

    assert consolidate_group(groups[0], complete=lambda _s, _u: "```\n用户常住上海\n```") == (
        "用户常住上海"
    )
