"""把旧式 ``MemoryBackend`` 包装成引擎中立端口 ``MemoryEngine``。

**这是过渡件，不是终点。** 它的存在只有一个理由：让服务层能逐步切到
新端口，而不必一次性改掉 93 个 Backend 测试替身（ADR-0016 第 3 步）。

两条路径都会经过它：

- 生产路径：``Mem0LibraryMemoryBackend`` → ``Mem0EngineAdapter``（真适配器）。
- 过渡路径：旧式后端（含测试替身）→ 本类。

本类**只翻译形状，不改行为**：旧后端拿到的参数与返回值原样传递。
特别是 ``explain`` —— 旧端口用 ``explain: bool`` 开关分数分解，
新端口用 ``SCORE_BREAKDOWN`` 能力表达。本类按旧后端自己声明的能力决定
要不要开 ``explain``，这样「后端不支持分数分解」这件事不会被这层翻译抹掉。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from thinkback.domain.admission import AdmissionFilter
from thinkback.domain.engine import (
    EngineCapabilities,
    EngineScope,
    EraseReceipt,
    RecallHit,
    WriteEvent,
)
from thinkback.domain.ports import MEMORY_LIST_PAGE_LIMIT
from thinkback.domain.proof import ScanOutcome, ScanRecord

#: 旧式 ``event`` 字段到中立 ``WriteKind`` 的映射（与 mem0 适配器一致）。
_EVENT_KIND: dict[str, str] = {
    "ADD": "created",
    "UPDATE": "updated",
    "DELETE": "removed",
}


class LegacyBackendEngine:
    """把旧式 ``MemoryBackend`` 包装成 ``MemoryEngine`` 端口。"""

    def __init__(self, backend: Any) -> None:
        self._backend = backend

    @property
    def engine_id(self) -> str:
        return str(getattr(self._backend, "engine_id", "") or type(self._backend).__name__)

    @property
    def capabilities(self) -> EngineCapabilities:
        getter = getattr(self._backend, "engine_capabilities", None)
        if getter is None:
            return EngineCapabilities(0)
        try:
            declared = getter() if callable(getter) else getter
        except Exception:  # noqa: BLE001 - 读取失败就当没声明
            return EngineCapabilities(0)
        if not isinstance(declared, EngineCapabilities):
            return EngineCapabilities(0)
        return declared

    # -- 写入 ---------------------------------------------------------------

    def retain(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        scope: EngineScope,
        metadata: Mapping[str, Any] | None = None,
        instructions: str | None = None,
        caller_extracted: bool = False,
    ) -> list[WriteEvent]:
        events = self._backend.add(
            [dict(message) for message in messages],
            user_id=scope.user_id,
            memory_scope_id=scope.memory_scope_id,
            metadata=dict(metadata) if metadata is not None else None,
            infer=not caller_extracted,
            prompt=instructions,
            # **不传 expiration_date**（ADR-0016 §4）：保留期由服务层管，
            # 引擎侧 TTL 语义各不相同，委托给引擎等于外包治理承诺。
            expiration_date=None,
        )
        return [_to_write_event(event) for event in events]

    # -- 检索 ---------------------------------------------------------------

    def recall(
        self,
        query: str,
        *,
        scope: EngineScope,
        limit: int,
        admission_filter: AdmissionFilter | None = None,
    ) -> list[RecallHit]:
        explain = EngineCapabilities.SCORE_BREAKDOWN in self.capabilities
        groups = admission_filter.groups_as_filters() if admission_filter else []
        if not groups:
            items = self._backend.search(
                query,
                user_id=scope.user_id,
                memory_scope_id=scope.memory_scope_id,
                limit=limit,
                threshold=0.0,
                explain=explain,
            )
            return [_to_recall_hit(item) for item in items]

        collected: dict[str, dict[str, Any]] = {}
        for group in groups:
            items = self._backend.search(
                query,
                user_id=scope.user_id,
                memory_scope_id=scope.memory_scope_id,
                limit=limit,
                threshold=0.0,
                explain=explain,
                filters=group,
            )
            for item in items:
                collected.setdefault(str(item.get("id", "")), item)
        return [_to_recall_hit(item) for item in collected.values()]

    # -- 改写 ---------------------------------------------------------------

    def update(self, memory_id: str, data: str, *, scope: EngineScope) -> None:  # noqa: ARG002
        """改单条记录的内容（旧端口的 ``update`` 不接受 scope）。"""
        self._backend.update(memory_id, data)

    # -- 点查与列举 ---------------------------------------------------------

    def point_lookup(self, memory_id: str, *, scope: EngineScope) -> WriteEvent | None:  # noqa: ARG002
        """按 ID 点查。

        旧端口的 ``get`` 不接受 scope（它按 ID 全局查），所以 ``scope``
        只用于接口一致性 —— 与 mem0 适配器的既有行为一致。
        """
        record = self._backend.get(memory_id)
        if not record:
            return None
        raw_metadata = record.get("metadata")
        return WriteEvent(
            memory_id=str(record.get("id", memory_id)),
            text=str(record.get("memory") or record.get("text") or ""),
            state="active",
            metadata=dict(raw_metadata) if isinstance(raw_metadata, Mapping) else {},
        )

    def bulk_list(self, *, scope: EngineScope, limit: int) -> list[WriteEvent]:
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
                metadata=(
                    dict(item["metadata"]) if isinstance(item.get("metadata"), Mapping) else {}
                ),
            )
            for item in items
        ]

    def list_by_source_refs(
        self, *, scope: EngineScope, round_ids: Sequence[str]
    ) -> tuple[WriteEvent, ...]:
        """按来源引用列出引擎侧记录（ADR-0027）。

        口径与 mem0 适配器一致：列出后按 ``metadata.source_refs`` 匹配，
        撞到单页上限就抛异常（不返回截断子集）。
        """
        wanted = {str(round_id) for round_id in round_ids if round_id}
        if not wanted:
            return ()

        items = self._backend.get_all(
            user_id=scope.user_id,
            memory_scope_id=scope.memory_scope_id,
            limit=MEMORY_LIST_PAGE_LIMIT,
        )
        if len(items) >= MEMORY_LIST_PAGE_LIMIT:
            raise RuntimeError(
                "legacy backend source-ref listing truncated: "
                f"{len(items)} records reached the page limit; "
                "cannot prove the sibling set is complete"
            )

        matched: list[WriteEvent] = []
        for item in items:
            raw_metadata = item.get("metadata")
            metadata = dict(raw_metadata) if isinstance(raw_metadata, Mapping) else {}
            refs = metadata.get("source_refs")
            if not isinstance(refs, list):
                continue
            if not any(
                isinstance(ref, Mapping) and str(ref.get("round_id", "")) in wanted for ref in refs
            ):
                continue
            matched.append(
                WriteEvent(
                    memory_id=str(item.get("id", "")),
                    text=str(item.get("memory") or item.get("text") or ""),
                    state="active",
                    metadata=metadata,
                )
            )
        return tuple(matched)

    # -- 擦除 ---------------------------------------------------------------

    def erase(self, memory_ids: Sequence[str], *, scope: EngineScope) -> EraseReceipt:  # noqa: ARG002
        self._backend.delete_many(list(memory_ids))
        return EraseReceipt(
            scope="MEMORY",
            memory_ids=tuple(memory_ids),
            engine_rows_purged=0,
            residual_verified=None,
            tier_achieved="logical",
        )

    def delete_scope(self, *, scope: EngineScope) -> tuple[str, ...]:
        """按作用域删全部记录，返回被删的 ID。"""
        deleted = self._backend.delete_all(
            user_id=scope.user_id,
            memory_scope_id=scope.memory_scope_id,
        )
        return tuple(str(item) for item in deleted if item)

    def purge_residue(
        self,
        *,
        scope: EngineScope,
        memory_ids: Sequence[str],
        message_texts: Sequence[str],
        purge_all_messages: bool,
    ) -> EraseReceipt:
        purged = self._backend.purge_history(
            user_id=scope.user_id,
            memory_ids=list(memory_ids),
            namespace=scope.namespace,
            message_texts=list(message_texts),
            purge_all_messages=purge_all_messages,
        )
        history_rows = int((purged or {}).get("history", 0) or 0)
        message_rows = int((purged or {}).get("messages", 0) or 0)
        supported = bool((purged or {}).get("supported", False))
        return EraseReceipt(
            scope="MEMORY",
            memory_ids=tuple(memory_ids),
            engine_rows_purged=history_rows + message_rows,
            history_rows=history_rows,
            message_rows=message_rows,
            residual_verified=None,
            # 后端不支持清引擎侧历史 → 「不可召回」那一档
            # （服务层据此封顶档位并声明残留位置）。
            tier_achieved="logical" if supported else "unreachable",
        )

    def scan_residue(
        self,
        *,
        scope: EngineScope,
        memory_ids: Sequence[str],
        message_texts: Sequence[str],
        purge_all_messages: bool,
    ) -> ScanRecord:
        """真实复核旧后端历史/消息表；后端没有扫描入口时返回未扫。"""
        scanner = getattr(self._backend, "scan_history", None)
        if not callable(scanner):
            return ScanRecord(
                location="engine_history",
                outcome=ScanOutcome.NOT_SCANNABLE,
                detail="legacy backend does not expose history scan",
            )
        result: ScanRecord = scanner(
            user_id=scope.user_id,
            memory_ids=list(memory_ids),
            namespace=scope.namespace or scope.memory_scope_id,
            message_texts=list(message_texts),
            purge_all_messages=purge_all_messages,
        )
        return result

    def native(self, capability: EngineCapabilities, **kwargs: Any) -> Any:
        raise NotImplementedError(f"旧式后端不支持原生能力 {capability.name}")


def _to_write_event(event: Mapping[str, Any]) -> WriteEvent:
    raw_kind = str(event.get("event", "")).upper()
    raw_metadata = event.get("metadata")
    return WriteEvent(
        memory_id=str(event.get("id", "")),
        text=str(event.get("memory") or event.get("text") or ""),
        kind=_EVENT_KIND.get(raw_kind, "created"),  # type: ignore[arg-type]
        state="active",
        metadata=dict(raw_metadata) if isinstance(raw_metadata, Mapping) else {},
    )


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
    raw_metadata = item.get("metadata")
    return RecallHit(
        memory_id=str(item.get("id", "")),
        text=str(item.get("memory") or item.get("text") or ""),
        score=float(raw_score) if isinstance(raw_score, int | float) else None,
        breakdown=parsed,
        metadata=dict(raw_metadata) if isinstance(raw_metadata, Mapping) else {},
    )
