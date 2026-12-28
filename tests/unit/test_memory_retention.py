"""保留期三段的第三段：物理清理作业。

钉住四件事：
- 宽限期内不删（到期 ≠ 可删）；
- 永不过期的记忆永远不删；
- 清理要同时删向量、引擎侧事实历史与治理行；
- 单条失败不拖垮整批，失败条目留给下一轮。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from thinkback.domain.engine import EngineScope, EraseReceipt
from thinkback.domain.entities import MemoryIndexEntry
from thinkback.memory.repositories.in_memory import InMemoryMemoryRepository
from thinkback.memory.retention import (
    DEFAULT_GRACE_DAYS,
    RetentionCleaner,
    is_purgeable,
    purge_cutoff,
)


class _FakeEngine:
    """引擎端口替身（ADR-0016 的 ``MemoryEngine`` 形状）。

    保留期清理走的是**引擎端口**，不是 mem0 形状的 backend —— 所以替身
    也必须实现端口方法（``erase`` / ``purge_residue``），否则测试测的
    是一条已经不存在的调用路径。
    """

    def __init__(self, *, fail_on: str | None = None) -> None:
        self.fail_on = fail_on
        self.deleted: list[str] = []
        self.purged: list[dict[str, Any]] = []
        #: 每次 ``erase`` 收到的作用域（用来钉住「按记录自己的作用域删」）。
        self.scopes: list[EngineScope] = []

    def erase(self, memory_ids: list[str], *, scope: EngineScope) -> EraseReceipt:
        for memory_id in memory_ids:
            if memory_id == self.fail_on:
                raise RuntimeError("backend delete failed")
            self.deleted.append(memory_id)
        self.scopes.append(scope)
        return EraseReceipt(
            scope="MEMORY",
            memory_ids=tuple(memory_ids),
            engine_rows_purged=0,
            residual_verified=None,
            tier_achieved="logical",
        )

    def purge_residue(
        self,
        *,
        scope: EngineScope,
        memory_ids: list[str],
        message_texts: list[str],
        purge_all_messages: bool,
    ) -> EraseReceipt:
        self.purged.append(
            {
                "memory_ids": list(memory_ids),
                "user_id": scope.user_id,
                "namespace": scope.namespace,
                "message_texts": list(message_texts),
                "purge_all_messages": purge_all_messages,
            }
        )
        return EraseReceipt(
            scope="MEMORY",
            memory_ids=tuple(memory_ids),
            engine_rows_purged=1,
            history_rows=1,
            message_rows=0,
            residual_verified=None,
            tier_achieved="logical",
        )


def _entry(
    memory_id: str,
    *,
    expires_at: datetime | None,
    scope: str = "thinkback",
) -> MemoryIndexEntry:
    return MemoryIndexEntry(
        memory_id=memory_id,
        backend_memory_id=f"backend-{memory_id}",
        user_id="user-1",
        memory_scope_id=scope,
        source_refs=[],
        memory_text=f"事实 {memory_id}",
        expires_at=expires_at,
    )


def _repository(entries: list[MemoryIndexEntry]) -> InMemoryMemoryRepository:
    repository = InMemoryMemoryRepository()
    for entry in entries:
        repository.memories[entry.memory_id] = entry
    return repository


def test_purge_cutoff_is_grace_days_before_now() -> None:
    now = datetime(2026, 10, 28, tzinfo=UTC)
    assert purge_cutoff(now=now, grace_days=DEFAULT_GRACE_DAYS) == now - timedelta(days=7)


def test_expired_but_within_grace_is_not_purgeable() -> None:
    now = datetime(2026, 10, 28, tzinfo=UTC)
    entry = _entry("m1", expires_at=now - timedelta(days=3))

    assert is_purgeable(entry, now=now) is False


def test_expired_beyond_grace_is_purgeable() -> None:
    now = datetime(2026, 10, 28, tzinfo=UTC)
    entry = _entry("m1", expires_at=now - timedelta(days=8))

    assert is_purgeable(entry, now=now) is True


def test_never_expiring_memory_is_not_purgeable() -> None:
    now = datetime(2026, 10, 28, tzinfo=UTC)

    assert is_purgeable(_entry("m1", expires_at=None), now=now) is False


def test_run_purges_backend_history_and_index_row() -> None:
    now = datetime(2026, 10, 28, tzinfo=UTC)
    repository = _repository([_entry("m1", expires_at=now - timedelta(days=30))])
    backend = _FakeEngine()
    cleaner = RetentionCleaner(repository=repository, engine=backend)

    report = cleaner.run(now=now)

    assert report.purged == 1
    assert backend.deleted == ["backend-m1"]
    assert backend.purged[0]["memory_ids"] == ["backend-m1"]
    assert "m1" not in repository.memories
    # 审计的两个计数要分开：引擎侧**记录**条数 vs 引擎侧**历史**行数。
    assert report.backend_records_deleted == 1
    assert report.history_rows_deleted == 1


def test_the_deleted_record_count_is_the_number_of_ids_the_engine_confirmed() -> None:
    """引擎报 0 个 ID 就是「没确认删掉任何东西」—— 计数必须如实是 0。

    拿「至少 1 条」兜底是在替引擎声称一次删除：审计里那个 1 是假的。
    """

    class _EngineConfirmingNothing(_FakeEngine):
        def erase(self, memory_ids: list[str], *, scope: EngineScope) -> EraseReceipt:
            self.deleted.extend(memory_ids)
            return EraseReceipt(
                scope="MEMORY",
                memory_ids=(),
                engine_rows_purged=0,
                residual_verified=None,
                tier_achieved="logical",
            )

    now = datetime(2026, 10, 28, tzinfo=UTC)
    repository = _repository([_entry("m1", expires_at=now - timedelta(days=30))])
    cleaner = RetentionCleaner(repository=repository, engine=_EngineConfirmingNothing())

    report = cleaner.run(now=now)

    assert report.purged == 1
    assert report.backend_records_deleted == 0


def test_the_deleted_record_count_adds_up_over_several_memories() -> None:
    """多条记忆的计数要累加 —— 不是取最后一条的数。"""

    now = datetime(2026, 10, 28, tzinfo=UTC)
    repository = _repository(
        [
            _entry("m1", expires_at=now - timedelta(days=30)),
            _entry("m2", expires_at=now - timedelta(days=31)),
        ]
    )
    cleaner = RetentionCleaner(repository=repository, engine=_FakeEngine())

    report = cleaner.run(now=now)

    assert report.purged == 2
    assert report.backend_records_deleted == 2


def test_the_erase_scope_comes_from_the_record_itself() -> None:
    """引擎侧删除必须带**这条记录自己的**作用域。

    作用域错了引擎就不知道去哪儿删 —— Hindsight 的隔离单元是 bank，
    bank 由 ``(user_id, memory_scope_id)`` 派生；作用域传空等于让引擎
    「不带范围约束地删」（mem0 时代的老写法），在多引擎下是错的。
    """
    now = datetime(2026, 10, 28, tzinfo=UTC)
    repository = _repository([_entry("m1", expires_at=now - timedelta(days=30), scope="acme")])
    backend = _FakeEngine()
    cleaner = RetentionCleaner(repository=repository, engine=backend)

    cleaner.run(now=now)

    assert len(backend.scopes) == 1
    scope = backend.scopes[0]
    assert scope.user_id == "user-1"
    assert scope.memory_scope_id == "acme"
    assert scope.namespace == "acme"


def test_the_residue_cleanup_uses_the_same_scope() -> None:
    """残留清理与删除必须用**同一个**作用域 —— 两处不一致会清错地方。"""
    now = datetime(2026, 10, 28, tzinfo=UTC)
    repository = _repository([_entry("m1", expires_at=now - timedelta(days=30), scope="acme")])
    backend = _FakeEngine()
    cleaner = RetentionCleaner(repository=repository, engine=backend)

    cleaner.run(now=now)

    assert backend.purged[0]["namespace"] == "acme"
    assert backend.purged[0]["user_id"] == "user-1"


def test_run_keeps_memory_within_grace() -> None:
    now = datetime(2026, 10, 28, tzinfo=UTC)
    repository = _repository([_entry("m1", expires_at=now - timedelta(days=2))])
    backend = _FakeEngine()
    cleaner = RetentionCleaner(repository=repository, engine=backend)

    report = cleaner.run(now=now)

    assert report.scanned == 0
    assert report.purged == 0
    assert backend.deleted == []
    assert "m1" in repository.memories


def test_dry_run_does_not_delete() -> None:
    now = datetime(2026, 10, 28, tzinfo=UTC)
    repository = _repository([_entry("m1", expires_at=now - timedelta(days=30))])
    backend = _FakeEngine()
    cleaner = RetentionCleaner(repository=repository, engine=backend)

    report = cleaner.run(now=now, dry_run=True)

    assert report.scanned == 1
    assert report.purged == 0
    assert backend.deleted == []
    assert "m1" in repository.memories


def test_one_failure_does_not_stop_the_batch() -> None:
    now = datetime(2026, 10, 28, tzinfo=UTC)
    repository = _repository(
        [
            _entry("m1", expires_at=now - timedelta(days=30)),
            _entry("m2", expires_at=now - timedelta(days=31)),
        ]
    )
    backend = _FakeEngine(fail_on="backend-m1")
    cleaner = RetentionCleaner(repository=repository, engine=backend)

    report = cleaner.run(now=now)

    assert report.purged == 1
    assert report.failed == 1
    assert report.failed_memory_ids == ["m1"]
    assert "m1" in repository.memories
    assert "m2" not in repository.memories


def test_namespace_filter_limits_scope() -> None:
    now = datetime(2026, 10, 28, tzinfo=UTC)
    repository = _repository(
        [
            _entry("m1", expires_at=now - timedelta(days=30), scope="acme"),
            _entry("m2", expires_at=now - timedelta(days=30), scope="thinkback"),
        ]
    )
    cleaner = RetentionCleaner(repository=repository, engine=_FakeEngine(), memory_scope_id="acme")

    entries = cleaner.plan(now=now)

    assert [entry.memory_id for entry in entries] == ["m1"]


def test_audit_records_counts_only() -> None:
    now = datetime(2026, 10, 28, tzinfo=UTC)
    repository = _repository([_entry("m1", expires_at=now - timedelta(days=30))])
    cleaner = RetentionCleaner(repository=repository, engine=_FakeEngine())

    report = cleaner.run(now=now)
    cleaner.record_audit(report)

    audits = repository.list_admin_audit(limit=5)
    assert len(audits) == 1
    assert audits[0].action == "memory.retention.purge"
    assert audits[0].detail["purged"] == 1
    # 审计只留计数，不留原文。
    assert "事实" not in str(audits[0].detail)
