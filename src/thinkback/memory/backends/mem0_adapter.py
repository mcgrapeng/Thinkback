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
- ``HYBRID_KEYWORD_SEARCH`` —— 有（Milvus 集合带 ``text`` + ``sparse``
  字段时跑 BM25 分路；集合没有 BM25 schema 时退化为纯语义并记 warning，
  readiness 在 schema 缺失时报 not_ready）。
- ``NATIVE_REFLECT`` / ``TEMPORAL_QUERY`` —— 没有。

擦除档位：适配器**不判定**档位。回执里的 ``tier_achieved`` 填 ``logical``，
由服务层按「能力 + 复核结果」重新判定（ADR-0016 第 3 步）。这里填
``logical`` 而不是 ``physical`` 是刻意的：适配器不知道调用方复核过没有，
更不该替治理层做这个判断。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Protocol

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


class Mem0EngineBackend(Protocol):
    """``Mem0EngineAdapter`` 实际用到的后端方法集合。

    **为什么要窄协议**：``MemoryBackend`` 端口把「记忆引擎」和「本地索引
    仓库」揉在一起（``add_memory_index`` / ``active_memories`` 等十几个
    仓库方法也在里面）。适配器只用其中 9 个引擎方法 —— 依赖窄协议，
    换一个引擎后端（Hindsight 等）只要实现这 9 个就能接上，不必继承
    整个 ``MemoryBackend``。
    """

    def add(self, *args: Any, **kwargs: Any) -> Any: ...
    def search(self, *args: Any, **kwargs: Any) -> Any: ...
    def get(self, *args: Any, **kwargs: Any) -> Any: ...
    def get_all(self, *args: Any, **kwargs: Any) -> Any: ...
    def update(self, *args: Any, **kwargs: Any) -> Any: ...
    def delete(self, *args: Any, **kwargs: Any) -> Any: ...
    def delete_many(self, *args: Any, **kwargs: Any) -> Any: ...
    def delete_all(self, *args: Any, **kwargs: Any) -> Any: ...
    def purge_history(self, *args: Any, **kwargs: Any) -> Any: ...


class Mem0EngineAdapter:
    """把 mem0 后端适配到 ``MemoryEngine`` 端口。"""

    def __init__(self, backend: Mem0EngineBackend) -> None:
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
            | EngineCapabilities.SOURCE_REF_LOOKUP
            | EngineCapabilities.RETRIEVE_FILTERS_BEFORE_TOPK
            # BM25 分路：Milvus 集合上有 ``text`` + ``sparse`` 字段时 mem0
            # 会跑词面检索并并进语义结果（``mem0_library.py`` 的
            # ``_merge_keyword_hits``）。集合没有 BM25 schema 时**退化成纯
            # 语义**（记 warning，不静默）。
            #
            # 声明这一位的前提是「默认部署真的有第二路信号」——Milvus 是
            # mem0 适配器的默认存储，而 ADR-0007 预建的集合带 BM25 schema。
            # 退化到纯语义时 readiness 会在集合 schema 缺失时报 not_ready
            # （``check_milvus``），所以「声明了但实际没有」这个窗口是
            # 启动期可见的，不是静默降级。
            | EngineCapabilities.HYBRID_KEYWORD_SEARCH
        )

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
        """写入并返回类型化的写入结果。

        ``caller_extracted=True`` → ``infer=False``（引擎不再抽一遍）。
        这个开关**必须**与 ``CALLER_EXTRACTION`` 能力声明一致：
        声明了能力却在实现里忽略它，调用方抽好的事实会被引擎的 LLM 二次抽取，
        而二次抽取的结果不受 Thinkback 的归属校验保护。

        **不再向 mem0 传 ``expiration_date``**（ADR-0016 §4）：到期日由服务层
        自己管（``metadata["expires_at"]`` + 本地索引过滤 + 保留期作业）。

        顺带消掉一个语义不一致：mem0 的 TTL 判定是
        ``expiration_date < 今日``（**到期日当天仍可见**），Thinkback 的本地
        索引是**到期日当天结束即过期**。两边差一天，对外行为由更严的本地
        索引决定 —— 所以移除引擎 TTL 不改变对外行为。
        """
        events = self._backend.add(
            [dict(message) for message in messages],
            user_id=scope.user_id,
            memory_scope_id=scope.memory_scope_id,
            metadata=dict(metadata) if metadata is not None else None,
            infer=not caller_extracted,
            prompt=instructions,
        )
        return [self._to_write_event(event) for event in events]

    @staticmethod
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

    # -- 检索 ---------------------------------------------------------------

    def recall(
        self,
        query: str,
        *,
        scope: EngineScope,
        limit: int,
        admission_filter: AdmissionFilter | None = None,
    ) -> list[RecallHit]:
        """语义检索。

        ``explain=True``：拿 mem0 的分数分解（semantic / bm25 / entity），
        否则 BM25 与 entity 的贡献在服务侧不可观测（ADR-0003）。

        ``admission_filter`` 是准入条件（ADR-0022）。mem0 的 Milvus 后端
        只能表达**顶层标量等值**（它的 ``_create_filter`` 明确拒绝 ``$or``
        与 ``in``），所以「标量组的并集」落成**每个组一次查询**，
        结果合并。

        **过滤仍然发生在 ANN 之前**：每次查询都带着自己的等值条件进
        Milvus，越权记录不会占用 top-k 名额 —— 这正是 ADR-0022 §2 要的
        形态（「取回后裁剪」会把名额浪费在越权记录上）。

        **threshold 显式传 0.0**：不传的话 mem0 会用它自己的默认值 0.1
        （``_search_vector_store`` 把 ``None`` 也回退成 0.1），于是引擎侧
        多出一道服务层看不见的分数门 —— 服务层的 ``l3_score_threshold``
        （默认 0.5）是取回之后才判的，管不到引擎侧这道 0.1。过渡桥
        ``LegacyBackendEngine`` 一直传 0.0，同一端口两个实现因此召回到不同
        的集合；这里对齐，让「分数门」只由服务层那一个参数决定。
        """
        groups = admission_filter.groups_as_filters() if admission_filter else []
        if not groups:
            items = self._backend.search(
                query,
                user_id=scope.user_id,
                memory_scope_id=scope.memory_scope_id,
                limit=limit,
                threshold=0.0,
                explain=True,
            )
            return [self._to_recall_hit(item) for item in items]

        collected: dict[str, dict[str, Any]] = {}
        for group in groups:
            items = self._backend.search(
                query,
                user_id=scope.user_id,
                memory_scope_id=scope.memory_scope_id,
                limit=limit,
                threshold=0.0,
                explain=True,
                filters=dict(group),
            )
            for item in items:
                collected.setdefault(str(item.get("id", "")), item)
        # 多组结果的顺序按首次命中定（先命中的组先得），不重排 ——
        # 引擎已经按相关度排好了，重排会引入第二套排序口径。
        return [self._to_recall_hit(item) for item in collected.values()]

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
        raw_metadata = item.get("metadata")
        return RecallHit(
            memory_id=str(item.get("id", "")),
            text=str(item.get("memory") or item.get("text") or ""),
            score=score,
            breakdown=parsed,
            metadata=dict(raw_metadata) if isinstance(raw_metadata, Mapping) else {},
        )

    # -- 改写 ---------------------------------------------------------------

    def update(self, memory_id: str, data: str, *, scope: EngineScope) -> None:  # noqa: ARG002
        """改单条记录的内容。

        mem0 的 ``update`` 按记录 ID 走，**不校验 scope** —— 隔离由服务层
        保证（调用方只会传自己 scope 内写出的 ID）。
        """
        self._backend.update(memory_id, data)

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
                metadata=(
                    dict(item["metadata"]) if isinstance(item.get("metadata"), Mapping) else {}
                ),
            )
            for item in items
        ]

    def list_by_source_refs(
        self, *, scope: EngineScope, round_ids: Sequence[str]
    ) -> tuple[WriteEvent, ...]:
        """按来源引用（轮次 ID）列出引擎侧记录。

        一轮对话会抽出多条事实，本地索引只留一条，其余是「暗数据」——
        引擎侧有、本地没有。不把它们找出来，按条/按会话擦除就删不干净
        （ADR-0027）。

        **实现口径**：mem0 没有「按 metadata 数组成员过滤」的能力
        （``_create_filter`` 只支持顶层标量等值），所以这里列出该 scope
        的记录后在**适配器层**按 ``metadata.source_refs`` 匹配。

        **截断不隐瞒**：列出的条数达到引擎单页上限时抛异常 —— 调用方
        会把它当作「无法证明已删」而让擦除失败重试；返回截断的子集会让
        擦除谎报完成。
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
            # 列出条数撞到单页上限：后面的记录没被看到，不能拿这个结果
            # 声称「同源记录已找全」。
            raise RuntimeError(
                "mem0 source-ref listing truncated: "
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
            hit = any(
                isinstance(ref, Mapping) and str(ref.get("round_id", "")) in wanted for ref in refs
            )
            if not hit:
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

    def delete_scope(self, *, scope: EngineScope) -> tuple[str, ...]:
        """按作用域删全部记录，返回被删的 ID。

        mem0 的 ``delete_all`` 返回被删的 ID 列表 —— 暗数据（抽取后索引
        失败的记录）也在里面，调用方要按这些 ID 清引擎侧原文。
        """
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
        history_rows = int(counts.get("history", 0))
        message_rows = int(counts.get("messages", 0))
        supported = bool(counts.get("supported", False))
        return EraseReceipt(
            # 擦除范围由**调用方**决定，不由「是否清空消息」推断 ——
            # 清空消息是「删多少」的事，范围是「删谁的」的事，两者不是一回事。
            scope="MEMORY",
            memory_ids=tuple(memory_ids),
            engine_rows_purged=history_rows + message_rows,
            history_rows=history_rows,
            message_rows=message_rows,
            residual_verified=None,
            # 支持清理给 logical（档位由服务层复核后判定）；不支持清理由
            # 服务层据此封顶为 unreachable —— 与 legacy bridge 同一口径。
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
        """真实复核 mem0 历史/消息表（ADR-0024）；无扫描能力时诚实降级。"""
        scanner = getattr(self._backend, "scan_history", None)
        if not callable(scanner):
            return ScanRecord(
                location="engine_history",
                outcome=ScanOutcome.NOT_SCANNABLE,
                detail="backend does not expose history scan",
            )
        result: ScanRecord = scanner(
            user_id=scope.user_id,
            memory_ids=list(memory_ids),
            namespace=scope.namespace or scope.memory_scope_id,
            message_texts=list(message_texts),
            purge_all_messages=purge_all_messages,
        )
        return result

    # -- 原生能力 -----------------------------------------------------------

    def native(self, capability: EngineCapabilities, **kwargs: Any) -> Any:
        """mem0 没有引擎中立层要暴露的原生能力。"""
        raise NotImplementedError(f"mem0 引擎没有 {capability} 能力")
