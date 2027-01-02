"""PostgreSQL 仓储实现（生产）。

异步 SQLAlchemy (asyncpg) 持久化 L1 流水 / L2 摘要 / L3 业务索引 / 任务；
对外保持同步接口：内部用独立事件循环线程桥接 ``run_coroutine_threadsafe``。
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event, Thread
from typing import Any, TypeVar
from uuid import uuid4

from loguru import logger
from sqlalchemy import and_, delete, func, literal, not_, or_, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from thinkback.domain.admission import (
    ACL_AUDIENCE_KEY,
    is_redact_marked,
    narrowest_audience,
)
from thinkback.domain.audit_anchor import append_anchor
from thinkback.domain.audit_chain import (
    GENESIS_PREV_HASH,
    compute_entry_hash,
    format_timestamp,
)
from thinkback.domain.entities import (
    AdminAuditChainEntry,
    AdminAuditEntry,
    AdminAuditView,
    JournalEntry,
    MemoryEntityEdge,
    MemoryIndexEntry,
    RecallInputs,
    SummaryEntry,
    TaskEntry,
    memory_is_processing_stopped,
    memory_is_quarantined,
)
from thinkback.domain.enums import (
    DataClassification,
    MemoryStatus,
    OperationType,
    SourceType,
    SummaryState,
    TaskStatus,
)
from thinkback.domain.errors import TaskStaleWriteError
from thinkback.domain.keys import (
    DEFAULT_NAMESPACE,
    request_fingerprint,
    source_ref_key,
)
from thinkback.domain.summarization import summarize_rounds
from thinkback.infra.database.engine import SessionLocal
from thinkback.infra.database.models import (
    AdminAuditRecord,
    CurrentSummaryRecord,
    MemoryEntityEdgeRecord,
    MemoryRecord,
    MemoryTaskRecord,
    SummaryRoundJournalRecord,
)
from thinkback.memory.repositories._l1_cache import L1_CACHE_LIMIT, L1CacheMixin
from thinkback.memory.schemas import AppendMemoryRequest

T = TypeVar("T")

#: 审计链推进用的 PG advisory lock 键。
#:
#: 固定常量，整个部署共用一把 —— 审计写入是低频操作（治理台操作 + 保留期
#: 作业），串行化的代价可接受；而按 namespace 分锁会让核验器无法校验
#: 一条跨 namespace 的完整链。
_AUDIT_CHAIN_LOCK_KEY = 0x7B1AB_C0DE_2026_12_31 & 0x7FFFFFFFFFFFFFFF


class SqlAlchemyMemoryRepository(L1CacheMixin):
    # 单次数据库操作的最大等待秒数。没有超时的话，数据库卡顿会把调用方的
    # API worker 线程永久阻塞在 future.result() 上，逐步耗尽读写线程池，
    # 即使数据库恢复也只能持续返回 503。
    OPERATION_TIMEOUT_SECONDS = 30.0

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession] = SessionLocal,
        *,
        operation_timeout_seconds: float | None = None,
        l1_cache_enabled: bool = True,
        audit_anchor_path: str = "",
        audit_anchor_secret: bytes = b"",
    ) -> None:
        if operation_timeout_seconds is not None and operation_timeout_seconds <= 0:
            raise ValueError("operation_timeout_seconds must be > 0")
        self.session_factory = session_factory
        # 关掉后 L1 走读穿透（每次回源 PG）。多副本部署必须关。
        self.l1_cache_enabled = l1_cache_enabled
        # 审计链的库外锚（ADR-0036）。两者都空 = 不锚定 —— 链仍能查单条
        # 篡改，但核验器会报「无锚 ⇒ unverifiable」。
        self.audit_anchor_path = audit_anchor_path
        self.audit_anchor_secret = audit_anchor_secret
        self.operation_timeout_seconds = (
            operation_timeout_seconds
            if operation_timeout_seconds is not None
            else self.OPERATION_TIMEOUT_SECONDS
        )
        self.l1_cache: dict[str, list[JournalEntry]] = {}
        # close() 一经调用即置位：_run 据此 fail-fast，覆盖 join 超时窗口
        # （loop 已 stop 未 close、worker 线程仍 alive 的竞态）。
        self._closed = False
        # N-5: 给 L1CacheMixin 注入锁，串行化 update_l1/clear_l1/get_l1。
        self.init_l1_lock()
        self._loop = asyncio.new_event_loop()
        self._loop_started = Event()
        self._loop_thread = Thread(
            target=self._run_loop,
            name="thinkback-sqlalchemy-repository",
            daemon=True,
        )
        self._loop_thread.start()
        self._loop_started.wait(timeout=5)
        logger.bind(
            timeout_seconds=self.operation_timeout_seconds,
            thread_name=self._loop_thread.name,
        ).info("sqlalchemy repository initialized")

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop_started.set()
        self._loop.run_forever()

    def close(self, timeout: float = 5.0) -> None:
        """Defensively shut down the worker thread and its event loop.

        ``daemon=True`` already keeps the process from hanging on interpreter
        shutdown, but in-flight ``run_coroutine_threadsafe`` tasks would be
        discarded and their database sessions left unclosed. SIGTERM-driven
        shutdown paths (``FastAPI`` lifespan, scripts) should call this so the
        event loop stops cleanly and the worker thread can join before exit.

        Idempotent: re-invoking after a previous close is a no-op (loop already
        stopped, thread already exited).
        """
        self._closed = True
        if not self._loop_thread.is_alive():
            logger.debug("sqlalchemy repository close skipped: worker thread already exited")
            return
        try:
            self._loop.call_soon_threadsafe(self._loop.stop)
        except RuntimeError:
            # Loop already closed (e.g. close() called twice in quick
            # succession). Treat as a no-op rather than a hard failure.
            logger.debug("sqlalchemy repository close skipped: loop already closed")
            return
        self._loop_thread.join(timeout=timeout)
        if self._loop_thread.is_alive():
            # Last-resort: still alive, leave daemon flag to clean up on exit.
            # We do NOT call _loop.close() here to avoid races with in-flight
            # operations that the caller is responsible for draining.
            logger.bind(timeout_seconds=timeout).warning(
                "sqlalchemy repository worker thread join timed out"
            )
            return
        # Worker has joined. Close the loop so any lingering resources (e.g.
        # selectors) are released. Wrap in suppress because a loop that has
        # already been closed raises RuntimeError.
        with suppress(RuntimeError):
            self._loop.close()
        logger.bind(timeout_seconds=timeout).info("sqlalchemy repository closed")

    def _run(self, awaitable: Coroutine[Any, Any, T]) -> T:
        # Wrap the coroutine to capture the inner asyncio.Task so we can
        # reliably cancel it on timeout. concurrent.futures.Future.cancel()
        # does not cancel RUNNING futures, which would leave the database
        # session held until the slow query finishes.
        inner_task: list[asyncio.Task[Any] | None] = [None]

        async def _wrapped() -> T:
            inner_task[0] = asyncio.current_task()
            return await awaitable

        def _reject() -> RuntimeError:
            # 拒绝路径必须显式关闭协程：它们从未被事件循环消费，否则
            # GC 时触发 "coroutine was never awaited"（2026-09 生产排查
            # 在关机竞态的 L3 straggler save_task 路径上复现过）。
            wrapped.close()
            awaitable.close()
            return RuntimeError("memory repository event loop is closed")

        wrapped = _wrapped()
        # 快速失败：仓储已关闭（关机顺序中 L3 executor 的残留任务可能晚于
        # repository.close 到达）时，run_coroutine_threadsafe 永不解析，
        # 调用线程会白等满 operation_timeout 秒才报一个误导性的超时。
        # ``_closed`` 覆盖 close() 的 join 超时窗口（loop 已 stop 未 close、
        # worker 线程仍 alive）：该窗口下 is_closed/is_alive 检查都会放行，
        # 提交到已停止的 loop 只会白等满超时。
        if self._closed or self._loop.is_closed() or not self._loop_thread.is_alive():
            raise _reject()
        try:
            future = asyncio.run_coroutine_threadsafe(wrapped, self._loop)
        except RuntimeError:
            # 竞态：守卫检查通过后、提交前 loop 被关闭 —— 协程未被消费。
            raise _reject() from None
        try:
            return future.result(timeout=self.operation_timeout_seconds)
        except TimeoutError:
            if future.done():
                # 协程自身抛出了 TimeoutError（如 asyncpg 命令超时），
                # 不是等待超时，按原始异常向上传播。
                raise
            # 取消事件循环里的协程，释放其占用的数据库连接，避免连接泄漏。
            task = inner_task[0]
            logger.bind(
                timeout_seconds=self.operation_timeout_seconds,
                has_inner_task=task is not None,
            ).warning("sqlalchemy repository operation timed out")
            if task is not None:
                # 事件循环已停止时 call_soon_threadsafe 会抛 RuntimeError，
                # 此时无法取消，安全忽略。
                with suppress(RuntimeError):
                    self._loop.call_soon_threadsafe(task.cancel)
            else:
                future.cancel()
            raise RuntimeError(
                f"memory repository operation timed out after {self.operation_timeout_seconds:g}s"
            ) from None

    def get_round(self, round_id: str) -> JournalEntry | None:
        return self._run(self._get_round(round_id))

    def get_l1(
        self,
        user_id: str,
        memory_scope_id: str,
        session_id: str,
        *,
        namespace: str = DEFAULT_NAMESPACE,
    ) -> list[JournalEntry]:
        """L1 读取：进程缓存优先，缓存缺失时回源 PG journal 派生。

        短期记忆的持久层是 PostgreSQL；进程内 L1 缓存只是单 Pod 读加速。
        多副本（或进程重启）下，append 落在其他 Pod 会让本 Pod 缓存为空 ——
        此时必须从 journal（round_state=active 的最近 N 轮）派生，否则
        recall 的 L1 会随机丢失最近轮次。
        """
        cached = super().get_l1(user_id, memory_scope_id, session_id, namespace=namespace)
        if cached:
            return cached
        rounds = self.list_rounds(
            user_id,
            memory_scope_id,
            session_id,
            limit=L1_CACHE_LIMIT,
            descending=True,
            namespace=namespace,
        )
        rounds.reverse()
        return self._l1_complete_read_through(
            rounds, user_id, memory_scope_id, session_id, namespace=namespace
        )

    def recall_inputs(
        self,
        *,
        user_id: str,
        session_scope_id: str,
        session_id: str,
        l3_scope_id: str,
    ) -> RecallInputs:
        """四处数据并发取回：PG 侧并行执行，墙钟时间取各处的最大值。

        串行取时每处都是一次完整往返，PG 一卡就串起来（实测 2026-11-03：
        争用下每次往返 75-250ms，四处串起来 2.5s，而引擎调用只要 327ms）。
        """
        return self._run(
            self._recall_inputs(
                user_id=user_id,
                session_scope_id=session_scope_id,
                session_id=session_id,
                l3_scope_id=l3_scope_id,
            )
        )

    async def _recall_inputs(
        self,
        *,
        user_id: str,
        session_scope_id: str,
        session_id: str,
        l3_scope_id: str,
    ) -> RecallInputs:
        excluded, l1, summary, active = await asyncio.gather(
            self._excluded_source_refs_for_user(user_id, l3_scope_id),
            self._read_l1(user_id, session_scope_id, session_id, namespace=l3_scope_id),
            self._get_summary(user_id, session_scope_id, namespace=l3_scope_id),
            self._active_memories(user_id, l3_scope_id),
        )
        return RecallInputs(
            excluded_refs=excluded,
            l1_entries=l1,
            summary=summary,
            active_memories=active,
        )

    async def _read_l1(
        self,
        user_id: str,
        memory_scope_id: str,
        session_id: str,
        *,
        namespace: str,
    ) -> list[JournalEntry]:
        """L1 读取的异步版（语义与 :meth:`get_l1` 相同，供并发取回用）。"""

        cached = super().get_l1(user_id, memory_scope_id, session_id, namespace=namespace)
        if cached:
            return cached
        rounds = await self._list_rounds(
            user_id,
            memory_scope_id,
            session_id,
            limit=L1_CACHE_LIMIT,
            descending=True,
            namespace=namespace,
        )
        rounds.reverse()
        return self._l1_complete_read_through(
            rounds, user_id, memory_scope_id, session_id, namespace=namespace
        )

    async def _get_round(self, round_id: str) -> JournalEntry | None:
        async with self.session_factory() as session:
            record = await session.scalar(
                select(SummaryRoundJournalRecord).where(
                    SummaryRoundJournalRecord.round_id == round_id
                )
            )
            return self._journal_from_record(record) if record else None

    def save_round(
        self, request: AppendMemoryRequest, *, request_metadata: dict[str, Any] | None = None
    ) -> JournalEntry:
        return self._run(self._save_round(request, request_metadata=request_metadata))

    @staticmethod
    def _journal_entry_from_append_request(
        request: AppendMemoryRequest,
        request_metadata: dict[str, Any] | None = None,
    ) -> JournalEntry:
        messages = [
            {
                "message_id": message.message_id,
                "role": message.role.value,
                "content": message.content,
                "timestamp": message.timestamp.isoformat(),
            }
            for message in request.messages
        ]
        return JournalEntry(
            journal_id=f"journal-{uuid4()}",
            user_id=request.user_id,
            # L1 的隔离维度是 (user, namespace, session)：namespace 存在
            # journal.namespace 列，作用域键仍是会话维度。
            memory_scope_id=request.session_id,
            session_id=request.session_id,
            round_id=request.round_id,
            round_index=request.round_index,
            messages=messages,
            source_timestamp=request.source_timestamp,
            round_fingerprint=request_fingerprint(request),
            namespace=request.namespace,
            request_metadata=dict(request_metadata or {}),
        )

    @staticmethod
    def _journal_record_from_entry(entry: JournalEntry) -> SummaryRoundJournalRecord:
        return SummaryRoundJournalRecord(
            journal_id=entry.journal_id,
            user_id=entry.user_id,
            memory_scope_id=entry.memory_scope_id,
            session_id=entry.session_id,
            round_id=entry.round_id,
            round_index=entry.round_index,
            round_fingerprint=entry.round_fingerprint,
            messages=entry.messages,
            source_timestamp=entry.source_timestamp,
            round_state=entry.round_state,
            namespace=entry.namespace,
            request_metadata=dict(entry.request_metadata or {}),
        )

    async def _save_round(
        self, request: AppendMemoryRequest, *, request_metadata: dict[str, Any] | None = None
    ) -> JournalEntry:
        entry = self._journal_entry_from_append_request(request, request_metadata)
        async with self.session_factory() as session:
            existing = await session.scalar(
                select(SummaryRoundJournalRecord).where(
                    SummaryRoundJournalRecord.round_id == request.round_id
                )
            )
            if existing:
                return self._journal_from_record(existing)
            session.add(self._journal_record_from_entry(entry))
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                concurrent = await session.scalar(
                    select(SummaryRoundJournalRecord).where(
                        SummaryRoundJournalRecord.round_id == request.round_id
                    )
                )
                if concurrent:
                    # 先写胜出：并发插入撞了 round_id 唯一约束时，返回已存的那轮，
                    # 与顺序写入（上面的 ``if existing: return``）和内存实现同语义。
                    #
                    # 指纹不同说明调用方把同一个 event_id 用在了两件事上 —— 那是
                    # 业务冲突，交给服务层判成 409。让裸 IntegrityError 冒到 API
                    # 层会变成 500：调用方按 5xx 重试，重试多少次都是 500。
                    # （本文件 :1377 记的就是这件事：_claim_task 已按同口径
                    # 回读并发行，_save_round 这里原先只处理了指纹相同的情形。）
                    return self._journal_from_record(concurrent)
                # 真的没有那一轮：不是 round_id 撞车，是别的完整性约束 violated，
                # 原样上抛。
                raise
        return entry

    def upsert_summary_from_journal(
        self, user_id: str, memory_scope_id: str, *, namespace: str = DEFAULT_NAMESPACE
    ) -> SummaryEntry:
        # 排除集按**用户**聚合（不按 scope）：L3 记忆在长期 scope，
        # 轮次在会话 scope；按 scope 过滤会漏掉已删除事实 → 摘要把原文复活。
        # 聚合范围限定在本 namespace（session_id 只在 namespace 内唯一）。
        excluded_refs = self.excluded_source_refs_for_user(user_id, namespace)
        rounds = [
            entry
            for entry in self.list_rounds(user_id, memory_scope_id, namespace=namespace)
            if (entry.session_id, entry.round_id) not in excluded_refs
        ]
        return self.upsert_summary_from_rounds(
            user_id, memory_scope_id, rounds, namespace=namespace
        )

    def upsert_summary_from_rounds(
        self,
        user_id: str,
        memory_scope_id: str,
        rounds: list[JournalEntry],
        *,
        summary_text: str | None = None,
        summary_kind: str = "concat",
        structured_sections: dict[str, str] | None = None,
        preserve_llm: bool = False,
        expected_row_version: int | None = None,
        namespace: str = DEFAULT_NAMESPACE,
        acl_audience: str = "",
    ) -> SummaryEntry:
        composed_text, latest = summarize_rounds(rounds)
        # 摘要是聚合产物：受众取所聚合各轮的交集（ADR-0022 §4）。
        acl_audience = narrowest_audience(
            str(round.request_metadata.get(ACL_AUDIENCE_KEY) or "") for round in rounds
        )
        # 「可见但明细受限」（ADR-0023 answer_redacted）也是聚合的：
        # 任意一轮打了 redact 标记 ⇒ 整份摘要算 redact。
        acl_redact = any(is_redact_marked(round.request_metadata or {}) for round in rounds)
        return self._run(
            self._upsert_summary(
                user_id=user_id,
                memory_scope_id=memory_scope_id,
                summary_text=summary_text if summary_text is not None else composed_text,
                latest=latest,
                summary_kind=summary_kind,
                structured_sections=structured_sections,
                preserve_llm=preserve_llm,
                expected_row_version=expected_row_version,
                namespace=namespace,
                acl_audience=acl_audience,
                acl_redact=acl_redact,
            )
        )

    async def _upsert_summary(
        self,
        *,
        user_id: str,
        memory_scope_id: str,
        summary_text: str,
        latest: JournalEntry | None,
        summary_kind: str = "concat",
        structured_sections: dict[str, str] | None = None,
        preserve_llm: bool = False,
        expected_row_version: int | None = None,
        namespace: str = DEFAULT_NAMESPACE,
        acl_audience: str = "",
        acl_redact: bool = False,
    ) -> SummaryEntry:
        async with self.session_factory() as session:
            # 单条条件 UPDATE —— 判据与写在一起，不给并发留窗口。
            # 原先是「SELECT 判 summary_kind → 再写」两步：后台 LLM 刷新
            # （l2_refresh.py:148）与每次 append 的同步拼接写天然重叠，
            # 拼接写读到 kind='concat' 时保护通过、随后提交，把刚写好的
            # LLM 摘要覆盖成拼接兜底 —— 而行上仍标着 kind='llm'，
            # _previous_llm_summary 会把这段拼接文本当「上一版 LLM 摘要」
            # 喂进下一轮刷新，污染自我强化。
            guard = not (preserve_llm and summary_kind == "concat")  # True = 允许覆盖
            stmt = (
                update(CurrentSummaryRecord)
                .where(
                    and_(
                        CurrentSummaryRecord.user_id == user_id,
                        CurrentSummaryRecord.namespace == namespace,
                        CurrentSummaryRecord.memory_scope_id == memory_scope_id,
                    )
                )
                .where(
                    or_(
                        not_(CurrentSummaryRecord.summary_kind == "llm"),
                        literal(summary_kind) != "concat",
                        literal(guard),
                    )
                )
            )
            if expected_row_version is not None:
                # 乐观锁：删除、状态变更都会让 row_version +1，
                # 于是基于旧快照的在飞刷新写不进来（不会把 DIRTY 改回 ACTIVE）。
                stmt = stmt.where(CurrentSummaryRecord.row_version == expected_row_version)
            result = await session.execute(
                stmt.values(
                    summary_text=summary_text,
                    summary_cursor_round=latest.round_id if latest else None,
                    latest_source_round_id=latest.round_id if latest else None,
                    latest_source_timestamp=latest.source_timestamp if latest else None,
                    summary_state=SummaryState.ACTIVE.value,
                    summary_kind=summary_kind,
                    structured_sections=(
                        dict(structured_sections) if structured_sections is not None else {}
                    ),
                    acl_audience=acl_audience,
                    acl_redact=acl_redact,
                    row_version=CurrentSummaryRecord.row_version + 1,
                )
            )
            if int(getattr(result, "rowcount", 0) or 0) == 0:
                # 两种可能：行不存在（要 INSERT），或保护生效（不覆盖 LLM 摘要），
                # 或版本不匹配（调用方的快照过期）。
                record = await session.scalar(
                    select(CurrentSummaryRecord).where(
                        and_(
                            CurrentSummaryRecord.user_id == user_id,
                            CurrentSummaryRecord.namespace == namespace,
                            CurrentSummaryRecord.memory_scope_id == memory_scope_id,
                        )
                    )
                )
                if record is not None:
                    # 保护生效：返回现有摘要，不覆盖。
                    return self._summary_from_record(record)
                record = CurrentSummaryRecord(
                    summary_id=f"summary-{uuid4()}",
                    user_id=user_id,
                    memory_scope_id=memory_scope_id,
                    namespace=namespace,
                    summary_text="",
                    summary_cursor_round=None,
                    latest_source_round_id=None,
                    latest_source_timestamp=None,
                    summary_state=SummaryState.ACTIVE.value,
                    structured_sections=dict(structured_sections) if structured_sections else {},
                    acl_audience=acl_audience,
                    acl_redact=acl_redact,
                    row_version=0,
                )
                session.add(record)
                record.summary_text = summary_text
                record.summary_cursor_round = latest.round_id if latest else None
                record.latest_source_round_id = latest.round_id if latest else None
                record.latest_source_timestamp = latest.source_timestamp if latest else None
                record.summary_state = SummaryState.ACTIVE.value
                record.summary_kind = summary_kind
                try:
                    await session.commit()
                except IntegrityError:
                    # 并发首次写入：新 scope 上两个写入者都看到「行不存在」并各自
                    # INSERT，输的一方拿到裸 IntegrityError → 500。
                    # 回读并发行，让调用方拿到对方的摘要（本方的写入放弃，
                    # 下一次去抖会再补）。
                    await session.rollback()
                    existing = await session.scalar(
                        select(CurrentSummaryRecord).where(
                            and_(
                                CurrentSummaryRecord.user_id == user_id,
                                CurrentSummaryRecord.namespace == namespace,
                                CurrentSummaryRecord.memory_scope_id == memory_scope_id,
                            )
                        )
                    )
                    if existing is None:
                        raise
                    return self._summary_from_record(existing)
                await session.refresh(record)
                return self._summary_from_record(record)
            await session.commit()
            record = await session.scalar(
                select(CurrentSummaryRecord).where(
                    and_(
                        CurrentSummaryRecord.user_id == user_id,
                        CurrentSummaryRecord.namespace == namespace,
                        CurrentSummaryRecord.memory_scope_id == memory_scope_id,
                    )
                )
            )
            if record is None:
                raise RuntimeError(f"summary vanished after upsert: {user_id}/{memory_scope_id}")
            await session.refresh(record)
            return self._summary_from_record(record)

    def get_summary(
        self, user_id: str, memory_scope_id: str, *, namespace: str = DEFAULT_NAMESPACE
    ) -> SummaryEntry | None:
        return self._run(self._get_summary(user_id, memory_scope_id, namespace))

    async def _get_summary(
        self, user_id: str, memory_scope_id: str, namespace: str
    ) -> SummaryEntry | None:
        async with self.session_factory() as session:
            record = await session.scalar(
                select(CurrentSummaryRecord).where(
                    and_(
                        CurrentSummaryRecord.user_id == user_id,
                        CurrentSummaryRecord.namespace == namespace,
                        CurrentSummaryRecord.memory_scope_id == memory_scope_id,
                    )
                )
            )
            return self._summary_from_record(record) if record else None

    def mark_summary(
        self,
        user_id: str,
        memory_scope_id: str,
        state: SummaryState,
        *,
        namespace: str = DEFAULT_NAMESPACE,
    ) -> None:
        self._run(self._mark_summary(user_id, memory_scope_id, state, namespace))

    async def _mark_summary(
        self, user_id: str, memory_scope_id: str, state: SummaryState, namespace: str
    ) -> None:
        async with self.session_factory() as session:
            record = await session.scalar(
                select(CurrentSummaryRecord).where(
                    and_(
                        CurrentSummaryRecord.user_id == user_id,
                        CurrentSummaryRecord.namespace == namespace,
                        CurrentSummaryRecord.memory_scope_id == memory_scope_id,
                    )
                )
            )
            if record:
                record.summary_state = state.value
                # 状态变更也要 +1：让基于旧快照的在飞刷新写不进来。
                record.row_version = record.row_version + 1
                await session.commit()

    def list_rounds(
        self,
        user_id: str,
        memory_scope_id: str,
        session_id: str | None = None,
        *,
        limit: int | None = None,
        descending: bool = False,
        include_pending: bool = False,
        namespace: str = DEFAULT_NAMESPACE,
    ) -> list[JournalEntry]:
        return self._run(
            self._list_rounds(
                user_id,
                memory_scope_id,
                session_id,
                limit=limit,
                descending=descending,
                include_pending=include_pending,
                namespace=namespace,
            )
        )

    async def _list_rounds(
        self,
        user_id: str,
        memory_scope_id: str,
        session_id: str | None,
        *,
        limit: int | None = None,
        descending: bool = False,
        include_pending: bool = False,
        namespace: str = DEFAULT_NAMESPACE,
    ) -> list[JournalEntry]:
        states = ("active", "pending_append") if include_pending else ("active",)
        filters = [
            SummaryRoundJournalRecord.user_id == user_id,
            SummaryRoundJournalRecord.namespace == namespace,
            SummaryRoundJournalRecord.memory_scope_id == memory_scope_id,
            SummaryRoundJournalRecord.round_state.in_(states),
        ]
        if session_id is not None:
            filters.append(SummaryRoundJournalRecord.session_id == session_id)
        timestamp_col = SummaryRoundJournalRecord.source_timestamp
        index_col = SummaryRoundJournalRecord.round_index
        round_id_col = SummaryRoundJournalRecord.round_id
        if descending:
            order_by = (
                timestamp_col.desc(),
                index_col.desc().nulls_last(),
                round_id_col.desc(),
            )
        else:
            order_by = (
                timestamp_col.asc(),
                index_col.nulls_first(),
                round_id_col.asc(),
            )
        stmt = select(SummaryRoundJournalRecord).where(and_(*filters)).order_by(*order_by)
        if limit is not None:
            stmt = stmt.limit(limit)
        async with self.session_factory() as session:
            records = (await session.scalars(stmt)).all()
            return [self._journal_from_record(record) for record in records]

    def list_user_rounds(
        self,
        user_id: str,
        *,
        include_pending: bool = False,
        namespace: str | None = None,
    ) -> list[JournalEntry]:
        return self._run(
            self._list_user_rounds(user_id, include_pending=include_pending, namespace=namespace)
        )

    async def _list_user_rounds(
        self, user_id: str, *, include_pending: bool = False, namespace: str | None = None
    ) -> list[JournalEntry]:
        states = ("active", "pending_append") if include_pending else ("active",)
        filters = [
            SummaryRoundJournalRecord.user_id == user_id,
            SummaryRoundJournalRecord.round_state.in_(states),
        ]
        if namespace is not None:
            filters.append(SummaryRoundJournalRecord.namespace == namespace)
        async with self.session_factory() as session:
            records = (
                await session.scalars(
                    select(SummaryRoundJournalRecord)
                    .where(and_(*filters))
                    .order_by(
                        SummaryRoundJournalRecord.source_timestamp,
                        SummaryRoundJournalRecord.round_index.nulls_first(),
                        SummaryRoundJournalRecord.round_id,
                    )
                )
            ).all()
            return [self._journal_from_record(record) for record in records]

    def mark_rounds_deleted(
        self,
        user_id: str,
        memory_scope_id: str,
        session_id: str | None = None,
        *,
        namespace: str = DEFAULT_NAMESPACE,
    ) -> int:
        return self._run(self._mark_rounds_deleted(user_id, memory_scope_id, session_id, namespace))

    def mark_round_deleted(self, round_id: str) -> bool:
        return self._run(self._mark_round_deleted(round_id))

    def mark_round_active(self, round_id: str) -> bool:
        return self._run(self._mark_round_active(round_id))

    def mark_round_pending_append(self, round_id: str) -> bool:
        return self._run(self._mark_round_pending_append(round_id))

    async def _mark_rounds_deleted(
        self,
        user_id: str,
        memory_scope_id: str,
        session_id: str | None,
        namespace: str = DEFAULT_NAMESPACE,
    ) -> int:
        filters = [
            SummaryRoundJournalRecord.user_id == user_id,
            SummaryRoundJournalRecord.namespace == namespace,
            SummaryRoundJournalRecord.memory_scope_id == memory_scope_id,
            SummaryRoundJournalRecord.round_state != "deleted_tombstone",
        ]
        if session_id is not None:
            filters.append(SummaryRoundJournalRecord.session_id == session_id)
        async with self.session_factory() as session:
            records = (
                await session.scalars(select(SummaryRoundJournalRecord).where(and_(*filters)))
            ).all()
            for record in records:
                record.round_state = "deleted_tombstone"
            await session.commit()
            return len(records)

    async def _mark_round_deleted(self, round_id: str) -> bool:
        async with self.session_factory() as session:
            record = await session.scalar(
                select(SummaryRoundJournalRecord).where(
                    SummaryRoundJournalRecord.round_id == round_id
                )
            )
            if record is None:
                return False
            record.round_state = "deleted_tombstone"
            await session.commit()
            return True

    async def _mark_round_active(self, round_id: str) -> bool:
        async with self.session_factory() as session:
            record = await session.scalar(
                select(SummaryRoundJournalRecord).where(
                    SummaryRoundJournalRecord.round_id == round_id
                )
            )
            if record is None:
                return False
            record.round_state = "active"
            await session.commit()
            return True

    async def _mark_round_pending_append(self, round_id: str) -> bool:
        async with self.session_factory() as session:
            record = await session.scalar(
                select(SummaryRoundJournalRecord).where(
                    SummaryRoundJournalRecord.round_id == round_id
                )
            )
            if record is None:
                return False
            record.round_state = "pending_append"
            await session.commit()
            return True

    def add_memory_index(
        self,
        *,
        backend_memory_id: str,
        user_id: str,
        memory_scope_id: str = "thinkback",
        source_refs: list[dict[str, str]],
        memory_text: str,
        source_type: str = SourceType.CHAT_ROUND.value,
        data_classification: str = DataClassification.NORMAL.value,
        memory_type: str | None = None,
        backend_categories: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        valid_at: datetime | None = None,
        expires_at: datetime | None = None,
        recorded_at: datetime | None = None,
    ) -> MemoryIndexEntry:
        return self._run(
            self._add_memory_index(
                backend_memory_id=backend_memory_id,
                user_id=user_id,
                memory_scope_id=memory_scope_id,
                source_refs=source_refs,
                memory_text=memory_text,
                source_type=source_type,
                data_classification=data_classification,
                memory_type=memory_type,
                backend_categories=backend_categories,
                metadata=metadata,
                valid_at=valid_at,
                expires_at=expires_at,
                recorded_at=recorded_at,
            )
        )

    async def _add_memory_index(
        self,
        *,
        backend_memory_id: str,
        user_id: str,
        memory_scope_id: str = "thinkback",
        source_refs: list[dict[str, str]],
        memory_text: str,
        source_type: str = SourceType.CHAT_ROUND.value,
        data_classification: str = DataClassification.NORMAL.value,
        memory_type: str | None = None,
        backend_categories: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        valid_at: datetime | None = None,
        expires_at: datetime | None = None,
        recorded_at: datetime | None = None,
    ) -> MemoryIndexEntry:
        async with self.session_factory() as session:
            existing = await session.scalar(
                select(MemoryRecord).where(
                    and_(
                        MemoryRecord.user_id == user_id,
                        MemoryRecord.memory_scope_id == memory_scope_id,
                        MemoryRecord.backend_memory_id == backend_memory_id,
                        MemoryRecord.memory_status == MemoryStatus.ACTIVE.value,
                    )
                )
            )
            if existing is not None:
                existing.source_refs = source_refs
                existing.memory_text = memory_text
                existing.source_type = source_type
                existing.data_classification = data_classification
                existing.memory_type = memory_type
                existing.backend_categories = list(backend_categories or [])
                existing.memory_metadata = dict(metadata or {})
                if valid_at is not None:
                    existing.valid_at = valid_at
                if expires_at is not None:
                    existing.expires_at = expires_at
                if recorded_at is not None:
                    existing.recorded_at = recorded_at
                await session.commit()
                await session.refresh(existing)
                logger.bind(
                    user_id=user_id,
                    memory_scope_id=memory_scope_id,
                    backend_memory_id=backend_memory_id,
                    memory_id=existing.memory_id,
                    action="updated",
                ).debug("memory index updated")
                return self._memory_from_record(existing)
            # P2#6：未显式给定时以写入时刻为事实生效时刻
            effective_valid_at = valid_at or datetime.now(UTC)
            # TTL 与记录时刻：后端会隐藏过期记忆，本地索引必须记同一份到期
            # 时间，否则过期事实会从本地召回/列表回流。
            effective_recorded_at = recorded_at or datetime.now(UTC)
            entry = MemoryIndexEntry(
                memory_id=f"memory-{uuid4()}",
                backend_memory_id=backend_memory_id,
                user_id=user_id,
                memory_scope_id=memory_scope_id,
                source_refs=source_refs,
                memory_text=memory_text,
                source_type=source_type,
                data_classification=data_classification,
                memory_type=memory_type,
                backend_categories=list(backend_categories or []),
                metadata=dict(metadata or {}),
                valid_at=effective_valid_at,
                expires_at=expires_at,
                recorded_at=effective_recorded_at,
            )
            session.add(
                MemoryRecord(
                    memory_id=entry.memory_id,
                    backend_memory_id=entry.backend_memory_id,
                    user_id=entry.user_id,
                    memory_scope_id=entry.memory_scope_id,
                    source_refs=entry.source_refs,
                    source_type=entry.source_type,
                    memory_status=entry.memory_status.value,
                    data_classification=entry.data_classification,
                    memory_text=entry.memory_text,
                    memory_type=entry.memory_type,
                    backend_categories=entry.backend_categories,
                    memory_metadata=entry.metadata,
                    valid_at=effective_valid_at,
                    expires_at=entry.expires_at,
                    recorded_at=entry.recorded_at,
                )
            )
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                logger.bind(
                    user_id=user_id,
                    memory_scope_id=memory_scope_id,
                    backend_memory_id=backend_memory_id,
                ).debug("memory index insert raced: falling back to concurrent row")
                concurrent = await session.scalar(
                    select(MemoryRecord).where(
                        and_(
                            MemoryRecord.user_id == user_id,
                            MemoryRecord.memory_scope_id == memory_scope_id,
                            MemoryRecord.backend_memory_id == backend_memory_id,
                            MemoryRecord.memory_status == MemoryStatus.ACTIVE.value,
                        )
                    )
                )
                if concurrent is None:
                    raise
                concurrent.source_refs = source_refs
                concurrent.memory_text = memory_text
                concurrent.source_type = source_type
                concurrent.data_classification = data_classification
                concurrent.memory_type = memory_type
                concurrent.backend_categories = list(backend_categories or [])
                concurrent.memory_metadata = dict(metadata or {})
                await session.commit()
                await session.refresh(concurrent)
                return self._memory_from_record(concurrent)
        logger.bind(
            user_id=user_id,
            memory_scope_id=memory_scope_id,
            backend_memory_id=backend_memory_id,
            memory_id=entry.memory_id,
            action="created",
        ).debug("memory index created")
        return entry

    def active_memories(self, user_id: str, memory_scope_id: str) -> list[MemoryIndexEntry]:
        return self._run(self._active_memories(user_id, memory_scope_id))

    async def _active_memories(self, user_id: str, memory_scope_id: str) -> list[MemoryIndexEntry]:
        async with self.session_factory() as session:
            records = (
                await session.scalars(
                    select(MemoryRecord)
                    .where(
                        and_(
                            MemoryRecord.user_id == user_id,
                            MemoryRecord.memory_scope_id == memory_scope_id,
                            MemoryRecord.memory_status == MemoryStatus.ACTIVE.value,
                        )
                    )
                    .order_by(MemoryRecord.created_at, MemoryRecord.memory_id)
                )
            ).all()
            return [
                entry
                for record in records
                if not memory_is_processing_stopped(entry := self._memory_from_record(record))
                and not memory_is_quarantined(entry)
            ]

    def list_memories(self, user_id: str, memory_scope_id: str) -> list[MemoryIndexEntry]:
        return self._run(self._list_memories(user_id, memory_scope_id))

    async def _list_memories(self, user_id: str, memory_scope_id: str) -> list[MemoryIndexEntry]:
        async with self.session_factory() as session:
            records = (
                await session.scalars(
                    select(MemoryRecord)
                    .where(
                        and_(
                            MemoryRecord.user_id == user_id,
                            MemoryRecord.memory_scope_id == memory_scope_id,
                        )
                    )
                    .order_by(MemoryRecord.created_at, MemoryRecord.memory_id)
                )
            ).all()
            return [self._memory_from_record(record) for record in records]

    def get_active_memory_by_backend_id(
        self, user_id: str, memory_scope_id: str, backend_memory_id: str
    ) -> MemoryIndexEntry | None:
        return self._run(
            self._get_active_memory_by_backend_id(user_id, memory_scope_id, backend_memory_id)
        )

    async def _get_active_memory_by_backend_id(
        self, user_id: str, memory_scope_id: str, backend_memory_id: str
    ) -> MemoryIndexEntry | None:
        async with self.session_factory() as session:
            record = await session.scalar(
                select(MemoryRecord).where(
                    and_(
                        MemoryRecord.user_id == user_id,
                        MemoryRecord.memory_scope_id == memory_scope_id,
                        MemoryRecord.backend_memory_id == backend_memory_id,
                        MemoryRecord.memory_status == MemoryStatus.ACTIVE.value,
                    )
                )
            )
            return self._memory_from_record(record) if record else None

    def update_memory_index(
        self,
        memory_id: str,
        *,
        backend_memory_id: str | None = None,
        source_refs: list[dict[str, str]],
        memory_text: str,
        source_type: str = SourceType.CHAT_ROUND.value,
        data_classification: str = DataClassification.NORMAL.value,
        memory_type: str | None = None,
        backend_categories: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        valid_at: datetime | None = None,
        expires_at: datetime | None = None,
        recorded_at: datetime | None = None,
    ) -> MemoryIndexEntry | None:
        return self._run(
            self._update_memory_index(
                memory_id,
                backend_memory_id=backend_memory_id,
                source_refs=source_refs,
                memory_text=memory_text,
                source_type=source_type,
                data_classification=data_classification,
                memory_type=memory_type,
                backend_categories=backend_categories,
                metadata=metadata,
                valid_at=valid_at,
                expires_at=expires_at,
                recorded_at=recorded_at,
            )
        )

    async def _update_memory_index(
        self,
        memory_id: str,
        *,
        backend_memory_id: str | None = None,
        source_refs: list[dict[str, str]],
        memory_text: str,
        source_type: str = SourceType.CHAT_ROUND.value,
        data_classification: str = DataClassification.NORMAL.value,
        memory_type: str | None = None,
        backend_categories: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        valid_at: datetime | None = None,
        expires_at: datetime | None = None,
        recorded_at: datetime | None = None,
    ) -> MemoryIndexEntry | None:
        async with self.session_factory() as session:
            record = await session.get(MemoryRecord, memory_id)
            if record is None:
                return None
            if backend_memory_id is not None:
                record.backend_memory_id = backend_memory_id
            record.source_refs = source_refs
            record.memory_text = memory_text
            record.source_type = source_type
            record.data_classification = data_classification
            record.memory_type = memory_type
            record.backend_categories = list(backend_categories or [])
            record.memory_metadata = dict(metadata or {})
            if valid_at is not None:
                record.valid_at = valid_at
            if expires_at is not None:
                record.expires_at = expires_at
            if recorded_at is not None:
                record.recorded_at = recorded_at
            await session.commit()
            await session.refresh(record)
            return self._memory_from_record(record)

    def mark_memory_deleted(self, memory_id: str) -> MemoryIndexEntry | None:
        return self._run(self._mark_memory_deleted(memory_id))

    def delete_memory_rows(self, memory_ids: list[str]) -> int:
        """物理删除 L3 业务索引行（erase 语义）。"""
        return self._run(self._delete_memory_rows(memory_ids))

    def list_expired_memories(
        self,
        *,
        before: datetime,
        limit: int = 500,
        memory_scope_id: str | None = None,
        user_id: str | None = None,
    ) -> list[MemoryIndexEntry]:
        """列出到期时刻早于 ``before`` 的 ACTIVE 记忆索引行。"""
        return self._run(
            self._list_expired_memories(
                before=before,
                limit=limit,
                memory_scope_id=memory_scope_id,
                user_id=user_id,
            )
        )

    async def _list_expired_memories(
        self,
        *,
        before: datetime,
        limit: int,
        memory_scope_id: str | None,
        user_id: str | None,
    ) -> list[MemoryIndexEntry]:
        statement = (
            select(MemoryRecord)
            .where(
                MemoryRecord.expires_at.is_not(None),
                MemoryRecord.expires_at <= before,
                MemoryRecord.memory_status == MemoryStatus.ACTIVE.value,
            )
            .order_by(MemoryRecord.expires_at)
            .limit(limit)
        )
        # 判「有没有传」用 ``is not None``，不用真值：``user_id=""`` 是
        # 「传了一个空租户」，不是「没传」。按真值判会把租户过滤整个丢掉，
        # 于是查询返回**全部租户**的记忆 —— 与内存实现（用 ``is None``）
        # 的行为分叉，且分叉的方向是「少一道隔离」。
        if memory_scope_id is not None:
            statement = statement.where(MemoryRecord.memory_scope_id == memory_scope_id)
        if user_id is not None:
            statement = statement.where(MemoryRecord.user_id == user_id)
        async with self.session_factory() as session:
            result = await session.execute(statement)
            return [
                entry
                for record in result.scalars().all()
                if not memory_is_processing_stopped(entry := self._memory_from_record(record))
                and not memory_is_quarantined(entry)
            ]

    def list_memories_for_backfill(
        self,
        *,
        memory_scope_id: str | None = None,
        user_id: str | None = None,
        limit: int = 500,
    ) -> list[MemoryIndexEntry]:
        """列出待补可见性标签的记忆索引行（ADR-0033 §3）。

        「待补」= **没有** ``acl_audience`` 的行。已经带标签的不列 ——
        那是调用方的真实意图，回填成 private 会把 public 降级。

        **范围与迁移一致**：不限 ``memory_status``。迁移
        ``20261228_0033`` 给的是**全部存量数据**（含 DELETED /
        SUPERSEDED），这里的口径必须与它一致 —— 否则「迁移补过了、
        脚本说还有待补」这种对不上的状态会出现。

        已删除的行不在召回路径上（``recall`` 只返回 ACTIVE 索引行），
        补标签对它们的可见性没有收益；但那不是不补的理由 ——
        它们的原文仍占着引擎侧，且标签补齐后元数据是自洽的。

        判「有没有传」用 ``is not None``：``user_id=""`` 是「传了一个空
        租户」，不是「没传」—— 按真值判会让过滤整个丢掉（与
        ``_list_expired_memories`` 同一坑）。
        """
        return self._run(
            self._list_memories_for_backfill(
                memory_scope_id=memory_scope_id,
                user_id=user_id,
                limit=limit,
            )
        )

    async def _list_memories_for_backfill(
        self,
        *,
        memory_scope_id: str | None,
        user_id: str | None,
        limit: int,
    ) -> list[MemoryIndexEntry]:
        # 「没有标签」= ``metadata`` 里没有 ``acl_audience`` 键，或它的值是
        # 空串。两种都算「没打标」。
        #
        # **为什么用 ``.as_string()`` 而不是 ``metadata[...]``**：``metadata``
        # 是 ``JSON`` 列（不是 JSONB），SQLAlchemy 的裸下标访问渲染成
        # ``metadata -> 'acl_audience'``，返回的是 **json**（带引号的 JSON
        # 值）。拿它跟 ``''`` 比较会报 ``invalid input syntax for type json``
        # （真 PG 实测）；而 ``CAST(... AS VARCHAR)`` 会渲染成 ``"\\"\\""``
        # （带引号的 JSON 文本），于是「值为空串」这一档判不出来（实测漏行）。
        #
        # ``.as_string()`` 渲染成 ``metadata ->> 'acl_audience'``（PG）与
        # ``JSON_EXTRACT(metadata, 'acl_audience')``（SQLite）：都返回**未加
        # 引号的文本**，空串判得出来，且两个方言都能编译（契约测试跑 SQLite）。
        audience = MemoryRecord.memory_metadata["acl_audience"].as_string()
        statement = (
            select(MemoryRecord)
            .where(
                or_(
                    MemoryRecord.memory_metadata.is_(None),
                    audience.is_(None),
                    func.coalesce(audience, "") == "",
                ),
            )
            .order_by(MemoryRecord.created_at, MemoryRecord.memory_id)
            .limit(limit)
        )
        if memory_scope_id is not None:
            statement = statement.where(MemoryRecord.memory_scope_id == memory_scope_id)
        if user_id is not None:
            statement = statement.where(MemoryRecord.user_id == user_id)
        async with self.session_factory() as session:
            result = await session.execute(statement)
            return [self._memory_from_record(record) for record in result.scalars().all()]

    async def _delete_memory_rows(self, memory_ids: list[str]) -> int:
        if not memory_ids:
            return 0
        async with self.session_factory() as session:
            # **连带删掉实体边**（B7(a)）：边是派生数据，事实没了边必须跟着
            # 没 —— 否则图上会留下指向已删事实的悬空边。
            #
            # 两条语句在**同一个事务**里：边删不掉而事实删掉了 ⇒ 悬空边；
            # 反过来边没了事实还在 ⇒ 边可重建（派生数据），不算数据丢失。
            # 所以先删边再删事实。
            await session.execute(
                delete(MemoryEntityEdgeRecord).where(
                    MemoryEntityEdgeRecord.memory_id.in_(memory_ids)
                )
            )
            result = await session.execute(
                delete(MemoryRecord).where(MemoryRecord.memory_id.in_(memory_ids))
            )
            await session.commit()
            return int(getattr(result, "rowcount", 0) or 0)

    # ── 实体-事实边（B7(a) / ADR-0042）──────────────────────────────────

    def add_entity_edges(
        self,
        *,
        memory_id: str,
        user_id: str,
        memory_scope_id: str = "thinkback",
        entity_names: tuple[str, ...] | list[str],
        entity_kind: str = "attribute",
    ) -> list[MemoryEntityEdge]:
        """落这条事实的实体边（**幂等**：同一目标只留一条）。

        幂等实现：先删同目标的旧边，再插新边（同一个事务里）。
        不用 ``ON CONFLICT DO UPDATE`` 是因为边没有需要更新的字段 ——
        只���「有没有」。
        """
        return self._run(
            self._add_entity_edges(
                memory_id=memory_id,
                user_id=user_id,
                memory_scope_id=memory_scope_id,
                entity_names=tuple(entity_names),
                entity_kind=entity_kind,
            )
        )

    async def _add_entity_edges(
        self,
        *,
        memory_id: str,
        user_id: str,
        memory_scope_id: str,
        entity_names: tuple[str, ...],
        entity_kind: str,
    ) -> list[MemoryEntityEdge]:
        targets = sorted({name for name in entity_names if name})
        if not targets:
            return []
        async with self.session_factory() as session:
            await session.execute(
                delete(MemoryEntityEdgeRecord).where(
                    MemoryEntityEdgeRecord.memory_id == memory_id,
                    MemoryEntityEdgeRecord.entity_name.in_(targets),
                )
            )
            rows = [
                MemoryEntityEdgeRecord(
                    edge_id=f"edge-{uuid4().hex}",
                    memory_id=memory_id,
                    user_id=user_id,
                    memory_scope_id=memory_scope_id,
                    entity_name=name,
                    entity_kind=entity_kind,
                )
                for name in targets
            ]
            session.add_all(rows)
            await session.commit()
            return [
                MemoryEntityEdge(
                    edge_id=row.edge_id,
                    memory_id=row.memory_id,
                    user_id=row.user_id,
                    memory_scope_id=row.memory_scope_id,
                    entity_name=row.entity_name,
                    entity_kind=row.entity_kind,
                    created_at=row.created_at,
                )
                for row in rows
            ]

    def list_entity_edges(
        self,
        *,
        user_id: str | None,
        memory_scope_id: str = "thinkback",
        entity_name: str | None = None,
    ) -> list[MemoryEntityEdge]:
        """列作用域内的实体边（可按实体名过滤）。

        ``user_id=None`` = **全部用户**（治理台跨用户视图）。
        """
        return self._run(
            self._list_entity_edges(
                user_id=user_id,
                memory_scope_id=memory_scope_id,
                entity_name=entity_name,
            )
        )

    async def _list_entity_edges(
        self,
        *,
        user_id: str | None,
        memory_scope_id: str,
        entity_name: str | None,
    ) -> list[MemoryEntityEdge]:
        statement = select(MemoryEntityEdgeRecord).where(
            MemoryEntityEdgeRecord.memory_scope_id == memory_scope_id,
        )
        if user_id is not None:
            statement = statement.where(MemoryEntityEdgeRecord.user_id == user_id)
        if entity_name is not None:
            statement = statement.where(MemoryEntityEdgeRecord.entity_name == entity_name)
        async with self.session_factory() as session:
            rows = list((await session.execute(statement)).scalars())
            return [
                MemoryEntityEdge(
                    edge_id=row.edge_id,
                    memory_id=row.memory_id,
                    user_id=row.user_id,
                    memory_scope_id=row.memory_scope_id,
                    entity_name=row.entity_name,
                    entity_kind=row.entity_kind,
                    created_at=row.created_at,
                )
                for row in rows
            ]

    def delete_entity_edges_for_memories(self, memory_ids: list[str]) -> int:
        """删掉这些事实的实体边（事实删除时调用；事实本身不在这里删）。"""
        return self._run(self._delete_entity_edges_for_memories(memory_ids))

    async def _delete_entity_edges_for_memories(self, memory_ids: list[str]) -> int:
        if not memory_ids:
            return 0
        async with self.session_factory() as session:
            result = await session.execute(
                delete(MemoryEntityEdgeRecord).where(
                    MemoryEntityEdgeRecord.memory_id.in_(memory_ids)
                )
            )
            await session.commit()
            return int(getattr(result, "rowcount", 0) or 0)

    def delete_rounds(
        self,
        user_id: str,
        memory_scope_id: str,
        session_id: str | None = None,
        round_ids: list[str] | None = None,
        *,
        namespace: str = DEFAULT_NAMESPACE,
    ) -> int:
        """物理删除 L1 轮次原文行（erase 语义）。"""
        return self._run(
            self._delete_rounds(user_id, memory_scope_id, session_id, round_ids, namespace)
        )

    async def _delete_rounds(
        self,
        user_id: str,
        memory_scope_id: str,
        session_id: str | None = None,
        round_ids: list[str] | None = None,
        namespace: str = DEFAULT_NAMESPACE,
    ) -> int:
        conditions = [
            SummaryRoundJournalRecord.user_id == user_id,
            SummaryRoundJournalRecord.namespace == namespace,
            SummaryRoundJournalRecord.memory_scope_id == memory_scope_id,
        ]
        if session_id is not None:
            conditions.append(SummaryRoundJournalRecord.session_id == session_id)
        if round_ids is not None:
            conditions.append(SummaryRoundJournalRecord.round_id.in_(round_ids))
        async with self.session_factory() as session:
            result = await session.execute(
                delete(SummaryRoundJournalRecord).where(and_(*conditions))
            )
            await session.commit()
            return int(getattr(result, "rowcount", 0) or 0)

    def clear_summary(
        self, user_id: str, memory_scope_id: str, *, namespace: str = DEFAULT_NAMESPACE
    ) -> None:
        """清空 L2 会话摘要正文（erase 语义）。"""
        self._run(self._clear_summary(user_id, memory_scope_id, namespace))

    async def _clear_summary(
        self, user_id: str, memory_scope_id: str, namespace: str = DEFAULT_NAMESPACE
    ) -> None:
        async with self.session_factory() as session:
            record = await session.scalar(
                select(CurrentSummaryRecord).where(
                    and_(
                        CurrentSummaryRecord.user_id == user_id,
                        CurrentSummaryRecord.namespace == namespace,
                        CurrentSummaryRecord.memory_scope_id == memory_scope_id,
                    )
                )
            )
            if record is None:
                return
            record.summary_text = ""
            record.structured_sections = {}
            # 置 DIRTY 并递增版本：在飞的 LLM 刷新带着旧版本号写不回来，
            # 已擦除的内容不会回到 ACTIVE 摘要。
            record.summary_state = SummaryState.DIRTY.value
            record.row_version = record.row_version + 1
            await session.commit()

    async def _mark_memory_deleted(self, memory_id: str) -> MemoryIndexEntry | None:
        return await self._set_memory_status(memory_id, MemoryStatus.DELETED)

    def mark_memory_superseded(self, memory_id: str) -> MemoryIndexEntry | None:
        return self._run(self._mark_memory_superseded(memory_id))

    async def _mark_memory_superseded(self, memory_id: str) -> MemoryIndexEntry | None:
        return await self._set_memory_status(memory_id, MemoryStatus.SUPERSEDED)

    def mark_memory_active(self, memory_id: str) -> MemoryIndexEntry | None:
        return self._run(self._mark_memory_active(memory_id))

    def mark_memory_suppressed(self, memory_id: str) -> MemoryIndexEntry | None:
        """P2#7 decay：SUPPRESSED（不可达而非删除）+ 幂等失效时刻。"""
        return self._run(self._set_memory_status(memory_id, MemoryStatus.SUPPRESSED))

    async def _mark_memory_active(self, memory_id: str) -> MemoryIndexEntry | None:
        return await self._set_memory_status(memory_id, MemoryStatus.ACTIVE)

    def update_memory_source_refs(
        self, memory_id: str, source_refs: list[dict[str, str]]
    ) -> MemoryIndexEntry | None:
        return self._run(self._update_memory_source_refs(memory_id, source_refs))

    async def _update_memory_source_refs(
        self, memory_id: str, source_refs: list[dict[str, str]]
    ) -> MemoryIndexEntry | None:
        async with self.session_factory() as session:
            record = await session.get(MemoryRecord, memory_id)
            if record is None:
                return None
            record.source_refs = source_refs
            await session.commit()
            await session.refresh(record)
            return self._memory_from_record(record)

    async def _set_memory_status(
        self, memory_id: str, status: MemoryStatus
    ) -> MemoryIndexEntry | None:
        async with self.session_factory() as session:
            record = await session.get(MemoryRecord, memory_id)
            if record is None:
                return None
            record.memory_status = status.value
            # P2#6 双时态：失效态记录事实失效时刻（幂等，不覆盖更早时刻）；
            # 重新激活 = 事实重新为真，清除历史失效时间。
            # P2#7：SUPPRESSED（decay）与 DELETED/SUPERSEDED 同为失效态。
            if status in {MemoryStatus.DELETED, MemoryStatus.SUPERSEDED, MemoryStatus.SUPPRESSED}:
                if record.invalid_at is None:
                    record.invalid_at = datetime.now(UTC)
            elif status is MemoryStatus.ACTIVE:
                record.invalid_at = None
            await session.commit()
            await session.refresh(record)
            return self._memory_from_record(record)

    def deleted_source_refs(
        self, user_id: str, memory_scope_id: str
    ) -> set[tuple[str | None, str | None]]:
        return self._run(self._deleted_source_refs(user_id, memory_scope_id))

    async def _deleted_source_refs(
        self, user_id: str, memory_scope_id: str
    ) -> set[tuple[str | None, str | None]]:
        async with self.session_factory() as session:
            records = (
                await session.scalars(
                    select(MemoryRecord).where(
                        and_(
                            MemoryRecord.user_id == user_id,
                            MemoryRecord.memory_scope_id == memory_scope_id,
                            MemoryRecord.memory_status == MemoryStatus.DELETED.value,
                        )
                    )
                )
            ).all()
            refs: set[tuple[str | None, str | None]] = set()
            for record in records:
                refs.update(source_ref_key(source_ref) for source_ref in record.source_refs)
            return refs

    def excluded_source_refs(
        self, user_id: str, memory_scope_id: str
    ) -> set[tuple[str | None, str | None]]:
        return self._run(self._excluded_source_refs(user_id, memory_scope_id))

    async def _excluded_source_refs(
        self, user_id: str, memory_scope_id: str
    ) -> set[tuple[str | None, str | None]]:
        async with self.session_factory() as session:
            rows = (
                await session.execute(
                    select(
                        MemoryRecord.source_refs,
                        MemoryRecord.memory_status,
                        MemoryRecord.memory_metadata,
                    ).where(
                        and_(
                            MemoryRecord.user_id == user_id,
                            MemoryRecord.memory_scope_id == memory_scope_id,
                        )
                    )
                )
            ).all()
            refs: set[tuple[str | None, str | None]] = set()
            terminal = {
                MemoryStatus.DELETED.value,
                MemoryStatus.SUPERSEDED.value,
                MemoryStatus.SUPPRESSED.value,
            }
            for raw_refs, status, raw_metadata in rows:
                metadata = raw_metadata if isinstance(raw_metadata, dict) else {}
                stopped = bool(metadata.get("processing_stopped")) or bool(
                    metadata.get("processing_stopped_at")
                )
                trust = str(metadata.get("trust_level") or "").strip().lower()
                quarantined = trust in {"quarantined", "poisoned"} or bool(
                    metadata.get("quarantined")
                )
                if status not in terminal and not stopped and not quarantined:
                    continue
                for source_ref in raw_refs or []:
                    refs.add(source_ref_key(source_ref))
            return refs

    def excluded_source_refs_for_user(
        self, user_id: str, namespace: str
    ) -> set[tuple[str | None, str | None]]:
        """该 namespace 内该用户全部 scope 下已删除/被取代/被遗忘记忆的来源轮次。

        跨表聚合口径：L3 记忆存在长期 scope（``memory_scope_id`` 即 namespace），
        L1 回合与 L2 摘要存在会话 scope，两侧 scope key 不同 —— 按单一 scope
        过滤排除集，被删除/被遗忘的事实会从 L2 摘要里复活。

        过滤必须带 namespace：来源引用 ``(session_id, round_id)`` 里的
        session_id 只在 namespace 内唯一（同 session_id 跨 namespace 是两份
        空间），不带这一维，A 空间删除的来源会误伤 B 空间的同名轮次。

        只取 ``source_refs`` 一列：这是召回热路径，不需要其余 18 列。
        """
        return self._run(self._excluded_source_refs_for_user(user_id, namespace))

    async def _excluded_source_refs_for_user(
        self, user_id: str, namespace: str
    ) -> set[tuple[str | None, str | None]]:
        async with self.session_factory() as session:
            rows = (
                await session.execute(
                    select(
                        MemoryRecord.source_refs,
                        MemoryRecord.memory_status,
                        MemoryRecord.memory_metadata,
                    ).where(
                        and_(
                            MemoryRecord.user_id == user_id,
                            MemoryRecord.memory_scope_id == namespace,
                        )
                    )
                )
            ).all()
            refs: set[tuple[str | None, str | None]] = set()
            terminal = {
                MemoryStatus.DELETED.value,
                MemoryStatus.SUPERSEDED.value,
                MemoryStatus.SUPPRESSED.value,
            }
            for raw_refs, status, raw_metadata in rows:
                metadata = raw_metadata if isinstance(raw_metadata, dict) else {}
                stopped = bool(metadata.get("processing_stopped")) or bool(
                    metadata.get("processing_stopped_at")
                )
                trust = str(metadata.get("trust_level") or "").strip().lower()
                quarantined = trust in {"quarantined", "poisoned"} or bool(
                    metadata.get("quarantined")
                )
                if status not in terminal and not stopped and not quarantined:
                    continue
                for source_ref in raw_refs or []:
                    refs.add(source_ref_key(source_ref))
            return refs

    def touch_memory_recalled(self, memory_ids: list[str]) -> int:
        """P2#7：批量记录召回触达（单条 UPDATE，last_recalled_at=now, count+1）。"""
        if not memory_ids:
            return 0
        return self._run(self._touch_memory_recalled(memory_ids))

    async def _touch_memory_recalled(self, memory_ids: list[str]) -> int:
        async with self.session_factory() as session:
            result = await session.execute(
                update(MemoryRecord)
                .where(MemoryRecord.memory_id.in_(memory_ids))
                .values(
                    last_recalled_at=datetime.now(UTC),
                    recall_count=MemoryRecord.recall_count + 1,
                )
            )
            await session.commit()
            return int(getattr(result, "rowcount", 0) or 0)

    def save_task(self, task: TaskEntry) -> TaskEntry:
        return self._run(self._save_task(task))

    def claim_task(self, task: TaskEntry) -> tuple[TaskEntry, bool]:
        return self._run(self._claim_task(task))

    async def _claim_task(self, task: TaskEntry) -> tuple[TaskEntry, bool]:
        async with self.session_factory() as session:
            record = MemoryTaskRecord(
                task_id=task.task_id,
                request_id=task.request_id,
                op_type=task.op_type.value,
                scope=task.scope,
                operation_id=task.operation_id,
                history_version=task.history_version,
                status=task.status.value,
                retry_count=task.retry_count,
                last_error=task.last_error,
                result=task.result,
            )
            session.add(record)
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                existing = await session.get(MemoryTaskRecord, task.task_id)
                if existing is None:
                    raise
                logger.bind(
                    task_id=task.task_id,
                    existing_status=existing.status,
                ).debug("task claim lost race: returning existing task")
                return self._task_from_record(existing), False
        logger.bind(task_id=task.task_id).debug("task claim succeeded")
        return task, True

    async def _save_task(self, task: TaskEntry) -> TaskEntry:
        """P1a：乐观锁写入。

        更新走原子 ``UPDATE ... WHERE task_id=? AND row_version=?``，
        rowcount=0（另一副本已基于更新快照提交）抛 ``TaskStaleWriteError``，
        由调用方重读重放或放弃——杜绝多副本盲写整行导致的丢失更新
        （retry_count 少计 / pending 计数失真 / 状态回跳）。
        成功后行版本 +1，并把 entry 的版本同步抬升，支持同锁内链式变更。

        插入路径同样要考虑并发：两个写入者都可能看到「行不存在」并各自 INSERT，
        输的一方拿到裸 IntegrityError → 500（api/errors.py 不映射它）。
        同文件的 _claim_task 与 _save_round 都 catch 了 IntegrityError 并回落并发行，
        这里补上同样的口径：回读并发行，再走 CAS 更新分支。
        """
        async with self.session_factory() as session:
            record = await session.get(MemoryTaskRecord, task.task_id)
            if record is None:
                record = MemoryTaskRecord(
                    task_id=task.task_id,
                    request_id=task.request_id,
                    op_type=task.op_type.value,
                    scope=task.scope,
                    operation_id=task.operation_id,
                    history_version=task.history_version,
                    status=task.status.value,
                    retry_count=task.retry_count,
                    last_error=task.last_error,
                    result=task.result,
                    row_version=0,
                )
                session.add(record)
                try:
                    await session.commit()
                except IntegrityError:
                    # 另一副本先插进去了：回读后走 CAS 更新分支（下面统一处理）。
                    await session.rollback()
                    record = await session.get(MemoryTaskRecord, task.task_id)
                    if record is None:
                        raise RuntimeError(f"task vanished after insert conflict: {task.task_id}")
                else:
                    task.row_version = 0
                    logger.bind(
                        task_id=task.task_id,
                        status=task.status.value,
                        op_type=task.op_type.value,
                        row_version=task.row_version,
                    ).debug("task saved")
                    return task
            result = await session.execute(
                update(MemoryTaskRecord)
                .where(
                    MemoryTaskRecord.task_id == task.task_id,
                    MemoryTaskRecord.row_version == task.row_version,
                )
                .values(
                    request_id=task.request_id,
                    op_type=task.op_type.value,
                    scope=task.scope,
                    operation_id=task.operation_id,
                    history_version=task.history_version,
                    status=task.status.value,
                    retry_count=task.retry_count,
                    last_error=task.last_error,
                    result=task.result,
                    row_version=task.row_version + 1,
                )
            )
            if int(getattr(result, "rowcount", 0) or 0) == 0:
                await session.rollback()
                raise TaskStaleWriteError(task.task_id, task.row_version)
            task.row_version += 1
            await session.commit()
        logger.bind(
            task_id=task.task_id,
            status=task.status.value,
            op_type=task.op_type.value,
            row_version=task.row_version,
        ).debug("task saved")
        return task

    def get_task(self, task_id: str) -> TaskEntry | None:
        return self._run(self._get_task(task_id))

    async def _get_task(self, task_id: str) -> TaskEntry | None:
        async with self.session_factory() as session:
            record = await session.get(MemoryTaskRecord, task_id)
            return self._task_from_record(record) if record else None

    def reclaim_stale_running_tasks(self, *, max_age_seconds: float) -> list[str]:
        return self._run(self._reclaim_stale_running_tasks(max_age_seconds=max_age_seconds))

    async def _reclaim_stale_running_tasks(self, *, max_age_seconds: float) -> list[str]:
        """把超过 ``max_age_seconds`` 未更新的 running 任务回收为 failed。

        服务进程被硬杀（SIGKILL / OOM / 节点驱逐）时，in-flight 任务
        停在 running 且无人推进，重启后 ``GetTask`` 对客户端永远返回
        running。启动时调用本方法让这些孤儿如实呈现失败。

        原子 ``UPDATE ... WHERE status='running' AND updated_at < cutoff``
        集合级条件更新：多副本并发执行时后到者的 WHERE 不再命中，
        天然幂等；正在健康执行的任务会随每次 ``save_task`` 刷新
        ``updated_at``（onupdate），只要阈值显著大于最长任务时长
        （L3 抽取分钟级）就不会被误回收。row_version 随行 +1，
        不与 ``TaskStaleWriteError`` 路径冲突（本更新不读旧快照）。
        """
        cutoff = datetime.now(UTC) - timedelta(seconds=max_age_seconds)
        async with self.session_factory() as session:
            result = await session.execute(
                update(MemoryTaskRecord)
                .where(
                    MemoryTaskRecord.status == TaskStatus.RUNNING.value,
                    MemoryTaskRecord.updated_at < cutoff,
                )
                .values(
                    status=TaskStatus.FAILED.value,
                    last_error=(
                        f"reclaimed: orphaned running task with no update for "
                        f"{max_age_seconds:g}s (startup recovery)"
                    ),
                    row_version=MemoryTaskRecord.row_version + 1,
                    updated_at=func.now(),
                )
                .returning(MemoryTaskRecord.task_id)
            )
            reclaimed = [str(row[0]) for row in result.fetchall()]
            await session.commit()
        if reclaimed:
            logger.bind(
                reclaimed_count=len(reclaimed),
                max_age_seconds=max_age_seconds,
                task_ids=reclaimed[:20],
            ).warning("memory stale running tasks reclaimed")
        return reclaimed

    def reclaim_stale_running_task(self, task_id: str, *, max_age_seconds: float) -> bool:
        return self._run(self._reclaim_stale_running_task(task_id, max_age_seconds=max_age_seconds))

    async def _reclaim_stale_running_task(self, task_id: str, *, max_age_seconds: float) -> bool:
        """get_task 读路径自愈：单任务原子条件回收，WHERE 未命中即 no-op。

        关机竞态 / SIGKILL 会让后台线程的终态写丢失，任务停留 RUNNING；
        启动回收只在启动时跑一次，快速重启后幽灵可能长期存活。本方法
        在被读取的那一刻惰性回收：健康任务（updated_at 新鲜）的 WHERE
        不命中，零影响；多副本并发时后到者不命中，天然幂等。
        """
        cutoff = datetime.now(UTC) - timedelta(seconds=max_age_seconds)
        async with self.session_factory() as session:
            result = await session.execute(
                update(MemoryTaskRecord)
                .where(
                    MemoryTaskRecord.task_id == task_id,
                    MemoryTaskRecord.status == TaskStatus.RUNNING.value,
                    MemoryTaskRecord.updated_at < cutoff,
                )
                .values(
                    status=TaskStatus.FAILED.value,
                    last_error=(
                        f"reclaimed: orphaned running task with no update for "
                        f"{max_age_seconds:g}s (stale read recovery)"
                    ),
                    row_version=MemoryTaskRecord.row_version + 1,
                    updated_at=func.now(),
                )
                .returning(MemoryTaskRecord.task_id)
            )
            reclaimed = result.fetchone() is not None
            await session.commit()
        if reclaimed:
            logger.bind(task_id=task_id, max_age_seconds=max_age_seconds).warning(
                "memory stale running task reclaimed on read"
            )
        return reclaimed

    def list_tasks(
        self,
        *,
        statuses: list[str] | None = None,
        older_than_seconds: float | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[TaskEntry]:
        return self._run(
            self._list_tasks(
                statuses=statuses,
                older_than_seconds=older_than_seconds,
                limit=limit,
                offset=offset,
            )
        )

    async def _list_tasks(
        self,
        *,
        statuses: list[str] | None,
        older_than_seconds: float | None,
        limit: int,
        offset: int,
    ) -> list[TaskEntry]:
        """管理面任务列表（只读）：状态/年龄过滤，updated_at 倒序分页。"""

        stmt = select(MemoryTaskRecord)
        if statuses:
            stmt = stmt.where(MemoryTaskRecord.status.in_(statuses))
        if older_than_seconds is not None:
            cutoff = datetime.now(UTC) - timedelta(seconds=older_than_seconds)
            stmt = stmt.where(MemoryTaskRecord.updated_at < cutoff)
        stmt = stmt.order_by(MemoryTaskRecord.updated_at.desc()).limit(limit).offset(offset)
        async with self.session_factory() as session:
            records = (await session.execute(stmt)).scalars().all()
            return [self._task_from_record(record) for record in records]

    def count_tasks_by_status(self) -> dict[str, int]:
        return self._run(self._count_tasks_by_status())

    async def _count_tasks_by_status(self) -> dict[str, int]:
        async with self.session_factory() as session:
            rows = (
                await session.execute(
                    select(MemoryTaskRecord.status, func.count()).group_by(MemoryTaskRecord.status)
                )
            ).all()
            return {str(status): int(count) for status, count in rows}

    def count_memories_by_status(self) -> dict[str, int]:
        return self._run(self._count_memories_by_status())

    async def _count_memories_by_status(self) -> dict[str, int]:
        async with self.session_factory() as session:
            rows = (
                await session.execute(
                    select(MemoryRecord.memory_status, func.count()).group_by(
                        MemoryRecord.memory_status
                    )
                )
            ).all()
            return {str(status): int(count) for status, count in rows}

    def count_memories_by_classification(self) -> dict[str, int]:
        return self._run(self._count_memories_by_classification())

    async def _count_memories_by_classification(self) -> dict[str, int]:
        async with self.session_factory() as session:
            rows = (
                await session.execute(
                    select(MemoryRecord.data_classification, func.count()).group_by(
                        MemoryRecord.data_classification
                    )
                )
            ).all()
            return {str(cls): int(count) for cls, count in rows}

    def count_memories_by_source_type(self) -> dict[str, int]:
        return self._run(self._count_memories_by_source_type())

    async def _count_memories_by_source_type(self) -> dict[str, int]:
        async with self.session_factory() as session:
            rows = (
                await session.execute(
                    select(MemoryRecord.source_type, func.count()).group_by(
                        MemoryRecord.source_type
                    )
                )
            ).all()
            return {str(src): int(count) for src, count in rows}

    def admin_list_memories(
        self,
        *,
        user_id: str | None = None,
        memory_scope_id: str | None = None,
        statuses: list[str] | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[MemoryIndexEntry], int]:
        return self._run(
            self._admin_list_memories(
                user_id=user_id,
                memory_scope_id=memory_scope_id,
                statuses=statuses,
                limit=limit,
                offset=offset,
            )
        )

    async def _admin_list_memories(
        self,
        *,
        user_id: str | None,
        memory_scope_id: str | None,
        statuses: list[str] | None,
        limit: int,
        offset: int,
    ) -> tuple[list[MemoryIndexEntry], int]:
        """管理面记忆检索（只读）：过滤 + 分页 + 总数，memory_id 稳定排序。"""

        conditions = []
        if user_id is not None:
            conditions.append(MemoryRecord.user_id == user_id)
        if memory_scope_id is not None:
            conditions.append(MemoryRecord.memory_scope_id == memory_scope_id)
        if statuses is not None:
            conditions.append(MemoryRecord.memory_status.in_(statuses))

        async with self.session_factory() as session:
            base = select(MemoryRecord)
            count_stmt = select(func.count()).select_from(MemoryRecord)
            for condition in conditions:
                base = base.where(condition)
                count_stmt = count_stmt.where(condition)
            total = int((await session.execute(count_stmt)).scalar_one())
            records = (
                (
                    await session.execute(
                        base.order_by(MemoryRecord.memory_id).limit(limit).offset(offset)
                    )
                )
                .scalars()
                .all()
            )
            return [self._memory_from_record(record) for record in records], total

    def get_memory_index(self, memory_id: str) -> MemoryIndexEntry | None:
        return self._run(self._get_memory_index(memory_id))

    async def _get_memory_index(self, memory_id: str) -> MemoryIndexEntry | None:
        async with self.session_factory() as session:
            record = await session.get(MemoryRecord, memory_id)
            return self._memory_from_record(record) if record else None

    def get_rounds_by_refs(self, refs: list[dict[str, str]]) -> list[JournalEntry]:
        return self._run(self._get_rounds_by_refs(refs))

    async def _get_rounds_by_refs(self, refs: list[dict[str, str]]) -> list[JournalEntry]:
        round_ids = [ref["round_id"] for ref in refs if ref.get("round_id")]
        if not round_ids:
            return []
        async with self.session_factory() as session:
            records = (
                (
                    await session.execute(
                        select(SummaryRoundJournalRecord).where(
                            SummaryRoundJournalRecord.round_id.in_(round_ids)
                        )
                    )
                )
                .scalars()
                .all()
            )
            by_round = {record.round_id: record for record in records}
            return [
                self._journal_from_record(by_round[round_id])
                for round_id in round_ids
                if round_id in by_round
            ]

    @staticmethod
    def _journal_from_record(record: SummaryRoundJournalRecord) -> JournalEntry:
        return JournalEntry(
            journal_id=record.journal_id,
            user_id=record.user_id,
            memory_scope_id=record.memory_scope_id,
            session_id=record.session_id,
            round_id=record.round_id,
            round_index=record.round_index,
            messages=[dict(message) for message in record.messages],
            source_timestamp=record.source_timestamp,
            round_fingerprint=record.round_fingerprint,
            round_state=record.round_state,
            namespace=getattr(record, "namespace", None) or "thinkback",
            request_metadata=dict(getattr(record, "request_metadata", None) or {}),
        )

    @staticmethod
    def _summary_from_record(record: CurrentSummaryRecord) -> SummaryEntry:
        return SummaryEntry(
            summary_id=record.summary_id,
            user_id=record.user_id,
            memory_scope_id=record.memory_scope_id,
            namespace=getattr(record, "namespace", None) or "thinkback",
            summary_text=record.summary_text,
            summary_cursor_round=record.summary_cursor_round,
            latest_source_round_id=record.latest_source_round_id,
            latest_source_timestamp=record.latest_source_timestamp,
            summary_state=SummaryState(record.summary_state),
            summary_kind=getattr(record, "summary_kind", "concat") or "concat",
            structured_sections=dict(getattr(record, "structured_sections", {}) or {}),
            acl_audience=str(getattr(record, "acl_audience", "") or ""),
            acl_redact=bool(getattr(record, "acl_redact", False) or False),
            row_version=int(getattr(record, "row_version", 0) or 0),
        )

    @staticmethod
    def _memory_from_record(record: MemoryRecord) -> MemoryIndexEntry:
        return MemoryIndexEntry(
            memory_id=record.memory_id,
            backend_memory_id=record.backend_memory_id,
            user_id=record.user_id,
            memory_scope_id=record.memory_scope_id,
            source_refs=[dict(source_ref) for source_ref in record.source_refs],
            memory_text=record.memory_text,
            memory_status=MemoryStatus(record.memory_status),
            source_type=record.source_type,
            data_classification=record.data_classification,
            memory_type=record.memory_type,
            backend_categories=list(record.backend_categories or []),
            metadata=dict(record.memory_metadata or {}),
            valid_at=getattr(record, "valid_at", None),
            invalid_at=getattr(record, "invalid_at", None),
            last_recalled_at=getattr(record, "last_recalled_at", None),
            recall_count=int(getattr(record, "recall_count", 0) or 0),
            expires_at=getattr(record, "expires_at", None),
            recorded_at=getattr(record, "recorded_at", None),
        )

    @staticmethod
    def _task_from_record(record: MemoryTaskRecord) -> TaskEntry:
        return TaskEntry(
            task_id=record.task_id,
            request_id=record.request_id,
            op_type=OperationType(record.op_type),
            scope=dict(record.scope),
            status=TaskStatus(record.status),
            operation_id=record.operation_id,
            history_version=record.history_version,
            retry_count=record.retry_count,
            last_error=record.last_error,
            result=dict(record.result or {}),
            row_version=int(getattr(record, "row_version", 0) or 0),
        )

    def save_admin_audit(self, entry: AdminAuditEntry) -> None:
        self._run(self._save_admin_audit(entry))
        self._anchor_audit_chain()

    def _anchor_audit_chain(self) -> None:
        """把当前链头锚定到库外文件（ADR-0036）。

        **锚定失败不抛异常** —— 审计写已经成功了，锚定失败只意味着
        「这一段链暂时没有锚保护」。抛出去会让调用方的 best-effort 包装
        把它记成「审计写失败」，而审计其实写进去了 —— 那是**误报**。

        但也不能静默：记一条日志（``warning``），让运维知道「有一段链
        没有锚」。
        """
        if not self.audit_anchor_path or not self.audit_anchor_secret:
            return
        try:
            chain = self.list_admin_audit_chain()
            if not chain:
                return
            append_anchor(
                Path(self.audit_anchor_path),
                head_hash=chain[-1].entry_hash,
                secret=self.audit_anchor_secret,
                entry_count=len(chain),
            )
        except Exception as exc:  # noqa: BLE001
            logger.bind(path=self.audit_anchor_path).opt(exception=exc).warning(
                "audit chain anchoring failed: this segment is unanchored"
            )

    async def _save_admin_audit(self, entry: AdminAuditEntry) -> None:
        """写一条审计条目，并把它接进哈希链（ADR-0036）。

        **链的推进必须在同一个事务里做完**：读链头 → 算本条散列 → 写行。
        三步之间若被另一个写者插进来，两条记录会拿到**同一个** ``prev_hash``
        —— 链分叉，两条之后的所有条目都对不上。

        所以这里用**会话级 advisory lock**（PG 的 ``pg_advisory_xact_lock``）
        把「读头 + 写行」串行化。锁在事务结束时自动释放，进程崩溃也不会
        留下死锁。

        SQLite 没有 advisory lock，但它的写事务本身就是串行的（整库写锁），
        而测试是单线程的 —— 所以 SQLite 上这条路径同样安全。

        拿不到锁时**不静默降级成无链写入**：那等于「审计写了但链断了」，
        核验器会把它报成断裂，而运维看到的是「没报错」。这里让异常抛出去，
        由调用方的 best-effort 包装处理（审计写失败不阻断治理操作）。
        """
        async with self.session_factory() as session:
            async with session.begin():
                await self._lock_audit_chain(session)
                # 时间戳在**锁内**生成（ADR-0036）：调用方没给就现在取。
                # 必须在这里取 —— 锁外取的时间戳反映的是「请求到达的时刻」，
                # 并发写时它与「加锁写入顺序」会颠倒，于是按时间排的链头
                # 会选错 ⇒ 链分叉 ⇒ 核验器误报篡改。
                created_at = entry.created_at or datetime.now(UTC)
                prev_hash = await self._read_audit_chain_head(session)
                timestamp = format_timestamp(created_at)
                entry_hash = compute_entry_hash(
                    audit_id=entry.audit_id,
                    created_at=timestamp,
                    operator=entry.operator,
                    action=entry.action,
                    target=entry.target,
                    detail=entry.detail,
                    prev_hash=prev_hash,
                )
                session.add(
                    AdminAuditRecord(
                        audit_id=entry.audit_id,
                        created_at=created_at,
                        operator=entry.operator,
                        action=entry.action,
                        target=entry.target,
                        detail=entry.detail,
                        prev_hash=prev_hash,
                        entry_hash=entry_hash,
                    )
                )
            await session.commit()

    async def _lock_audit_chain(self, session: AsyncSession) -> None:
        """给审计链的推进加一把会话级排他锁。

        用 PG 的 ``pg_advisory_xact_lock`` —— 事务级 advisory lock 在事务
        结束时自动释放，不需要显式解锁，也不会有「进程崩了留下锁」的问题。

        锁键是**固定常量**：整个部署共用一把锁。审计写入是低频操作
        （治理台操作 + 保留期作业），串行化的代价可以接受；而用「按
        namespace 分锁」会让核验器无法跨 namespace 校验一条完整的链。
        """
        dialect = session.bind.dialect.name if session.bind is not None else ""
        if dialect != "postgresql":
            # SQLite / 其它：写事务本身串行，且没有 advisory lock 概念。
            return
        await session.execute(
            text("SELECT pg_advisory_xact_lock(:lock_key)"),
            {"lock_key": _AUDIT_CHAIN_LOCK_KEY},
        )

    async def _read_audit_chain_head(self, session: AsyncSession) -> str:
        """读当前链头（最后一条**有散列**的记录的 ``entry_hash``）。

        跳过没有 ``entry_hash`` 的行 —— 那是升级前写入的历史记录
        （ADR-0036 迁移不给历史行伪造散列）。

        排序按 ``created_at`` **再按 ``audit_id``**：同一时刻写入的多条记录
        时间戳可能相同，只按时间排序不稳定 ⇒ 链的顺序会随机 ⇒ 散列对不上。
        ``audit_id`` 是 ``audit-<uuid4>``，唯一，用它做第二排序键是稳定的。

        注意：这里取的是**当前最大**的一条，而不是「最近写入的那条」。
        链是线性追加的，最大 ``created_at`` 的那条就是链尾。
        """
        stmt = (
            select(AdminAuditRecord.entry_hash)
            .where(AdminAuditRecord.entry_hash != "")
            .order_by(AdminAuditRecord.created_at.desc(), AdminAuditRecord.audit_id.desc())
            .limit(1)
        )
        head = (await session.execute(stmt)).scalars().first()
        return head if head else GENESIS_PREV_HASH

    def list_admin_audit(
        self,
        *,
        action: str | None = None,
        operator: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[AdminAuditView]:
        return self._run(
            self._list_admin_audit(action=action, operator=operator, limit=limit, offset=offset)
        )

    async def _list_admin_audit(
        self,
        *,
        action: str | None,
        operator: str | None,
        limit: int,
        offset: int,
    ) -> list[AdminAuditView]:
        stmt = select(AdminAuditRecord)
        if action is not None:
            stmt = stmt.where(AdminAuditRecord.action == action)
        if operator is not None:
            stmt = stmt.where(AdminAuditRecord.operator == operator)
        stmt = stmt.order_by(AdminAuditRecord.created_at.desc()).limit(limit).offset(offset)
        async with self.session_factory() as session:
            records = (await session.execute(stmt)).scalars().all()
            return [
                AdminAuditView(
                    audit_id=record.audit_id,
                    created_at=record.created_at,
                    operator=record.operator,
                    action=record.action,
                    target=record.target,
                    detail=dict(record.detail or {}),
                )
                for record in records
            ]

    def list_admin_audit_chain(self) -> list[AdminAuditChainEntry]:
        """按**链序**读出审计链（首条在前）。

        与 :meth:`list_admin_audit` 的区别有两个，都是为核验服务的：

        1. **顺序相反**：那个是「最近的在前」（给治理台看），这个是
           「链的起点在前」（给校验器走）。
        2. **只含有散列的记录**：历史行（``entry_hash`` 为空）没有散列，
           参与校验只会报出「hash_mismatch」这种无意义的断裂。

        排序键与写链时**必须一致**（``created_at`` + ``audit_id``），
        否则校验时算出的链序与写入时的不一样 ⇒ 误报断裂。
        """
        return self._run(self._list_admin_audit_chain())

    async def _list_admin_audit_chain(self) -> list[AdminAuditChainEntry]:
        stmt = (
            select(AdminAuditRecord)
            .where(AdminAuditRecord.entry_hash != "")
            .order_by(AdminAuditRecord.created_at.asc(), AdminAuditRecord.audit_id.asc())
        )
        async with self.session_factory() as session:
            records = (await session.execute(stmt)).scalars().all()
            return [
                AdminAuditChainEntry(
                    audit_id=record.audit_id,
                    created_at=format_timestamp(record.created_at),
                    operator=record.operator,
                    action=record.action,
                    target=record.target,
                    detail=dict(record.detail or {}),
                    prev_hash=record.prev_hash,
                    entry_hash=record.entry_hash,
                )
                for record in records
            ]
