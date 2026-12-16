"""按条/按会话擦除必须删掉同源兄弟事实（ADR-0027）。

一轮对话进引擎后会抽出**多条**事实，但 Thinkback 只把其中一条写进本地
索引 —— 其余是「暗数据」：引擎侧（向量库 + 引擎侧历史）有、本地没有。

只删本地索引里的 ID，暗数据就留在引擎侧，**明文没删干净，而擦除报
「已完成」**。这是真实的隐私缺陷：用户删除一轮对话，看到「已删除」，
密文还在 Milvus 与 mem0 的 SQLite 里。

这些用例钉住三件事：
1. 同源兄弟会被一起删；
2. 引擎不支持按来源引用查找时，擦除**不谎报**（档位封顶）；
3. 同源兄弟的引擎侧历史也被清掉。
"""

from __future__ import annotations

from typing import Any

from thinkback.domain.engine import EngineCapabilities
from thinkback.domain.enums import DeleteScope, TaskStatus
from thinkback.memory.backends import FakeMemoryBackend
from thinkback.memory.repositories import InMemoryMemoryRepository
from thinkback.memory.schemas import AppendMemoryRequest, DeleteMemoryRequest
from thinkback.memory.service import MemoryService

ROUND_ID = "round-sibling"
SESSION_ID = "session-sibling"
USER_ID = "user-sibling"


class _SiblingBackend(FakeMemoryBackend):
    """后端里躺着两条同源事实：一条进了本地索引，一条是暗数据。"""

    def __init__(self) -> None:
        super().__init__()
        self.metadata: dict[str, Any] = {
            "source_refs": [{"session_id": SESSION_ID, "round_id": ROUND_ID}],
            "source_type": "chat_round",
        }
        # 进索引的那条
        self.memories["backend-indexed"] = {
            "id": "backend-indexed",
            "memory": "用户负责的项目代号是夜莺计划",
            "event": "ADD",
            "user_id": USER_ID,
            "agent_id": "thinkback",
            "metadata": dict(self.metadata),
            "score": 1.0,
        }
        # 没进索引的那条（暗数据）：同源，引擎侧也有
        self.memories["backend-sibling"] = {
            "id": "backend-sibling",
            "memory": "用户负责的项目夜莺计划的交付时间是 2027 年 Q1",
            "event": "ADD",
            "user_id": USER_ID,
            "agent_id": "thinkback",
            "metadata": dict(self.metadata),
            "score": 1.0,
        }

    def delete(self, memory_id: str) -> None:
        self.memories.pop(memory_id, None)

    def delete_many(self, memory_ids: list[str]) -> None:
        for memory_id in memory_ids:
            self.memories.pop(memory_id, None)


class _NoSourceRefBackend(_SiblingBackend):
    """不支持按来源引用查找的引擎：只能删本地索引里的 ID。"""

    def engine_capabilities(self) -> EngineCapabilities:
        return EngineCapabilities.SOURCE_REF_LOOKUP & super().engine_capabilities()


def _seeded(backend: FakeMemoryBackend) -> tuple[InMemoryMemoryRepository, MemoryService, str]:
    repository = InMemoryMemoryRepository()
    request = AppendMemoryRequest(
        request_id=f"req-{ROUND_ID}",
        user_id=USER_ID,
        session_id=SESSION_ID,
        round_id=ROUND_ID,
        source_timestamp="2026-10-29T10:00:00Z",
        messages=[
            {
                "role": "user",
                "content": "我负责的项目代号是夜莺计划，交付时间是下个季度。",
                "message_id": "m-1",
                "timestamp": "2026-10-29T10:00:00Z",
            },
            {
                "role": "assistant",
                "content": "记住了",
                "message_id": "ma-1",
                "timestamp": "2026-10-29T10:00:05Z",
            },
        ],
    )
    round_entry = repository.save_round(request)
    repository.update_l1(round_entry)
    memory = repository.add_memory_index(
        backend_memory_id="backend-indexed",
        user_id=USER_ID,
        memory_scope_id="thinkback",
        source_refs=[{"session_id": SESSION_ID, "round_id": ROUND_ID}],
        memory_text="用户负责的项目代号是夜莺计划",
    )
    return repository, MemoryService(repository=repository, backend=backend), memory.memory_id


def _erase(service: MemoryService, memory_id: str) -> None:
    service.erase(
        DeleteMemoryRequest(
            request_id="req-erase-sibling",
            user_id=USER_ID,
            scope=DeleteScope.MEMORY,
            operation_id="op-erase-sibling",
            memory_id=memory_id,
        )
    )


def test_sibling_fact_is_deleted_too() -> None:
    """同源兄弟事实必须一起删：它带着同一轮的原文明文。"""
    backend = _SiblingBackend()
    repository, service, memory_id = _seeded(backend)

    _erase(service, memory_id)

    assert "backend-indexed" not in backend.memories, "索引里的那条没删"
    assert "backend-sibling" not in backend.memories, "同源兄弟（暗数据）没删 —— 明文还留在引擎侧"


def test_sibling_fact_is_purged_from_engine_history() -> None:
    """同源兄弟的引擎侧历史也要清：向量删了但 history 表里留原文不算删干净。"""
    backend = _SiblingBackend()
    repository, service, memory_id = _seeded(backend)
    purged_ids: list[str] = []

    original_purge = backend.purge_history

    def _capture(**kwargs: Any) -> dict[str, int]:
        purged_ids.extend(str(item) for item in kwargs.get("memory_ids") or [])
        return original_purge(**kwargs)

    backend.purge_history = _capture  # type: ignore[method-assign]

    _erase(service, memory_id)

    assert "backend-sibling" in purged_ids, (
        "同源兄弟没进引擎侧历史清理名单 —— 它的原文还留在 mem0 的 history 表里"
    )


def test_erase_without_source_ref_support_does_not_claim_physical_erase() -> None:
    """引擎不支持按来源引用查找时，暗数据删不掉 ⇒ 不得宣称物理擦除。

    降级不是「假装删干净」，而是把擦除档位封顶到「逻辑删除」并说清楚
    残留位置 —— 与 ``POINT_LOOKUP`` 缺失时的处理同源。
    """
    backend = _NoSourceRefBackend()
    repository, service, memory_id = _seeded(backend)

    _erase(service, memory_id)

    task = repository.get_task("memory-erase:op-erase-sibling")
    assert task is not None
    # 索引里的那条删掉了
    assert "backend-indexed" not in backend.memories
    # 暗数据还在（引擎不支持查找，无能为力）
    assert "backend-sibling" in backend.memories

    # 但必须被**如实记录**：残留面进声明，不能只说「已擦除」
    detail = next(
        (audit.detail for audit in repository.list_admin_audit() if audit.action == "memory.erase"),
        {},
    )
    residual = list(detail.get("residual_locations") or [])
    assert "engine_sibling_facts" in residual, (
        f"引擎不支持同源查找，暗数据删不掉，却没写进残留声明：{detail}"
    )
    assert task.status is not TaskStatus.FAILED, "降级不是失败：擦除本身成功了，只是档位更低"


def test_source_ref_lookup_missing_capability_returns_no_siblings() -> None:
    """没有 ``SOURCE_REF_LOOKUP`` 能力时，兄弟查找返回空 —— 而不是假装查过了。"""
    backend = _NoSourceRefBackend()
    repository, service, _ = _seeded(backend)

    assert EngineCapabilities.SOURCE_REF_LOOKUP not in service.engine_capabilities
    assert (
        service._sibling_backend_ids(  # noqa: SLF001
            user_id=USER_ID,
            memory_scope_id="thinkback",
            source_refs=[{"session_id": SESSION_ID, "round_id": ROUND_ID}],
        )
        == []
    )
