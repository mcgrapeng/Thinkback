"""decay 不碰「已停止处理」与「已隔离」的记忆（ADR-0026 + 信任治理）。

decay 把长期没用的记忆置成 SUPPRESSED —— 这是**降级**，不是删除。
但「已停止处理」（ADR-0026 的第五档擦除状态）与「已隔离/投毒」
的记忆**不能被降级**：前者是调用方明确说「别再处理这条」，
后者是治理判定「这条不可信」。衰减把它们压制掉，等于让这两类
记忆从 ACTIVE 变成 SUPPRESSED —— 状态被改写了，而且没有任何提示。

这两条判据的**唯一口径**在 ``domain/entities``（见
``tests/unit/test_entities_trust_state_contract.py``）。本文件钉住
decay 侧的两个调用点：``_decay_scope`` 的清扫循环与
``_is_decay_candidate`` 的候选判定。

两处都要钉：只在循环里判，候选判定被直接调用时（别处复用这个谓词）
仍会把受保护记忆判成候选；只在候选判定里判，则清扫循环仍会先查
一遍状态再压制 —— 那次压制调用本身就是写操作。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from tests.unit.test_memory_decay import OLD, make_sweeper
from thinkback.memory.decay import MemoryDecaySweeper
from thinkback.memory.repositories import InMemoryMemoryRepository


def _seed(
    repository: InMemoryMemoryRepository,
    *,
    backend_id: str,
    metadata: dict[str, Any] | None = None,
) -> Any:
    """播种一条**够老且久未召回**的记忆（否则不会成为 decay 候选）。

    ``recorded_at`` 必须显式给成 OLD —— decay 判龄看的是「我们记下它多久了」
    （``recorded_at``），不是 ``valid_at``；不显式给就是「刚刚记下的」，
    永远不是候选，上面的用例会假绿。

    文本刻意避开槽位词表（槽位记忆由槽位系统治理，与本文件无关）。
    """

    return repository.add_memory_index(
        backend_memory_id=backend_id,
        user_id="user-1",
        memory_scope_id="thinkback",
        source_refs=[{"session_id": "session-1", "round_id": f"round-{backend_id}"}],
        memory_text="User is reading a book about sailing",
        source_type="chat_round",
        metadata=metadata,
        valid_at=OLD,
        recorded_at=OLD,
        expires_at=datetime(2099, 1, 1, tzinfo=UTC),
    )


def _still_active(repository: InMemoryMemoryRepository) -> int:
    """该作用域里仍是 ACTIVE 的行数。

    用 ``list_memories`` 而不是 ``active_memories``：后者**本身**就过滤掉
    已停止处理 / 已隔离的行（仓储层的同一道判据），拿它断言「没被压制」
    会把「被 decay 压制」和「被召回面过滤」混成一件事。
    """

    return sum(
        1
        for row in repository.list_memories("user-1", "thinkback")
        if row.memory_status.value == "ACTIVE"
    )


def _candidate(sweeper: MemoryDecaySweeper, memory: Any) -> bool:
    return bool(
        sweeper._is_decay_candidate(  # noqa: SLF001
            memory,
            datetime.now(UTC) - timedelta(days=90),
            datetime.now(UTC) - timedelta(days=60),
        )
    )


# ── 已停止处理（ADR-0026）───────────────────────────────────────────


def test_a_processing_stopped_memory_is_not_a_decay_candidate() -> None:
    repository = InMemoryMemoryRepository()
    entry = _seed(repository, backend_id="stopped", metadata={"processing_stopped": True})
    sweeper = make_sweeper(repository)

    assert _candidate(sweeper, entry) is False


def test_a_processing_stopped_memory_is_not_suppressed_by_the_sweep() -> None:
    repository = InMemoryMemoryRepository()
    _seed(repository, backend_id="stopped", metadata={"processing_stopped": True})
    sweeper = make_sweeper(repository)

    assert sweeper.sweep_now("user-1", "thinkback") == 0
    assert _still_active(repository) == 1


def test_a_memory_stopped_by_timestamp_is_also_protected() -> None:
    """两种写入方式都要护住 —— 只认一个字段，另一种写入就静默失效。"""

    repository = InMemoryMemoryRepository()
    entry = _seed(
        repository, backend_id="stopped-at", metadata={"processing_stopped_at": "2026-01-01"}
    )
    sweeper = make_sweeper(repository)

    assert _candidate(sweeper, entry) is False
    assert sweeper.sweep_now("user-1", "thinkback") == 0


# ── 隔离 / 投毒 ─────────────────────────────────────────────────────


def test_a_quarantined_memory_is_not_a_decay_candidate() -> None:
    repository = InMemoryMemoryRepository()
    entry = _seed(repository, backend_id="quar", metadata={"trust_level": "quarantined"})
    sweeper = make_sweeper(repository)

    assert _candidate(sweeper, entry) is False


def test_a_poisoned_memory_is_not_suppressed_by_the_sweep() -> None:
    repository = InMemoryMemoryRepository()
    _seed(repository, backend_id="poisoned", metadata={"trust_level": "poisoned"})
    sweeper = make_sweeper(repository)

    assert sweeper.sweep_now("user-1", "thinkback") == 0
    assert _still_active(repository) == 1


# ── 对照组：没有这些标记的老记忆照常被抑制 ─────────────────────────


def test_an_unmarked_old_memory_is_still_suppressed() -> None:
    """上面几条不能靠「decay 整体坏了」通过 —— 普通老记忆必须仍可被抑制。"""

    repository = InMemoryMemoryRepository()
    entry = _seed(repository, backend_id="plain")
    sweeper = make_sweeper(repository)

    assert _candidate(sweeper, entry) is True
    assert sweeper.sweep_now("user-1", "thinkback") == 1
    assert _still_active(repository) == 0
