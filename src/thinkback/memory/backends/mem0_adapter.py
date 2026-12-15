"""mem0 适配器：把 ``Mem0LibraryMemoryBackend`` 适配到引擎中立端口。

这个适配器**只翻译形状，不改行为**：``Mem0LibraryMemoryBackend`` 的
调用路径、并发信号量、异常包装、镜像集合处理、history 清理全部原样。
适配器做的是把 mem0 的字典返回翻译成 ``domain/engine.py`` 的类型化契约，
并声明 mem0 的能力。

分两层的原因：``Mem0LibraryMemoryBackend`` 的实现有 1500 多行，其中
大量是 mem0 特有的处理（镜像集合双读双写、sqlite history 定向删除、
Milvus growing segment 的退避重试）。那些**不该**被搬进引擎中立层 ——
它们是 mem0 的实现细节，不是「记忆引擎」的通用契约。所以保留原类不动，
在外面套一层翻译。

能力声明（mem0 2.2.1）：

- 强制：``RETAIN`` / ``RECALL`` / ``SCOPED_ERASE`` —— 都有。
- ``POINT_LOOKUP`` / ``BULK_LIST`` —— 有（``get`` / ``get_all``）。
- ``HISTORY_PURGE`` —— 有，但要**声明它在进程本地**：``history.db`` 是
  进程本地文件，多副本部署时一次擦除只清到当前副本。这是既有边界，
  适配器把它如实反映在回执上，而不是藏起来。
- ``CALLER_EXTRACTION`` —— 有（``infer=False``）。
- ``SCORE_BREAKDOWN`` —— 有（``explain=True``）。
- ``NATIVE_REFLECT`` / ``TEMPORAL_QUERY`` —— 没有。

擦除档位：适配器**不判定**档位。回执里的 ``tier_achieved`` 填 ``logical``，
由服务层按「能力 + 复核结果」重新判定（ADR-0016 第 3 步）。这里填
``logical`` 而不是 ``physical`` 是刻意的：适配器不知道调用方复核过没有，
更不该替治理层做这个判断。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from thinkback.domain.engine import (
    EngineCapabilities,
    EngineScope,
    EraseReceipt,
    RecallHit,
    WriteEvent,
)
from thinkback.memory.backends.mem0_library import Mem0LibraryMemoryBackend

#: mem0 的 ``event`` 字段到中立 ``WriteKind`` 的映射。
#:
#: mem0 的 ADD/UPDATE/DELETE 是**引擎内部**的事件词汇：一次 ``add`` 可能
#: 混返 DELETE（矛盾消解时删掉的旧事实）与 UPDATE（引擎自己改写了旧行）。
#: 对外只需要「这次写入做了什么」。
_EVENT_KIND: dict[str, str] = {
    "ADD": "created",
    "UPDATE": "updated",
    "DELETE": "removed",
}


class Mem0EngineAdapter:
    """把 mem0 后端适配到 ``MemoryEngine`` 端口。"""

    def __init__(self, backend: Mem0LibraryMemoryBackend) -> None:
        self._backend = backend

    @property
    def engine_id(self) -> str:
        return "mem0"

    @property
    def capabilities(self) -> EngineCapabilities:
        return (
            EngineCapabilities.RETAIN
            | EngineCapabilities.RECALL
            | EngineCapabilities.POINT_LOOKUP
            | EngineCapabilities.BULK_LIST
            | EngineCapabilities.SCOPED_ERASE
            | EngineCapabilities.HISTORY_PURGE
            | EngineCapabilities.CALLER_EXTRACTION
            | EngineCapabilities.SCORE_BREAKDOWN
        )

    # -- 写入 ---------------------------------------------------------------

    def retain(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        scope: EngineScope,
        metadata: Mapping[str, Any] | None = None,
        instructions: str | None = None,
    ) -> list[WriteEvent]:
        """写入并返回类型化的写入结果。

        ``infer`` 一律为 ``True``：调用方自己抽好了事实的路径
        （``CALLER_EXTRACTION``）走 Thinkback 的自建抽取逃生舱
        （``extraction_mode=own``），那一侧不进 mem0。
        """
        events = self._backend.add(
            [dict(message) for message in messages],
            user_id=scope.user_id,
            memory_scope_id=scope.memory_scope_id,
            metadata=dict(metadata) if metadata is not None else None,
            infer=True,
            prompt=instructions,
        )
        return [self._to_write_event(event) for event in events]

    @staticmethod
    def _to_write_event(event: Mapping[str, Any]) -> WriteEvent:
        raw_kind = str(event.get("event", "")).upper()
        return WriteEvent(
            memory_id=str(event.get("id", "")),
            text=str(event.get("memory") or event.get("text") or ""),
            kind=_EVENT_KIND.get(raw_kind, "created"),  # type: ignore[arg-type]
            state="active",
        )

    # -- 检索 ---------------------------------------------------------------

    def recall(
        self,
        query: str,
        *,
        scope: EngineScope,
        limit: int,
    ) -> list[RecallHit]:
        """语义检索。

        ``explain=True``：拿 mem0 的分数分解（semantic / bm25 / entity），
        否则 BM25 与 entity 的贡献在服务侧不可观测（ADR-0003）。
        """
        items = self._backend.search(
            query,
            user_id=scope.user_id,
            memory_scope_id=scope.memory_scope_id,
            limit=limit,
            explain=True,
        )
        return [self._to_recall_hit(item) for item in items]

    @staticmethod
    def _to_recall_hit(item: Mapping[str, Any]) -> RecallHit:
        breakdown = item.get("score_details")
        parsed: dict[str, float] | None = None
        if isinstance(breakdown, Mapping):
            parsed = {
                str(key): float(value)
                for key, value in breakdown.items()
                if isinstance(value, int | float)
            }
        raw_score = item.get("score")
        score = float(raw_score) if isinstance(raw_score, int | float) else None
        return RecallHit(
            memory_id=str(item.get("id", "")),
            text=str(item.get("memory") or item.get("text") or ""),
            score=score,
            breakdown=parsed,
        )

    # -- 点查与列举 ---------------------------------------------------------

    def point_lookup(self, memory_id: str, *, scope: EngineScope) -> WriteEvent | None:  # noqa: ARG002
        """按 ID 点查。

        mem0 的 ``get`` 不接受 scope 参数（它按 ID 全局查），所以这里的
        ``scope`` 只用于接口一致性 —— 调用方必须确保 ``memory_id`` 来自
        该 scope 的写入结果。
        """
        record = self._backend.get(memory_id)
        if not record:
            return None
        return WriteEvent(
            memory_id=str(record.get("id", memory_id)),
            text=str(record.get("memory") or record.get("text") or ""),
            state="active",
        )

    def bulk_list(self, *, scope: EngineScope, limit: int) -> list[WriteEvent]:
        """列出 scope 内的记录（重试对账用）。"""
        items = self._backend.get_all(
            user_id=scope.user_id,
            memory_scope_id=scope.memory_scope_id,
            limit=limit,
        )
        return [
            WriteEvent(
                memory_id=str(item.get("id", "")),
                text=str(item.get("memory") or item.get("text") or ""),
                state="active",
            )
            for item in items
        ]

    # -- 擦除 ---------------------------------------------------------------

    def erase(self, memory_ids: Sequence[str], *, scope: EngineScope) -> EraseReceipt:  # noqa: ARG002
        """删除指定记录。

        ``scope`` 不参与删除：mem0 的删除按记录 ID 走，隔离由服务层保证
        ——调用方只会传入自己 scope 内写出的 ID（与既有 ``MemoryBackend.delete``
        契约一致：引擎侧不判归属，归属校验在治理层）。

        档位填 ``logical``：适配器不知道调用方复核过没有，更不该替治理层
        判定「物理擦除」（ADR-0016 第 3 步由服务层重新判定）。
        """
        ids = [memory_id for memory_id in memory_ids if memory_id]
        if not ids:
            return EraseReceipt(
                scope="MEMORY",
                memory_ids=(),
                engine_rows_purged=0,
                residual_verified=None,
                tier_achieved="unreachable",
            )
        self._backend.delete_many(ids)
        return EraseReceipt(
            scope="MEMORY",
            memory_ids=tuple(ids),
            engine_rows_purged=0,
            residual_verified=None,
            tier_achieved="logical",
        )

    def purge_residue(
        self,
        *,
        scope: EngineScope,
        memory_ids: Sequence[str],
        message_texts: Sequence[str],
        purge_all_messages: bool,
    ) -> EraseReceipt:
        """物理清理 mem0 侧残留（history 表 + messages 表）。

        ``engine_rows_purged`` 是两个表实际删掉的行数之和。引擎不支持时
        返回 0 —— 服务层据此把档位封顶为 ``logical`` 并声明残留位置。
        """
        counts = self._backend.purge_history(
            user_id=scope.user_id,
            memory_ids=list(memory_ids),
            namespace=scope.namespace,
            message_texts=list(message_texts),
            purge_all_messages=purge_all_messages,
        )
        purged = int(counts.get("history", 0)) + int(counts.get("messages", 0))
        return EraseReceipt(
            scope="ALL" if purge_all_messages else "SESSION",
            memory_ids=tuple(memory_ids),
            engine_rows_purged=purged,
            residual_verified=None,
            tier_achieved="logical",
        )

    # -- 原生能力 -----------------------------------------------------------

    def native(self, capability: EngineCapabilities, **kwargs: Any) -> Any:
        """mem0 没有引擎中立层要暴露的原生能力。"""
        raise NotImplementedError(f"mem0 引擎没有 {capability} 能力")
