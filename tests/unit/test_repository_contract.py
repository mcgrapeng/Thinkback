"""仓储契约测试：``InMemoryMemoryRepository`` 与 ``SqlAlchemyMemoryRepository`` 行为必须一致。

同一组用例参数化跑两条后端（SQL 后端用 SQLite 文件库 + NullPool，
无需真实 PG 即可覆盖 async 查询/事务/CAS 分支）。任何一侧行为漂移，
对应测试即失败——这正是"内存假实现绿、生产实现红"的防线。

已知无害差异（断言中已归一，不视为漂移）：
- 时区：SQLite 读回 naive datetime，in-memory 保留 aware，断言统一去 tz；
- 任务行版本绝对值：创建后 in-memory 为 1、SQL 为 0，自洽即可，
  断言只验证"相对 +1"与 CAS 冲突。
"""

from __future__ import annotations

import asyncio
import os
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from tests.unit.test_memory_service import make_append
from thinkback.domain.audit_chain import compute_entry_hash
from thinkback.domain.entities import AdminAuditEntry, TaskEntry
from thinkback.domain.enums import (
    DataClassification,
    MemoryStatus,
    OperationType,
    SourceType,
    SummaryState,
    TaskStatus,
)
from thinkback.domain.errors import TaskStaleWriteError
from thinkback.domain.keys import source_ref_key
from thinkback.infra.database.base import Base
from thinkback.infra.database.models import MemoryTaskRecord
from thinkback.memory.repositories import InMemoryMemoryRepository, SqlAlchemyMemoryRepository


def _naive(value: datetime | None) -> datetime | None:
    """SQLite 往返丢 tz；两条后端时间断言统一剥掉 tzinfo 再比。"""
    return value.replace(tzinfo=None) if value is not None else None


def _make_task(
    task_id: str = "task-1",
    *,
    status: TaskStatus = TaskStatus.RUNNING,
    row_version: int = 0,
) -> TaskEntry:
    return TaskEntry(
        task_id=task_id,
        request_id=f"req-{task_id}",
        op_type=OperationType.WRITE_ROUND,
        scope={"user_id": "user-1", "session_id": "session-1"},
        status=status,
        row_version=row_version,
    )


@pytest.fixture(params=["in_memory", "sqlalchemy"])
def repository(request: pytest.FixtureRequest, tmp_path: Path):  # type: ignore[no-untyped-def]
    if request.param == "in_memory":
        yield InMemoryMemoryRepository()
        return

    db_path = tmp_path / "contract.db"

    def _init_schema() -> None:
        async def _create() -> None:
            engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}", poolclass=NullPool)
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            await engine.dispose()

        asyncio.run(_create())

    _init_schema()
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}", poolclass=NullPool)
    repo = SqlAlchemyMemoryRepository(
        session_factory=async_sessionmaker(engine, expire_on_commit=False)
    )
    try:
        yield repo
    finally:
        # 收尾顺序必须是**先 dispose 引擎、再关仓储的事件循环**：
        # aiosqlite 的 worker 线程要把结果投递回它创建时所在的那个循环
        # （仓储的 worker loop）。先关 loop 再 dispose 引擎，投递就撞上
        # 已关的循环 → "Event loop is closed" 的 unraisable 异常，pytest
        # 把它记成**下一条**用例的 ERROR（看着像 flaky，其实是自己收尾
        # 顺序错了）。同一个道理见
        # ``tests/unit/test_sqlalchemy_repository_branches.py`` 的 ``_dispose``。
        async def _dispose() -> None:
            await engine.dispose()

        asyncio.run(_dispose())
        repo.close()


@pytest.fixture()
def age_task(repository):  # type: ignore[no-untyped-def]
    """把任务最后更新时间拨旧，触发 stale 回收路径（两条后端各自的时钟）。"""

    def _age(task_id: str, seconds: float) -> None:
        if isinstance(repository, InMemoryMemoryRepository):
            repository.task_updated_at[task_id] = time.time() - seconds
            return
        stamp = datetime.now(UTC) - timedelta(seconds=seconds)

        async def _backdate() -> None:
            async with repository.session_factory() as session:
                await session.execute(
                    update(MemoryTaskRecord)
                    .where(MemoryTaskRecord.task_id == task_id)
                    .values(updated_at=stamp)
                )
                await session.commit()

        repository._run(_backdate())

    return _age


# ---------------------------------------------------------------------------
# journal（回合流水）
# ---------------------------------------------------------------------------


def test_save_round_is_idempotent_first_write_wins(repository) -> None:  # type: ignore[no-untyped-def]
    first = repository.save_round(make_append(round_id="r1", content="第一版"))
    again = repository.save_round(make_append(round_id="r1", content="第二版不应覆盖"))

    assert again.journal_id == first.journal_id
    assert again.round_fingerprint == first.round_fingerprint
    stored = repository.get_round("r1")
    assert stored is not None
    assert stored.messages[0]["content"] == "第一版"


def test_save_round_keeps_pending_state_on_resave(repository) -> None:  # type: ignore[no-untyped-def]
    repository.save_round(make_append(round_id="r1"))
    assert repository.mark_round_pending_append("r1") is True

    repository.save_round(make_append(round_id="r1"))
    assert repository.list_rounds("user-1", "session-1") == []


def test_get_round_returns_missing_as_none(repository) -> None:  # type: ignore[no-untyped-def]
    assert repository.get_round("missing") is None


def test_list_rounds_orders_by_timestamp_then_round_index(repository) -> None:  # type: ignore[no-untyped-def]
    repository.save_round(
        make_append(round_id="round-10", source_timestamp="2026-05-04T10:00:03Z", round_index=10)
    )
    repository.save_round(
        make_append(round_id="round-2", source_timestamp="2026-05-04T10:00:03Z", round_index=2)
    )
    repository.save_round(
        make_append(round_id="round-early", source_timestamp="2026-05-04T09:00:00Z", round_index=99)
    )

    rounds = repository.list_rounds("user-1", "session-1")
    assert [entry.round_id for entry in rounds] == ["round-early", "round-2", "round-10"]

    scoped = repository.list_rounds("user-1", "session-1", "session-1")
    assert [entry.round_id for entry in scoped] == ["round-early", "round-2", "round-10"]
    assert repository.list_rounds("user-1", "session-1", "other-session") == []
    assert repository.list_rounds("user-1", "other-scope") == []


def test_list_rounds_null_round_index_sorts_first(repository) -> None:  # type: ignore[no-untyped-def]
    repository.save_round(
        make_append(round_id="round-3", source_timestamp="2026-05-04T10:00:03Z", round_index=3)
    )
    repository.save_round(
        make_append(
            round_id="round-null", source_timestamp="2026-05-04T10:00:03Z", round_index=None
        )
    )

    rounds = repository.list_rounds("user-1", "session-1")
    assert [entry.round_id for entry in rounds] == ["round-null", "round-3"]


def test_list_user_rounds_spans_sessions(repository) -> None:  # type: ignore[no-untyped-def]
    repository.save_round(make_append(round_id="r1", session_id="session-a"))
    repository.save_round(make_append(round_id="r2", session_id="session-b"))

    rounds = repository.list_user_rounds("user-1")
    assert sorted(entry.round_id for entry in rounds) == ["r1", "r2"]
    assert repository.list_user_rounds("user-missing") == []


def test_list_rounds_can_include_pending(repository) -> None:  # type: ignore[no-untyped-def]
    """删除屏障要能看到在飞轮次：sync 模式下它们是 pending_append。"""
    repository.save_round(make_append(round_id="r-pending"))
    repository.mark_round_pending_append("r-pending")

    assert repository.list_rounds("user-1", "session-1") == []
    pending = repository.list_rounds("user-1", "session-1", include_pending=True)
    assert [entry.round_id for entry in pending] == ["r-pending"]
    user_pending = repository.list_user_rounds("user-1", include_pending=True)
    assert [entry.round_id for entry in user_pending] == ["r-pending"]


def test_excluded_source_refs_include_tombstoned_rounds(repository) -> None:  # type: ignore[no-untyped-def]
    """墓碑行携带来源轮次后，排除集必须包含它们（删除屏障的来源集合）。"""
    tombstone = repository.add_memory_index(
        backend_memory_id="delete-session:tombstone-1",
        user_id="user-1",
        memory_scope_id="thinkback",
        source_refs=[{"session_id": "s1", "round_id": "r1"}],
        memory_text="delete_session tombstone",
    )
    repository.mark_memory_deleted(tombstone.memory_id)

    assert ("s1", "r1") in repository.excluded_source_refs("user-1", "thinkback")
    assert ("s1", "r1") in repository.excluded_source_refs_for_user("user-1", "thinkback")


def test_recall_inputs_matches_the_separate_reads(repository) -> None:  # type: ignore[no-untyped-def]
    """召回取数的四处必须与分开取一致（两条实现同语义）。

    这四处互不依赖，实现可以并发取回；并发取回的值不能与串行取的不同，
    否则「召回内容」就取决于实现细节了。
    """
    repository.save_round(make_append(round_id="r1", session_id="session-1"))
    repository.save_round(make_append(round_id="r2", session_id="session-1"))
    repository.mark_round_deleted("r2")
    repository.upsert_summary_from_journal("user-1", "session-1", namespace="thinkback")
    repository.add_memory_index(
        backend_memory_id="backend-1",
        user_id="user-1",
        memory_scope_id="thinkback",
        source_refs=[{"session_id": "session-1", "round_id": "r1"}],
        memory_text="User lives in 上海",
    )

    inputs = repository.recall_inputs(
        user_id="user-1",
        session_scope_id="session-1",
        session_id="session-1",
        l3_scope_id="thinkback",
    )

    assert inputs.excluded_refs == repository.excluded_source_refs_for_user("user-1", "thinkback")
    assert [entry.round_id for entry in inputs.l1_entries] == [
        entry.round_id
        for entry in repository.get_l1("user-1", "session-1", "session-1", namespace="thinkback")
    ]
    assert (inputs.summary is None) == (
        repository.get_summary("user-1", "session-1", namespace="thinkback") is None
    )
    assert [memory.memory_text for memory in inputs.active_memories] == [
        memory.memory_text for memory in repository.active_memories("user-1", "thinkback")
    ]


def test_mark_round_states_round_trip(repository) -> None:  # type: ignore[no-untyped-def]
    repository.save_round(make_append(round_id="r1"))
    assert repository.mark_round_deleted("r1") is True
    assert repository.list_rounds("user-1", "session-1") == []
    assert repository.mark_round_active("r1") is True
    assert [entry.round_id for entry in repository.list_rounds("user-1", "session-1")] == ["r1"]

    assert repository.mark_round_deleted("missing") is False
    assert repository.mark_round_active("missing") is False
    assert repository.mark_round_pending_append("missing") is False


def test_mark_rounds_deleted_bulk_counts_and_scopes(repository) -> None:  # type: ignore[no-untyped-def]
    # journal 条目的 memory_scope_id 即 session_id，按 scope 整体墓碑。
    repository.save_round(make_append(round_id="r1", session_id="session-a"))
    repository.save_round(make_append(round_id="r2", session_id="session-a"))
    repository.save_round(make_append(round_id="r3", session_id="session-b"))
    repository.mark_round_deleted("r1")

    assert repository.mark_rounds_deleted("user-1", "session-a", "session-a") == 1
    assert repository.list_rounds("user-1", "session-a", "session-a") == []
    assert [
        entry.round_id for entry in repository.list_rounds("user-1", "session-b", "session-b")
    ] == ["r3"]

    assert repository.mark_rounds_deleted("user-1", "session-b") == 1
    assert repository.list_rounds("user-1", "session-b") == []


# ---------------------------------------------------------------------------
# namespace 隔离（L1 轮次与 L2 摘要）
# ---------------------------------------------------------------------------


def test_same_session_in_two_namespaces_stays_separate(repository) -> None:  # type: ignore[no-untyped-def]
    """同一 session_id 在不同 namespace 下必须是两份互不可见的记忆空间。"""
    repository.save_round(make_append(round_id="r-alpha", namespace="alpha"))
    repository.save_round(make_append(round_id="r-beta", namespace="beta"))

    alpha = repository.list_rounds("user-1", "session-1", namespace="alpha")
    beta = repository.list_rounds("user-1", "session-1", namespace="beta")
    assert [entry.round_id for entry in alpha] == ["r-alpha"]
    assert [entry.round_id for entry in beta] == ["r-beta"]
    assert repository.get_l1("user-1", "session-1", "session-1", namespace="alpha") != []
    assert (
        repository.get_l1("user-1", "session-1", "session-1", namespace="beta")[0].round_id
        == "r-beta"
    )


def test_summary_rows_are_isolated_per_namespace(repository) -> None:  # type: ignore[no-untyped-def]
    """L2 摘要按 (user, namespace, scope) 唯一：alpha 的摘要不能被 beta 覆盖。"""
    alpha_rounds = repository.list_rounds("user-1", "session-1", namespace="alpha")
    beta_rounds = repository.list_rounds("user-1", "session-1", namespace="beta")
    repository.upsert_summary_from_rounds(
        "user-1", "session-1", alpha_rounds, summary_text="alpha 摘要", namespace="alpha"
    )
    repository.upsert_summary_from_rounds(
        "user-1", "session-1", beta_rounds, summary_text="beta 摘要", namespace="beta"
    )

    alpha = repository.get_summary("user-1", "session-1", namespace="alpha")
    beta = repository.get_summary("user-1", "session-1", namespace="beta")
    assert alpha is not None and alpha.summary_text == "alpha 摘要"
    assert beta is not None and beta.summary_text == "beta 摘要"


def test_mark_rounds_deleted_does_not_cross_namespace(repository) -> None:  # type: ignore[no-untyped-def]
    """在 alpha 墓碑化轮次，不得影响 beta 的同名会话轮次。"""
    repository.save_round(make_append(round_id="r-alpha", namespace="alpha"))
    repository.save_round(make_append(round_id="r-beta", namespace="beta"))

    assert repository.mark_rounds_deleted("user-1", "session-1", namespace="alpha") == 1
    assert repository.list_rounds("user-1", "session-1", namespace="alpha") == []
    assert [
        entry.round_id for entry in repository.list_rounds("user-1", "session-1", namespace="beta")
    ] == ["r-beta"]


def test_list_user_rounds_can_filter_by_namespace(repository) -> None:  # type: ignore[no-untyped-def]
    """跨 namespace 删除/重建时必须能只取本 namespace 的轮次。"""
    repository.save_round(make_append(round_id="r-alpha", namespace="alpha"))
    repository.save_round(make_append(round_id="r-beta", namespace="beta"))

    alpha = repository.list_user_rounds("user-1", namespace="alpha")
    assert [entry.round_id for entry in alpha] == ["r-alpha"]
    assert len(repository.list_user_rounds("user-1")) == 2


# ---------------------------------------------------------------------------
# L1 缓存
# ---------------------------------------------------------------------------


def test_get_l1_falls_back_to_journal_and_clears(repository) -> None:  # type: ignore[no-untyped-def]
    repository.save_round(make_append(round_id="r1", content="缓存回源"))
    entries = repository.get_l1("user-1", "session-1", "session-1")
    assert [entry.round_id for entry in entries] == ["r1"]

    repository.update_l1(entries[0], limit=5)
    repository.clear_l1("user-1", "session-1", "session-1")
    repopulated = repository.get_l1("user-1", "session-1", "session-1")
    assert [entry.round_id for entry in repopulated] == ["r1"]


# ---------------------------------------------------------------------------
# L2 摘要
# ---------------------------------------------------------------------------


def test_upsert_summary_from_rounds_tracks_cursor(repository) -> None:  # type: ignore[no-untyped-def]
    repository.save_round(
        make_append(round_id="r1", content="第一句", source_timestamp="2026-05-04T10:00:00Z")
    )
    repository.save_round(
        make_append(round_id="r2", content="第二句", source_timestamp="2026-05-04T10:00:03Z")
    )

    summary = repository.upsert_summary_from_rounds(
        "user-1", "session-1", repository.list_rounds("user-1", "session-1")
    )
    assert summary.summary_cursor_round == "r2"
    assert summary.latest_source_round_id == "r2"
    assert summary.summary_state is SummaryState.ACTIVE
    assert "第一句" in summary.summary_text

    fetched = repository.get_summary("user-1", "session-1")
    assert fetched is not None
    assert fetched.summary_id == summary.summary_id


def test_upsert_summary_rejects_stale_row_version(repository) -> None:  # type: ignore[no-untyped-def]
    """基于旧版本的摘要写入必须被拒绝：删除、状态变更都会让版本 +1。"""
    first = repository.upsert_summary_from_rounds("user-1", "session-1", [], summary_text="v1")
    assert first.row_version == 0

    second = repository.upsert_summary_from_rounds(
        "user-1", "session-1", [], summary_text="v2", expected_row_version=0
    )
    assert second.summary_text == "v2"
    assert second.row_version == 1

    stale = repository.upsert_summary_from_rounds(
        "user-1", "session-1", [], summary_text="v3", expected_row_version=0
    )
    assert stale.summary_text == "v2"
    assert stale.row_version == 1


def test_mark_summary_bumps_row_version(repository) -> None:  # type: ignore[no-untyped-def]
    """置脏（删除、编辑）必须让版本 +1：在飞的旧刷新因此写不进来。"""
    repository.upsert_summary_from_rounds("user-1", "session-1", [], summary_text="v1")
    before = repository.get_summary("user-1", "session-1")
    assert before is not None
    # in-memory 实现返回的是活对象，版本号要取快照值再比较。
    before_version = before.row_version

    repository.mark_summary("user-1", "session-1", SummaryState.DIRTY)

    after = repository.get_summary("user-1", "session-1")
    assert after is not None
    assert after.summary_state is SummaryState.DIRTY
    assert after.row_version == before_version + 1


def test_mark_summary_overrides_state(repository) -> None:  # type: ignore[no-untyped-def]
    repository.upsert_summary_from_rounds("user-1", "session-1", [])
    repository.mark_summary("user-1", "session-1", SummaryState.STALE)

    summary = repository.get_summary("user-1", "session-1")
    assert summary is not None
    assert summary.summary_state is SummaryState.STALE

    repository.mark_summary("user-missing", "session-1", SummaryState.DIRTY)
    assert repository.get_summary("user-missing", "session-1") is None


def test_upsert_summary_preserve_llm_blocks_concat_overwrite(repository) -> None:  # type: ignore[no-untyped-def]
    repository.upsert_summary_from_rounds(
        "user-1", "session-1", [], summary_text="LLM 综合画像", summary_kind="llm"
    )
    kept = repository.upsert_summary_from_rounds(
        "user-1",
        "session-1",
        [],
        summary_text="concat 占位",
        summary_kind="concat",
        preserve_llm=True,
    )
    assert kept.summary_kind == "llm"
    assert kept.summary_text == "LLM 综合画像"

    overwritten = repository.upsert_summary_from_rounds(
        "user-1", "session-1", [], summary_text="concat 占位", summary_kind="concat"
    )
    assert overwritten.summary_text == "concat 占位"
    assert overwritten.summary_kind == "concat"


def test_upsert_summary_from_journal_excludes_deleted_memory_sources(
    repository: InMemoryMemoryRepository | SqlAlchemyMemoryRepository,
) -> None:
    repository.save_round(make_append(round_id="r1", content="请记住我叫阿鹏"))
    repository.save_round(make_append(round_id="r2", content="我住在沈阳"))
    # L3 记忆行的 memory_scope_id 是 namespace（生产写入路径全部钉在
    # l3_scope_id），不是会话 scope；排除集跨的是**表**（L3 行 → journal
    # 里会话 scope 的轮次），不是 ins_memory 内部跨 scope。
    memory = repository.add_memory_index(
        backend_memory_id="backend-1",
        user_id="user-1",
        memory_scope_id="thinkback",
        source_refs=[{"session_id": "session-1", "round_id": "r1"}],
        memory_text="用户叫阿鹏",
    )
    repository.mark_memory_deleted(memory.memory_id)

    summary = repository.upsert_summary_from_journal("user-1", "session-1")
    assert "我住在沈阳" in summary.summary_text
    assert "请记住我叫阿鹏" not in summary.summary_text


# ---------------------------------------------------------------------------
# L3 记忆索引
# ---------------------------------------------------------------------------


def test_add_memory_index_upserts_by_backend_id(repository) -> None:  # type: ignore[no-untyped-def]
    first = repository.add_memory_index(
        backend_memory_id="backend-1",
        user_id="user-1",
        source_refs=[{"session_id": "s1", "round_id": "r1"}],
        memory_text="旧文本",
    )
    second = repository.add_memory_index(
        backend_memory_id="backend-1",
        user_id="user-1",
        source_refs=[{"session_id": "s1", "round_id": "r1"}],
        memory_text="新文本",
    )

    assert second.memory_id == first.memory_id
    active = repository.active_memories("user-1", "thinkback")
    assert [entry.memory_text for entry in active] == ["新文本"]
    assert (
        repository.get_active_memory_by_backend_id("user-1", "thinkback", "backend-1") is not None
    )


def test_add_memory_index_reuses_backend_id_after_delete(repository) -> None:  # type: ignore[no-untyped-def]
    first = repository.add_memory_index(
        backend_memory_id="backend-1",
        user_id="user-1",
        source_refs=[{"session_id": "s1", "round_id": "r1"}],
        memory_text="旧事实",
    )
    repository.mark_memory_deleted(first.memory_id)

    second = repository.add_memory_index(
        backend_memory_id="backend-1",
        user_id="user-1",
        source_refs=[{"session_id": "s1", "round_id": "r2"}],
        memory_text="新事实",
    )
    assert second.memory_id != first.memory_id
    assert [entry.memory_text for entry in repository.active_memories("user-1", "thinkback")] == [
        "新事实"
    ]
    assert len(repository.list_memories("user-1", "thinkback")) == 2


def test_memory_status_transitions_stamp_invalid_at(repository) -> None:  # type: ignore[no-untyped-def]
    memory = repository.add_memory_index(
        backend_memory_id="backend-1",
        user_id="user-1",
        source_refs=[{"session_id": "s1", "round_id": "r1"}],
        memory_text="事实",
    )

    deleted = repository.mark_memory_deleted(memory.memory_id)
    assert deleted is not None
    assert deleted.memory_status is MemoryStatus.DELETED
    assert deleted.invalid_at is not None
    first_invalid_at = deleted.invalid_at

    suppressed = repository.mark_memory_suppressed(memory.memory_id)
    assert suppressed is not None
    assert suppressed.memory_status is MemoryStatus.SUPPRESSED
    assert _naive(suppressed.invalid_at) == _naive(first_invalid_at)

    revived = repository.mark_memory_active(memory.memory_id)
    assert revived is not None
    assert revived.memory_status is MemoryStatus.ACTIVE
    assert revived.invalid_at is None

    superseded = repository.mark_memory_superseded(memory.memory_id)
    assert superseded is not None
    assert superseded.memory_status is MemoryStatus.SUPERSEDED

    assert repository.mark_memory_deleted("missing") is None
    assert repository.mark_memory_active("missing") is None
    assert repository.mark_memory_suppressed("missing") is None
    assert repository.mark_memory_superseded("missing") is None


def test_update_memory_index_and_source_refs(repository) -> None:  # type: ignore[no-untyped-def]
    memory = repository.add_memory_index(
        backend_memory_id="backend-1",
        user_id="user-1",
        source_refs=[{"session_id": "s1", "round_id": "r1"}],
        memory_text="原文",
    )

    updated = repository.update_memory_index(
        memory.memory_id,
        source_refs=[{"session_id": "s1", "round_id": "r2"}],
        memory_text="改后",
        source_type=SourceType.MANUAL_FIX.value,
        data_classification=DataClassification.PERSONAL.value,
        memory_type="preference",
        backend_categories=["偏好"],
        metadata={"source": "admin"},
    )
    assert updated is not None
    assert updated.memory_text == "改后"
    assert updated.source_type == SourceType.MANUAL_FIX.value
    assert updated.data_classification == DataClassification.PERSONAL.value
    assert updated.backend_categories == ["偏好"]
    assert updated.metadata == {"source": "admin"}

    assert (
        repository.update_memory_index(
            "missing",
            source_refs=[],
            memory_text="x",
        )
        is None
    )

    rebound = repository.update_memory_source_refs(
        memory.memory_id, [{"session_id": "s9", "round_id": "r9"}]
    )
    assert rebound is not None
    assert rebound.source_refs == [{"session_id": "s9", "round_id": "r9"}]
    assert repository.update_memory_source_refs("missing", []) is None


def test_touch_memory_recalled_counts_reaches(repository) -> None:  # type: ignore[no-untyped-def]
    memory = repository.add_memory_index(
        backend_memory_id="backend-1",
        user_id="user-1",
        source_refs=[{"session_id": "s1", "round_id": "r1"}],
        memory_text="事实",
    )

    assert repository.touch_memory_recalled([memory.memory_id, "missing"]) == 1
    entry = repository.get_memory_index(memory.memory_id)
    assert entry is not None
    assert entry.recall_count == 1
    assert entry.last_recalled_at is not None

    assert repository.touch_memory_recalled([memory.memory_id]) == 1
    assert repository.get_memory_index(memory.memory_id).recall_count == 2
    assert repository.touch_memory_recalled([]) == 0
    assert repository.touch_memory_recalled(["missing"]) == 0


def test_source_ref_sets_split_deleted_and_excluded(repository) -> None:  # type: ignore[no-untyped-def]
    deleted = repository.add_memory_index(
        backend_memory_id="b-deleted",
        user_id="user-1",
        memory_scope_id="session-1",
        source_refs=[{"session_id": "session-1", "round_id": "r1"}],
        memory_text="已删",
    )
    superseded = repository.add_memory_index(
        backend_memory_id="b-superseded",
        user_id="user-1",
        memory_scope_id="session-1",
        source_refs=[{"session_id": "session-1", "round_id": "r2"}],
        memory_text="被取代",
    )
    suppressed = repository.add_memory_index(
        backend_memory_id="b-suppressed",
        user_id="user-1",
        memory_scope_id="session-1",
        source_refs=[{"session_id": "session-1", "round_id": "r3"}],
        memory_text="被遗忘",
    )
    repository.add_memory_index(
        backend_memory_id="b-active",
        user_id="user-1",
        memory_scope_id="session-1",
        source_refs=[{"session_id": "session-1", "round_id": "r4"}],
        memory_text="仍有效",
    )
    repository.mark_memory_deleted(deleted.memory_id)
    repository.mark_memory_superseded(superseded.memory_id)
    repository.mark_memory_suppressed(suppressed.memory_id)

    assert repository.deleted_source_refs("user-1", "session-1") == {
        source_ref_key({"session_id": "session-1", "round_id": "r1"})
    }
    assert repository.excluded_source_refs("user-1", "session-1") == {
        source_ref_key({"session_id": "session-1", "round_id": "r1"}),
        source_ref_key({"session_id": "session-1", "round_id": "r2"}),
        source_ref_key({"session_id": "session-1", "round_id": "r3"}),
    }


def test_excluded_source_refs_for_user_spans_memory_scopes(
    repository: InMemoryMemoryRepository | SqlAlchemyMemoryRepository,
) -> None:
    """排除集按用户聚合：该 namespace 下已删除记忆的来源都要算进来。

    生产里 ins_memory 行的 memory_scope_id 就是 namespace（L3 写入与三类
    墓碑都钉死在 l3_scope_id）；聚合的意义是**跨表**（L3 行的来源要过滤
    journal 里会话 scope 的轮次），不是 ins_memory 内部跨 scope。
    """
    long_term = repository.add_memory_index(
        backend_memory_id="b-long-term",
        user_id="user-1",
        memory_scope_id="thinkback",
        source_refs=[{"session_id": "session-1", "round_id": "r1"}],
        memory_text="长期 scope 的记忆",
    )
    second_row = repository.add_memory_index(
        backend_memory_id="b-second",
        user_id="user-1",
        memory_scope_id="thinkback",
        source_refs=[{"session_id": "session-2", "round_id": "r9"}],
        memory_text="同 namespace 的另一条记忆",
    )
    other_user = repository.add_memory_index(
        backend_memory_id="b-other-user",
        user_id="user-2",
        memory_scope_id="thinkback",
        source_refs=[{"session_id": "session-3", "round_id": "r7"}],
        memory_text="别的用户的记忆",
    )
    repository.mark_memory_deleted(long_term.memory_id)
    repository.mark_memory_suppressed(second_row.memory_id)
    repository.mark_memory_deleted(other_user.memory_id)

    assert repository.excluded_source_refs_for_user("user-1", "thinkback") == {
        source_ref_key({"session_id": "session-1", "round_id": "r1"}),
        source_ref_key({"session_id": "session-2", "round_id": "r9"}),
    }


def test_excluded_source_refs_for_user_does_not_leak_across_namespaces(
    repository: InMemoryMemoryRepository | SqlAlchemyMemoryRepository,
) -> None:
    """排除集限定在本 namespace：session_id 只在 namespace 内唯一。

    同一 user 在两个 namespace 复用同一 ``(session_id, round_id)`` 时，
    A 空间删除的来源不能把 B 空间里仍活跃的同名轮次也排除掉 ——
    否则 B 的摘要会静默丢内容。
    """
    deleted_in_alpha = repository.add_memory_index(
        backend_memory_id="b-alpha-deleted",
        user_id="user-1",
        memory_scope_id="alpha",
        source_refs=[{"session_id": "shared-session", "round_id": "r1"}],
        memory_text="alpha 里被删除的记忆",
    )
    repository.add_memory_index(
        backend_memory_id="b-beta-active",
        user_id="user-1",
        memory_scope_id="beta",
        source_refs=[{"session_id": "shared-session", "round_id": "r1"}],
        memory_text="beta 里仍活跃的同名轮次来源",
    )
    repository.mark_memory_deleted(deleted_in_alpha.memory_id)

    # alpha 的排除集：自己那条被删的来源在。
    assert repository.excluded_source_refs_for_user("user-1", "alpha") == {
        source_ref_key({"session_id": "shared-session", "round_id": "r1"})
    }
    # beta 的排除集：必须是空的 —— alpha 的删除与 beta 无关。
    assert repository.excluded_source_refs_for_user("user-1", "beta") == set()


def test_upsert_summary_from_journal_excludes_memory_deleted_in_long_term_scope(
    repository: InMemoryMemoryRepository | SqlAlchemyMemoryRepository,
) -> None:
    """回归：记忆在长期 scope、轮次在会话 scope 时，已删除事实不得留在 L2 摘要。

    生产常量：L3 记忆 memory_scope_id="thinkback"，journal 轮次
    memory_scope_id=session_id。旧实现用会话 scope 去查排除集 → 永远查不到
    长期 scope 里的已删除记忆 → 被删除的原文从 L2 摘要里复活。
    """
    repository.save_round(make_append(round_id="r1", content="请记住我叫阿鹏"))
    repository.save_round(make_append(round_id="r2", content="我住在沈阳"))
    memory = repository.add_memory_index(
        backend_memory_id="backend-long-term",
        user_id="user-1",
        memory_scope_id="thinkback",
        source_refs=[{"session_id": "session-1", "round_id": "r1"}],
        memory_text="用户叫阿鹏",
    )
    repository.mark_memory_deleted(memory.memory_id)

    summary = repository.upsert_summary_from_journal("user-1", "session-1")
    assert "我住在沈阳" in summary.summary_text
    assert "请记住我叫阿鹏" not in summary.summary_text


# ---------------------------------------------------------------------------
# 后台任务（claim / CAS / stale 回收）
# ---------------------------------------------------------------------------


def test_claim_task_is_exclusive(repository) -> None:  # type: ignore[no-untyped-def]
    claimed, created = repository.claim_task(_make_task("task-1"))
    assert created is True
    assert claimed.task_id == "task-1"

    again, created_again = repository.claim_task(_make_task("task-1"))
    assert created_again is False
    assert again.task_id == "task-1"

    assert repository.get_task("task-1") is not None
    assert repository.get_task("missing") is None


def test_save_task_cas_rejects_stale_versions(repository) -> None:  # type: ignore[no-untyped-def]
    task = _make_task("task-1", status=TaskStatus.PENDING)
    created = repository.save_task(task)
    stored = repository.get_task("task-1")
    assert stored is not None
    assert stored.row_version == created.row_version

    stored.status = TaskStatus.RUNNING
    stored.retry_count = 1
    advanced = repository.save_task(stored)
    assert advanced.row_version == created.row_version + 1

    stale = repository.get_task("task-1")
    assert stale is not None
    stale.row_version = created.row_version
    stale.retry_count = 99
    with pytest.raises(TaskStaleWriteError):
        repository.save_task(stale)

    untouched = repository.get_task("task-1")
    assert untouched is not None
    assert untouched.retry_count == 1


def test_reclaim_stale_running_tasks_recycles_only_aged_running(repository, age_task) -> None:  # type: ignore[no-untyped-def]
    repository.claim_task(_make_task("orphan"))
    repository.claim_task(_make_task("fresh", status=TaskStatus.RUNNING))
    repository.save_task(_make_task("done", status=TaskStatus.COMPLETED))
    age_task("orphan", 7200)

    assert repository.reclaim_stale_running_tasks(max_age_seconds=1800.0) == ["orphan"]

    orphan = repository.get_task("orphan")
    assert orphan is not None
    assert orphan.status is TaskStatus.FAILED
    assert orphan.last_error is not None and "reclaimed" in orphan.last_error
    assert repository.get_task("fresh").status is TaskStatus.RUNNING
    assert repository.get_task("done").status is TaskStatus.COMPLETED

    assert repository.reclaim_stale_running_tasks(max_age_seconds=1800.0) == []


def test_reclaim_stale_running_task_single_target(repository, age_task) -> None:  # type: ignore[no-untyped-def]
    repository.claim_task(_make_task("orphan"))
    repository.claim_task(_make_task("fresh"))
    age_task("orphan", 7200)

    assert repository.reclaim_stale_running_task("orphan", max_age_seconds=1800.0) is True
    assert repository.reclaim_stale_running_task("orphan", max_age_seconds=1800.0) is False
    assert repository.reclaim_stale_running_task("fresh", max_age_seconds=1800.0) is False
    assert repository.reclaim_stale_running_task("missing", max_age_seconds=1800.0) is False

    orphan = repository.get_task("orphan")
    assert orphan is not None
    assert orphan.status is TaskStatus.FAILED
    assert orphan.last_error is not None and "reclaimed" in orphan.last_error


def test_list_tasks_filters_and_paginates(repository, age_task) -> None:  # type: ignore[no-untyped-def]
    repository.claim_task(_make_task("task-a", status=TaskStatus.RUNNING))
    repository.claim_task(_make_task("task-b", status=TaskStatus.PENDING))
    repository.claim_task(_make_task("task-c", status=TaskStatus.COMPLETED))
    age_task("task-a", 7200)

    running = repository.list_tasks(statuses=[TaskStatus.RUNNING.value])
    assert [task.task_id for task in running] == ["task-a"]

    aged = repository.list_tasks(older_than_seconds=3600.0)
    assert [task.task_id for task in aged] == ["task-a"]

    all_first_page = repository.list_tasks(limit=2)
    all_second_page = repository.list_tasks(limit=2, offset=2)
    assert len(all_first_page) == 2
    assert {task.task_id for task in all_first_page + all_second_page} == {
        "task-a",
        "task-b",
        "task-c",
    }
    assert repository.list_tasks(statuses=[TaskStatus.FAILED.value]) == []


def test_count_aggregates(repository) -> None:  # type: ignore[no-untyped-def]
    repository.claim_task(_make_task("task-a", status=TaskStatus.RUNNING))
    repository.claim_task(_make_task("task-b", status=TaskStatus.RUNNING))
    repository.claim_task(_make_task("task-c", status=TaskStatus.FAILED))

    repository.add_memory_index(
        backend_memory_id="b-1",
        user_id="user-1",
        source_refs=[],
        memory_text="正常",
    )
    second = repository.add_memory_index(
        backend_memory_id="b-2",
        user_id="user-1",
        source_refs=[],
        memory_text="机密",
        data_classification=DataClassification.SENSITIVE.value,
    )
    repository.mark_memory_deleted(second.memory_id)

    assert repository.count_tasks_by_status() == {
        TaskStatus.RUNNING.value: 2,
        TaskStatus.FAILED.value: 1,
    }
    assert repository.count_memories_by_status() == {
        MemoryStatus.ACTIVE.value: 1,
        MemoryStatus.DELETED.value: 1,
    }
    assert repository.count_memories_by_classification() == {
        DataClassification.NORMAL.value: 1,
        DataClassification.SENSITIVE.value: 1,
    }
    assert repository.count_memories_by_source_type() == {SourceType.CHAT_ROUND.value: 2}


def test_admin_list_memories_filters_and_paginates(repository) -> None:  # type: ignore[no-untyped-def]
    first = repository.add_memory_index(
        backend_memory_id="b-1",
        user_id="user-1",
        memory_scope_id="scope-a",
        source_refs=[],
        memory_text="第一条",
    )
    second = repository.add_memory_index(
        backend_memory_id="b-2",
        user_id="user-1",
        memory_scope_id="scope-a",
        source_refs=[],
        memory_text="第二条",
    )
    repository.add_memory_index(
        backend_memory_id="b-3",
        user_id="user-2",
        memory_scope_id="scope-b",
        source_refs=[],
        memory_text="别人家的",
    )
    repository.mark_memory_deleted(second.memory_id)

    entries, total = repository.admin_list_memories(user_id="user-1")
    assert total == 2
    assert {entry.memory_text for entry in entries} == {"第一条", "第二条"}

    entries, total = repository.admin_list_memories(user_id="user-1", statuses=["DELETED"])
    assert total == 1
    assert entries[0].memory_id == second.memory_id

    entries, total = repository.admin_list_memories(memory_scope_id="scope-b")
    assert total == 1
    assert entries[0].memory_text == "别人家的"

    page, total = repository.admin_list_memories(user_id="user-1", limit=1)
    assert total == 2
    assert len(page) == 1

    detail = repository.get_memory_index(first.memory_id)
    assert detail is not None
    assert detail.memory_text == "第一条"
    assert repository.get_memory_index("missing") is None


def test_get_rounds_by_refs_preserves_order_and_skips_missing(repository) -> None:  # type: ignore[no-untyped-def]
    repository.save_round(make_append(round_id="r1", content="一"))
    repository.save_round(make_append(round_id="r2", content="二"))

    rounds = repository.get_rounds_by_refs(
        [
            {"session_id": "session-1", "round_id": "r2"},
            {"session_id": "session-1", "round_id": "missing"},
            {"session_id": "session-1", "round_id": "r1"},
        ]
    )
    assert [entry.round_id for entry in rounds] == ["r2", "r1"]
    assert repository.get_rounds_by_refs([]) == []


# ---------------------------------------------------------------------------
# 管理审计
# ---------------------------------------------------------------------------


def test_admin_audit_round_trip_orders_desc(repository) -> None:  # type: ignore[no-untyped-def]
    earlier = datetime(2026, 5, 4, 10, 0, 0, tzinfo=UTC)
    later = datetime(2026, 5, 4, 11, 0, 0, tzinfo=UTC)
    repository.save_admin_audit(
        AdminAuditEntry(
            audit_id="audit-1",
            created_at=earlier,
            operator="admin",
            action="delete_memory",
            target="memory-1",
            detail={"reason": "test"},
        )
    )
    repository.save_admin_audit(
        AdminAuditEntry(
            audit_id="audit-2",
            created_at=later,
            operator="ops",
            action="rebuild_l2",
            target="session-1",
        )
    )

    entries = repository.list_admin_audit()
    assert [entry.audit_id for entry in entries] == ["audit-2", "audit-1"]
    assert [entry.audit_id for entry in repository.list_admin_audit(action="delete_memory")] == [
        "audit-1"
    ]
    assert [entry.audit_id for entry in repository.list_admin_audit(operator="ops")] == ["audit-2"]
    assert [entry.audit_id for entry in repository.list_admin_audit(limit=1, offset=1)] == [
        "audit-1"
    ]
    assert repository.list_admin_audit(action="nope") == []


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="需要 POSIX tzset 才能切换进程时区")
def test_admin_audit_generates_an_aware_utc_timestamp(
    repository,  # type: ignore[no-untyped-def]
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """调用方不传 ``created_at`` ⇒ 仓储自己生成，且链上用的是 UTC 规范串。

    naive 时间会被当成本地时间解释 —— 那会让散列与库里的值对不上，
    核验器误报「被篡改」。两个实现（SQL / 内存）都必须满足，所以这条
    契约对两个实现跑同一组断言。

    断言落在**链上的散列**而不是读回的 datetime：读回值在 SQLite 后端
    本来就是 naive（本文件头部记为「已知无害差异」），而散列是正确性
    所在 —— 它必须是「时间戳归一到 UTC 后」的规范串。

    进程时区被换成一个非 UTC 偏移：在 UTC 机器上「按 UTC 解释」与
    「按本地时区解释」输出相同，错误实现就杀不掉（``audit_chain``
    那边有三个这样的存活体）。换掉时区，这两者才区分得开。
    """
    original_tz = os.environ.get("TZ")
    monkeypatch.setenv("TZ", "Asia/Shanghai")
    time.tzset()
    try:
        repository.save_admin_audit(
            AdminAuditEntry(
                audit_id="audit-generated-timestamp",
                operator="admin",
                action="delete_memory",
                target="memory-1",
            )
        )

        chain = repository.list_admin_audit_chain()
        assert len(chain) == 1
        created_at = chain[0].created_at
        assert created_at.endswith("Z"), "链上的时间戳必须是 UTC（Z 结尾）"
        assert (
            compute_entry_hash(
                audit_id=chain[0].audit_id,
                created_at=created_at,
                operator=chain[0].operator,
                action=chain[0].action,
                target=chain[0].target,
                detail=chain[0].detail,
                prev_hash=chain[0].prev_hash,
            )
            == chain[0].entry_hash
        ), "散列必须与链上记录一致（时间戳参与散列）"
    finally:
        # tzset 改的是**进程全局**的时区 ⇒ 必须还原，否则后面的用例
        # 在别的时区下跑（顺序不同 ⇒ 结果不同 ⇒ 偶发红）。
        if original_tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = original_tz
        time.tzset()


# ---------------------------------------------------------------------------
# erase 语义：物理删除（两条后端行为必须一致）
# ---------------------------------------------------------------------------


def test_delete_memory_rows_removes_rows_physically(repository) -> None:  # type: ignore[no-untyped-def]
    first = repository.add_memory_index(
        backend_memory_id="b-erase-1",
        user_id="user-1",
        memory_scope_id="thinkback",
        source_refs=[],
        memory_text="User is vegetarian",
    )
    second = repository.add_memory_index(
        backend_memory_id="b-erase-2",
        user_id="user-1",
        memory_scope_id="thinkback",
        source_refs=[],
        memory_text="User lives in Shanghai",
    )

    deleted = repository.delete_memory_rows([first.memory_id])

    assert deleted == 1
    assert repository.get_memory_index(first.memory_id) is None
    assert repository.get_memory_index(second.memory_id) is not None


def test_delete_rounds_removes_only_requested_rounds(repository) -> None:  # type: ignore[no-untyped-def]
    repository.save_round(make_append(round_id="r-keep"))
    repository.save_round(make_append(round_id="r-drop"))

    deleted = repository.delete_rounds("user-1", "session-1", round_ids=["r-drop"])

    assert deleted == 1
    assert repository.get_round("r-keep") is not None
    assert repository.get_round("r-drop") is None


def test_clear_summary_empties_text(repository) -> None:  # type: ignore[no-untyped-def]
    repository.upsert_summary_from_rounds(
        "user-1", "session-1", repository.list_rounds("user-1", "session-1")
    )

    repository.clear_summary("user-1", "session-1")

    summary = repository.get_summary("user-1", "session-1")
    assert summary is not None
    assert summary.summary_text == ""


def test_clear_summary_marks_dirty_and_bumps_row_version(repository) -> None:  # type: ignore[no-untyped-def]
    """擦除用的 clear_summary 必须置 DIRTY 并递增版本。

    在飞的 L2 刷新带着旧版本号写回：版本不变则乐观锁通过，已擦除的摘要
    会回到 ACTIVE。
    """
    repository.upsert_summary_from_rounds(
        "user-1", "session-1", [], summary_text="旧摘要", summary_kind="llm"
    )
    before = repository.get_summary("user-1", "session-1")
    assert before is not None
    # in-memory 仓储返回同一实例，版本号必须先取成 int 再比较。
    version_before = before.row_version

    repository.clear_summary("user-1", "session-1")

    after = repository.get_summary("user-1", "session-1")
    assert after is not None
    assert after.summary_state is SummaryState.DIRTY
    assert after.row_version > version_before


def test_list_expired_memories_includes_the_exact_boundary(repository) -> None:  # type: ignore[no-untyped-def]
    """恰好到期于 ``before`` 的记忆必须被列出：比较是 ``<=``。

    保留期作业靠这个列表决定清理谁。同一口径散在三处 —— 仓储的
    ``list_expired_memories``（内存 / SQL）与服务层的 ``is_purgeable``
    —— 任一处把 ``<=`` 写成 ``<``，恰好卡在宽限边界上的记忆就永远不被清理，
    而既有用例全都不落在边界上（只有 3 天与 8 天两个样本）。
    """
    boundary = datetime(2026, 1, 1, tzinfo=UTC)

    def _add(backend_memory_id: str, expires_at: datetime | None) -> None:
        repository.add_memory_index(
            backend_memory_id=backend_memory_id,
            user_id="user-1",
            memory_scope_id="thinkback",
            source_refs=[{"session_id": "session-1", "round_id": "r-1"}],
            memory_text=f"记忆 {backend_memory_id}",
            expires_at=expires_at,
        )

    _add("exact-boundary", boundary)
    _add("after-boundary", boundary + timedelta(seconds=1))
    _add("never-expires", None)

    listed = repository.list_expired_memories(before=boundary, limit=100)
    ids = {entry.backend_memory_id for entry in listed}

    assert "exact-boundary" in ids, "恰好到期的记忆没被列出：边界比较不是闭区间"
    assert "after-boundary" not in ids
    assert "never-expires" not in ids, "永不过期的记忆不该出现在待清理列表里"


def test_an_empty_tenant_filter_is_not_treated_as_absent(repository) -> None:  # type: ignore[no-untyped-def]
    """``user_id=""`` 是「传了一个空租户」，不是「没传」。

    按真值判（``if user_id:``）会把整个租户过滤丢掉，查询返回**全部租户**
    的记忆 —— 少一道隔离。两个实现必须同一口径，且口径是「按 None 判」。
    """
    before = datetime(2026, 1, 1, tzinfo=UTC)
    for suffix in ("a", "b"):
        repository.add_memory_index(
            backend_memory_id=f"b-{suffix}",
            user_id=f"tenant-{suffix}",
            memory_scope_id="thinkback",
            source_refs=[{"session_id": "session-1", "round_id": "r-1"}],
            memory_text=f"记忆 {suffix}",
            expires_at=before - timedelta(days=1),
        )

    listed = repository.list_expired_memories(before=before, limit=10, user_id="")

    assert listed == [], "空 user_id 不能被当成「不过滤」"


def test_list_expired_memories_respects_the_limit(repository) -> None:  # type: ignore[no-untyped-def]
    """limit 必须真的限制条数：保留期作业按批清理，批大小是硬约束。"""
    before = datetime(2026, 1, 1, tzinfo=UTC)
    for index in range(5):
        repository.add_memory_index(
            backend_memory_id=f"expired-{index}",
            user_id="user-1",
            memory_scope_id="thinkback",
            source_refs=[{"session_id": "session-1", "round_id": "r-1"}],
            memory_text=f"记忆 {index}",
            expires_at=before - timedelta(days=1),
        )

    listed = repository.list_expired_memories(before=before, limit=2)

    assert len(listed) == 2


# ── list_memories_for_backfill（ADR-0033 §3）───────────────────────────


def _add_memory(
    repository,  # type: ignore[no-untyped-def]
    *,
    memory_id: str,
    user_id: str = "user-1",
    memory_scope_id: str = "thinkback",
    metadata: dict[str, object] | None = None,
) -> None:
    repository.add_memory_index(
        backend_memory_id=f"b-{memory_id}",
        user_id=user_id,
        memory_scope_id=memory_scope_id,
        source_refs=[{"session_id": "session-1", "round_id": "r-1"}],
        memory_text=f"记忆 {memory_id}",
        metadata=metadata,
    )


def test_list_memories_for_backfill_lists_only_the_untagged_ones(repository) -> None:  # type: ignore[no-untyped-def]
    """只列**没有**受众标签的行。

    已带标签的是调用方的真实意图 —— 回填成 private 会把 public 降级，
    那是权限收紧，不是迁移。
    """
    _add_memory(repository, memory_id="m-plain")
    _add_memory(repository, memory_id="m-tagged", metadata={"acl_audience": "public"})

    listed = repository.list_memories_for_backfill()

    assert [entry.backend_memory_id for entry in listed] == ["b-m-plain"]


def test_list_memories_for_backfill_treats_an_empty_audience_as_untagged(repository) -> None:  # type: ignore[no-untyped-def]
    """标签值为空串 = 没打标 —— 与「键不存在」同档。

    空串是「谁都看不到」（fail-closed 的空受众），存量数据里可能是上一轮
    迁移留下的。漏掉它就等于漏回填一批永远不可见的记忆。
    """
    _add_memory(repository, memory_id="m-empty", metadata={"acl_audience": ""})

    listed = repository.list_memories_for_backfill()

    assert [entry.backend_memory_id for entry in listed] == ["b-m-empty"]


def test_list_memories_for_backfill_covers_deleted_rows_too(repository) -> None:  # type: ignore[no-untyped-def]
    """范围与迁移 ``20261228_0033`` 一致：**不限状态**。

    迁移给的是全部存量数据（含 DELETED / SUPERSEDED）。这里如果只列
    ACTIVE，就会出现「迁移已经补过了、脚本还说有 N 条待补」这种对不上的
    状态 —— 运维没法判断到底补没补完。

    已删除的行不在召回路径上，补标签对可见性没收益；但它们的原文仍占着
    引擎侧，且标签补齐后元数据是自洽的。
    """
    memory = repository.add_memory_index(
        backend_memory_id="b-m-deleted",
        user_id="user-1",
        memory_scope_id="thinkback",
        source_refs=[{"session_id": "session-1", "round_id": "r-1"}],
        memory_text="已删除的记忆",
    )
    repository.mark_memory_deleted(memory.memory_id)

    listed = repository.list_memories_for_backfill()

    assert [entry.backend_memory_id for entry in listed] == ["b-m-deleted"]


def test_list_memories_for_backfill_respects_the_scope_filter(repository) -> None:  # type: ignore[no-untyped-def]
    """命名空间过滤要真的过滤 —— 回填脚本按批跑，不能跨命名空间。"""
    _add_memory(repository, memory_id="m-a", memory_scope_id="thinkback")
    _add_memory(repository, memory_id="m-b", memory_scope_id="acme")

    listed = repository.list_memories_for_backfill(memory_scope_id="acme")

    assert [entry.backend_memory_id for entry in listed] == ["b-m-b"]


def test_list_memories_for_backfill_treats_an_empty_tenant_as_a_tenant(repository) -> None:  # type: ignore[no-untyped-def]
    """``user_id=""`` 是「传了一个空租户」，不是「没传」。

    按真值判会把租户过滤整个丢掉，返回**全部租户**的记忆 —— 少一道隔离。
    """
    _add_memory(repository, memory_id="m-a", user_id="tenant-a")
    _add_memory(repository, memory_id="m-b", user_id="tenant-b")

    listed = repository.list_memories_for_backfill(user_id="")

    assert listed == [], "空 user_id 不能被当成「不过滤」"


def test_list_memories_for_backfill_respects_the_limit(repository) -> None:  # type: ignore[no-untyped-def]
    """limit 是硬约束 —— 回填按批跑，批大小决定单次事务的大小。"""
    for index in range(5):
        _add_memory(repository, memory_id=f"m-{index}")

    listed = repository.list_memories_for_backfill(limit=2)

    assert len(listed) == 2
