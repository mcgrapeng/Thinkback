"""自建抽取器：调 LLM + 宽容解析，失败必须上抛（不得静默降级）。

关键判据：**不能把「没抽出来」伪装成「原样存了一条」** —— 那正是 P0 修掉的
那类静默失败。所以 LLM 故障与「该抽却没抽」都必须抛 ``OwnExtractionError``，
由调用方把任务标 FAILED + ``degradation_reasons``。
"""

from __future__ import annotations

from typing import Any

import pytest

from thinkback.memory.own_extraction import (
    OwnExtractionError,
    build_transcript,
    extract_with_own_llm,
)

_INSTRUCTIONS = 'Return {"memory": [{"id": "0", "text": "<fact>"}]}'


def _user(content: str) -> dict[str, Any]:
    return {"role": "user", "content": content}


def _completer_returning(payload: str):
    def complete(system: str, user: str) -> str:
        return payload

    return complete


# ---------------------------------------------------------------------------
# transcript 组装
# ---------------------------------------------------------------------------


def test_transcript_labels_roles() -> None:
    """角色标签让模型知道谁说的（指令要求「从 whichever message is present 抽取」）。"""
    text = build_transcript(
        [_user("我负责 28nm 工艺"), {"role": "tool", "content": "机台状态：正常"}]
    )

    assert text == "user: 我负责 28nm 工艺\ntool: 机台状态：正常"


def test_transcript_skips_empty_messages() -> None:
    """空内容跳过 —— 否则会抽出「user: 」这种空事实。"""
    text = build_transcript([_user("我在杭州"), _user("   "), {"role": "user", "content": ""}])

    assert text == "user: 我在杭州"


def test_transcript_of_only_empty_messages_is_blank() -> None:
    assert build_transcript([_user("  "), {"role": "", "content": "x"}]) == ""


# ---------------------------------------------------------------------------
# 正常路径
# ---------------------------------------------------------------------------


def test_extracts_candidates_from_llm_output() -> None:
    result = extract_with_own_llm(
        [_user("我在杭州做后端")],
        instructions=_INSTRUCTIONS,
        complete=_completer_returning(
            '{"memory": [{"id": "0", "text": "用户住在杭州。"},'
            ' {"id": "1", "text": "用户是后端工程师。"}]}'
        ),
    )

    assert result.candidates == ("用户住在杭州。", "用户是后端工程师。")
    assert result.dropped == 0
    assert result.payload_parsed is True


def test_instructions_and_transcript_both_reach_the_llm() -> None:
    """指令正文必须完整传给 LLM —— 指令是实测调优的，丢了等于抽不出东西。"""
    seen: dict[str, str] = {}

    def complete(system: str, user: str) -> str:
        seen["system"] = system
        seen["user"] = user
        return '{"memory": []}'

    extract_with_own_llm([_user("我在杭州")], instructions=_INSTRUCTIONS, complete=complete)

    assert _INSTRUCTIONS in seen["user"]
    assert "user: 我在杭州" in seen["user"]
    assert "JSON" in seen["system"]


def test_empty_transcript_is_not_a_failure() -> None:
    """全部是空消息 ⇒ 本轮无事实，不是失败（也不该调 LLM 白花钱）。"""

    def complete(system: str, user: str) -> str:  # pragma: no cover - 不该被调用
        raise AssertionError("空 transcript 不该调 LLM")

    result = extract_with_own_llm([_user("   ")], instructions=_INSTRUCTIONS, complete=complete)

    assert result.candidates == ()


def test_greeting_with_no_facts_is_not_a_failure() -> None:
    """寒暄抽不出事实是正常的 —— ``min_candidates=0`` 时零候选不算失败。"""
    result = extract_with_own_llm(
        [_user("你好")],
        instructions=_INSTRUCTIONS,
        complete=_completer_returning('{"memory": []}'),
    )

    assert result.candidates == ()


# ---------------------------------------------------------------------------
# 失败必须上抛（不得静默降级）
# ---------------------------------------------------------------------------


def test_llm_failure_is_raised_not_swallowed() -> None:
    """LLM 不可达 ⇒ 上抛，由调用方标 FAILED + degradation_reasons。"""

    def complete(system: str, user: str) -> str:
        raise RuntimeError("endpoint unreachable")

    with pytest.raises(OwnExtractionError, match="llm call failed"):
        extract_with_own_llm([_user("我在杭州")], instructions=_INSTRUCTIONS, complete=complete)


def test_zero_candidates_raise_when_facts_are_expected() -> None:
    """``min_candidates > 0`` 时零候选是失败 —— 指令第 7 条：含事实却返回空列表是 WRONG。"""
    with pytest.raises(OwnExtractionError, match="no candidates"):
        extract_with_own_llm(
            [_user("我负责 28nm 工艺，良率目标 99.5%")],
            instructions=_INSTRUCTIONS,
            complete=_completer_returning('{"memory": []}'),
            min_candidates=1,
        )


def test_truncated_output_raises_when_facts_are_expected() -> None:
    """截断（max_tokens 用尽）⇒ 零候选 + ``min_candidates`` ⇒ 上抛。"""
    with pytest.raises(OwnExtractionError):
        extract_with_own_llm(
            [_user("我负责 28nm 工艺")],
            instructions=_INSTRUCTIONS,
            complete=_completer_returning('{"memory": [{"id": "0", "text": "用户负'),
            min_candidates=1,
        )


def test_error_carries_dropped_count_for_observability() -> None:
    """错误要带判废计数 —— 否则运维不知道「模型给了但没吃下」多少。"""
    with pytest.raises(OwnExtractionError) as excinfo:
        extract_with_own_llm(
            [_user("我负责 28nm 工艺")],
            instructions=_INSTRUCTIONS,
            complete=_completer_returning('{"memory": [{"id": "0"}]}'),  # 缺 text
            min_candidates=1,
        )

    assert excinfo.value.dropped == 1


# ---------------------------------------------------------------------------
# 宽容解析在抽取器层的透传
# ---------------------------------------------------------------------------


def test_fullwidth_quotes_are_tolerated() -> None:
    """中文端点常见全角引号 —— 不能因此整轮归零。"""
    result = extract_with_own_llm(
        [_user("我在杭州")],
        instructions=_INSTRUCTIONS,
        complete=_completer_returning("{“memory”: [{“id”: “0”, “text”: “用户住在杭州。”}]}"),
    )

    assert result.candidates == ("用户住在杭州。",)


def test_dropped_count_is_reported_without_failing() -> None:
    """个别候选判废不该让整轮失败 —— 只丢那一条，且计数可观测。"""
    result = extract_with_own_llm(
        [_user("我在杭州做后端")],
        instructions=_INSTRUCTIONS,
        complete=_completer_returning(
            '{"memory": [{"id": "0", "text": "用户住在杭州。"}, {"id": "1"}]}'
        ),
    )

    assert result.candidates == ("用户住在杭州。",)
    assert result.dropped == 1
