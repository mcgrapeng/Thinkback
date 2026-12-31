"""自建抽取的接线：抽取权归属 + 失败不得静默降级。

三条关键判据：

1. **默认 mem0**：不改变现网行为（抽取质量需真实栈 A/B 评测背书）。
2. **own 模式真接管**：引擎只做嵌入 + 落库（``infer=False``），抽取结果作为
   message 逐条写入。
3. **声明 own 却没给抽取器 ⇒ 构造期报错**：不允许静默回退到 mem0 —— 那会把
   「自建抽取没接上」伪装成「mem0 抽取正常」。
"""

from __future__ import annotations

from typing import Any

import pytest

from thinkback.domain.engine import EngineCapabilities
from thinkback.domain.enums import TaskStatus
from thinkback.memory.backends import FakeMemoryBackend
from thinkback.memory.own_extraction import OwnExtractionError, OwnExtractionResult
from thinkback.memory.repositories import InMemoryMemoryRepository
from thinkback.memory.schemas import AppendMemoryRequest
from thinkback.memory.service import MemoryService


def _request(round_id: str = "round-own") -> AppendMemoryRequest:
    return AppendMemoryRequest(
        request_id=f"req-{round_id}",
        user_id="user-1",
        session_id="session-1",
        round_id=round_id,
        source_timestamp="2026-12-08T10:00:00Z",
        messages=[
            {
                "role": "user",
                "content": "我负责 28nm 工艺，良率目标 99.5%",
                "message_id": f"m-{round_id}",
                "timestamp": "2026-12-08T10:00:00Z",
            }
        ],
    )


class _RecordingBackend(FakeMemoryBackend):
    """记录每次 add 的 infer 参数 —— 用来证明 own 模式确实关掉了引擎抽取。"""

    def __init__(self) -> None:
        super().__init__()
        self.infer_flags: list[bool] = []
        self.added_contents: list[str] = []

    def add(self, messages: list[dict[str, str]], **kwargs: Any) -> list[dict[str, Any]]:
        self.infer_flags.append(bool(kwargs.get("infer", True)))
        for message in messages:
            self.added_contents.append(str(message.get("content", "")))
        return super().add(messages, **kwargs)


def _extractor_returning(*texts: str):
    def extract(messages: list[dict[str, Any]], instructions: str) -> OwnExtractionResult:
        return OwnExtractionResult(candidates=tuple(texts), dropped=0, payload_parsed=True)

    return extract


def _extractor_raising(reason: str):
    def extract(messages: list[dict[str, Any]], instructions: str) -> OwnExtractionResult:
        raise OwnExtractionError(reason)

    return extract


# ---------------------------------------------------------------------------
# 默认不改变现网行为
# ---------------------------------------------------------------------------


def test_the_service_level_default_stays_mem0() -> None:
    """服务层的**参数默认**仍是 mem0（ADR-0038 第 3 步）。

    分层口径：
    - **服务层默认**（``MemoryService(extraction_mode=...)``）保持 mem0 ——
      库级默认不动，避免所有调用方（含测试替身）行为突变。
    - **配置层默认**（``Settings.memory_extraction_mode``）是 ``own`` ——
      生产装配按配置走，切默认发生在**装配层**，不是库层。

    切默认的位置决定了回退成本：配置层回退 = 改一个环境变量；
    库层回退 = 改代码 + 发版。
    """
    service = MemoryService(repository=InMemoryMemoryRepository(), backend=FakeMemoryBackend())

    assert service.extraction_mode == "mem0"


def test_the_production_default_is_own_extraction() -> None:
    """**配置层**默认是 own —— 这才是「切默认」的实际落点（ADR-0038 第 3 步）。"""
    from thinkback.infra.config import Settings

    assert Settings().memory_extraction_mode == "own"


def test_the_extraction_mode_can_be_rolled_back_by_config() -> None:
    """一键回退：``MEMORY_EXTRACTION_MODE=mem0`` 即回到旧行为，不需要改代码。"""
    from thinkback.infra.config import Settings

    rolled_back = Settings(memory_extraction_mode="mem0")

    assert rolled_back.memory_extraction_mode == "mem0"


def test_default_mode_delegates_extraction_to_the_engine() -> None:
    """服务层默认（mem0）下引擎自己做抽取（infer=True）。"""
    backend = _RecordingBackend()
    service = MemoryService(repository=InMemoryMemoryRepository(), backend=backend)

    service.append(_request())

    assert backend.infer_flags, "没有调用后端"
    assert all(backend.infer_flags), "默认模式不该关掉引擎抽取"


# ---------------------------------------------------------------------------
# own 模式：抽取权真接管
# ---------------------------------------------------------------------------


def test_own_mode_turns_off_engine_extraction() -> None:
    """own 模式必须用 ``infer=False`` —— 否则会双重抽取（多花一次 LLM 且结果混杂）。"""
    backend = _RecordingBackend()
    service = MemoryService(
        repository=InMemoryMemoryRepository(),
        backend=backend,
        extraction_mode="own",
        own_extractor=_extractor_returning("用户的工艺节点是 28nm。"),
        verify_l3_write_retry_delays=(0.0, 0.0, 0.0),
    )

    service.append(_request())

    assert backend.infer_flags
    assert not any(backend.infer_flags), "own 模式下引擎不该再做抽取"


def test_own_mode_writes_each_extracted_fact_as_its_own_memory() -> None:
    """抽取结果逐条作为 message 写入 —— infer=False 时 mem0 每条 message 存一条记忆。"""
    backend = _RecordingBackend()
    service = MemoryService(
        repository=InMemoryMemoryRepository(),
        backend=backend,
        extraction_mode="own",
        own_extractor=_extractor_returning("用户的工艺节点是 28nm。", "用户的良率目标是 99.5%。"),
        verify_l3_write_retry_delays=(0.0, 0.0, 0.0),
    )

    service.append(_request())

    assert "用户的工艺节点是 28nm。" in backend.added_contents
    assert "用户的良率目标是 99.5%。" in backend.added_contents


def test_own_mode_passes_the_assembled_instructions_to_the_extractor() -> None:
    """指令正文必须传到抽取器 —— 指令是实测调优的，丢了等于抽不出东西。"""
    seen: dict[str, str] = {}

    def extract(messages: list[dict[str, Any]], instructions: str) -> OwnExtractionResult:
        seen["instructions"] = instructions
        return OwnExtractionResult(candidates=("事实",), dropped=0, payload_parsed=True)

    service = MemoryService(
        repository=InMemoryMemoryRepository(),
        backend=FakeMemoryBackend(),
        extraction_mode="own",
        own_extractor=extract,
        verify_l3_write_retry_delays=(0.0, 0.0, 0.0),
    )

    service.append(_request())

    assert seen["instructions"], "抽取器没收到指令"
    assert "memory" in seen["instructions"], "指令正文不是拼接后的版本"


def test_own_mode_with_no_facts_writes_nothing() -> None:
    """寒暄抽不出事实 ⇒ 不写后端（也不该把原文当事实存进去）。"""
    backend = _RecordingBackend()
    service = MemoryService(
        repository=InMemoryMemoryRepository(),
        backend=backend,
        extraction_mode="own",
        own_extractor=_extractor_returning(),
        verify_l3_write_retry_delays=(0.0, 0.0, 0.0),
    )

    service.append(_request("round-none"))

    assert backend.added_contents == []


# ---------------------------------------------------------------------------
# 失败不得静默降级
# ---------------------------------------------------------------------------


def test_own_extraction_failure_marks_task_failed() -> None:
    """抽取失败 ⇒ 任务 FAILED，不得报完成。"""
    repository = InMemoryMemoryRepository()
    service = MemoryService(
        repository=repository,
        backend=FakeMemoryBackend(),
        extraction_mode="own",
        own_extractor=_extractor_raising("llm call failed: RuntimeError"),
        verify_l3_write_retry_delays=(0.0, 0.0, 0.0),
    )

    with pytest.raises(OwnExtractionError):
        service.append(_request())

    task = repository.get_task("memory-extract:round-own")
    assert task is not None
    assert task.status is TaskStatus.FAILED, "抽取失败却报了完成"


def test_own_extraction_failure_does_not_fall_back_to_raw_storage() -> None:
    """抽取失败时**不得**把原文存成事实 —— 那会把「没抽出来」伪装成「记住了」。"""
    backend = _RecordingBackend()
    service = MemoryService(
        repository=InMemoryMemoryRepository(),
        backend=backend,
        extraction_mode="own",
        own_extractor=_extractor_raising("llm call failed"),
        verify_l3_write_retry_delays=(0.0, 0.0, 0.0),
    )

    with pytest.raises(OwnExtractionError):
        service.append(_request())

    assert backend.added_contents == [], "抽取失败却把原文写进了后端"


def test_declaring_own_without_extractor_is_rejected_at_construction() -> None:
    """声明 own 却没给抽取器 ⇒ 构造期报错，不允许静默回退到 mem0。"""
    with pytest.raises(ValueError, match="requires own_extractor"):
        MemoryService(
            repository=InMemoryMemoryRepository(),
            backend=FakeMemoryBackend(),
            extraction_mode="own",
            own_extractor=None,
        )


def test_own_mode_is_rejected_when_engine_lacks_caller_extraction() -> None:
    """引擎不声明 ``CALLER_EXTRACTION`` 时 own 模式必须报错，且一条都不写。

    传 ``caller_extracted=True`` 给不认这个开关的引擎，它只会忽略 —— 抽取好
    的事实被引擎的 LLM **二次抽取**，结果不受归属校验保护。端口 docstring
    明确写了这条，所以服务层不能只凭构造期的 ``own_extractor`` 就放行。
    """

    class _NoCallerExtraction(_RecordingBackend):
        @property
        def engine_capabilities(self) -> EngineCapabilities:
            return super().engine_capabilities & ~EngineCapabilities.CALLER_EXTRACTION

    backend = _NoCallerExtraction()
    service = MemoryService(
        repository=InMemoryMemoryRepository(),
        backend=backend,
        extraction_mode="own",
        own_extractor=_extractor_returning("用户的工艺节点是 28nm。"),
        verify_l3_write_retry_delays=(0.0, 0.0, 0.0),
    )

    with pytest.raises(ValueError, match="CALLER_EXTRACTION"):
        service.append(_request())

    assert backend.added_contents == [], "引擎不支持调用方抽取却照样写了"


# ---------------------------------------------------------------------------
# 切默认的行为不变性（ADR-0038 第 3 步）
# ---------------------------------------------------------------------------


def _entries_for(mode: str) -> list[tuple[str, ...]]:
    """跑一轮写入，返回本地索引里每条记忆的关键元数据（**不含正文**）。

    不含正文是故意的：切默认换的正是「抽出来的正文」（mem0 模式下测试替身
    不做 LLM 抽取，原样存原始消息；own 模式下是抽取后的事实）。正文不同
    正是切换的**目的**，比它就没意义了。
    """
    backend = _RecordingBackend()
    repository = InMemoryMemoryRepository()
    kwargs: dict[str, Any] = {}
    if mode == "own":
        kwargs = {
            "extraction_mode": "own",
            "own_extractor": _extractor_returning("用户的工艺节点是 28nm。"),
        }
    service = MemoryService(
        repository=repository,
        backend=backend,
        verify_l3_write_retry_delays=(0.0, 0.0, 0.0),
        **kwargs,
    )
    service.append(_request())
    return [
        (
            entry.memory_status.value,
            entry.source_type,
            entry.data_classification,
            tuple(sorted((ref.get("round_id") or "") for ref in entry.source_refs)),
        )
        for entry in repository.list_memories("user-1", "thinkback")
    ]


def test_switching_the_extraction_mode_keeps_the_index_metadata_identical() -> None:
    """**切默认不能改行为** —— 改的只有「谁抽」，不改「抽出来的东西怎么落」。

    这条钉的是 ADR-0038 第 3 步的「四态语义、准入、擦除证明、溯源链路不受
    影响」在**可观察的那一层**（本地索引的元数据）：状态机、来源类型、
    敏感等级、来源引用。

    为什么按「落库后的元数据」比而不是「调用参数」比：调用参数一样但
    落库结果不同（状态被改、来源引用丢了）才是真的行为回归 ——
    而那正是切默认最容易出事的地方。

    **不比正文**：切换换的正是抽出来的正文（mem0 模式下测试替身不做
    LLM 抽取，原样存原始消息；own 模式下是抽取后的事实）。正文不同是
    切换的**目的**，不是回归。
    """
    own_entries = _entries_for("own")
    mem0_entries = _entries_for("mem0")

    assert own_entries, "own 模式没有落库"
    assert mem0_entries, "mem0 模式没有落库"
    assert own_entries == mem0_entries


def test_own_mode_still_records_the_source_round_for_tracing() -> None:
    """溯源链路不受影响：own 抽出来的事实仍带着 round_id（来源反链要它）。"""
    own_entries = _entries_for("own")

    assert own_entries[0][3] == ("round-own",)
