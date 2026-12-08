"""自建抽取的输出解析：宽容但不静默。

每条用例对应一类实测失败形态（lumen 的实战教训）：整批判定会让「模型漏一个
字段」变成「这一轮全部作废」；不宽容的解析会**零日志零重试**地丢掉整轮抽取，
表现为「一条都没抽到」—— 看起来像召回坏了而不是抽取坏了。
"""

from __future__ import annotations

import pytest

from thinkback.domain.extraction import (
    MAX_CANDIDATES,
    parse_extraction_output,
)

# ---------------------------------------------------------------------------
# 正常路径
# ---------------------------------------------------------------------------


def test_parses_the_documented_shape() -> None:
    """指令要求的形状（``domain/prompts.py`` 第 2 条）。"""
    output = parse_extraction_output(
        '{"memory": [{"id": "0", "text": "用户负责华东仓的库存周转。"},'
        ' {"id": "1", "text": "用户的库存周转目标是每季度 4 轮。"}]}'
    )

    assert [c.text for c in output.candidates] == [
        "用户负责华东仓的库存周转。",
        "用户的库存周转目标是每季度 4 轮。",
    ]
    assert output.dropped == 0
    assert output.payload_parsed is True


def test_empty_memory_list_yields_no_candidates_but_counts_a_drop() -> None:
    """``{"memory": []}`` 是合法输出（没有值得记的内容），但必须可观测。

    空数组时逐条计数为 0 —— 若不兜底，调用方看不到「模型回复了但零产出」。
    """

    output = parse_extraction_output('{"memory": []}')

    assert output.candidates == ()
    assert output.dropped == 1
    assert output.payload_parsed is True


# ---------------------------------------------------------------------------
# 逐条判定：一条不合格不牵连其余
# ---------------------------------------------------------------------------


def test_one_malformed_candidate_does_not_discard_the_others() -> None:
    """模型漏一个字段不能作废整轮 —— 这是最常见的失败形态。"""
    output = parse_extraction_output(
        '{"memory": ['
        '{"id": "0", "text": "用户住在杭州。"},'
        '{"id": "1"},'  # 缺 text
        '{"id": "2", "text": "用户是程序员。"}'
        "]}"
    )

    assert [c.text for c in output.candidates] == ["用户住在杭州。", "用户是程序员。"]
    assert output.dropped == 1


def test_nested_text_is_rejected_per_candidate() -> None:
    """``text`` 必须是纯字符串（指令第 2 条明写不许嵌套），嵌套只丢那一条。"""
    output = parse_extraction_output(
        '{"memory": [{"id": "0", "text": {"nested": "x"}},{"id": "1", "text": "用户住在杭州。"}]}'
    )

    assert [c.text for c in output.candidates] == ["用户住在杭州。"]
    assert output.dropped == 1


def test_blank_text_is_rejected() -> None:
    """空白 text 判废 —— 空内容进索引会占位并让召回返回空串。"""
    output = parse_extraction_output('{"memory": [{"id": "0", "text": "   "}]}')

    assert output.candidates == ()
    assert output.dropped == 1


def test_candidates_beyond_the_cap_are_dropped_and_counted() -> None:
    """超上限的候选计入 dropped —— 模型给了但我们没吃下，必须可观测。"""

    items = ", ".join(f'{{"id": "{i}", "text": "事实 {i}"}}' for i in range(MAX_CANDIDATES + 3))
    output = parse_extraction_output(f'{{"memory": [{items}]}}')

    assert len(output.candidates) == MAX_CANDIDATES
    assert output.dropped == 3


# ---------------------------------------------------------------------------
# 形状救回
# ---------------------------------------------------------------------------


def test_fullwidth_quotes_are_recovered() -> None:
    """中文端点常见 ``{“memory”:[…]}`` —— 归一化后必须能救回。"""
    output = parse_extraction_output("{“memory”: [{“id”: “0”, “text”: “用户住在杭州。”}]}")

    assert [c.text for c in output.candidates] == ["用户住在杭州。"]
    assert output.payload_parsed is True


def test_fenced_json_is_recovered() -> None:
    """代码块包裹（```json ... ```）。"""
    output = parse_extraction_output(
        '好的，抽取结果如下：\n```json\n{"memory": [{"id": "0", "text": "用户住在杭州。"}]}\n```'
    )

    assert [c.text for c in output.candidates] == ["用户住在杭州。"]
    assert output.payload_parsed is True


def test_leading_prose_does_not_break_parsing() -> None:
    """模型在 JSON 前后加解释文字 —— 抠出第一个 ``{`` 到最后一个 ``}``。"""
    output = parse_extraction_output(
        '我分析了对话，结论如下：{"memory": [{"id": "0", "text": "用户住在杭州。"}]} 以上。'
    )

    assert [c.text for c in output.candidates] == ["用户住在杭州。"]


def test_alternative_outer_key_is_recovered() -> None:
    """模型偶发把 ``memory`` 写成 ``results`` —— 换键名不该让整轮归零。"""
    output = parse_extraction_output('{"results": [{"id": "0", "text": "用户住在杭州。"}]}')

    assert [c.text for c in output.candidates] == ["用户住在杭州。"]
    assert output.dropped == 0


def test_first_array_value_is_used_when_no_known_key() -> None:
    """外层键完全不认时退到首个数组值。"""
    output = parse_extraction_output('{"extracted": [{"id": "0", "text": "用户住在杭州。"}]}')

    assert [c.text for c in output.candidates] == ["用户住在杭州。"]


# ---------------------------------------------------------------------------
# 不可救回：必须计判废（可触发重试）
# ---------------------------------------------------------------------------


def test_truncated_json_counts_as_dropped() -> None:
    """截断（模型 max_tokens 用尽）⇒ 判废，调用方据此重试。"""
    output = parse_extraction_output('{"memory": [{"id": "0", "text": "用户住在杭')

    assert output.candidates == ()
    assert output.dropped >= 1
    assert output.payload_parsed is False


def test_plain_text_reply_counts_as_dropped() -> None:
    """模型没回 JSON（纯文本）⇒ 判废。"""
    output = parse_extraction_output("抱歉，我无法从这段对话中抽取任何事实。")

    assert output.candidates == ()
    assert output.dropped >= 1
    assert output.payload_parsed is False


def test_empty_input_is_not_counted_as_dropped() -> None:
    """空输入不是「模型给了但没吃下」—— 它本来就什么都没给。"""
    output = parse_extraction_output("   ")

    assert output.candidates == ()
    assert output.dropped == 0
    assert output.payload_parsed is False


def test_json_array_at_top_level_is_not_a_candidate_list() -> None:
    """顶层是数组（不是对象）⇒ 找不到候选数组，判废。"""
    output = parse_extraction_output('[{"id": "0", "text": "用户住在杭州。"}]')

    assert output.candidates == ()
    assert output.dropped == 1
    assert output.payload_parsed is False


@pytest.mark.parametrize(
    "raw",
    [
        "{}",  # 空对象：没有数组
        '{"memory": "not a list"}',  # 键对了但不是数组
        '{"memory": null}',
    ],
)
def test_shape_mismatch_without_array_counts_as_dropped(raw: str) -> None:
    """语法合法但找不到候选数组 ⇒ 判废且 ``payload_parsed`` 为真。

    ``payload_parsed`` 区分「载荷抠出来了但形状不对」与「连载荷都没抠出来」，
    前者值得调指令，后者该重试。
    """

    output = parse_extraction_output(raw)

    assert output.candidates == ()
    assert output.dropped >= 1
