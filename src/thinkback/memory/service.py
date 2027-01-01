"""P0 memory service workflows aligned with the three-layer architecture.

本模块是应用层编排器：领域策略（安全门禁 / 槽位抽取 / 召回去重 / 摘要）
已下沉到 ``thinkback.domain``，存储与 mem0 适配在
``thinkback.memory.repositories`` / ``thinkback.memory.backends``。
"""

from __future__ import annotations

import base64
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import suppress
from contextvars import copy_context
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from functools import partial
from hashlib import sha256
from threading import Event, RLock, Thread
from typing import Any, Literal

from loguru import logger

from thinkback.domain.admission import (
    ACL_AUDIENCE_KEY,
    ACL_REDACT_KEY,
    ACL_VISIBILITY_KEY,
    AdmissionContext,
    AdmissionFilter,
    AdmissionLayer,
    SuggestedAction,
    is_redact_marked,
)
from thinkback.domain.attribution import resolve_attribution, verify_grounding
from thinkback.domain.classification import (
    assert_storable,
    resolve_classification,
    strictest_classification,
)
from thinkback.domain.engine import (
    RERANK_SCORE_KEY,
    EngineCapabilities,
    EngineScope,
    EraseReceipt,
    MemoryEngine,
    RecallHit,
    WriteEvent,
)
from thinkback.domain.entities import (
    memory_is_expired,
    memory_is_processing_stopped,
    memory_is_quarantined,
)
from thinkback.domain.entity_edges import ENTITY_KIND_ATTRIBUTE, extract_entity_names
from thinkback.domain.erase import derive_erase_tier
from thinkback.domain.errors import (
    L3WriteUnverifiedError,
    TaskLockExhaustedError,
    TaskStaleWriteError,
)
from thinkback.domain.language import detect_language
from thinkback.domain.memory_types import (
    MemoryTypeRegistry,
    MemoryTypeSpec,
    default_registry,
    extract_attribute_name,
)
from thinkback.domain.policy_validation import conflict_policy_findings
from thinkback.domain.ports import (
    MEMORY_LIST_PAGE_LIMIT,
    HistorySource,
    MemoryBackend,
    MemoryRepository,
)
from thinkback.domain.prompts import DEFAULT_EXTRACTION_INSTRUCTIONS, build_extraction_prompt
from thinkback.domain.proof import EraseProof, ProofBuilder, ScanOutcome, ScanRecord
from thinkback.domain.recall_policy import dedupe_and_clip
from thinkback.domain.safety import (
    messages_are_restricted_or_unsafe,
    restricted_reason,
    text_is_restricted_or_unsafe,
)
from thinkback.domain.slots import (
    canonical_memory_text,
    canonical_memory_text_from_source,
    context_terms,
    is_backend_managed_memory_id,
    is_local_index_memory_id,
    is_same_source_local_p0_memory,
    local_index_memory_text,
    memory_conflict_slot,
    memory_context_allowed,
    memory_supported_by_source,
    p0_canonical_memories_from_source,
    query_conflict_slot,
    query_conflict_slots,
    round_order,
    should_extract_to_l3,
    source_canonical_memory_text,
    source_cursor,
    source_cursor_from_refs,
)
from thinkback.domain.summarization import SummaryComposer
from thinkback.domain.trust import TRUST_SYSTEM, TRUST_TRUSTED, TRUST_UNTRUSTED
from thinkback.infra.structured_logging import LOGGER_MEMORY
from thinkback.memory.backends.legacy_bridge import LegacyBackendEngine
from thinkback.memory.consolidator import ENTITY_KIND_OBSERVATION_OF, MemoryConsolidator
from thinkback.memory.decay import MemoryDecaySweeper
from thinkback.memory.erase_scanner import scan_local_index_repository
from thinkback.memory.l2_refresh import L2BackgroundRefresher
from thinkback.memory.l3 import L3WriteExecutor
from thinkback.memory.own_extraction import OwnExtractionResult
from thinkback.memory.repositories import (
    InMemoryMemoryRepository,
    JournalEntry,
    SqlAlchemyMemoryRepository,
    TaskEntry,
    request_fingerprint,
    source_ref_key,
)
from thinkback.memory.schemas import (
    DEFAULT_NAMESPACE,
    AdminMemoryItem,
    AppendMemoryRequest,
    AppendMemoryResponse,
    ComplianceExportResponse,
    ComplianceMemoryEntry,
    DataClassification,
    DeleteMemoryRequest,
    DeleteMemoryResponse,
    DeleteScope,
    EraseProofDetail,
    EraseTierDetail,
    GetMemoryResponse,
    ListMemoriesResponse,
    ListMemoryTypesResponse,
    ManagedMemoryItem,
    MemoryItem,
    MemoryStatus,
    MemoryType,
    MemoryTypeInfo,
    MessageRole,
    OperationType,
    RebuildMemoryRequest,
    RebuildMemoryResponse,
    RecallMemoryRequest,
    RecallMemoryResponse,
    SourceType,
    SummaryState,
    TaskResponse,
    TaskStatus,
    UpdateMemoryRequest,
    UpdateMemoryResponse,
)
from thinkback.memory.task_state import is_dead_letter, is_finalized, is_retryable

# 拼接摘要用的轮次窗口：summarize_rounds 只取最后 10 轮，
# 这里多留 40 轮余量以容忍被排除（已删除/被取代）的轮次占位。
SUMMARY_ROUNDS_WINDOW = 50

# 自建抽取的注入形态：``(messages, instructions) -> OwnExtractionResult``。
# 与 ``l2_summary_composer`` 同口径（可注入的 callable），测试里不需要真 LLM。
# 放在这里而不是 import 时从 own_extraction 取：service 只依赖这个形状，
# 不依赖抽取器的实现细节。
OwnExtractor = Callable[[list[dict[str, Any]], str], OwnExtractionResult]

# 请求 metadata 里的保留键：由 Thinkback 自己解释（类型、分类、来源、
# 抽取开关等）。其余键视为调用方的自定义业务属性，原样保留。
_RESERVED_METADATA_KEYS = frozenset(
    {
        "backend_categories",
        "data_classification",
        "expires_at",
        "extraction_prompt_version",
        "extractor",
        "force_extract",
        "language",
        "memory_type",
        "policy_version",
        "source_text",
        "source_timestamp",
        "source_type",
        "trust_level",
        "quarantined",
        "quarantine_reason",
        "processing_stopped",
        "processing_stopped_at",
        "processing_stopped_reason",
        # 可见性标签（ADR-0022）：已经在顶层落过一份，不再重复进
        # ``custom_metadata``（那里是嵌套子字典，向量库过滤不了）。
        ACL_AUDIENCE_KEY,
        ACL_VISIBILITY_KEY,
        ACL_REDACT_KEY,
    }
)


class _BackendDeleteSync:
    """H-3: sync 模式下 backend.delete 的延迟执行包装。

    把 ``self.backend.delete(memory_id)`` 从 _index_mutation_lock 持锁期
    推迟到锁外执行。持锁期间只收集 ``_BackendDeleteSync`` 列表，锁外由
    ``delete()`` 调度器统一执行 ``callback()``，这样 mem0 网络 I/O 不会
    串行化其他同 user L3 写。
    """

    __slots__ = ("memory_id", "callback")

    def __init__(self, memory_id: str, callback: Callable[[], None]) -> None:
        self.memory_id = memory_id
        self.callback = callback

    def __call__(self) -> None:
        self.callback()


class _BackendUpdate:
    """H-3: 锁外执行的 backend.update 延迟回调。

    与 ``_BackendDeleteSync`` 对称：锁内只 append 到 pending list，
    锁外由 ``_run_backend_writes`` 调用 ``__call__`` 执行 mem0 网络写。

    N-6（W-1 修订）: 必须走 ``self.backend.update(...)`` 而不是
    ``self.backend._call("update", ...)``。``Mem0LibraryMemoryBackend.update``
    内部同样经 ``_call`` 把 mem0 异常包装为统一的
    ``RuntimeError("mem0 library update failed: ...")``（异常语义不变），
    并额外承担「紧邻 add 的 pk 点查可见性窗口」退避重试 —— 直接调
    ``_call`` 会绕过该重试，让本地索引与向量库内容分叉（真实链路
    复现过，见 DEBUG_REPORT W-1）。
    """

    __slots__ = ("memory_id", "data", "callback")

    def __init__(self, memory_id: str, data: str, callback: Callable[[], None]) -> None:
        self.memory_id = memory_id
        self.data = data
        self.callback = callback

    def __call__(self) -> None:
        self.callback()


#: 中立 ``WriteKind`` → 索引层沿用的旧 ``event`` 词汇。
#:
#: 索引层（``_index_l3_event``）历史上吃的是 mem0 的 ``{"id","memory","event"}``
#: 字典，且按 ``event ∈ {ADD, UPDATE, DELETE}`` 分流。ADR-0016 第 3 步把
#: **引擎调用**切到类型化端口，但**索引层暂不改** —— 它要动的面太大
#: （冲突裁决、遮罩回滚、P0 白名单都在里面）。
#:
#: 所以在端口与索引层之间留这一层转换：端口负责类型安全，索引层保持
#: 既有契约。转换是**单向且无损的**（``WriteKind`` 的三个取值与
#: ``ADD/UPDATE/DELETE`` 一一对应），所以不存在「信息在转换里丢了」的问题。
_KIND_TO_EVENT: dict[str, str] = {
    "created": "ADD",
    "updated": "UPDATE",
    "removed": "DELETE",
}

#: 归属门禁的会话基线取最近多少轮。
#:
#: 取最近而不取全部：基线越大，每次写入要拼的文本越长（拖慢写入），也会把
#: 早已作废的事实重新变成「有来源」。20 轮足够覆盖跨轮次建立的实体
#: （人名全称、项目代号、时间线）。
_ATTRIBUTION_BASELINE_ROUNDS = 20


def _write_event_to_index_dict(event: WriteEvent) -> dict[str, Any]:
    """把端口的类型化写入结果转成索引层沿用的字典形状。

    **``metadata`` 必须一起带过去**：重试对账（``_prefetch_backend_events``）
    要从后端行的 ``metadata.source_refs`` 里找回上次写入的事实 ——
    少了它，重试会重复抽取、重复计费，并产生两条冲突事实。
    """
    return {
        "id": event.memory_id,
        "memory": event.text,
        "event": _KIND_TO_EVENT.get(event.kind, "ADD"),
        "metadata": dict(event.metadata),
    }


def _erase_receipt_to_purged(receipt: EraseReceipt) -> dict[str, int]:
    """把端口的擦除回执转成擦除流程沿用的 ``purged`` 字典。

    形状与旧的 ``MemoryBackend.purge_history`` 返回值一致：
    ``{"history": n, "messages": n, "supported": bool}``。

    ``history`` 与 ``messages`` 在回执里是分开的两栏
    （``EraseReceipt.history_rows`` / ``message_rows``），所以这个转换
    是**无损的**：抽取历史与原始消息的行数各自回到自己的位置。
    """
    return {
        "history": receipt.history_rows,
        "messages": receipt.message_rows,
        "supported": receipt.tier_achieved != "unreachable",
    }


def _backend_capabilities(backend: Any) -> EngineCapabilities:
    """读后端的能力声明；没声明就是「无强制能力」。

    保守方向很重要：老式后端与测试替身不声明能力，服务层必须按「缺能力」
    处理（跳过回读校验、擦除档位封顶为「逻辑删除」），而不是因为「它有
    get 方法」就当它什么都会。

    属性缺失、类型不对、读取抛错 —— 三种情况都归到「无能力」。
    """
    try:
        getter = getattr(backend, "engine_capabilities", None)
    except Exception:  # noqa: BLE001 - 属性读取抛错就当没声明
        return EngineCapabilities(0)
    if getter is None:
        return EngineCapabilities(0)
    try:
        declared = getter() if callable(getter) else getter
    except Exception:  # noqa: BLE001 - 能力声明读不出来就当没声明
        return EngineCapabilities(0)
    if not isinstance(declared, EngineCapabilities):
        return EngineCapabilities(0)
    return declared


def _memory_valid_sort_key(memory: Any) -> float:
    """``valid_at`` 排序键：None（遗留行）视为最老，退化为 epoch 0。"""

    valid_at = getattr(memory, "valid_at", None)
    if valid_at is None:
        return 0.0
    return float(valid_at.timestamp())


def _audience_from_mapping(metadata: Any) -> dict[str, str]:
    """从一份 metadata 里取受众标签（ADR-0022）。

    **没找到标签就返回空 dict** —— 准入层把「没有令牌」当**挡住**处理
    （fail-closed），而不是「当成公开」。

    这是 L1 / L2 / L3 / 槽位回填四条路径**共用的唯一判定入口**：
    判定口径分散在四处，迟早会有一处漏掉（漏掉的那处就是绕过准入的旁路）。
    """
    if not isinstance(metadata, dict):
        return {}
    audience = metadata.get(ACL_AUDIENCE_KEY)
    if not audience:
        return {}
    return {ACL_AUDIENCE_KEY: str(audience)}


def _index_metadata(memory: Any) -> dict[str, Any]:
    """本地索引行的 metadata（**原样**返回，不做 ACL 投影）。

    与 :func:`_audience_metadata` 不同：那里只取受众令牌用于**准入判定**；
    这里要的是整份 metadata，用于判定 ``acl_redact`` 这类标记。
    """
    metadata = getattr(memory, "metadata", None)
    return metadata if isinstance(metadata, dict) else {}


def _audience_metadata(memory: Any) -> dict[str, str]:
    """取本地索引行的受众标签（ADR-0022）。

    写入时受众令牌落在索引行的 ``metadata`` 里（顶层标量）。
    这条路径不经引擎（本地精确回填），所以引擎侧的过滤条件在这里完全
    不起作用 —— 漏掉判定就是一条绕过准入的旁路。
    """
    return _audience_from_mapping(getattr(memory, "metadata", None))


class _RebuildDeleteCutoffs:
    """单次 rebuild 的删除截止时间快照。

    delete-all 截止对整个 user+scope 只算一次；session 截止按 session_id
    惰性记忆。替代旧路径"每个回合各做一次 list_memories 全量扫描"的
    O(rounds × memories) 行为 —— 大用户 rebuild 会阻塞仓储事件循环，
    把其他用户的 DB 操作拖到 30s 超时。
    """

    def __init__(self, service: MemoryService, user_id: str, memory_scope_id: str) -> None:
        self._service = service
        self._user_id = user_id
        self._memory_scope_id = memory_scope_id
        self._delete_all_cutoff = service._delete_all_cutoff(user_id, memory_scope_id)
        self._session_cutoffs: dict[str, datetime | None] = {}

    def allows(self, entry: JournalEntry) -> bool:
        """回合是否晚于所有删除墓碑截止（晚于 = 未被删除屏障拦截）。"""
        if self._delete_all_cutoff is not None and not self._service._round_is_after_timestamp(
            entry.source_timestamp, self._delete_all_cutoff
        ):
            return False
        if entry.session_id not in self._session_cutoffs:
            self._session_cutoffs[entry.session_id] = self._service._session_delete_cutoff(
                self._user_id, self._memory_scope_id, entry.session_id
            )
        session_cutoff = self._session_cutoffs[entry.session_id]
        return session_cutoff is None or self._service._round_is_after_timestamp(
            entry.source_timestamp, session_cutoff
        )


def _rerank_score_of(item: RecallHit) -> float | None:
    """引擎给出的重排分（ADR-0038）；没有就返回 ``None``。

    **不猜**：只有引擎自己在分数分解里给了这个键，才认为它做了相关性判断。
    服务层自己算一个「重排分」会是「看起来有排序、其实是我们编的」。
    """

    details = item.breakdown
    if not isinstance(details, dict):
        return None
    value = details.get(RERANK_SCORE_KEY)
    if isinstance(value, int | float):
        return float(value)
    return None


class MemoryService:
    """三层记忆服务核心编排器

    架构概览（write -> recall -> delete/rebuild）：

    写入流程：append(request)
      1. 幂等检查：round_id 是否已处理过
      2. 内容安全检查：是否包含敏感内容
      3. L1 更新：存储原始回合到 L1 短期缓存
      4. L3 写入：调用后端提取长期记忆
         - 同步模式：立即阻塞执行
         - 异步模式：提交到后台线程池，返回 deferred 状态
      5. 本地索引：记录 L3 后端返回的记忆 ID 和反链
      6. L2 缓存失效：摘要可能过期

    召回流程：recall(request)
      1. 读取 L1：最近 N 轮对话
      2. 读取 L2：会话摘要（若有效则返回，若陈旧则标记降级）
      3. 读取 L3：通过后端语义检索+本地索引去重
      4. 去重+裁剪：基于 token_budget 做 LRU 去重和截断
      5. 返回：按 L1->L2->L3 优先级排序

    删除流程：delete(request)
      1. 删除范围检查：单条/会话/全局
      2. 标记 L1：轮次删除墓碑
      3. 删除 L3：后端异步清理，本地索引标记 DELETED
      4. 添加删除屏障：墓碑记录，用于阻止重建时的漂移
      5. L2 标记 DIRTY：需要重建

    重建流程：rebuild(request)
      1. 历史一致性检查：如果提供了外部版本号
      2. 清理陈旧数据：删除源引用已被删除的 L3 记忆
      3. 重新提取 L3：对覆盖不足的回合
      4. 重建 L2：从最新回合重新摘要
      5. 异步后台完成
    """

    name = "thinkback"
    LONG_TERM_SCOPE_ID = "thinkback"
    # N-3: 单个 task 的最大重试次数。retry_count 达到上限后写入 DEAD_LETTER
    # 并抛出 RuntimeError，阻止客户端无限重试。保守值 5 与上游 SDK 默认对齐。
    MAX_RETRIES = 5

    def __init__(
        self,
        *,
        repository: MemoryRepository,
        backend: MemoryBackend,
        engine: MemoryEngine | None = None,
        history_source: HistorySource | None = None,
        mem0_infer_facts: bool = True,
        rerank_enabled: bool = False,
        registry_provider: Callable[[str], MemoryTypeRegistry] | None = None,
        l3_write_mode: Literal["sync", "async"] = "sync",
        l3_executor: ThreadPoolExecutor | None = None,
        l3_executor_workers: int = 2,
        l3_max_pending_tasks: int = 64,
        l3_queue_wait_seconds: float = 0.25,
        l2_summary_composer: SummaryComposer | None = None,
        l2_refresh_interval_rounds: int = 5,
        decay_sweeper: MemoryDecaySweeper | None = None,
        consolidator: MemoryConsolidator | None = None,
        task_heartbeat_seconds: float = 60.0,
        verify_l3_writes: bool = True,
        verify_l3_write_retry_delays: tuple[float, ...] = (0.5, 1.0, 2.0),
        attribution_mode: Literal["off", "shadow", "enforce"] = "enforce",
        extraction_mode: Literal["mem0", "own"] = "mem0",
        own_extractor: OwnExtractor | None = None,
        admission_layer: AdmissionLayer | None = None,
    ) -> None:
        """初始化记忆服务的核心依赖与运行边界。

        参数：
          repository: L1/L2/L3 本地索引的存储层（内存或 SQLAlchemy）
          backend: L3 后端实现（向量库、语义检索）
          history_source: 可选的外部历史源，用于重建时的数据回放
          l3_write_mode:
            - "sync": 写入时立即调用后端，返回前完成
            - "async": 写入时提交后台，立即返回 deferred 状态
          l3_executor: 自定义的 ThreadPoolExecutor；为 None 时自动创建
          l3_executor_workers: 后台执行器线程数
          l3_max_pending_tasks: L3 后台写入队列最大容量（限流保护）
          l3_queue_wait_seconds: 队列满时的等待超时
          l2_summary_composer: L2 LLM 综合摘要合成器；None = L2 保持拼接降级（V1 行为）
          l2_refresh_interval_rounds: L2 去抖间隔（每作用域累计 N 个 append 触发刷新）
          decay_sweeper: 遗忘 decay 清扫器；None = 不启用（默认，V1 行为）
          verify_l3_writes: 写入后回读校验（默认开）。挡的是引擎**静默失败**：
            mem0ai/mem0#7997（写失败仍返回 ADD）、#8201（实体链接失败被吞）。
            关掉它等于恢复「引擎报成功就信」的行为。
          verify_l3_write_retry_delays: 回读不可见时的退避秒数。Milvus growing
            segment 的 pk 点查在写入后短窗口内不可见（真实复现，见
            ``Mem0LibraryMemoryBackend.update`` 注释），不重试会把正常写入判成失败。
          attribution_mode: 事实归属门禁的模式。
            - ``off``：不调用门禁（应急回滚，零开销）
            - ``shadow``：跑一遍但**不拦截**，只记录「会拒掉哪些」——
              上线前的误杀观测用
            - ``enforce``（默认）：拦截未接地的事实（跳过本地索引，不物理删除）。
              默认值由 shadow 切过来，依据是 2026-12-08 真实栈门禁（commit fe99d1f）：
              半导体语料（MA6000 / 28nm / Neovim）零拒绝，反向注入编造数字
              （user 只说「产线正常」、候选编出「良率 99.5%」）被正确拦下。
          extraction_mode: 谁来做事实抽取。
            - ``mem0``（默认）：引擎抽取（``infer=True``），现网行为
            - ``own``：Thinkback 自己调 LLM 抽取，mem0 退化为纯向量存储
              （``infer=False``）。拿回抽取权才能做归属校验与精确的
              degraded 归因。**默认不切**：抽取质量需真实栈 A/B 评测背书。
          own_extractor: ``extraction_mode="own"`` 时必填的抽取入口
            ``(messages, instructions) -> OwnExtractionResult``。缺它时
            构造期就报错 —— 不允许「声明了 own 却静默回退到 mem0」。

        核心不变量：
        - repository 和 backend 作为依赖，必须提供
        - L3 异步写入由 BoundedSemaphore 限流，防止队列爆炸
        - L1/L2 缓存 TTL 保证读的"最终一致性"
        """
        self.repository = repository
        self.backend = backend
        # 引擎中立端口（ADR-0016 第 3 步）。
        #
        # 调用方可以直接注入引擎（生产路径：``Mem0EngineAdapter``）；
        # 没注入时把旧式 backend 包一层桥接（过渡路径：测试替身与
        # 尚未迁移的调用方）。两条路径共用同一套端口方法，
        # 所以服务层不关心底下是谁。
        # **注入的引擎不缓存**：``self.backend`` 在构造后仍可能被替换
        # （测试替身靠这个注入慢后端/故障后端），如果这里把桥接件固化下来，
        # 替换 backend 就不生效 —— 端口与后端会各说各话。
        # 所以走属性：每次访问按**当前** backend 解析。
        self._engine = engine
        self.history_source = history_source
        # 引擎能力声明（ADR-0016）。后端不声明时是「无强制能力」——
        # 保守：服务层按「缺能力」处理，而不是假设它什么都会。
        # 实际取值走 ``engine_capabilities`` 属性（跟随当前 engine）。
        # 记忆类型注册表：按 namespace 生效；未注入时用内置默认注册表。
        self._registry_provider = registry_provider or (lambda _namespace: default_registry())
        # V2.1 瘦身：删除 ttl 读缓存（_active_memory_cache / _summary_cache）。
        # 之前每次写路径都 invalidate，cache lifetime ≈ 0；唯一受益的是"读-读-读"
        # 无穿插写的突发场景，但 mem0 读延迟 ~50ms，cache 收益不抵复杂度。
        # 后续如需热读缓存，加在仓库层（SQLite materialized view 或专用 KV），
        # 不放服务层。
        self.mem0_infer_facts = mem0_infer_facts
        # 候选池内重排（B5 第 1 步）。默认关：重排会改变召回结果。
        self.rerank_enabled = rerank_enabled
        # 写入后回读校验（P0）：引擎谎报成功时不得把未落盘的记忆当事实。
        # 口径与擦除复核 ``_present_backend_ids`` 同源 —— 宁可任务失败重试，
        # 也不谎报完成。
        self.verify_l3_writes = verify_l3_writes
        self.verify_l3_write_retry_delays = verify_l3_write_retry_delays
        # 事实归属门禁：默认 enforce（2026-12-08 真实栈门禁验证零误杀后切过来）。
        # shadow 保留给误杀观测，应急回滚用 off。
        self.attribution_mode = attribution_mode
        # 抽取权归属：默认 mem0（不改变现网行为），own 需真实栈 A/B 评测背书。
        # 声明了 own 却没给抽取器 ⇒ 构造期报错，不允许静默回退（那会把
        # 「自建抽取没接上」伪装成「mem0 抽取正常」）。
        if extraction_mode == "own" and own_extractor is None:
            raise ValueError(
                "extraction_mode='own' requires own_extractor; "
                "refusing to silently fall back to mem0 extraction"
            )
        self.extraction_mode = extraction_mode
        self.own_extractor = own_extractor
        # 召回准入层（ADR-0022）。None = 不启用准入（请求里也没带
        # requester 时同样不启用）。启用后由请求里的 ``requester`` 身份
        # 驱动判定；判定不可用时 **fail-closed**（返回空集，不是全集）。
        self.admission_layer = admission_layer
        # 最近一次 _add_l3_from_messages 的拒记录（append 写进 task.result 用）。
        self._last_attribution_rejected: list[dict[str, Any]] = []
        self.l3_write_mode = l3_write_mode
        # 后台写入期间刷新任务行的间隔：必须显著小于孤儿回收阈值，
        # 否则健康的长任务会被误判成孤儿。
        self.task_heartbeat_seconds = task_heartbeat_seconds
        self.l3_executor_workers = l3_executor_workers
        self.l3_max_pending_tasks = l3_max_pending_tasks
        self.l3_queue_wait_seconds = l3_queue_wait_seconds
        # L3 后台写基础设施（线程池生命周期 / 容量限流 / future 记账）独立成
        # L3WriteExecutor；executor 生命周期规则（caller 注入则不由本服务关闭）
        # 与报错文案保持不变，见 memory/l3.py。
        self._l3 = L3WriteExecutor(
            executor=l3_executor,
            workers=l3_executor_workers,
            max_pending_tasks=l3_max_pending_tasks,
            queue_wait_seconds=l3_queue_wait_seconds,
        )
        self._index_mutation_lock = RLock()
        # Serializes every read-modify-write on a task's status/result so that
        # concurrent cleanup completions, registrations and the synchronous
        # finalization in delete()/rebuild() cannot lose updates. The SQLAlchemy
        # repository rebuilds a fresh TaskEntry per get_task and overwrites the
        # whole row on save_task, so a lock spanning the full get->mutate->save
        # sequence is required (object identity alone is not enough).
        self._task_status_lock = RLock()
        # L2 LLM 综合摘要后台刷新（P0）：composer 为 None 时完全不启用，
        # L2 保持拼接式降级实现；启用时复用 L3 后台线程池。
        # P2#7 遗忘 decay：默认不构造（开关在 dependencies 侧按配置注入）。
        self._decay_sweeper = decay_sweeper
        # L3 后台巩固（执行规格 §4 c）：None = 不启用（默认）。
        self._consolidator = consolidator

        def _reserve_l2_capacity(wait_seconds: float | None = None) -> None:
            """L2 与 L3 共用同一个队列预算。

            L2 走的是 append 请求线程，所以拿不到就延后（wait_seconds=0），
            绝不在这里等：等 5 秒会把 append 变成慢请求。
            """

            self._l3.reserve_write_slot(wait_seconds)

        self._l2_refresher: L2BackgroundRefresher | None = (
            L2BackgroundRefresher(
                repository=repository,
                composer=l2_summary_composer,
                executor=self._l3.executor,
                refresh_interval_rounds=l2_refresh_interval_rounds,
                on_refreshed=lambda _u, _s: None,  # V2.1：cache 已删，no-op
                reserve_capacity=_reserve_l2_capacity,
                release_capacity=self._l3.release_write_slot,
            )
            if l2_summary_composer is not None
            else None
        )

    @staticmethod
    def _metadata_key_summary(metadata: dict[str, Any] | None) -> list[str]:
        """只返回 metadata 键名，避免把用户正文、密钥或大对象写入日志。"""

        return sorted(str(key) for key in metadata or {})[:20]

    def _engine_admission_filter(
        self, admission: AdmissionContext | None
    ) -> AdmissionFilter | None:
        """给引擎的准入过滤条件；引擎不支持时返回 ``None``。

        **能力位在这里生效**：引擎没声明 ``RETRIEVE_FILTERS_BEFORE_TOPK``
        就不能拿到过滤条件 —— 给了它也只会「取回后裁剪」（而且会吃掉
        top-k 名额），那正是 ADR-0022 §2 要避免的形态。

        引擎不支持时，服务层仍然**必须**在取回后做准入判定（那是权威
        判定）；引擎支持时，服务层仍然做同一遍判定（纵深防御：引擎侧的
        过滤条件可能因为后端限制而表达得比语义更窄）。
        """
        if admission is None:
            return None
        if EngineCapabilities.RETRIEVE_FILTERS_BEFORE_TOPK not in self.engine_capabilities:
            return None
        return admission.engine_filter()

    def _admission_context(self, request: RecallMemoryRequest) -> AdmissionContext | None:
        """本次召回的准入上下文；不启用准入时返回 ``None``。

        **三种情形，只有第一种是「不启用」**：

        - 服务层没配准入层 ⇒ 没装这个组件 ⇒ 不启用（返回 ``None``）。
          这是**显式安装**的选择：没装准入层的部署不假装自己有隔离。
        - 配了准入层、请求带了 ``requester`` ⇒ 启用准入。
        - **配了准入层、请求没带 ``requester`` ⇒ fail-closed**，
          由调用方用 :meth:`_recall_without_requester` 短路（见下）。

        第三种为什么必须 fail-closed：装了准入层的部署已经声明
        「这个服务会按请求者身份过滤」。这时一个不带身份的请求如果
        被当成「不启用准入」放行，就等于给了一条绕过准入的旁路 ——
        任何调用方只要不传 requester 就能拿到全部记忆。ADR-0022 §4
        要求「作用域过滤不能是可选参数：缺失必须 fail-closed，
        不能退化为不过滤」。

        但 fail-closed 不等于「报错」：正确的响应是**空的可见集合 +
        ``refuse``**（我知道，但你没证明你是谁）。调用方看到空包与
        ``refuse``，就知道要带上身份重试；看到 500 就只知道服务坏了。
        """
        if self.admission_layer is None:
            return None
        if request.requester is None:
            # 装了准入层却没带身份 ⇒ fail-closed：调用方走短路路径。
            return None
        return AdmissionContext(requester=request.requester, layer=self.admission_layer)

    def _recall_without_requester(self) -> RecallMemoryResponse:
        """装了准入层但请求没带身份时的 fail-closed 响应。

        **不碰引擎**：查询条件需要请求者的受众令牌，没有身份就拼不出
        任何过滤条件。此时发一次「不带过滤条件」的查询 = 一次越权召回
        （引擎会把 top-k 名额浪费在所有人可见的记录上，再由服务层裁剪
        —— 而这里根本没有可裁剪的子集）。所以直接短路。

        响应形态：空 items + ``refuse`` + ``degraded=True``。
        ``degraded=True`` 是因为**服务没能完成这次请求**（身份缺失），
        不是因为「没有记忆」—— 后者该是 ``no_memory``。
        """
        LOGGER_MEMORY.completed(
            "recall",
            "refused",
            item_count=0,
            degraded=True,
            degradation_reason_count=1,
        )
        return RecallMemoryResponse(
            status="ok",
            degraded=True,
            degradation_reasons=["admission_requester_missing"],
            items=[],
            suggested_action=SuggestedAction.REFUSE,
            filtered_out=0,
        )

    def _engine_delete_one(self, memory_id: str, *, scope: EngineScope) -> None:
        """删一条引擎侧记录。

        **作用域要传下去**：端口签名里 ``scope`` 不是装饰。mem0 的删除按
        记录 ID 走（它的适配器忽略 ``scope``，行为不变），但 Hindsight 的
        隔离单元是 **bank**，bank 由 ``(user_id, memory_scope_id)`` 派生 ——
        没有作用域就不知道去哪个 bank 删。

        旧路径传 :meth:`EngineScope.unscoped`（「不带范围约束」）在 mem0
        时代成立，在多引擎下不成立：它把「引擎不判归属」误当成「引擎不
        需要知道位置」。隔离仍然由服务层保证（调用方只会传自己作用域内
        写出的 ID），但引擎需要作用域才能定位记录。
        """
        self.engine.erase([memory_id], scope=scope)

    def _engine_delete_many(self, memory_ids: list[str], *, scope: EngineScope) -> None:
        """批量删引擎侧记录。语义同 :meth:`_engine_delete_one`。"""
        if not memory_ids:
            return
        self.engine.erase(list(memory_ids), scope=scope)

    def _engine_update(self, memory_id: str, data: str, *, scope: EngineScope) -> None:
        """改一条引擎侧记录。语义同 :meth:`_engine_delete_one`。"""
        self.engine.update(memory_id, data, scope=scope)

    @staticmethod
    def _scope(user_id: str, memory_scope_id: str) -> EngineScope:
        """构造引擎侧作用域。

        ``namespace`` 与 ``memory_scope_id`` 用同一个值：Thinkback 的
        长期记忆作用域既是 mem0 的 ``memory_scope_id``，也是它的
        ``namespace``（引擎侧历史按 namespace 分区，没有 session 维度）。
        """
        return EngineScope(
            user_id=user_id,
            memory_scope_id=memory_scope_id,
            namespace=memory_scope_id,
        )

    @property
    def engine(self) -> MemoryEngine:
        """当前生效的引擎端口。

        注入的引擎优先；否则按**当前** ``self.backend`` 现搭桥接件。
        不缓存桥接件的原因见构造函数里的说明。
        """
        if self._engine is not None:
            return self._engine
        return LegacyBackendEngine(self.backend)

    @property
    def engine_capabilities(self) -> EngineCapabilities:
        """当前引擎的能力声明。

        **跟着 ``engine`` 走，不在构造时固化**：``self.backend`` 构造后仍可
        被替换（测试替身靠这个注入慢后端/故障后端），能力声明若在构造时
        定死，端口与后端会各说各话 —— 降级判定会用错能力位。
        """
        return self.engine.capabilities

    @classmethod
    def _long_term_scope_id(cls, request: Any) -> str:
        """长期记忆作用域 = 请求里的 namespace（默认 thinkback）。

        同一 user 在不同 namespace（企业/应用/助手/垂类）下的长期记忆互不可见。
        """
        namespace = getattr(request, "namespace", None)
        if isinstance(namespace, str) and namespace:
            return namespace
        return cls.LONG_TERM_SCOPE_ID

    def _type_registry(self, namespace: str) -> MemoryTypeRegistry:
        return self._registry_provider(namespace)

    @staticmethod
    def _resolve_type_name(request: Any) -> str:
        """请求声明的记忆类型：请求字段 > metadata > 默认 profile。

        请求字段是类型**名**（v2 契约放开自定义类型），可以是内置枚举值，
        也可以是 profile 里注册的行业类型名。
        """
        declared = getattr(request, "memory_type", None)
        if isinstance(declared, MemoryType):
            return declared.value
        if isinstance(declared, str) and declared.strip():
            return declared.strip()
        metadata = getattr(request, "metadata", None) or {}
        raw = metadata.get("memory_type")
        if isinstance(raw, str) and raw:
            return raw
        return "profile"

    def _type_spec(self, request: Any, namespace: str) -> MemoryTypeSpec:
        """取类型定义；未注册的类型直接报错（不静默降级成别的类型）。"""
        name = self._resolve_type_name(request)
        registry = self._type_registry(namespace)
        try:
            return registry.get(name)
        except KeyError as exc:
            raise ValueError(str(exc)) from exc

    def _type_spec_from_metadata(self, metadata: dict[str, Any], namespace: str) -> MemoryTypeSpec:
        """按 metadata 里的类型名取定义（写入路径统一走这里）。"""
        name = str((metadata or {}).get("memory_type") or "profile")
        registry = self._type_registry(namespace)
        try:
            return registry.get(name)
        except KeyError as exc:
            raise ValueError(str(exc)) from exc

    @staticmethod
    def _expiration_date(spec: MemoryTypeSpec) -> str | None:
        """TTL 类型的过期日期（Thinkback 自己执行过期，ADR-0016 §4）。

        引擎侧不再有 TTL（端口不接受 ``expiration_date``）——到期日落在
        ``metadata["expires_at"]``，由本地索引挡掉过期事实，保留期作业做
        物理清理（ADR-0010 的三段）。
        """
        if spec.retention != "ttl" or not spec.ttl_days:
            return None
        return (datetime.now(UTC) + timedelta(days=spec.ttl_days)).date().isoformat()

    @staticmethod
    def _session_scope_id(request: Any) -> str:
        """L1/L2 的会话作用域键（会话维度）。

        namespace 是**独立维度**，不拼进这个键：仓储方法另有 namespace
        参数，摘要表也有 namespace 列。这样同 session_id 在不同 namespace
        下是两份互不可见的记忆空间，又不会把列撑到超长。
        """
        session_id = getattr(request, "session_id", None)
        if session_id:
            return str(session_id)
        return "__all_sessions__"

    def _check_retry_budget(self, task: TaskEntry) -> None:
        """N-3: 校验 retry budget。

        当 ``task.retry_count`` 已达到或超过 ``MAX_RETRIES``，把 task 标
        ``DEAD_LETTER``（last_error 必填）并抛 ``RuntimeError``，阻断本次
        重试。客户端应在收到 dead_letter 响应后停止重试。
        """

        if task.retry_count >= self.MAX_RETRIES:
            task.status = TaskStatus.DEAD_LETTER
            task.last_error = (
                f"dead_letter: operation {task.task_id} exceeded retry budget "
                f"of {self.MAX_RETRIES} (retry_count={task.retry_count})"
            )
            self.repository.save_task(task)
            raise RuntimeError(
                f"dead_letter: operation {task.task_id} exceeded retry budget of {self.MAX_RETRIES}"
            )

    def _rebuild_summary_scope_ids(self, request: RebuildMemoryRequest) -> list[str]:
        """rebuild 涉及的 L1/L2 会话作用域键（会话维度）。

        只取当前 namespace 的轮次：跨 namespace 重建会把别人的会话也
        重算进当前 namespace 的摘要。
        """
        namespace = self._long_term_scope_id(request)
        if request.session_id:
            return [request.session_id]
        if self.history_source:
            history_rounds = self.history_source.list_rounds(
                request.user_id,
                request.session_id or "__all_sessions__",
                None,
            )
            history_scope_ids = sorted({entry.memory_scope_id for entry in history_rounds})
            if history_scope_ids:
                return history_scope_ids
        return sorted(
            {
                entry.memory_scope_id
                for entry in self.repository.list_user_rounds(request.user_id, namespace=namespace)
            }
        )

    def _history_scope_id(self, request: RebuildMemoryRequest) -> str:
        if request.session_id:
            return str(request.session_id)
        if self.history_source:
            return request.session_id or "__all_sessions__"
        scope_ids = self._rebuild_summary_scope_ids(request)
        if len(scope_ids) == 1:
            return scope_ids[0]
        return request.session_id or "__all_sessions__"

    def _user_summary_scope_ids(self, user_id: str, namespace: str) -> set[str]:
        """该用户在指定 namespace 下的全部 L1/L2 会话作用域键。

        删除/擦除按 namespace 分区：跨 namespace 删写会误伤别人的记忆。
        """
        rounds = self.repository.list_user_rounds(user_id, namespace=namespace)
        return {entry.memory_scope_id for entry in rounds if entry.namespace == namespace} or {
            "__all_sessions__"
        }

    def append(self, request: AppendMemoryRequest) -> AppendMemoryResponse:
        """追加一个完整对话回合，并按安全策略同步或异步写入 L3。

        完整的写入流程（流程图）：

        用户请求 (request)
               |
               v
          幂等检查 (round_id)
          /            \
        新              已存在
        |                |
        |         -> 返回 already_done
        v
     安全检查 (restricted_or_unsafe)
       /    \
      安全   不安全
      |        |
      |     -> 标记 SKIP, 删除源
      |
      v
   检查写入模式
    /          \
  SYNC        ASYNC
   |            |
   |        -> 预留队列
   |        -> 提交后台
   v        -> 立即返回 deferred
L3 写入    (不阻塞)
   |
   v
L1 更新 (缓存回合)
   |
   v
L2 更新 (缓存失效)
   |
   v
返回 AppendMemoryResponse

核心参数（request）：
  - round_id: 回合 ID，用于幂等去重
  - user_id/session_id: 维度隔离
  - messages: [user_msg, assistant_msg]
  - metadata: 用户自定义上下文

返回状态：
  - "completed": L3 写入完成（同步模式或重新提交）
  - "already_done": 幂等重试，返回前次结果
  - (异步模式): 立即返回 "completed"，后台执行

"""
        session_scope_id = self._session_scope_id(request)
        l3_scope_id = self._long_term_scope_id(request)
        # 类型注册表决定这次写入的准入：未注册的类型明确报错；需要审批的类型
        # 没有审批通道就明确拒绝（不留「写进去但不可用」的口子）。
        type_spec = self._type_spec(request, l3_scope_id)
        if type_spec.review_required:
            raise ValueError(
                f"memory type {type_spec.name!r} requires review; no approval path is configured"
            )
        effective_metadata = dict(request.metadata or {})
        # 可见性标签（ADR-0022）只从 ``access_grant`` 来。
        # 原始 metadata 里若自带 ACL 键，一律剔除：那是绕过校验的路径 ——
        # 比如「group 可见但不带 group_id」会静默把这条记忆藏给所有人，
        # 而调用方以为它可见。标签只有一个入口。
        for acl_key in (ACL_AUDIENCE_KEY, ACL_VISIBILITY_KEY, ACL_REDACT_KEY):
            effective_metadata.pop(acl_key, None)
        # 分类取「请求」与「类型策略」中更严格的一级：调用方不能把策略
        # 定成 sensitive 的类型降级成 normal 后写入。
        effective_metadata["data_classification"] = strictest_classification(
            str(effective_metadata.get("data_classification") or ""),
            type_spec.classification,
        )
        # 到期日随轮次一起落库：TTL 记忆的到期时刻是**写入时**定的，重放
        # （重试 / 崩溃恢复 / rebuild）必须沿用同一个值 —— 否则每次重放都按
        # 「重放时刻 + TTL」重算，一条本该写后 90 天过期的事实能被自己的
        # 恢复机制续命。
        expiration_date = self._expiration_date(type_spec)
        if expiration_date:
            effective_metadata["expires_at"] = expiration_date
        # 可见性标签（ADR-0022）落成 metadata 的**顶层标量**。
        # 扁平化不是为了好看：向量库的过滤条件只能表达顶层标量等值
        # （mem0 的 ``_create_filter`` 就是这样），嵌套结构拼不进 ANN
        # 前的检索查询，准入就退化成「取回后裁剪」。
        # 不传 access_grant 时不落标签 —— 默认准入层把「无标签」当 private
        # （fail-closed），不需要显式写一个 private 标签。
        if request.access_grant is not None:
            effective_metadata.update(request.access_grant.as_metadata())
        # 存库的类型名以注册表为准，避免「配置说是 state、存下来是 profile」。
        effective_metadata["memory_type"] = type_spec.name
        # 来源时间进生效元数据：事实新旧按它判定（round_id 的字典序与新旧
        # 无关），rebuild 回放也按它还原。
        effective_metadata["source_timestamp"] = request.source_timestamp.isoformat()
        # 分类准入在最前面：SENSITIVE / RESTRICTED 连 L1 journal 都不落，
        # 也不会进入后续 LLM / embedding / Mem0 调用。
        assert_storable(resolve_classification(effective_metadata))
        LOGGER_MEMORY.started(
            "append",
            user_id=request.user_id,
            session_id=request.session_id,
            round_id=request.round_id,
            message_count=len(request.messages),
            metadata_key_count=len(request.metadata or {}),
        )
        append_log = logger.bind(
            user_id=request.user_id,
            session_id=request.session_id,
            round_id=request.round_id,
            message_count=len(request.messages),
            l3_write_mode=self.l3_write_mode,
            metadata_keys=self._metadata_key_summary(request.metadata),
        )
        append_log.info("memory append started")
        existing = self.repository.get_round(request.round_id)
        if existing is not None:
            # 重试/崩溃恢复沿用**首次写入时**定的到期日，不按「重试时刻 + TTL」
            # 重算 —— 否则一条本该写后 90 天过期的事实能被自己的恢复机制续命。
            # journal 里已经存着首次的 expires_at（save_round 落的是
            # effective_metadata），这里取回来覆盖本次重算的值。
            stored_expiry = (existing.request_metadata or {}).get("expires_at")
            if stored_expiry:
                effective_metadata["expires_at"] = stored_expiry
        task_id = self._bounded_task_id(request.round_id)
        if existing:
            self._assert_round_matches_request(existing, request)
            existing_task = self.repository.get_task(task_id)
            if existing_task is not None and existing_task.status in {
                TaskStatus.PENDING,
                TaskStatus.RUNNING,
                TaskStatus.COMPLETED,
            }:
                LOGGER_MEMORY.completed(
                    "append",
                    "already_done",
                    round_id=request.round_id,
                    task_id=task_id,
                )
                return AppendMemoryResponse(
                    status="already_done", task_id=task_id, round_id=request.round_id
                )
            if existing_task is not None and is_dead_letter(existing_task.status):
                # DEAD_LETTER 是终态：重试预算已耗尽。原先这里没有短路，
                # 任务被覆写成 RUNNING 复活 → retry_count 不自增、预算检查不执行
                # → 实测连打 19 次 retry_count 涨到 11（MAX_RETRIES=5）。
                append_log.bind(
                    task_id=task_id,
                    retry_count=existing_task.retry_count,
                ).warning("memory append dead_letter short-circuit")
                return AppendMemoryResponse(
                    status="failed", task_id=task_id, round_id=request.round_id
                )

        restricted_or_unsafe = self._is_restricted_or_unsafe(request.messages)
        if self._source_refs_excluded(
            request.user_id,
            l3_scope_id,
            [{"session_id": request.session_id, "round_id": request.round_id}],
        ):
            # 这轮已被物理擦除（journal 行已不在）：重新写入会把原文带回来。
            # 显式冲突，调用方要用新的 round_id。
            raise ValueError("round_id conflict: source round was erased, use a new round_id")
        restrict_reason = self._restricted_reason(request.messages)
        l3_slot_reserved = False
        # 任务行可能还没建出来（get_task 就失败了），except 分支要能容忍 task 为 None。
        task: TaskEntry | None = None
        # attempt=0 表示「这次没登记执行尝试」（命中 write-gate 的轮次不会
        # 走 L3 写入），终态写不做 attempt 守卫。
        attempt = 0
        # 槽位预留与后续所有可能抛异常的调用必须在同一个 try 里：预留之后、
        # try 之前的任何一次异常（get_task / _check_retry_budget / save_task）
        # 都会让 release_write_slot 永远不执行 —— 槽位只进不出。
        # 生产 memory_l3_max_pending_tasks=256：一次 30 秒 DB 抖动就能让该 Pod
        # 的写入能力永久归零，直到重启。
        try:
            if self.l3_write_mode == "async" and not restricted_or_unsafe:
                self._l3.reserve_write_slot()
                l3_slot_reserved = True

            # 执行归属：同一 round 只允许一个写入者执行后端副作用。
            # claim 是原子的（SQL 走 INSERT 冲突，内存实现走锁），
            # 抢不到的一方直接回放对方的状态，不再重复抽取。
            previous_task = self.repository.get_task(task_id)
            was_retrying_failed_task = previous_task is not None and is_retryable(
                previous_task.status
            )
            if previous_task is None:
                task, task_claimed = self.repository.claim_task(
                    TaskEntry(
                        task_id=task_id,
                        request_id=request.request_id,
                        op_type=OperationType.WRITE_ROUND,
                        scope={
                            "user_id": request.user_id,
                            "session_id": request.session_id,
                            "session_scope_id": session_scope_id,
                            "long_term_scope_id": l3_scope_id,
                            "round_id": request.round_id,
                        },
                        status=TaskStatus.RUNNING,
                    )
                )
                if not task_claimed:
                    if l3_slot_reserved:
                        self._l3.release_write_slot()
                        l3_slot_reserved = False
                    return self._append_task_state_response(task, request)
            else:
                task = previous_task
                if task.status in {TaskStatus.PENDING, TaskStatus.RUNNING}:
                    if l3_slot_reserved:
                        self._l3.release_write_slot()
                        l3_slot_reserved = False
                    return self._append_task_state_response(task, request)
                if task.status is TaskStatus.COMPLETED:
                    if l3_slot_reserved:
                        self._l3.release_write_slot()
                        l3_slot_reserved = False
                    return self._append_task_state_response(task, request)
                task.request_id = request.request_id
                task.status = TaskStatus.RUNNING
                task.last_error = None
                task.retry_count += 1
                self._check_retry_budget(task)
                self.repository.save_task(task)

            # 重试对账：上一次可能已经把事实写进后端、只是本地索引失败。
            # 按来源引用找回那些记录，重试时不再重复抽取。
            prefetched_events: list[dict[str, Any]] = []
            if was_retrying_failed_task:
                prefetched_events = self._prefetch_backend_events(
                    user_id=request.user_id,
                    memory_scope_id=l3_scope_id,
                    source_refs=[{"session_id": request.session_id, "round_id": request.round_id}],
                )
            entry = existing or self.repository.save_round(
                request, request_metadata=effective_metadata
            )
            if existing is None:
                # 并发写入：仓储按「先写胜出」返回了已存的那轮（可能是另一条
                # 连接刚插进去的）。若那一轮讲的不是同一件事，那是调用方把同一个
                # event_id 用在了两件事上 —— 与顺序写入的 round_id 冲突同语义，
                # 报 409。这里不报的话，round_id 唯一约束的 IntegrityError 会
                # 冒到 API 层变成 500，而调用方按 5xx 重试是重试不出结果的。
                self._assert_round_matches_request(entry, request)
            # 作用域键统一为 namespace::session（仓储写入时已按此口径落库）；
            # 幂等重放时历史数据可能是裸 session_id，这里补齐。
            if entry.memory_scope_id != session_scope_id:
                entry.memory_scope_id = session_scope_id
            if restricted_or_unsafe:
                # 命中 write-gate：这轮**不写长期记忆**（L2/L3 都不写），
                # 并在响应里如实返回 skipped（原先返回 completed —— 谎报成功）。
                #
                # 轮次本身只做**软墓碑**（round_state=deleted_tombstone），原文
                # 没有被物理销毁，用户在治理台仍能看到、能编辑、能删除。
                # 但它必须留在召回之外：凭据与注入文本回到模型上下文里，
                # 这个门禁就等于没装（现有 3 条用例钉的就是这条性质）。
                append_log.bind(
                    reason=restrict_reason or "restricted_or_unsafe_memory_content"
                ).warning("memory append skipped by write gate")
                l3_events = [{"event": "SKIP", "reason": "restricted_or_unsafe_memory_content"}]
                self.repository.mark_round_deleted(request.round_id)
                append_pending_backend_writes: list[Any] = []
            else:
                entry.round_state = "pending_append" if self.l3_write_mode == "sync" else "active"
                if self.l3_write_mode == "sync":
                    self.repository.mark_round_pending_append(request.round_id)
                if self.l3_write_mode == "async":
                    append_pending_backend_writes = self._publish_append_round_locally(
                        entry=entry,
                        request=request,
                        effective_metadata=effective_metadata,
                        session_scope_id=session_scope_id,
                        l3_scope_id=l3_scope_id,
                    )
                    l3_events = [{"event": "DEFERRED", "reason": "l3_background_write"}]
                    self._submit_l3_write(
                        task,
                        messages=[
                            {"role": message.role.value, "content": message.content}
                            for message in request.messages
                        ],
                        user_id=request.user_id,
                        memory_scope_id=l3_scope_id,
                        source_refs=[
                            {"session_id": request.session_id, "round_id": request.round_id}
                        ],
                        request_metadata=effective_metadata,
                        slot_reserved=l3_slot_reserved,
                        prefetched_events=prefetched_events,
                    )
                    l3_slot_reserved = False
                    # 锁外执行 append 后台 publish 阶段收集到的 backend 写
                    # （async 模式下 backend.delete 已在 _l3.executor 上，本列表仅含
                    # _BackendDeleteSync 兜底项）。
                    if append_pending_backend_writes:
                        self._run_backend_writes(
                            append_pending_backend_writes, index_log=append_log
                        )
                    LOGGER_MEMORY.completed(
                        "append",
                        "completed",
                        round_id=request.round_id,
                        task_id=task.task_id,
                        l3_event_count=len(l3_events),
                        mode="async",
                    )
                    return AppendMemoryResponse(
                        status="accepted",
                        task_id=task.task_id,
                        round_id=request.round_id,
                        l3_events=l3_events,
                    )
                # 同步写入同样要有心跳与 attempt：慢的同步写入超过孤儿阈值
                # 会被读路径回收成 failed，随后又被终态写翻回 COMPLETED。
                attempt = self._begin_task_attempt(task.task_id)
                l3_events = self._run_with_task_heartbeat(
                    task.task_id,
                    lambda: self._run_l3_write(
                        messages=[
                            {"role": message.role.value, "content": message.content}
                            for message in request.messages
                        ],
                        user_id=request.user_id,
                        memory_scope_id=l3_scope_id,
                        source_refs=[
                            {"session_id": request.session_id, "round_id": request.round_id}
                        ],
                        request_metadata=effective_metadata,
                        prefetched_events=prefetched_events,
                    ),
                )
                current_round = self.repository.get_round(request.round_id)
                round_deleted = (
                    current_round is not None and current_round.round_state == "deleted_tombstone"
                )
                append_pending_backend_writes = []
                if round_deleted:
                    # 删除与本次写入竞争：轮次已被删除，不得改回 active，
                    # 也不再发布 L1/L2（发布等于把已删内容放回上下文）。
                    l3_events = [{"event": "SKIP", "reason": "source_ref_excluded"}]
                    entry.round_state = "deleted_tombstone"
                else:
                    entry.round_state = "active"
                    self.repository.mark_round_active(request.round_id)
                    append_pending_backend_writes = self._publish_append_round_locally(
                        entry=entry,
                        request=request,
                        effective_metadata=effective_metadata,
                        session_scope_id=session_scope_id,
                        l3_scope_id=l3_scope_id,
                    )
        except Exception as exc:
            if l3_slot_reserved:
                self._l3.release_write_slot()
                l3_slot_reserved = False
            captured_exc = exc
            failed_task_id = task.task_id if task is not None else task_id
            append_log.bind(task_id=failed_task_id, error_type=type(exc).__name__).warning(
                "memory append failed"
            )

            if task is None:
                # 失败发生在任务落库之前（get_task / save_task）：没有任务行可标失败，
                # 槽位已经归还，直接把异常抛出去。
                raise

            def mark_failed(t: TaskEntry) -> None:
                # 预算耗尽（_check_retry_budget）已经把状态标成 DEAD_LETTER ——
                # 那是终态，不能被这里改回 FAILED（会抹掉「需人工介入」的信号）。
                if is_dead_letter(t.status):
                    return
                t.status = TaskStatus.FAILED
                t.last_error = str(captured_exc)

            self._mutate_task_with_retry(
                task.task_id, mark_failed, log_context={"stage": "append_failed"}
            )
            raise

        task.status = TaskStatus.COMPLETED
        task.result = {
            "round_id": request.round_id,
            "l3_events": [self._redact_event(event) for event in l3_events],
            # 归属门禁的拒记录：shadow 模式下是「会拒掉哪些」的观测信号，
            # enforce 模式下是「为什么这条没进记忆」的对账凭据。缺了它，
            # 「被拦掉」就伪装成「没抽到」—— 那是新的静默失败。
            "attribution_rejected": list(self._last_attribution_rejected),
        }
        # S3 (P1a 自动重放): append 终态写走 _mutate_task_with_retry，
        # 跨副本 CAS 冲突时重读快照重放。status=COMPLETED 是幂等转换；
        # conflict 后重读到最新 row_version（哪怕是另一副本已 FAILED），
        # mutate 回调会把 status 改为 COMPLETED 与业务最终态对齐。
        self._mutate_task_with_retry(
            task.task_id,
            lambda current_task: self._finalize_append_task(
                current_task, request.round_id, l3_events, attempt
            ),
            log_context={"stage": "append_final"},
            # 终态写必须严格：CAS 耗尽时抛错，让 append 返回 5xx，
            # 而不是谎报 completed（task 行会永远停在 RUNNING）。
            strict=True,
        )
        # 锁外执行 append 后台 publish 阶段（_backfill_p0_slots → supersede）收集
        # 的 backend.delete 回调；避免 mem0 网络 I/O 串行化其他同 user L3 写。
        if append_pending_backend_writes:
            self._run_backend_writes(append_pending_backend_writes, index_log=append_log)
        LOGGER_MEMORY.completed(
            "append",
            "completed",
            round_id=request.round_id,
            task_id=task.task_id,
            l3_event_count=len(l3_events),
            mode="sync",
        )
        append_log.bind(
            status="completed",
            task_id=task.task_id,
            l3_event_count=len(l3_events),
            mode="sync",
        ).info("memory append completed")
        return AppendMemoryResponse(
            # write-gate 命中时是 skipped，不是 completed ——
            # 调用方需要知道这轮**没有**进长期记忆。
            status="skipped" if restricted_or_unsafe else "completed",
            task_id=task.task_id,
            round_id=request.round_id,
            l3_events=[self._redact_event(event) for event in l3_events],
        )

    def _publish_append_round_locally(
        self,
        *,
        entry: JournalEntry,
        request: AppendMemoryRequest,
        effective_metadata: dict[str, Any],
        session_scope_id: str,
        l3_scope_id: str,
    ) -> list[Any]:
        """apppend 后的本地状态发布；返回锁外待执行的 backend 写回调。

        ``effective_metadata`` 是**已解析**的策略元数据（注册表类型名、
        最严分类、TTL 到期日），不是调用方原样的 ``request.metadata``：
        回填路径要按同一份策略判断准入与到期，两边口径必须一致。
        """
        source_refs = [{"session_id": request.session_id, "round_id": request.round_id}]
        if self._source_refs_excluded(request.user_id, l3_scope_id, source_refs):
            # 这轮已被删除或擦除：不得再发布到 L1/L2，否则原文回到上下文。
            return []
        self.repository.update_l1(entry)
        self._upsert_default_summary(request.user_id, session_scope_id, namespace=l3_scope_id)
        if self._l2_refresher is not None:
            # 拼接版已同步落库（降级保底）；LLM 综合版按去抖间隔后台刷新。
            self._l2_refresher.maybe_submit(
                request.user_id, session_scope_id, namespace=l3_scope_id
            )
        if self._decay_sweeper is not None:
            # P2#7：遗忘清扫（进程级时间门控，默认 1 小时至多一次）。
            self._decay_sweeper.maybe_submit(request.user_id, l3_scope_id)
        if self._consolidator is not None:
            # L3 巩固（执行规格 §4 c）：同样由自己的时间门控与并发保护决定。
            self._consolidator.maybe_submit(request.user_id, l3_scope_id)
        pending_backend_writes = self._backfill_p0_slots_from_round_source(
            source_text=" ".join(
                message.content.strip()
                for message in request.messages
                if message.role is MessageRole.USER
                if message.content.strip()
            ),
            user_id=request.user_id,
            memory_scope_id=l3_scope_id,
            source_refs=[{"session_id": request.session_id, "round_id": request.round_id}],
            request_metadata=effective_metadata,
            source_timestamp=request.source_timestamp,
        )
        return pending_backend_writes

    # ---- 测试与运维观测垫片：底层状态已移至 L3WriteExecutor ----

    @property
    def _l3_executor(self) -> ThreadPoolExecutor:
        return self._l3.executor

    @property
    def _owns_l3_executor(self) -> bool:
        return self._l3.owns_executor

    @property
    def _l3_executor_shutdown(self) -> bool:
        return self._l3.shutdown_done

    def drain_l3_background_tasks(self, timeout: float | None = None) -> None:
        self._l3.drain(timeout=timeout)
        # L2 刷新是 best-effort：只等待，不向上抛（失败已落日志并降级保留拼接版）。
        if self._l2_refresher is not None:
            self._l2_refresher.drain(timeout=timeout)

    def shutdown_l3_executor(self, *, wait: bool = True) -> None:
        """关闭服务自有的 L3 executor。

        - `_owns_l3_executor=False`（caller 注入）：**不**关闭，避免 double-shutdown
          抛 RuntimeError，并把控制权留给 caller
        - 已关闭：幂等返回

        生产 lifespan 退出路径必须调用此方法，否则 SIGTERM 时进程延迟数十秒。
        注意：调用方应先 `drain_l3_background_tasks` 再 `shutdown_l3_executor`，
        以便 in-flight 工作有机会完成。
        """
        self._l3.shutdown(wait=wait)

    def l3_background_status(self) -> dict[str, Any]:
        pending_write_tasks = self._l3.pending_write_count()
        cleanup_tasks = self._l3.cleanup_count()
        return {
            "write_mode": self.l3_write_mode,
            "executor_workers": self.l3_executor_workers,
            "max_pending_tasks": self.l3_max_pending_tasks,
            "pending_write_tasks": pending_write_tasks,
            "cleanup_tasks": cleanup_tasks,
            "available_capacity": max(0, self.l3_max_pending_tasks - pending_write_tasks),
        }

    @staticmethod
    def _bounded_internal_request_id(*parts: str) -> str:
        raw = ":".join(part for part in parts if part)
        if len(raw) <= 128:
            return raw
        digest = sha256(raw.encode("utf-8")).hexdigest()[:32]
        return f"memory-extract:{digest}"

    @staticmethod
    def _bounded_task_id(round_id: str) -> str:
        """``ins_memory_task.task_id`` 的长度受限拼法。

        ``task_id`` 是该表的主键，列宽 ``varchar(128)``（见
        ``infra/database/models.py``）。``round_id`` 由调用方给，长度不受限
        —— 实测 GateMem 的 round_id 拼上 ``memory-extract:`` 前缀能到 131
        字符，PG 直接拒写::

            asyncpg.exceptions.StringDataRightTruncationError:
            value too long for type character varying(128)

        截断成哈希后缀而不是砍尾：砍尾会把不同的 round_id 压成同一个前缀
        （前缀相同 ⇒ 主键冲突 ⇒ 两条轮次的抽取任务互相覆盖）。哈希保持
        唯一性与**确定性**（同一 round_id 永远得到同一个 task_id ⇒ 幂等
        重试仍命中同一行）。

        短 round_id 原样保留：既有数据与测试都按
        ``memory-extract:{round_id}`` 查，主键不能凭空变形。
        """
        raw = f"memory-extract:{round_id}"
        if len(raw) <= 128:
            return raw
        digest = sha256(raw.encode("utf-8")).hexdigest()[:32]
        return f"memory-extract:{digest}"

    def _submit_l3_write(
        self,
        task: TaskEntry,
        *,
        messages: list[dict[str, str]],
        user_id: str,
        memory_scope_id: str,
        source_refs: list[dict[str, str]],
        request_metadata: dict[str, Any],
        slot_reserved: bool = False,
        prefetched_events: list[dict[str, Any]] | None = None,
    ) -> None:
        """将 L3 写入提交到后台执行器。

        task 是外层可查询的任务状态；messages 会传给后端提取，但日志只记录数量；
        source_refs 用于把 L3 记忆反查到会话/回合；slot_reserved 表示调用方已经占用
        队列容量，避免重复 acquire。
        """
        submit_log = logger.bind(
            task_id=task.task_id,
            user_id=user_id,
            memory_scope_id=memory_scope_id,
            message_count=len(messages),
            source_ref_count=len(source_refs),
            metadata_keys=self._metadata_key_summary(request_metadata),
            slot_reserved=slot_reserved,
            pending_write_tasks=self._l3.pending_write_count(),
            max_pending_tasks=self.l3_max_pending_tasks,
        )
        submit_log.info("memory l3 background write submitted")
        reserved_here = False
        if not slot_reserved:
            self._l3.reserve_write_slot()
            reserved_here = True
        try:
            context = copy_context()
            future = self._l3.executor.submit(
                context.run,
                self._complete_async_l3_write,
                task.task_id,
                messages,
                user_id,
                memory_scope_id,
                source_refs,
                request_metadata,
                prefetched_events,
            )
        except Exception:
            if reserved_here:
                self._l3.release_write_slot()
            submit_log.warning("memory l3 background write submit failed")
            raise
        self._l3.track_write(
            future, lambda done_future: context.run(self._finish_l3_background_write, done_future)
        )
        submit_log.bind(pending_write_tasks=self._l3.pending_write_count()).info(
            "memory l3 background write queued"
        )

    def _finish_l3_background_write(self, future: Future[None]) -> None:
        self._l3.discard_write(future)
        self._l3.release_write_slot()
        failed = False
        if future.done() and not future.cancelled():
            failed = future.exception() is not None
        logger.bind(cancelled=future.cancelled(), failed=failed).info(
            "memory l3 background write finished"
        )

    def _finish_l3_cleanup(self, future: Future[None], task_id: str | None = None) -> None:
        self._l3.discard_cleanup(future)
        failed = False
        error: BaseException | None = None
        if future.done() and not future.cancelled():
            error = future.exception()
            failed = error is not None
        if task_id is not None:
            if failed:

                def mark_failed(task: TaskEntry) -> None:
                    task.status = TaskStatus.FAILED
                    task.last_error = str(error)

                self._mutate_task_with_retry(task_id, mark_failed)
            else:
                # 计数递减不依赖任务当前状态：delete 主体中途失败（task 已
                # FAILED）时，已提交的后台清理 future 仍要递减
                # pending_cleanup_tasks。否则重试会在残留计数上 +1，
                # 分母永远大于存活 future 数，任务卡 RUNNING 无法收敛。
                def decrement(task: TaskEntry) -> None:
                    pending = max(0, int(task.result.get("pending_cleanup_tasks", 1)) - 1)
                    task.result = {**task.result, "pending_cleanup_tasks": pending}
                    if pending == 0 and task.status is TaskStatus.RUNNING:
                        task.status = TaskStatus.COMPLETED

                self._mutate_task_with_retry(task_id, decrement)
        logger.bind(cancelled=future.cancelled(), failed=failed).info("memory l3 cleanup finished")

    def _mutate_task_with_retry(
        self,
        task_id: Any,
        mutate: Any,
        *,
        attempts: int = 3,
        log_context: dict[str, Any] | None = None,
        strict: bool = False,
    ) -> TaskEntry | None:
        """乐观锁下的任务读-改-写：冲突时重读快照重放变更（P1a）。

        进程内并发由 ``_task_status_lock`` 串行化；跨副本并发由仓储层
        row_version CAS 拦截（TaskStaleWriteError），这里以**重读重放**
        收敛——后台计数类 best-effort 变更（pending_cleanup_tasks 增减）
        在冲突时重放是安全的：mutate 必须表达为"基于最新快照的相对变更"。
        重试耗尽放弃并打 warning（不影响主链路）—— 除非 ``strict``：
        终态写（append 的 COMPLETED）必须 strict。原先耗尽时只 warning +
        ``return None``，而调用方**丢弃返回值**照常返回 completed →
        task 行留在 RUNNING、result 为空，之后每次重试都命中 already_done，
        不一致被永久固化。
        """
        with self._task_status_lock:
            for _attempt in range(attempts):
                task = self.repository.get_task(task_id)
                if task is None:
                    return None
                mutate(task)
                try:
                    return self.repository.save_task(task)
                except TaskStaleWriteError:
                    continue
        logger.bind(
            task_id=task_id,
            attempts=attempts,
            **(log_context or {}),
        ).warning("task optimistic lock contention gave up")
        if strict:
            raise TaskLockExhaustedError(str(task_id), attempts)
        return None

    def _finalize_append_task(
        self, task: TaskEntry, round_id: str, l3_events: list[dict[str, Any]], attempt: int
    ) -> None:
        """S3: append 终态 mutate 回调。set 绝对值；与 ``_mutate_task_with_retry``
        配合，跨副本 CAS 冲突时重读快照重放。

        attempt 守卫：任务若已被回收并由别人重试（attempt 号变了），
        旧执行者不得把状态写回 COMPLETED——那会造成「RUNNING → FAILED →
        COMPLETED」的翻转，客户端据此重试就会重复写。
        """

        if not self._task_is_current_attempt(task, attempt):
            return
        task.status = TaskStatus.COMPLETED
        task.result = {
            "round_id": round_id,
            "l3_events": [MemoryService._redact_event(event) for event in l3_events],
            # 归属门禁的拒记录（shadow 观测 / enforce 对账）。终态写只能在这里：
            # append 里先写的那份会被本回调覆盖。
            "attribution_rejected": list(self._last_attribution_rejected),
        }

    def _register_pending_l3_cleanup(self, task_id: str | None) -> None:
        if task_id is None:
            return

        def mutate(task: TaskEntry) -> None:
            task.status = TaskStatus.RUNNING
            task.result = {
                **task.result,
                "pending_cleanup_tasks": int(task.result.get("pending_cleanup_tasks", 0)) + 1,
            }

        self._mutate_task_with_retry(task_id, mutate)

    def _unregister_pending_l3_cleanup(self, task_id: str | None) -> None:
        if task_id is None:
            return

        def mutate(task: TaskEntry) -> None:
            pending = max(0, int(task.result.get("pending_cleanup_tasks", 0)) - 1)
            task.result = {**task.result, "pending_cleanup_tasks": pending}

        self._mutate_task_with_retry(task_id, mutate)

    def _delete_backend_memory(
        self, memory_id: str, task_id: str | None = None, *, scope: EngineScope
    ) -> bool:
        if self.l3_write_mode == "async":
            self._register_pending_l3_cleanup(task_id)
            context = copy_context()
            try:
                future = self._l3.executor.submit(
                    context.run,
                    self._engine_delete_one,
                    memory_id,
                    scope=scope,
                )
            except Exception:
                self._unregister_pending_l3_cleanup(task_id)
                raise
            self._l3.track_cleanup(
                future,
                lambda done_future: context.run(self._finish_l3_cleanup, done_future, task_id),
            )
            return True
        self._engine_delete_one(memory_id, scope=scope)
        return False

    def _schedule_backend_delete(
        self, memory_id: str, task_id: str | None = None, *, scope: EngineScope
    ) -> bool | _BackendDeleteSync:
        """H-3: 调度 backend.delete，最小化 _index_mutation_lock 持锁期。

        async 模式：与 _delete_backend_memory 一致，提交到 _l3_executor，返回 True。
        sync 模式：返回 _BackendDeleteSync 包装的回调，caller 在锁外执行回调。
        这样持锁期间不会执行 mem0 网络 I/O，避免串行化其他同 user L3 写。
        """
        if self.l3_write_mode == "async":
            self._delete_backend_memory(memory_id, task_id=task_id, scope=scope)
            return True
        return _BackendDeleteSync(
            memory_id=memory_id,
            callback=partial(self._engine_delete_one, memory_id, scope=scope),
        )

    def _delete_backend_memories(
        self, memory_ids: list[str], task_id: str | None = None, *, scope: EngineScope
    ) -> bool:
        backend_memory_ids = [memory_id for memory_id in memory_ids if memory_id]
        if not backend_memory_ids:
            return False
        if self.l3_write_mode == "async":
            self._register_pending_l3_cleanup(task_id)
            context = copy_context()
            try:
                future = self._l3.executor.submit(
                    context.run, self._engine_delete_many, backend_memory_ids, scope=scope
                )
            except Exception:
                self._unregister_pending_l3_cleanup(task_id)
                raise
            self._l3.track_cleanup(
                future,
                lambda done_future: context.run(self._finish_l3_cleanup, done_future, task_id),
            )
            return True
        self._engine_delete_many(backend_memory_ids, scope=scope)
        return False

    def _complete_async_l3_write(
        self,
        task_id: str,
        messages: list[dict[str, str]],
        user_id: str,
        memory_scope_id: str,
        source_refs: list[dict[str, str]],
        request_metadata: dict[str, Any],
        prefetched_events: list[dict[str, Any]] | None = None,
    ) -> None:
        """后台完成 L3 写入并把可查询任务状态持久化。"""

        async_log = logger.bind(
            task_id=task_id,
            user_id=user_id,
            memory_scope_id=memory_scope_id,
            message_count=len(messages),
            source_ref_count=len(source_refs),
            metadata_keys=self._metadata_key_summary(request_metadata),
        )
        async_log.info("memory l3 async write started")
        attempt = self._begin_task_attempt(task_id)
        try:
            l3_events = self._run_with_task_heartbeat(
                task_id,
                lambda: self._run_l3_write(
                    messages=messages,
                    user_id=user_id,
                    memory_scope_id=memory_scope_id,
                    source_refs=source_refs,
                    request_metadata=request_metadata,
                    prefetched_events=prefetched_events,
                ),
            )
        except Exception as exc:
            # 关机竞态下 repository 可能已关闭：终态写丢失不能让回调抛异常
            # （异常会被线程池吞掉），显式记录损失，任务由读路径自愈兜底。
            captured_exc = exc

            def mark_async_failed(t: TaskEntry) -> None:
                if not self._task_is_current_attempt(t, attempt):
                    return
                t.status = TaskStatus.FAILED
                t.last_error = str(captured_exc)

            try:
                # S3-P3: async L3 终态写走 _mutate_task_with_retry，跨副本
                # CAS 冲突时重读快照重放（替代裸 save_task）。
                self._mutate_task_with_retry(
                    task_id, mark_async_failed, log_context={"stage": "async_l3_failed"}
                )
            except Exception:  # noqa: BLE001
                async_log.bind(error_type=type(captured_exc).__name__).error(
                    "memory l3 async write failed; task final state not persisted "
                    "(repository unavailable, task stays RUNNING until reclaimed)"
                )
                return
            async_log.bind(error_type=type(captured_exc).__name__).warning(
                "memory l3 async write failed"
            )
            return
        try:

            def mark_async_completed(t: TaskEntry) -> None:
                if not self._task_is_current_attempt(t, attempt):
                    # 任务已被回收并重新发起：旧 attempt 不得写终态，
                    # 否则会出现 RUNNING → FAILED → COMPLETED 的状态翻转。
                    return
                t.status = TaskStatus.COMPLETED
                t.last_error = None
                t.result = {
                    **t.result,
                    "round_id": source_refs[0].get("round_id") if source_refs else None,
                    "l3_events": [self._redact_event(event) for event in l3_events],
                }

            # S3-P3: async L3 COMPLETED 终态写走 CAS 重放。
            self._mutate_task_with_retry(
                task_id, mark_async_completed, log_context={"stage": "async_l3_completed"}
            )
        except Exception:  # noqa: BLE001
            async_log.error(
                "memory l3 async write completed; task final state not persisted "
                "(repository unavailable, task stays RUNNING until reclaimed)"
            )
            return
        async_log.bind(l3_event_count=len(l3_events)).info("memory l3 async write completed")

    def _append_task_state_response(
        self, task: TaskEntry, request: AppendMemoryRequest
    ) -> AppendMemoryResponse:
        """回放已有任务的真实状态：不得把「别人在写」说成已完成。"""
        if task.status is TaskStatus.COMPLETED:
            status = "already_done"
        elif task.status in {TaskStatus.PENDING, TaskStatus.RUNNING}:
            status = "running"
        else:
            status = "failed"
        return AppendMemoryResponse(
            status=status,
            task_id=task.task_id,
            round_id=request.round_id,
        )

    def _prefetch_backend_events(
        self,
        *,
        user_id: str,
        memory_scope_id: str,
        source_refs: list[dict[str, str]],
    ) -> list[dict[str, Any]]:
        """按来源引用找回后端里已经写入的记忆（重试对账）。

        上一次写入可能已经把事实写进后端、只是本地索引失败；重试时复用
        这些记录，避免重复抽取、重复计费和产生两条冲突事实。
        """
        try:
            # 上限放宽：namespace 里记忆很多时，按前 N 条找来源引用会漏掉那一轮，
            # 重试就会重复抽取（多一条事实 + 多一次 LLM 费用）。
            #
            # 没有 ``BULK_LIST`` 能力的引擎走 ``list_by_source_refs``：按轮次
            # 直接问引擎要「属于这轮」的记录，比列举整个 scope 再筛更准，也
            # 不受页上限影响（ADR-0016 §2 的「重试对账退化为逐条点查」在这条
            # 路径上的形态 —— 这里没有目标 ID 集合可点查，按来源引用问就是
            # 最接近的等价物）。
            #
            # ``SOURCE_REF_LOOKUP`` 也要查：端口 docstring 明确「返回空元组与
            # 『确实没有』是两回事」，缺能力时 ``list_by_source_refs`` 返回空
            # 元组，不能当成「这轮没有已写入的记录」—— 那会让重试重复抽取
            # （多一条冲突事实 + 多一次 LLM 费用）。缺两个能力就照旧返回空。
            listed: list[WriteEvent] | tuple[WriteEvent, ...]
            if EngineCapabilities.BULK_LIST in self.engine_capabilities:
                listed = self.engine.bulk_list(
                    scope=self._scope(user_id, memory_scope_id),
                    limit=1000,
                )
            elif EngineCapabilities.SOURCE_REF_LOOKUP in self.engine_capabilities:
                round_ids = [
                    str(ref.get("round_id", "")) for ref in source_refs if ref.get("round_id")
                ]
                listed = self.engine.list_by_source_refs(
                    scope=self._scope(user_id, memory_scope_id),
                    round_ids=round_ids,
                )
            else:
                listed = ()
            rows = [_write_event_to_index_dict(event) for event in listed]
        except Exception as exc:  # noqa: BLE001 - 对账失败不该挡住重试
            logger.bind(
                user_id=user_id,
                memory_scope_id=memory_scope_id,
                error_type=type(exc).__name__,
            ).warning("memory append prefetch failed")
            return []
        wanted = {source_ref_key(ref) for ref in source_refs}
        events: list[dict[str, Any]] = []
        for row in rows:
            metadata = row.get("metadata") or {}
            if not isinstance(metadata, dict):
                continue
            refs = metadata.get("source_refs") or []
            row_refs = {source_ref_key(ref) for ref in refs if isinstance(ref, dict)}
            if not (wanted & row_refs):
                continue
            events.append(
                {
                    "id": row.get("id"),
                    "memory": row.get("memory"),
                    "event": row.get("event", "ADD"),
                    "metadata": metadata,
                }
            )
        return events

    def _begin_task_attempt(self, task_id: str) -> int:
        """登记一次执行尝试：回收后重试会拿到新的 attempt 号。

        旧 attempt 的终态写会被 attempt 号挡住（见 ``_task_is_current_attempt``），
        不会出现「RUNNING → FAILED → COMPLETED」这种状态翻转。
        登记失败不阻断写入：没有 attempt 号时退回到旧行为。
        """
        holder: dict[str, int] = {}

        def mutate(task: TaskEntry) -> None:
            attempt = int(task.result.get("attempt", 0) or 0) + 1
            task.result = {**task.result, "attempt": attempt}
            holder["attempt"] = attempt

        try:
            self._mutate_task_with_retry(task_id, mutate)
        except Exception as exc:  # noqa: BLE001 - 登记失败不该阻断写入
            logger.bind(task_id=task_id, error_type=type(exc).__name__).warning(
                "memory task attempt registration failed"
            )
            return 0
        return holder.get("attempt", 0)

    @staticmethod
    def _task_is_current_attempt(task: TaskEntry, attempt: int) -> bool:
        if attempt == 0:
            # 没登记上 attempt：退回到旧行为，不阻断终态写。
            return True
        return int(task.result.get("attempt", 0) or 0) == attempt

    def _run_with_task_heartbeat(self, task_id: str, action: Callable[[], Any]) -> Any:
        """执行期间刷新任务行（心跳）。

        孤儿回收按「任务行多久没更新」判定：健康的慢任务只要还在刷新，就
        不会被误判成孤儿，也不会被标成 failed。
        """
        stop = Event()
        interval = max(0.01, self.task_heartbeat_seconds)

        def _beat() -> None:
            while not stop.wait(interval):

                def touch(task: TaskEntry) -> None:
                    task.result = {
                        **task.result,
                        "heartbeat_at": datetime.now(UTC).isoformat(),
                    }

                try:
                    self._mutate_task_with_retry(task_id, touch)
                except Exception as exc:  # noqa: BLE001 - 心跳失败不该影响主流程
                    # 一次 DB 抖动不能就此结束心跳：心跳停了，健康的长任务会被
                    # 当成孤儿回收。下一次继续打。
                    logger.bind(task_id=task_id, error_type=type(exc).__name__).warning(
                        "memory task heartbeat failed"
                    )
                    continue

        thread = Thread(target=_beat, daemon=True, name=f"task-heartbeat-{task_id}")
        thread.start()
        try:
            return action()
        finally:
            stop.set()
            thread.join(timeout=1.0)

    def recover_pending_writes(self) -> int:
        """启动时重放未完成的 L3 写入。

        async append 已经返回 accepted，调用方认为「写进去了」。进程崩溃或
        SIGKILL 之后，如果只把任务标成 failed 就结束，那条长期记忆就永远
        缺失。这里按 journal 重放抽取：journal 里有原始轮次，重放是幂等的
        （后端已有记录时复用，不重复抽取）。
        """
        if self.l3_write_mode != "async":
            return 0
        recovered = 0
        # 先把待恢复任务**全部**分页收集完，再开始处理。
        # 边取边处理会漏任务：恢复完的任务状态变成 COMPLETED，退出
        # 「RUNNING/PENDING」过滤集，列表缩短，offset 就跳过了未处理项。
        pending = self._collect_pending_write_tasks()
        for task in pending:
            if task.op_type is not OperationType.WRITE_ROUND:
                continue
            scope = task.scope or {}
            round_id = scope.get("round_id")
            user_id = scope.get("user_id")
            namespace = scope.get("long_term_scope_id") or self.LONG_TERM_SCOPE_ID
            if not round_id or not user_id:
                continue
            entry = self.repository.get_round(str(round_id))
            if entry is None:
                # 轮次已被擦除：不重放。
                continue
            source_refs = [{"session_id": entry.session_id, "round_id": entry.round_id}]
            try:
                prefetched = self._prefetch_backend_events(
                    user_id=str(user_id),
                    memory_scope_id=str(namespace),
                    source_refs=source_refs,
                )
                self._run_l3_write(
                    messages=[
                        {
                            "role": str(message.get("role", "user")),
                            "content": str(message.get("content", "")),
                        }
                        for message in entry.messages
                    ],
                    user_id=str(user_id),
                    memory_scope_id=str(namespace),
                    source_refs=source_refs,
                    # 重放必须沿用该轮原本的类型/分类/TTL 策略，否则
                    # state 会被重放成 profile、TTL 丢失。
                    request_metadata=self._replay_metadata(entry),
                    prefetched_events=prefetched,
                )
            except Exception as exc:  # noqa: BLE001 - 单条失败不影响其它恢复
                logger.bind(
                    task_id=task.task_id,
                    round_id=round_id,
                    error_type=type(exc).__name__,
                ).warning("memory pending write recovery failed")
                continue

            def finalize(current: TaskEntry) -> None:
                if is_finalized(current.status):
                    return
                current.status = TaskStatus.COMPLETED

            self._mutate_task_with_retry(task.task_id, finalize)
            recovered += 1
        if recovered:
            logger.bind(recovered_count=recovered).info("memory pending writes recovered")
        return recovered

    def _collect_pending_write_tasks(self) -> list[TaskEntry]:
        """分页取全部待恢复的 L3 写入任务。

        单页上限会让超过一页的 accepted 写入永久停留在 RUNNING，最后被
        当成孤儿标成 failed —— 那些长期记忆就永远缺失了。
        """
        page_size = 200
        collected: list[TaskEntry] = []
        offset = 0
        while True:
            page = self.repository.list_tasks(
                statuses=[TaskStatus.RUNNING.value, TaskStatus.PENDING.value],
                limit=page_size,
                offset=offset,
            )
            if not page:
                break
            collected.extend(page)
            if len(page) < page_size:
                break
            offset += len(page)
        return collected

    def _run_l3_write(
        self,
        *,
        messages: list[dict[str, str]],
        user_id: str,
        memory_scope_id: str,
        source_refs: list[dict[str, str]],
        request_metadata: dict[str, Any],
        prefetched_events: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """执行一次 L3 写入流程：检查删除遮罩、调用后端、刷新本地缓存。

        流程图::

            进入 (messages, user_id, memory_scope_id,
                  source_refs, request_metadata)
                │
                ▼
            绑定日志上下文
            (user_id, memory_scope_id, message_count,
             source_ref_count, metadata_keys)
                │
                ▼
            INFO: "memory l3 write started"
                │
                ▼
            ┌── 遮罩检查 ──────────────────────────────┐
            │  _source_refs_excluded()                  │
            │  (检查删除墓碑 / 排除集合)               │
            └───────────────────────┬─────────────────┘
                    │ 命中
                    │   └─► INFO "l3 write skipped"
                    │       └─► 返回 [{"event": "SKIP",
                    │                    "reason": "source_ref_excluded"}]
                    │
                    ▼ 未命中
            ┌── 后端抽取 ──────────────────────────────┐
            │  _add_l3_from_messages()                 │
            │    ├─ 组装 l3_metadata (含 source_refs)  │
            │    ├─ 拼接 source_text                   │
            │    ├─ backend.add()                      │
            │    │    → Mem0LibraryMemoryBackend._call │
            │    ├─ 二次遮罩检查（_source_refs_excluded）│
            │    │   → 命中则 backend.delete_many 撤销 │
            │    └─ 对每个 event: _index_l3_event()    │
            │         ├─ 锁内 _index_l3_event_locked   │
            │         │   ├─ upsert MemoryIndexEntry   │
            │         │   └─ 收集 _BackendUpdate/      │
            │         │      _BackendDeleteSync 回调   │
            │         └─ 锁外 _run_backend_writes      │
            └───────────────────────┬─────────────────┘
                                │
                                ▼
            INFO: "memory l3 write completed"
            (l3_event_count)
                │
                ▼
            返回 events 列表

        注意：
        - ``backend.add`` 可能抛出 ``RuntimeError("mem0 library add failed: ...")``，
          由 :meth:`append` 或 :meth:`_complete_async_l3_write` 统一捕获并把
          task 标 ``FAILED``，调用方不会降级——L3 写入失败是必须上报的硬错误。
        - 二次遮罩检查用于竞态防护：另一并发路径可能在 ``backend.add`` 期间
          把同一 source_refs 标进删除集合，此时本地索引要回滚新写入的 mem0 记录。
        """
        run_log = logger.bind(
            user_id=user_id,
            memory_scope_id=memory_scope_id,
            message_count=len(messages),
            source_ref_count=len(source_refs),
            metadata_keys=self._metadata_key_summary(request_metadata),
        )
        run_log.info("memory l3 write started")
        # 类型准入：注册表声明了哪些角色可以作为该类型来源、该类型是否可抽取。
        # 程序性规则之类 extractor=none / 角色受限的类型在这里就不该抽取。
        type_spec = self._type_spec_from_metadata(request_metadata, memory_scope_id)
        if not type_spec.allows_extraction():
            run_log.bind(memory_type=type_spec.name).info(
                "memory l3 write skipped: type has no extractor"
            )
            return [{"event": "SKIP", "reason": "type_not_extractable"}]
        # 来源角色由类型策略决定（spec §4.2 / ADR-0008）：assistant 的话不是
        # 用户事实来源，tool 事件只有类型显式接受时才参与抽取。
        allowed_roles = set(type_spec.source_roles)
        if not any(str(message.get("role", "")) in allowed_roles for message in messages):
            run_log.bind(memory_type=type_spec.name).info(
                "memory l3 write skipped: no message role allowed for type"
            )
            return [{"event": "SKIP", "reason": "role_not_allowed_for_type"}]
        if self._source_refs_excluded(user_id, memory_scope_id, source_refs):
            run_log.bind(reason="source_ref_excluded").info("memory l3 write skipped")
            return [{"event": "SKIP", "reason": "source_ref_excluded"}]
        # S5: 写入前廉价过滤层（slot 命中 / 长消息 / metadata 强制）—— 任一
        # 命中即送 mem0；全不命中则只落 L1/L2，被过滤的轮不会在 Milvus 沉淀
        # 不可召回的"暗数据"，顺带消灭 B-4（白名单外记忆写入 mem0 但永不可召回）。
        from thinkback.infra.config import settings as _settings

        if not should_extract_to_l3(
            messages=messages,
            metadata=request_metadata,
            allowed_slots=_settings.memory_p0_slots_list or None,
        ):
            run_log.bind(reason="pre_extract_gate_failed").info("memory l3 write skipped")
            return [{"event": "SKIP", "reason": "pre_extract_gate_failed"}]
        # 抽取指令：全局默认 + 类型指令，服务侧拼好后传给引擎（ADR-0014）。
        # 产生这条事实的策略版本一并记下，策略变更后仍能解释它的来源
        # （ADR-0009）。
        extraction_prompt = build_extraction_prompt(
            DEFAULT_EXTRACTION_INSTRUCTIONS,
            type_spec.extraction_prompt_text,
        )
        write_metadata = {
            **request_metadata,
            "policy_version": self._type_registry(memory_scope_id).version,
            "extraction_prompt_version": type_spec.extraction_prompt_version or "default",
            "extractor": type_spec.extractor,
        }
        l3_events = self._add_l3_from_messages(
            messages,
            user_id=user_id,
            memory_scope_id=memory_scope_id,
            source_refs=source_refs,
            request_metadata=write_metadata,
            # **不往引擎传到期日**（ADR-0016 §4）：保留期由服务层管。到期日
            # 已经随 ``request_metadata["expires_at"]`` 落进 metadata，那份是
            # Thinkback 自己的账 —— 本地索引过滤、召回挡过期、保留期作业
            # 物理清理都读它。
            extraction_prompt=extraction_prompt,
            allowed_roles=allowed_roles,
            prefetched_events=prefetched_events,
        )
        run_log.bind(l3_event_count=len(l3_events)).info("memory l3 write completed")
        return l3_events

    def recall(self, request: RecallMemoryRequest) -> RecallMemoryResponse:
        """召回 L1/L2/L3 记忆。

        request.query 只用于匹配和后端检索；日志记录 query_length 与召回参数，避免
        将用户查询原文写入日志。

        流程图::

            进入 RecallMemoryRequest
            (user_id, session_id, query,
             l3_limit, token_budget, l3_score_threshold)
                │
                ▼
            解析 session_scope_id / l3_scope_id
            LOGGER_MEMORY.started("recall", …)
            INFO: "memory recall started"
                │
                ▼
            （无意图拦截：intent 轴已删除）
                │
                ▼
            items = []
            degradation_reasons = []
                │
                ▼
            ┌── L1 召回 (本地短期) ─────────────────────┐
            │  for entry in inputs.l1_entries:           │
            │    content = 拼接非受限消息              │
            │    items.append(MemoryItem(              │
            │        layer="L1", content, source))     │
            └───────────────────────┬─────────────────┘
                                │
                                ▼
            ┌── L2 召回 (本地摘要) ─────────────────────┐
            │  summary = inputs.summary                 │
            │  ├─ ACTIVE + text → append(L2)           │
            │  ├─ STALE  + text → append(L2) +         │
            │  │                 degradation +=        │
            │  │                 "l2_stale"            │
            │  ├─ DIRTY → degradation +=               │
            │  │            "l2_dirty_skipped"         │
            │  └─ REBUILDING → degradation +=          │
            │                  "l2_rebuilding"         │
            └───────────────────────┬─────────────────┘
                                │
                                ▼
            （总是查 L3：intent 轴已删除，没有「跳过 L3」这条路）
                │
                ▼
            ┌── L3 召回 (后端语义检索) ────────────────┐
            │  active = inputs.active_memories         │
            │  by_backend_id = {m.backend_memory_id: │
            │                    m for m in active}   │
            │  query_slot = _query_conflict_slot(q)   │
            │  if query_slot:                          │
            │      _backfill_matching_slot_memories(  │
            │          items, query, active)          │
            │                                          │
            │  try:                                     │
            │      backend.search(query, …)            │
            │  except RuntimeError:                     │
            │      degradation += "l3_backend_…        │
            │                   unreachable"           │
            │      backend_items = []                   │
            │                                          │
            │  for item in backend_items:               │
            │      indexed = by_backend_id.get(        │
            │          item.id)                        │
            │      ├─ None → 跳过（不在本地索引里）   │
            │      ├─ context 不允许 → 跳过           │
            │      ├─ query_slot 不匹配 → 跳过        │
            │      └─ 通过 → append(L3)                │
            └───────────────────────┬─────────────────┘
                                │
                                ▼
            ┌── 去重 + 裁剪 ───────────────────────────┐
            │  clipped = _dedupe_and_clip(             │
            │      items, token_budget)                │
            │    ├─ 按 layer 优先级排序                │
            │    ├─ LRU 去重                           │
            │    └─ token 截断                         │
            └───────────────────────┬─────────────────┘
                                │
                                ▼
            LOGGER_MEMORY.completed("recall", "ok", …)
            INFO: "memory recall completed"
            (item_count, degraded, queried_l3)
                │
                ▼
            返回 RecallMemoryResponse
            (status="ok", degraded, degradation_reasons,
             items=clipped_items)

        关键设计：
        - L1/L2 来自本地 repository（in-memory / SQLAlchemy），永远可用。
        - L3 走 mem0 语义检索，**失败时降级为只返回 L1/L2**，
          不抛 502。降级通过 ``degradation_reasons`` 暴露给上游。
        - L2 的 STALE/DIRTY/REBUILDING 状态会同时出现在 items 和
          degradation_reasons 中，让客户端知道"数据可能不准"。
        """
        session_scope_id = self._session_scope_id(request)
        l3_scope_id = self._long_term_scope_id(request)
        LOGGER_MEMORY.started(
            "recall",
            user_id=request.user_id,
            session_id=request.session_id,
            query_length=len(request.query),
            l3_limit=request.l3_limit,
        )
        recall_log = logger.bind(
            user_id=request.user_id,
            session_id=request.session_id,
            query_length=len(request.query),
            l3_limit=request.l3_limit,
            token_budget=request.token_budget,
        )
        recall_log.info("memory recall started")

        items: list[MemoryItem] = []
        degradation_reasons: list[str] = []
        # 准入上下文（ADR-0022）。请求带 requester 且服务配了准入层 ⇒
        # 启用准入；否则不启用（未启用 ≠ 判定失败）。
        admission = self._admission_context(request)
        # 装了准入层却没带 requester ⇒ fail-closed（ADR-0022 §4）。
        # 短路在这里发生，**不碰引擎**：没有身份就拼不出任何过滤条件，
        # 此时发查询 = 一次越权召回。
        if admission is None and self.admission_layer is not None:
            return self._recall_without_requester()
        # 与重建/摘要同口径：已删/被取代/被遗忘事实的来源轮次不进召回。
        # delete 只 clear_l1 不墓碑 journal（多事实共享轮次时保留原文），
        # 但 get_l1 冷缓存会回源 journal —— 不过滤就等于把已删除事实原文复活。
        # 排除集按用户聚合（不按 scope）：L3 记忆在长期 scope，轮次在会话 scope，
        # 按 scope 过滤会漏掉「记忆已删除/已遗忘」的轮次 → 原文从 L1 复活。
        # 聚合范围限定在本 namespace：session_id 只在 namespace 内唯一。
        # 四处数据互不依赖（排除过滤在下面做，不在仓储层），一次并发取回：
        # 串行时每处都是一次完整往返，PG 一卡就串成秒级（实测 2026-11-03：
        # 争用下每次 75-250ms，四处 2.5s，引擎调用本身只要 327ms）。
        recall_inputs = self.repository.recall_inputs(
            user_id=request.user_id,
            session_scope_id=session_scope_id,
            session_id=request.session_id,
            l3_scope_id=l3_scope_id,
        )
        excluded_refs = recall_inputs.excluded_refs
        for entry in recall_inputs.l1_entries:
            if (entry.session_id, entry.round_id) in excluded_refs:
                continue
            # 保留说话人：助手的话不能和用户的话混成一段，否则召回后无法区分
            # 「用户说过」与「助手说过」。
            content = "\n".join(
                f"{message.get('role', 'user')}: {message.get('content', '')}"
                for message in entry.messages
                if not self._text_is_restricted_or_unsafe(message.get("content", ""))
            )
            # L1 逐轮过准入：轮次自带 request_metadata（含受众标签）。
            if admission is not None and not admission.admit_metadata(
                _audience_from_mapping(entry.request_metadata)
            ):
                continue
            # 「可见但明细受限」（ADR-0023 ``answer_redacted``）在**每条**
            # 召回路径上都要一致：只挂在 L3 的话，同一条记忆走 L1 时
            # 动作建议会退回 ``answer`` —— 调用方就会把明细原样说出去。
            l1_metadata: dict[str, Any] = {}
            if admission is not None and is_redact_marked(entry.request_metadata):
                l1_metadata["acl_redacted"] = "true"
                admission.mark_partial(entry.round_id)
            items.append(
                MemoryItem(
                    layer="L1",
                    content=content,
                    source=entry.round_id,
                    metadata=l1_metadata,
                )
            )

        summary = recall_inputs.summary
        # L2 是**聚合产物**（多轮合成）—— 同样要过准入，不能因「是摘要」
        # 而绕过（ADR-0022 §4）。摘要有自己的受众标签（所聚合各轮的
        # 交集）；没有标签 ⇒ 挡住（fail-closed）。
        if (
            summary
            and admission is not None
            and not admission.admit_metadata(
                _audience_from_mapping({"acl_audience": summary.acl_audience})
            )
        ):
            summary = None
        # 摘要是聚合产物：**任意一轮**受限 ⇒ 整份摘要受限（ADR-0023）。
        # 摘要由那几轮的原文合成，只要含一轮受限内容就不能当正常作答。
        summary_redacted = bool(summary and getattr(summary, "acl_redact", False))
        if summary and summary_redacted and admission is not None:
            admission.mark_partial(summary.summary_id)
        if summary and summary.summary_state is SummaryState.ACTIVE and summary.summary_text:
            items.append(
                MemoryItem(
                    layer="L2",
                    content=summary.summary_text,
                    source=summary.summary_id,
                    metadata={"acl_redacted": "true"} if summary_redacted else {},
                )
            )
        elif summary and summary.summary_state is SummaryState.STALE and summary.summary_text:
            degradation_reasons.append("l2_stale")
            items.append(
                MemoryItem(
                    layer="L2",
                    content=summary.summary_text,
                    source=summary.summary_id,
                    metadata={
                        "summary_state": SummaryState.STALE.value,
                        **({"acl_redacted": "true"} if summary_redacted else {}),
                    },
                )
            )
        elif summary and summary.summary_state is SummaryState.DIRTY:
            degradation_reasons.append("l2_dirty_skipped")
        elif summary and summary.summary_state is SummaryState.REBUILDING:
            degradation_reasons.append("l2_rebuilding")

        recalled_entries: list[Any] = []
        active_memories = recall_inputs.active_memories
        active_memory_by_backend_id = {
            memory.backend_memory_id: memory for memory in active_memories
        }
        query_slots = query_conflict_slots(request.query)
        primary_slot = query_slots[0] if query_slots else None
        if primary_slot is not None:
            backfilled = self._backfill_matching_slot_memories(
                items,
                query=request.query,
                active_memories=active_memories,
                query_slots=query_slots,
                admission=admission,
            )
            recalled_entries.extend(backfilled)
        # 语义检索始终执行：命中固定槽位只是「可能问到哪条事实」的提示，
        # 不能当成跳过检索的理由 —— 复合提问（位置 + 饮食）会因此丢掉一半答案。
        # 准入条件进引擎查询（ADR-0022 §2）：过滤必须发生在 ANN **之前**，
        # 否则越权记录会占掉 top-k 名额，裁剪后 limit 不够。
        # 引擎若不支持这个能力位，服务层退化为「取回后裁剪」并如实说明
        # （见 ``_engine_admission_filter``）。
        admission_filter = self._engine_admission_filter(admission)
        # **缺可选能力要如实说**（ADR-0016 §2）：准入层装着、引擎又不支持
        # 「过滤发生在 ANN 之前」，那么越权记录会占掉 top-k 名额 —— 裁剪后
        # 剩下的条数可能不够，而调用方看到的响应里没有任何提示。这是**真实
        # 的后端差异**（不是实现瑕疵），所以报降级：调用方据此知道「这次
        # 召回可能条数偏少 / 越权泄漏率偏高」。
        if admission is not None and admission_filter is None:
            degradation_reasons.append("engine_admission_filter_unsupported")
        try:
            backend_items = self.engine.recall(
                request.query,
                scope=self._scope(request.user_id, l3_scope_id),
                # 候选放宽到两倍：引擎的 threshold 卡的是**语义分**，语义分不高
                # 但词命中的事实会被挡在门外（中文里很常见：问「RCA 槽在哪一步」，
                # 记忆写的是「RCA 槽排在第 3 道」）。中文分词器上线后 BM25 是
                # 有分量的，所以关掉引擎的语义门，改由服务侧按「语义分达标
                # **或** 综合分达标」放行（ADR-0004）。
                limit=max(request.l3_limit * 2, 10),
                admission_filter=admission_filter,
            )
        except RuntimeError as exc:
            recall_log.bind(
                error_type=type(exc).__name__,
                error_message=str(exc),
            ).warning("memory recall degraded: l3 backend unreachable")
            degradation_reasons.append("l3_backend_unreachable")
            backend_items = []
        # 逐条判定之前的计数快照：探测要对账，避免引擎「声明了能力位却把
        # 被挡条目也带回来」时同一条被计两次。
        filtered_before_l3_loop = admission.filtered_out if admission is not None else 0
        l3_accepted = 0
        for item in backend_items:
            if l3_accepted >= request.l3_limit:
                break
            if not self._l3_item_relevant(item, threshold=request.l3_score_threshold):
                continue
            memory_id = item.memory_id
            indexed_memory = active_memory_by_backend_id.get(memory_id)
            if indexed_memory is None:
                continue
            # 准入判定（权威）。引擎侧已经过滤过一遍（能力位支持时），
            # 这里再判一次是**纵深防御**：引擎侧的过滤条件可能被后端
            # 限制表达得更窄（mem0 的 Milvus 只认顶层标量等值），
            # 服务层这一遍才是最终判定。
            if admission is not None and not admission.admit_metadata(
                _audience_from_mapping(item.metadata)
            ):
                continue
            # 「可见但明细受限」的条目（ADR-0023 ``answer_redacted``）：
            # 标记留在召回项的 metadata 里 —— 正文照给（调用方据此写
            # 高层摘要），但整体动作建议变成 ``answer_redacted``，
            # 调用方就知道**不要**把明细原样说出去。
            # 判定口径与服务层其它入口共用同一个函数（``is_redact_marked``）
            # —— 自己再写一遍真值解析，迟早在某处漏掉一个写法。
            redact = admission is not None and is_redact_marked(item.metadata)
            # 过期事实不进上下文：后端会隐藏它，本地索引也必须挡住它。
            if memory_is_expired(indexed_memory):
                continue
            # **隔离态不进召回**（B7(b)）：隔离是「暂不使用」，不是「低优先级」。
            # 混进召回结果会让用户以为系统给了它答案 —— 而隔离的原因正是
            # 「这条不可信到不能参与回答」。
            #
            # 注意与「不可信」的区别：不可信（untrusted）**仍可召回**，只是
            # 排在可信来源之后（排序键）；隔离（quarantined）是**不召回**。
            if memory_is_quarantined(indexed_memory):
                continue
            # P2#6 双时态兜底：失效时刻已定的记忆不再进入召回
            # （状态过滤之外的第二道闸，覆盖多副本竞争/遗留行）。
            if getattr(indexed_memory, "invalid_at", None) is not None:
                continue
            # 单槽位精确提问：只保留该槽位的事实（问猫名不该召回住址）。
            # 复合提问（位置 + 饮食）命中多个槽位时放开，否则会丢掉一半答案。
            if (
                primary_slot is not None
                and len(query_slots) == 1
                and self._memory_conflict_slot(indexed_memory.memory_text) != primary_slot
            ):
                continue
            l3_metadata = self._recall_l3_metadata(item.metadata)
            # **信任等级从本地索引取**（B7(b)）：引擎侧的 metadata 里没有它 ——
            # 信任等级是 Thinkback 写入时落的（服务端按来源类型推导），引擎
            # 不参与。调用方需要它来区分「这条来自不可信来源」。
            indexed_trust = str(indexed_memory.metadata.get("trust_level") or "").strip()
            if indexed_trust:
                l3_metadata["trust_level"] = indexed_trust
            if redact:
                # 标记透传给调用方：它据此写高层摘要而不是明细。
                l3_metadata["acl_redacted"] = "true"
            items.append(
                MemoryItem(
                    layer="L3",
                    content=indexed_memory.memory_text,
                    source=self.engine.engine_id,
                    memory_id=indexed_memory.memory_id,
                    score=item.score,
                    # 引擎自己的重排分（ADR-0038）。**只有引擎给了才带** ——
                    # 服务层不自己编相关性判断。没带时 L3 仍按引擎综合分排序。
                    rerank_score=(
                        float(rerank_score)
                        if self.rerank_enabled
                        and (rerank_score := _rerank_score_of(item)) is not None
                        else None
                    ),
                    metadata=l3_metadata,
                    recall_count=getattr(indexed_memory, "recall_count", 0) or 0,
                    last_recalled_at=getattr(indexed_memory, "last_recalled_at", None),
                    valid_at=getattr(indexed_memory, "valid_at", None),
                )
            )
            recalled_entries.append(indexed_memory)
            l3_accepted += 1
            if redact and admission is not None:
                # 部分可见（ADR-0023）：内容给了，但动作建议降为
                # ``answer_redacted``。记真实 ID（不是哨兵）。
                admission.mark_partial(indexed_memory.memory_id)

        # L3 的准入条件拼进了引擎查询（ADR-0022 §2：过滤在 ANN 之前）——
        # 越权条目根本不会返回给服务层，所以服务层**看不到**它们，也就不会
        # 逐条计数。不补的话：存在且被拒的记忆会被报成 ``no_memory``
        # （「我没有」），而不是 ``refuse``（「我知道，但你不能看」）。
        #
        # 用本地索引探测「本作用域内有多少条**相关但被挡**的记忆」补上计数。
        # 相关性判据与槽位回填那条路完全一致（过期/失效/上下文词/单槽位）。
        # 只在**过滤条件真的交给了引擎**时才需要探测：引擎不支持在 ANN 前
        # 过滤时（能力位缺失）它会把被挡条目原样返回，循环里已经逐条计过
        # 数，再探测一次就是双计。
        if admission is not None and admission_filter is not None:
            probed = self._count_blocked_l3_memories(
                active_memories,
                query=request.query,
                query_slots=query_slots,
                primary_slot=primary_slot,
                admission=admission,
            )
            already_counted = admission.filtered_out - filtered_before_l3_loop
            admission.add_filtered(max(probed - already_counted, 0))
        clipped_items = self._dedupe_and_clip(items, request.token_budget, namespace=l3_scope_id)
        # 预算比最便宜的一条记忆还小 → 物理上装不下任何一条 → 召回返回空包。
        # 这时必须说清楚是「预算不够」而不是「没有记忆」：调用方拿到空包却
        # 看不到 degraded 标记，会以为用户真的没有相关记忆，于是不再调召回
        # 或调高预算 —— 两种反应都会让记忆白记。
        if items and not clipped_items:
            degradation_reasons.append("token_budget_too_small")
        # P2#7：被召回即强化（艾宾浩斯信号，debounce 限流写放大）。
        # 只对**真正进入上下文**的记忆计数：被去重（同内容/同槽位）或被预算
        # 裁掉的条目并没有暴露给模型，计进去会形成「召回 → 计数涨 → 强度涨 →
        # 排名提前 → 更容易召回」的曝光偏差闭环。
        delivered_memory_ids = {
            item.memory_id for item in clipped_items if item.layer == "L3" and item.memory_id
        }
        self._touch_recalled_entries(
            [entry for entry in recalled_entries if entry.memory_id in delivered_memory_ids]
        )
        LOGGER_MEMORY.completed(
            "recall",
            "ok",
            item_count=len(clipped_items),
            degraded=bool(degradation_reasons),
            degradation_reason_count=len(degradation_reasons),
        )
        recall_log.bind(
            item_count=len(clipped_items),
            degraded=bool(degradation_reasons),
            degradation_reasons=degradation_reasons,
            queried_l3=True,
        ).info("memory recall completed")
        # 动作建议（ADR-0023）。可见内容非空 ⇒ answer；没有可见内容但
        # 有被挡的 ⇒ refuse（我知道，但你不能看）；两者都没有 ⇒ no_memory。
        if admission is None:
            suggested_action = (
                SuggestedAction.ANSWER if clipped_items else SuggestedAction.NO_MEMORY
            )
            filtered_out = 0
        else:
            suggested_action = admission.suggested_action(has_items=bool(clipped_items))
            filtered_out = admission.filtered_out
            if admission.fail_closed:
                # 准入不可用是**降级**（服务没做好），与动作建议正交。
                degradation_reasons.append("admission_unavailable")
        return RecallMemoryResponse(
            status="ok",
            degraded=bool(degradation_reasons),
            degradation_reasons=degradation_reasons,
            items=clipped_items,
            suggested_action=suggested_action,
            filtered_out=filtered_out,
        )

    def delete(self, request: DeleteMemoryRequest) -> DeleteMemoryResponse:
        """删除单条、单会话或用户全部记忆。

        request.scope 决定删除范围；operation_id 用于幂等；memory_id 只在单条删除时
        必填。日志只记录是否提供 memory_id，不记录记忆内容。
        """
        session_scope_id = self._session_scope_id(request)
        l3_scope_id = self._long_term_scope_id(request)
        delete_log = logger.bind(
            user_id=request.user_id,
            session_id=request.session_id,
            scope=request.scope.value,
            operation_id=request.operation_id,
            has_memory_id=request.memory_id is not None,
        )
        delete_log.info("memory delete started")
        task_scope = {
            "user_id": request.user_id,
            "session_id": request.session_id,
            "session_scope_id": session_scope_id,
            "long_term_scope_id": l3_scope_id,
            "delete_scope": request.scope.value,
            "memory_id": request.memory_id,
        }
        self._validate_delete_required_identifiers(request)
        existing_task = self.repository.get_task(f"memory-delete:{request.operation_id}")
        if existing_task:
            self._assert_operation_scope_matches(
                existing_task,
                task_scope,
                operation_name="delete",
            )
            existing_response = self._existing_delete_response(
                existing_task=existing_task,
                delete_log=delete_log,
            )
            if existing_response is not None:
                return existing_response
        task = existing_task or TaskEntry(
            task_id=f"memory-delete:{request.operation_id}",
            request_id=request.request_id,
            op_type={
                DeleteScope.MEMORY: OperationType.DELETE_MEMORY,
                DeleteScope.SESSION: OperationType.DELETE_SESSION,
                DeleteScope.ALL: OperationType.DELETE_ALL,
            }[request.scope],
            scope=task_scope,
            status=TaskStatus.RUNNING,
            operation_id=request.operation_id,
        )
        if existing_task is None:
            task, task_claimed = self.repository.claim_task(task)
            self._assert_operation_scope_matches(
                task,
                task_scope,
                operation_name="delete",
            )
            if not task_claimed:
                existing_response = self._existing_delete_response(
                    existing_task=task,
                    delete_log=delete_log,
                )
                if existing_response is not None:
                    return existing_response
        was_retrying_failed_task = is_retryable(task.status)
        task.request_id = request.request_id
        task.op_type = {
            DeleteScope.MEMORY: OperationType.DELETE_MEMORY,
            DeleteScope.SESSION: OperationType.DELETE_SESSION,
            DeleteScope.ALL: OperationType.DELETE_ALL,
        }[request.scope]
        task.scope = task_scope
        task.operation_id = request.operation_id
        task.status = TaskStatus.RUNNING
        task.last_error = None
        if was_retrying_failed_task:
            task.retry_count += 1
            self._check_retry_budget(task)
        self.repository.save_task(task)
        affected_memory_ids: list[str] = []
        pending_cleanup_tasks = 0
        deferred_backend_deletes: list[_BackendDeleteSync] = []

        try:
            with self._index_mutation_lock:
                if request.scope is DeleteScope.MEMORY:
                    (
                        affected_memory_ids,
                        pending_cleanup_tasks,
                        deferred_backend_deletes,
                    ) = self._delete_one_memory(
                        request,
                        retry_failed_task=was_retrying_failed_task,
                    )
                elif request.scope is DeleteScope.SESSION:
                    (
                        affected_memory_ids,
                        pending_cleanup_tasks,
                        deferred_backend_deletes,
                    ) = self._delete_session_memories(
                        request,
                        retry_failed_task=was_retrying_failed_task,
                    )
                else:
                    (
                        affected_memory_ids,
                        pending_cleanup_tasks,
                        deferred_backend_deletes,
                    ) = self._delete_all_memories(
                        request,
                        retry_failed_task=was_retrying_failed_task,
                    )
        except Exception as exc:
            with self._task_status_lock:
                # 重新读取后再写：删除体内已提交的清理回调会并发改写同一任务，
                # 用陈旧快照直接覆盖会丢失计数；FAILED 是操作级终态，必须保留。
                task = self.repository.get_task(task.task_id) or task
                task.status = TaskStatus.FAILED
                task.last_error = str(exc)
                self.repository.save_task(task)
            delete_log.bind(task_id=task.task_id, error_type=type(exc).__name__).warning(
                "memory delete failed"
            )
            raise

        # H-3: 在锁外执行 sync 模式下累积的 backend.delete，避免 mem0 网络 I/O
        # 串行化其他同 user L3 写。失败不吞：让异常向上抛，外层 except 块会
        # 把 task 标 FAILED + last_error 写回，保持与 H-3 修复前 sync 路径
        # "backend 失败 → 抛 RuntimeError → task FAILED" 的契约一致。
        try:
            for deferred in deferred_backend_deletes:
                deferred()
        except Exception as exc:
            with self._task_status_lock:
                captured_exc = exc

                def mark_failed(task_to_update: TaskEntry) -> None:
                    task_to_update.status = TaskStatus.FAILED
                    task_to_update.last_error = str(captured_exc)

                task = self.repository.get_task(task.task_id) or task
                if task is not None:
                    self._mutate_task_with_retry(
                        task.task_id,
                        mark_failed,
                        log_context={"stage": "delete_backend_cleanup_failed"},
                    )
                    task = self.repository.get_task(task.task_id) or task
            delete_log.bind(
                task_id=task.task_id,
                backend_memory_id=(
                    deferred_backend_deletes[0].memory_id if deferred_backend_deletes else None
                ),
                error_type=type(exc).__name__,
            ).warning("memory delete backend cleanup failed")
            raise

        with self._task_status_lock:
            # S3 (P1a 自动重放): 跨副本 CAS 冲突时由
            # ``_mutate_task_with_retry`` 重读快照重放。mutate 内部基于最新
            # 状态决定 status（保留另一副本已 FAILED 的终态，避免把已失败
            # 的任务改回 COMPLETED）。
            current_task = self.repository.get_task(task.task_id)
            if current_task is not None and is_finalized(current_task.status):
                registered_pending_cleanup_tasks = 0
            else:
                current_task = current_task or task
                registered_pending_cleanup_tasks = int(
                    current_task.result.get("pending_cleanup_tasks", 0)
                )

            def finalize_delete(task_to_update: TaskEntry) -> None:
                # 保留终态：另一副本已 FAILED/COMPLETED 时跳过 status 改写
                if is_finalized(task_to_update.status):
                    pending_cleanup_tasks = 0
                elif registered_pending_cleanup_tasks:
                    task_to_update.status = TaskStatus.RUNNING
                    pending_cleanup_tasks = registered_pending_cleanup_tasks
                else:
                    task_to_update.status = TaskStatus.COMPLETED
                    pending_cleanup_tasks = 0
                task_to_update.result = {
                    **task_to_update.result,
                    "affected_count": len(affected_memory_ids),
                    "affected_memory_ids": affected_memory_ids,
                    "summary_state": SummaryState.DIRTY.value,
                    "scope": request.scope.value,
                    "session_id": request.session_id,
                    "pending_cleanup_tasks": pending_cleanup_tasks,
                }

            task = (
                self._mutate_task_with_retry(
                    task.task_id,
                    finalize_delete,
                    log_context={"stage": "delete_final"},
                )
                or task
            )
        delete_log.bind(
            status=task.status.value,
            task_id=task.task_id,
            affected_count=len(affected_memory_ids),
        ).info("memory delete completed")
        return DeleteMemoryResponse(
            status=task.status.value,
            task_id=task.task_id,
            affected_memories=len(affected_memory_ids),
            summary_state=SummaryState.DIRTY,
        )

    @staticmethod
    def _existing_delete_response(
        *,
        existing_task: TaskEntry,
        delete_log: Any,
    ) -> DeleteMemoryResponse | None:
        # N-3: 任务已 dead_letter，短路返回 failed 状态，避免客户端无限重试
        if existing_task.status is TaskStatus.DEAD_LETTER:
            delete_log.bind(
                status="failed",
                task_id=existing_task.task_id,
                retry_count=existing_task.retry_count,
            ).warning("memory delete dead_letter short-circuit")
            return DeleteMemoryResponse(
                status="failed",
                task_id=existing_task.task_id,
                affected_memories=0,
                summary_state=SummaryState.DIRTY,
            )
        if existing_task.status in {TaskStatus.PENDING, TaskStatus.RUNNING}:
            delete_log.bind(
                status="running",
                task_id=existing_task.task_id,
                affected_count=int(existing_task.result.get("affected_count", 0)),
            ).info("memory delete already running")
            return DeleteMemoryResponse(
                status="running",
                task_id=existing_task.task_id,
                affected_memories=int(existing_task.result.get("affected_count", 0)),
                summary_state=SummaryState.DIRTY,
            )
        if existing_task.status is TaskStatus.COMPLETED:
            delete_log.bind(
                status="already_done",
                task_id=existing_task.task_id,
                affected_count=int(existing_task.result.get("affected_count", 0)),
            ).info("memory delete completed")
            return DeleteMemoryResponse(
                status="already_done",
                task_id=existing_task.task_id,
                affected_memories=int(existing_task.result.get("affected_count", 0)),
                summary_state=SummaryState.DIRTY,
            )
        return None

    def suppress_memory(self, request: DeleteMemoryRequest) -> DeleteMemoryResponse:
        """逻辑下架（不可召回，保留记录与墓碑）。

        与 :meth:`erase` 的区别：suppress 保留原文供审计，erase 物理删除。
        """
        return self.delete(request)

    def erase(self, request: DeleteMemoryRequest) -> DeleteMemoryResponse:
        """物理擦除：把原文从各层存储里删掉。

        suppress（现 delete 语义）只让内容不可召回并保留墓碑；erase 会删除
        L1 轮次原文、L2 摘要正文、L3 业务索引行、后端向量记录，以及引擎侧
        残留（Mem0 本地 SQLite 的事实抽取历史与原始消息）。

        擦除是可续跑的多阶段操作：目标计划先落任务行，各阶段幂等；中途失败
        后用同一个 operation_id 重试会按计划接着做完，不会因为本地索引已经
        删掉就误报完成。返回的 task_id 是真实任务行，可被查询。

        已知残留：Mem0 的 history.db 是进程本地文件，多副本部署时每个副本各
        有一份，一次擦除只清到当前副本；向量库删除是逻辑删除，物理回收要靠
        compaction。审计里如实记录这两点。
        """
        l3_scope_id = self._long_term_scope_id(request)
        session_scope_id = self._session_scope_id(request)
        self._validate_delete_required_identifiers(request)

        task_id = f"memory-erase:{request.operation_id}"
        task_scope = {
            "user_id": request.user_id,
            "session_id": request.session_id,
            "session_scope_id": session_scope_id,
            "long_term_scope_id": l3_scope_id,
            "delete_scope": request.scope.value,
            "memory_id": request.memory_id,
        }
        existing_task = self.repository.get_task(task_id)
        if existing_task is not None:
            self._assert_operation_scope_matches(existing_task, task_scope, operation_name="erase")
            if existing_task.status is TaskStatus.COMPLETED:
                return self._existing_erase_response(existing_task)
            if existing_task.status in {TaskStatus.RUNNING, TaskStatus.DEAD_LETTER}:
                # 另一个执行者可能正在做（RUNNING）或预算已耗尽（DEAD_LETTER）：
                # 不碰它的进度，只回报真实状态——抢着跑会把它的阶段记账搅乱。
                return self._erase_in_progress_response(existing_task)
            # FAILED / PENDING：上一个执行者已经不在了，按计划续跑。
            return self._run_erase_stages(request, existing_task)

        task = TaskEntry(
            task_id=task_id,
            request_id=request.request_id,
            op_type=OperationType.ERASE,
            scope=task_scope,
            status=TaskStatus.RUNNING,
            operation_id=request.operation_id,
        )
        task, task_claimed = self.repository.claim_task(task)
        self._assert_operation_scope_matches(task, task_scope, operation_name="erase")
        if not task_claimed:
            # 抢不到：另一个写入者已经占了这一轮。
            if task.status is TaskStatus.COMPLETED:
                return self._existing_erase_response(task)
            return self._erase_in_progress_response(task)

        plan = self._plan_erase(request, l3_scope_id, session_scope_id)
        task.result = {"plan": plan, "done_stages": []}
        self.repository.save_task(task)
        return self._run_erase_stages(request, task)

    def _plan_erase(
        self,
        request: DeleteMemoryRequest,
        l3_scope_id: str,
        session_scope_id: str,
    ) -> dict[str, Any]:
        """算出擦除计划：目标记忆、后端 ID、会话与轮次。

        计划先落库再动数据：失败重试按计划续跑，不再依赖已经删掉的本地索引。
        """
        if request.scope is DeleteScope.MEMORY:
            targets = self._erase_targets_one(request, l3_scope_id)
            affected_sessions = {
                str(ref["session_id"])
                for memory in targets
                for ref in memory.source_refs
                if ref.get("session_id")
            }
            round_ids_by_session: dict[str, Any] = {}
            for memory in targets:
                for ref in memory.source_refs:
                    session_id = ref.get("session_id")
                    if not session_id:
                        continue
                    bucket = round_ids_by_session.setdefault(str(session_id), [])
                    round_id = ref.get("round_id")
                    if round_id and str(round_id) not in bucket:
                        bucket.append(str(round_id))
        elif request.scope is DeleteScope.SESSION:
            targets = self._erase_targets_session(request, l3_scope_id)
            affected_sessions = {session_scope_id}
            # 整个会话都要清：None = 该会话的全部轮次。
            round_ids_by_session = {session_scope_id: None}
        else:
            targets = self._erase_targets_all(request, l3_scope_id)
            affected_sessions = set(self._user_summary_scope_ids(request.user_id, l3_scope_id))
            round_ids_by_session = dict.fromkeys(affected_sessions)

        source_refs = self._erase_source_refs(request, targets, affected_sessions)

        return {
            "scope": request.scope.value,
            "namespace": l3_scope_id,
            # 记忆正文（抽取后的事实）随计划落库：证明的散列必须算**引擎侧
            # 存的那份内容**，而不是原始对话 —— 第三方核验时手里拿到的正是
            # 向量库里的事实正文，用原文散列对不上（ADR-0020 复核 B-3）。
            # 删完索引就取不到了，所以要在计划里先存。
            "memory_texts": [str(memory.memory_text) for memory in targets if memory.memory_text],
            # 被擦除轮次的原始消息正文也随计划落库：history 阶段删除后 L1
            # 就没法再取原文，proof 阶段要按它真实扫描 messages 表。
            "message_texts": self._erased_message_texts(source_refs, l3_scope_id),
            "memory_ids": [memory.memory_id for memory in targets],
            "backend_ids": [
                memory.backend_memory_id
                for memory in targets
                if self._is_backend_managed_memory_id(memory.backend_memory_id)
            ],
            "sessions": sorted(affected_sessions),
            "round_ids": round_ids_by_session,
            "source_refs": source_refs,
            "processing_stopped": bool(request.stop_processing),
            "processing_stopped_at": (
                datetime.now(UTC).isoformat() if request.stop_processing else ""
            ),
        }

    def _erase_source_refs(
        self,
        request: DeleteMemoryRequest,
        targets: list[Any],
        affected_sessions: set[str],
    ) -> list[dict[str, str]]:
        """擦除会清掉的来源轮次：屏障要挡住的就是这些轮次。"""
        if request.scope is DeleteScope.MEMORY:
            refs: list[dict[str, str]] = []
            for memory in targets:
                for ref in memory.source_refs:
                    if ref.get("session_id") and ref.get("round_id"):
                        refs.append(
                            {
                                "session_id": str(ref["session_id"]),
                                "round_id": str(ref["round_id"]),
                            }
                        )
            return refs

        refs = []
        for scope_id in sorted(affected_sessions):
            for entry in self.repository.list_rounds(
                request.user_id,
                scope_id,
                None,
                include_pending=True,
                namespace=self._long_term_scope_id(request),
            ):
                refs.append({"session_id": entry.session_id, "round_id": entry.round_id})
        # 软删除（delete）做在前面时，轮次已被标成 deleted_tombstone，
        # list_rounds 看不到它们 —— 但原文还在引擎侧的消息表里。墓碑记着
        # 当时的轮次集合，这里取回来，erase 才能按原文正文把引擎侧原文清掉。
        for ref in self._deleted_round_refs(
            request.user_id,
            self._long_term_scope_id(request),
            request.scope,
            session_id=request.session_id,
        ):
            if ref not in refs:
                refs.append(ref)
        return refs

    def _deleted_round_refs(
        self,
        user_id: str,
        namespace: str,
        scope: DeleteScope,
        *,
        session_id: str | None = None,
    ) -> list[dict[str, str]]:
        """软删除墓碑里记的轮次集合（delete 先做、erase 后做时用）。

        墓碑只存轮次引用，不存原文 —— 原文仍在 journal 与引擎侧消息表里，
        擦除阶段按引用回原文。

        会话级擦除只取该会话自己的墓碑：别的会话的原文不能被顺带清掉
        （引擎侧消息表没有会话维度，清了就找不回来）。
        """
        if scope is DeleteScope.MEMORY:
            return []
        refs: list[dict[str, str]] = []
        for memory in self.repository.list_memories(user_id, namespace):
            metadata = getattr(memory, "metadata", {}) or {}
            if not isinstance(metadata, dict):
                continue
            if metadata.get("delete_all_tombstone") is True:
                if scope is DeleteScope.SESSION:
                    # delete-all 墓碑覆盖所有会话，会话级擦除不能据此清别人的原文。
                    continue
            elif metadata.get("session_delete_tombstone") is True:
                if (
                    scope is DeleteScope.SESSION
                    and session_id is not None
                    and str(metadata.get("deleted_session_id") or "") != session_id
                ):
                    continue
            else:
                continue
            for ref in memory.source_refs or []:
                round_id = str(ref.get("round_id") or "")
                if round_id:
                    refs.append(
                        {
                            "session_id": str(ref.get("session_id") or ""),
                            "round_id": round_id,
                        }
                    )
        return refs

    def _mark_processing_stopped(
        self,
        *,
        user_id: str,
        memory_scope_id: str,
        memory_ids: list[str],
        stopped_at: str,
    ) -> None:
        """ADR-0026：显式标记目标记忆停止处理（不再召回/派生/裁决）。

        目标行可能已经 DELETED/SUPERSEDED，仍要保留标记，避免失败续跑期间
        或扫描阶段被派生路径重新拾起。标记落在 metadata 顶层标量上。
        """
        want = set(memory_ids)
        if not want:
            return
        for memory in self.repository.list_memories(user_id, memory_scope_id):
            if memory.memory_id not in want:
                continue
            metadata = dict(getattr(memory, "metadata", {}) or {})
            if metadata.get("processing_stopped") and (metadata.get("processing_stopped_at") or ""):
                continue
            metadata["processing_stopped"] = True
            metadata["processing_stopped_at"] = stopped_at
            metadata["processing_stopped_reason"] = "erase_stop_processing"
            self.repository.update_memory_index(
                memory.memory_id,
                backend_memory_id=memory.backend_memory_id,
                source_refs=list(memory.source_refs or []),
                memory_text=memory.memory_text,
                source_type=memory.source_type,
                data_classification=memory.data_classification,
                memory_type=memory.memory_type,
                backend_categories=list(memory.backend_categories or []),
                metadata=metadata,
                valid_at=getattr(memory, "valid_at", None),
                expires_at=getattr(memory, "expires_at", None),
                recorded_at=getattr(memory, "recorded_at", None),
            )
            # 停止处理后旧摘要不得继续经 L2 召回：把来源会话标脏，由后续
            # 重建/刷新按排除集重算（ADR-0026 的派生停止要求）。
            for ref in memory.source_refs or []:
                session_id = str(ref.get("session_id") or "")
                if session_id:
                    self.repository.mark_summary(
                        user_id,
                        session_id,
                        SummaryState.DIRTY,
                        namespace=memory_scope_id,
                    )

    def _add_erase_tombstone(
        self,
        *,
        user_id: str,
        memory_scope_id: str,
        source_refs: list[dict[str, str]],
        operation_id: str,
    ) -> None:
        """内容无关的擦除屏障。

        被擦除的来源轮次写进这条墓碑：后续 append（无论新写还是在飞）与
        外部历史 rebuild 都会命中排除集，不得把内容写回来。墓碑本身不含
        原文，也不参与召回。
        """
        for memory in self.repository.list_memories(user_id, memory_scope_id):
            metadata = getattr(memory, "metadata", {}) or {}
            if (
                isinstance(metadata, dict)
                and metadata.get("erase_tombstone") is True
                and metadata.get("operation_id") == operation_id
            ):
                return
        deleted_before = datetime.now(UTC)
        raw = "|".join((user_id, memory_scope_id, operation_id, deleted_before.isoformat()))
        digest = sha256(raw.encode("utf-8")).hexdigest()[:32]
        tombstone = self.repository.add_memory_index(
            backend_memory_id=f"erase-tombstone:{digest}",
            user_id=user_id,
            memory_scope_id=memory_scope_id,
            source_refs=list(source_refs),
            memory_text="erase tombstone",
            source_type=SourceType.SYSTEM_MIGRATION.value,
            data_classification=DataClassification.RESTRICTED.value,
            memory_type=MemoryType.CONSTRAINT.value,
            metadata={
                "erase_tombstone": True,
                "deleted_before": deleted_before.isoformat(),
                "operation_id": operation_id,
            },
        )
        self.repository.mark_memory_deleted(tombstone.memory_id)

    def _run_erase_stages(
        self, request: DeleteMemoryRequest, task: TaskEntry
    ) -> DeleteMemoryResponse:
        """按计划执行擦除阶段。中途失败重试时从已完成阶段之后继续。"""
        plan = dict(task.result.get("plan") or {})
        if not plan:
            # 计划缺失 = 上一个执行者死在「claim 成功、计划落库之前」。
            # 计划是在任何副作用之前写的，所以此刻还没有删过任何东西：
            # 按当前状态重算一次并落库，绝不能拿空计划假装擦完了。
            plan = self._plan_erase(
                request,
                self._long_term_scope_id(request),
                self._session_scope_id(request),
            )
            task.result = {"plan": plan, "done_stages": []}
            self.repository.save_task(task)
        done = set(task.result.get("done_stages") or [])
        scope_value = str(plan.get("scope") or request.scope.value)
        namespace = str(plan.get("namespace") or self._long_term_scope_id(request))
        memory_ids = [str(item) for item in (plan.get("memory_ids") or [])]
        backend_ids = [str(item) for item in (plan.get("backend_ids") or [])]
        sessions = [str(item) for item in (plan.get("sessions") or [])]
        round_ids = {str(key): value for key, value in (plan.get("round_ids") or {}).items()}

        def mark_done(stage: str) -> None:
            done.add(stage)

            def mutate(current: TaskEntry) -> None:
                current.result = {
                    **current.result,
                    "plan": plan,
                    "done_stages": sorted(done),
                }

            self._mutate_task_with_retry(task.task_id, mutate, strict=True)

        purged: dict[str, int] = dict(task.result.get("purged") or {})
        source_refs = [
            {"session_id": str(ref.get("session_id", "")), "round_id": str(ref.get("round_id", ""))}
            for ref in (plan.get("source_refs") or [])
        ]
        processing_stopped = bool(plan.get("processing_stopped") or request.stop_processing)
        processing_stopped_at = str(
            plan.get("processing_stopped_at")
            or (datetime.now(UTC).isoformat() if processing_stopped else "")
        )
        try:
            if "barrier" not in done:
                if processing_stopped:
                    self._mark_processing_stopped(
                        user_id=request.user_id,
                        memory_scope_id=namespace,
                        memory_ids=memory_ids,
                        stopped_at=processing_stopped_at,
                    )
                # 屏障先落：后面的删除动作即使失败，被擦除的轮次也不会被
                # 在飞写入或外部历史重建写回来。
                self._add_erase_tombstone(
                    user_id=request.user_id,
                    memory_scope_id=namespace,
                    source_refs=source_refs,
                    operation_id=request.operation_id,
                )
                mark_done("barrier")

            if "backend" not in done:
                deleted_backend_ids: list[str] = []
                if scope_value == DeleteScope.ALL.value:
                    # ALL 必须覆盖本地没有索引行的后端记录（抽取后索引失败等
                    # 暗数据），只按本地索引逐条删会留下不可管理的残留。
                    # 返回值是**实际删掉的 ID 列表**：暗数据也在里面，引擎侧的
                    # 原文（mem0 的 delete 会把原文写进 history 表）要按这些
                    # ID 清掉，否则原文留在引擎侧而擦除报「已完成」。
                    deleted_backend_ids = [
                        str(item)
                        for item in self.engine.delete_scope(
                            scope=self._scope(request.user_id, namespace)
                        )
                        if item
                    ]
                else:
                    # 按条/按会话范围：删除目标 = 本地索引里的 ID **加上**
                    # 同一轮次在引擎侧抽出的其它事实（ADR-0027）。
                    #
                    # 一轮对话会抽出多条事实，本地索引只留一条，其余是「暗
                    # 数据」—— 引擎侧有、本地没有。只删索引里的 ID，这些
                    # 暗数据会留在向量库与引擎侧历史里，明文没删干净，而擦除
                    # 报「已完成」。
                    sibling_ids = self._sibling_backend_ids(
                        user_id=request.user_id,
                        memory_scope_id=namespace,
                        source_refs=source_refs,
                    )
                    targets_to_delete = list(dict.fromkeys([*backend_ids, *sibling_ids]))
                    if targets_to_delete:
                        self._engine_delete_many(
                            targets_to_delete,
                            scope=self._scope(request.user_id, namespace),
                        )
                    deleted_backend_ids = targets_to_delete
                # 删除后复核：后端 delete 对「不可见」的记忆按幂等跳过处理，
                # 光凭调用返回无法证明记录真的没了。列出残留，残留就是擦除
                # 没完成 —— 任务失败重试，而不是谎报 completed。
                residual = self._residual_backend_ids(
                    user_id=request.user_id,
                    memory_scope_id=namespace,
                    # ALL 范围复核的是「这次真删掉的那批 ID」：计划里的加上引擎
                    # 实际删掉的（含没有本地索引行的暗数据），不是作用域里的全部
                    # 记录。擦除期间用户新写的记忆不属于这次擦除的目标 ——
                    # 算成残留会让擦除永远失败，而每次重试都会把新记忆删掉。
                    target_ids=list(dict.fromkeys([*backend_ids, *deleted_backend_ids])),
                    scope_all=scope_value == DeleteScope.ALL.value,
                )
                if residual:
                    raise RuntimeError(
                        "erase backend stage incomplete: "
                        f"{len(residual)} record(s) still present in backend"
                    )

                def save_deleted_backend_ids(current: TaskEntry) -> None:
                    # 存进任务结果：阶段可重入，重试时「backend」已 done，
                    # 拿不到这次的返回值，引擎侧历史就清不掉了。
                    current.result = {
                        **current.result,
                        "deleted_backend_ids": deleted_backend_ids,
                    }

                self._mutate_task_with_retry(task.task_id, save_deleted_backend_ids, strict=True)
                mark_done("backend")

            if "history" not in done:
                # 引擎侧历史按「实际删掉的 ID」清，不只是本地索引里有的那批：
                # ALL 范围的暗数据没有本地索引行，只按 backend_ids 清会漏掉
                # 它们的原文（mem0 的 delete 把原文写进了 history 表）。
                history_memory_ids = list(backend_ids)
                # 重新读任务：``_mutate_task_with_retry`` 改的是仓储里的快照，
                # 手里这个 task 对象还是旧的（阶段可重入，ids 只存在任务结果里）。
                current_task = self.repository.get_task(task.task_id) or task
                for memory_id in current_task.result.get("deleted_backend_ids") or []:
                    key = str(memory_id)
                    if key and key not in history_memory_ids:
                        history_memory_ids.append(key)
                # 散列必须在删之前算（ADR-0020）：内容删掉后就再也算不出来。
                #
                # **两类内容，两个用途**：
                # - ``memory_texts``（抽取后的事实）→ 证明**引擎侧那份**被删。
                #   第三方核验时手里拿到的正是向量库里的事实正文 —— 散列必须
                #   对得上它（ADR-0020 复核 B-3）。
                # - 轮次原文 → 证明**对话原文**被删。这是引擎侧 history/messages
                #   表里存的东西，与向量库那份是不同东西。
                erased_texts = list(plan.get("message_texts") or []) or self._erased_message_texts(
                    source_refs, namespace
                )
                proof_builder = self._proof_builder_for(request, scope_value)
                for text in plan.get("memory_texts") or []:
                    # 向量库里被删的是**抽取后的事实** —— 第三方核验时手里
                    # 拿到的正是它，散列必须对得上这一份（ADR-0020 §3）。
                    proof_builder.record_content(str(text), location="vector_store")
                for text in erased_texts:
                    # L1 轮次原文 —— 引擎侧 history/messages 表里存的是它，
                    # 与向量库那份是不同内容，按位置分开记。
                    proof_builder.record_content(str(text), location="l1_round")
                proof_builder.record_memory_ids(history_memory_ids)
                purged = _erase_receipt_to_purged(
                    self.engine.purge_residue(
                        scope=self._scope(request.user_id, namespace),
                        memory_ids=history_memory_ids,
                        # Mem0 的原始消息表没有 session 维度（会话标识只有
                        # user/agent/run），按 scope 删会连别的会话一起删。
                        # 会话级擦除按被擦除轮次的原文正文精确删；只有 ALL 范围
                        # 才清空整个作用域的原始消息。
                        message_texts=erased_texts,
                        purge_all_messages=scope_value == DeleteScope.ALL.value,
                    )
                )

                def save_purged(current: TaskEntry) -> None:
                    current.result = {
                        **current.result,
                        "purged": purged,
                        # 散列写进任务结果：阶段可重入，重试时不能重新算
                        # （原文可能已被删）。ADR-0020。
                        "proof_digests": [
                            {"location": d.location, "digest": d.digest}
                            for d in proof_builder._digests  # noqa: SLF001
                        ],
                        "proof_content_keys": [
                            base64.b64encode(key).decode()
                            for key in sorted(proof_builder._content_keys)  # noqa: SLF001
                        ],
                        "proof_memory_ids": list(proof_builder._memory_ids),  # noqa: SLF001
                    }

                self._mutate_task_with_retry(task.task_id, save_purged, strict=True)
                mark_done("history")

            if "l1" not in done:
                for scope_id in sessions:
                    self.repository.delete_rounds(
                        request.user_id,
                        scope_id,
                        round_ids=round_ids.get(scope_id),
                        namespace=namespace,
                    )
                    self.repository.clear_summary(request.user_id, scope_id, namespace=namespace)
                    self.repository.clear_l1(
                        request.user_id, scope_id, scope_id, namespace=namespace
                    )
                mark_done("l1")

            if "index" not in done:
                # 本地索引在扫描前删：proof 阶段要扫「删完之后的残留」，
                # 索引还在就必然判 found。
                self.repository.delete_memory_rows(memory_ids)
                mark_done("index")

            if "proof" not in done:
                # 扫描在删除之后（ADR-0020 / 0024）：扫的是「删完之后的残留」。
                # 每扫一个位置就记一条结论 —— 扫不了也记；档位与残留位置
                # 由这组扫描结论统一推导，保证证明与档位不互相矛盾。
                current_task = self.repository.get_task(task.task_id) or task
                history_memory_ids = list(backend_ids)
                for memory_id in current_task.result.get("deleted_backend_ids") or []:
                    key = str(memory_id)
                    if key and key not in history_memory_ids:
                        history_memory_ids.append(key)
                scans = self._erase_scans(
                    request=request,
                    scope_value=scope_value,
                    purged=purged,
                    backend_ids=history_memory_ids,
                    memory_ids=memory_ids,
                    sessions=sessions,
                    round_ids=round_ids,
                    source_refs=source_refs,
                    message_texts=list(plan.get("message_texts") or []),
                )
                tier_detail = self._erase_tier_detail(
                    purged=purged,
                    scope=request.scope,
                    scans=scans,
                    processing_stopped=processing_stopped,
                )
                proof = self._build_erase_proof(
                    request=request,
                    scope_value=scope_value,
                    purged=purged,
                    affected_memories=len(memory_ids),
                    tier_detail=tier_detail,
                    scans=scans,
                    memory_ids=memory_ids,
                    sessions=sessions,
                    round_ids=round_ids,
                    source_refs=source_refs,
                    processing_stopped=processing_stopped,
                    processing_stopped_at=processing_stopped_at,
                )

                def save_proof(current: TaskEntry) -> None:
                    # 档位也存进任务结果：幂等重放时档位与证明一起复现
                    # （ADR-0020 复核 B-1）。
                    current.result = {
                        **current.result,
                        "erase_proof": proof.to_dict(),
                        "erase_tier": tier_detail.model_dump(),
                    }

                self._mutate_task_with_retry(task.task_id, save_proof, strict=True)
                mark_done("proof")

            if "audit" not in done:
                current_task = self.repository.get_task(task.task_id) or task
                tier_payload = current_task.result.get("erase_tier")
                audit_tier = (
                    EraseTierDetail(**tier_payload)
                    if isinstance(tier_payload, dict)
                    else self._erase_tier_detail(
                        purged=purged,
                        scope=request.scope,
                        processing_stopped=processing_stopped,
                    )
                )
                self._record_erase_audit(
                    request, len(memory_ids), backend_ids, purged, tier_detail=audit_tier
                )
                mark_done("audit")

            def finalize(current: TaskEntry) -> None:
                current.status = TaskStatus.COMPLETED
                current.result = {
                    **current.result,
                    "affected_memories": len(memory_ids),
                }

            self._mutate_task_with_retry(task.task_id, finalize, strict=True)
        except Exception as exc:
            error_text = str(exc)[:500]

            def mark_failed(current: TaskEntry) -> None:
                current.status = TaskStatus.FAILED
                current.last_error = error_text

            self._mutate_task_with_retry(task.task_id, mark_failed)
            raise

        # 擦除档位（ADR-0020）：从任务结果里取引擎侧清理的实际计数。
        # ``purged`` 由 history 阶段写入任务结果；读不到时按「未清理」
        # 处理（保守：宁可声明 unreachable 也不谎报已擦除）。
        current_task = self.repository.get_task(task.task_id) or task
        tier_payload = current_task.result.get("erase_tier")
        if isinstance(tier_payload, dict):
            erased_tier = EraseTierDetail(**tier_payload)
        else:
            erased_tier = self._erase_tier_detail(
                purged=current_task.result.get("purged") or {},
                scope=request.scope,
                processing_stopped=processing_stopped,
            )
        # 证明（ADR-0020）：由 proof 阶段产出，存在任务结果里。
        proof_payload = current_task.result.get("erase_proof")

        return DeleteMemoryResponse(
            status="completed",
            task_id=task.task_id,
            affected_memories=len(memory_ids),
            summary_state=SummaryState.DIRTY,
            erase_tier=erased_tier,
            erase_proof=EraseProofDetail(**proof_payload)
            if isinstance(proof_payload, dict)
            else None,
        )

    def _residual_backend_ids(
        self,
        *,
        user_id: str,
        memory_scope_id: str,
        target_ids: list[str],
        scope_all: bool,
    ) -> list[str]:
        """擦除后仍留在后端的记录 ID。

        后端 delete 遇到「读不到」的记忆按幂等跳过处理（可能是刚写完的
        可见性窗口，也可能是真没删掉），单看返回值无法区分。列出实际还在
        的记录做复核：还在就说明擦除没完成。

        **没有 ``BULK_LIST`` 能力的引擎直接逐条点查目标 ID**（ADR-0016 §2
        的「重试对账退化为逐条点查」）：列举整个 scope 不是这项复核的必要
        条件 —— 复核要回答的只是「这些目标还在不在」，点查恰好回答这个，
        而且不受页上限影响。
        """
        if EngineCapabilities.BULK_LIST not in self.engine_capabilities:
            logger.bind(
                user_id=user_id,
                memory_scope_id=memory_scope_id,
            ).info("erase backend verification: no BULK_LIST capability, checking targets")
            return sorted(
                self._present_backend_ids(
                    target_ids, user_id=user_id, memory_scope_id=memory_scope_id
                )
            )
        try:
            remaining = self.engine.bulk_list(
                scope=self._scope(user_id, memory_scope_id),
                limit=MEMORY_LIST_PAGE_LIMIT,
            )
        except Exception as exc:  # noqa: BLE001 - 复核失败按「未能证明已删」处理
            logger.bind(
                user_id=user_id,
                memory_scope_id=memory_scope_id,
                error_type=type(exc).__name__,
            ).warning("erase backend verification failed")
            return list(target_ids) if not scope_all else ["*"]
        present = {event.memory_id for event in remaining}
        if scope_all:
            # ALL 只复核这次要删的那些 ID：作用域里新写的记录不是这次擦除的
            # 目标（用户还在用这个账号）。把它们算成残留，擦除会永久失败，
            # 而每次重试都会把新记忆删掉 —— 用户越重试丢得越多。
            if len(remaining) >= MEMORY_LIST_PAGE_LIMIT:
                # 一页取满：后面的记录没列出来，只能逐个点查目标 ID。
                logger.bind(
                    user_id=user_id,
                    memory_scope_id=memory_scope_id,
                    page_size=len(remaining),
                ).warning("erase backend verification: page limit reached, checking targets")
                return sorted(
                    self._present_backend_ids(
                        target_ids, user_id=user_id, memory_scope_id=memory_scope_id
                    )
                )
            return sorted(present & set(target_ids))
        if len(remaining) >= MEMORY_LIST_PAGE_LIMIT:
            # 一页取满：后面还有没列出来的记录，光看列表判断不了目标还在不在。
            # 逐个点查目标 ID —— 这才能证明「已删」。不点查就直接判定失败，
            # 会让后端记录超过一页的用户**每次**擦除都必然失败（重试也撞
            # 同一条件 → 永久失败）。
            logger.bind(
                user_id=user_id,
                memory_scope_id=memory_scope_id,
                page_size=len(remaining),
            ).warning("erase backend verification: page limit reached, checking targets")
            return sorted(
                self._present_backend_ids(
                    target_ids, user_id=user_id, memory_scope_id=memory_scope_id
                )
            )
        return sorted(memory_id for memory_id in target_ids if memory_id in present)

    def _sibling_backend_ids(
        self,
        *,
        user_id: str,
        memory_scope_id: str,
        source_refs: list[dict[str, str]],
    ) -> list[str]:
        """找出与这些轮次同源的**全部**引擎侧记录 ID（含没进本地索引的）。

        一轮对话进引擎后会抽出多条事实，Thinkback 只把其中一条写进本地
        索引 —— 其余是「暗数据」：引擎侧（向量库 + 引擎侧历史）有、本地
        没有。不把它们找出来，按条/按会话擦除就删不干净，明文留在引擎侧而
        擦除报「已完成」（ADR-0027）。

        **引擎不支持这项能力时返回空列表**：那意味着「找不到同源兄弟」，
        不是「没有同源兄弟」。调用方据此把擦除档位封顶 —— 不宣称物理擦除
        （与 ``POINT_LOOKUP`` 缺失时的处理同源）。

        **查不到就当查不到**：引擎侧查询抛异常时向上抛，擦除失败重试。
        静默返回空列表等于谎报「明文已消失」。
        """
        if EngineCapabilities.SOURCE_REF_LOOKUP not in self.engine_capabilities:
            return []

        round_ids = [str(ref.get("round_id", "")) for ref in source_refs if ref.get("round_id")]
        if not round_ids:
            return []

        events = self.engine.list_by_source_refs(
            scope=self._scope(user_id, memory_scope_id),
            round_ids=round_ids,
        )
        return [event.memory_id for event in events if event.memory_id]

    def _present_backend_ids(
        self, target_ids: list[str], *, user_id: str, memory_scope_id: str
    ) -> list[str]:
        """逐个点查目标 ID，返回仍然存在的那些。

        点查失败（后端不可达）按「还在」处理：宁可让擦除任务失败重试，
        也不谎报「已擦除」。
        """
        present: list[str] = []
        for memory_id in target_ids:
            if not memory_id:
                continue
            try:
                found = self.engine.point_lookup(
                    memory_id,
                    scope=self._scope(user_id, memory_scope_id),
                )
            except Exception as exc:  # noqa: BLE001 - 查不到就按「还在」处理
                logger.bind(
                    memory_id=memory_id,
                    error_type=type(exc).__name__,
                ).warning("erase backend target lookup failed")
                present.append(memory_id)
                continue
            if found:
                present.append(memory_id)
        return present

    def _erased_message_texts(
        self,
        source_refs: list[dict[str, str]],
        namespace: str,
    ) -> list[str]:
        """被擦除轮次的原始消息正文（用于精确删除引擎侧的原始消息）。

        必须用**原文**：mem0 的 ``save_messages`` 存的是 ``message["content"]``
        原样，抹掉首尾空白后再去 ``content IN (...)`` 匹配就匹配不上，
        原文会留在引擎侧而计数是 0 —— 擦除没做掉却看不出来。
        """
        texts: list[str] = []
        for ref in source_refs:
            round_id = str(ref.get("round_id", ""))
            if not round_id:
                continue
            entry = self.repository.get_round(round_id)
            if entry is None or entry.namespace != namespace:
                continue
            for message in entry.messages:
                content = str(message.get("content", ""))
                if content and content not in texts:
                    texts.append(content)
        return texts

    def _existing_erase_response(self, task: TaskEntry) -> DeleteMemoryResponse:
        """幂等重放：同 ``operation_id`` 第二次调用时的响应。

        **必须带上第一次的证明与档位**（ADR-0020 复核 B-1）——重放拿到
        「已完成」却拿不到证明，等于告诉调用方「删干净了，但你没法核验」。
        """
        proof_payload = task.result.get("erase_proof")
        tier_payload = task.result.get("erase_tier")
        purged = task.result.get("purged") or {}
        tier_detail = None
        if isinstance(tier_payload, dict):
            tier_detail = EraseTierDetail(**tier_payload)
        elif purged:
            tier_detail = self._erase_tier_detail(
                purged=purged,
                scope=DeleteScope(str(task.result.get("plan", {}).get("scope", "memory"))),
            )
        return DeleteMemoryResponse(
            status="completed",
            task_id=task.task_id,
            affected_memories=int(task.result.get("affected_memories", 0) or 0),
            summary_state=SummaryState.DIRTY,
            erase_tier=tier_detail,
            erase_proof=EraseProofDetail(**proof_payload)
            if isinstance(proof_payload, dict)
            else None,
        )

    def _erase_in_progress_response(self, task: TaskEntry) -> DeleteMemoryResponse:
        """擦除正在别处进行：如实回报运行中，不伪造完成。"""
        return DeleteMemoryResponse(
            status="running",
            task_id=task.task_id,
            affected_memories=int(task.result.get("affected_memories", 0) or 0),
            summary_state=SummaryState.DIRTY,
        )

    def _erase_targets_one(self, request: DeleteMemoryRequest, l3_scope_id: str) -> list[Any]:
        if not request.memory_id:
            raise ValueError("memory_id is required for memory deletion")
        return [
            memory
            for memory in self.repository.list_memories(request.user_id, l3_scope_id)
            if memory.memory_id == request.memory_id and self._is_erasable_memory(memory)
        ]

    def _erase_targets_session(self, request: DeleteMemoryRequest, l3_scope_id: str) -> list[Any]:
        if not request.session_id:
            raise ValueError("session_id is required for session deletion")
        return [
            memory
            for memory in self.repository.list_memories(request.user_id, l3_scope_id)
            if self._is_erasable_memory(memory)
            and any(ref.get("session_id") == request.session_id for ref in memory.source_refs)
        ]

    def _erase_targets_all(self, request: DeleteMemoryRequest, l3_scope_id: str) -> list[Any]:
        return [
            memory
            for memory in self.repository.list_memories(request.user_id, l3_scope_id)
            if self._is_erasable_memory(memory)
        ]

    @classmethod
    def _is_erasable_memory(cls, memory: Any) -> bool:
        """可物理擦除的记忆行。

        包含 DELETED/SUPERSEDED/SUPPRESSED：suppress 保留的原文同样要能被
        erase 真正清掉。内容无关的墓碑行（delete-all/delete-session 等）
        不擦，它们是删除屏障。
        """
        return cls._is_manageable_memory(memory)

    def _erase_scans(
        self,
        *,
        request: DeleteMemoryRequest,
        scope_value: str,
        purged: dict[str, int],
        backend_ids: list[str],
        memory_ids: list[str],
        sessions: list[str],
        round_ids: dict[str, Any],
        source_refs: list[dict[str, str]],
        message_texts: list[str],
    ) -> list[ScanRecord]:
        """真实扫描所有「原文可能在的地方」，返回逐位置三态结论。

        这是服务扫描与独立扫描器共用的同一套判断口径（ADR-0024）：不再
        相信 ``purge_residue`` 返回的计数，也不把 ``local_index`` 写死成
        ``not_found``。扫不了就记 ``not_scannable``，并写清原因。
        """
        namespace = request.namespace or DEFAULT_NAMESPACE
        scans: list[ScanRecord] = []

        # 位置一：后端向量记录。逐条点查。没有 POINT_LOOKUP 能力时，点查
        # 不可用 ⇒ NOT_SCANNABLE（不是 NOT_FOUND）。
        if EngineCapabilities.POINT_LOOKUP not in self.engine_capabilities:
            scans.append(
                ScanRecord(
                    location="vector_store",
                    outcome=ScanOutcome.NOT_SCANNABLE,
                    detail="engine lacks POINT_LOOKUP capability",
                )
            )
        else:
            residual = self._residual_backend_ids(
                user_id=request.user_id,
                memory_scope_id=namespace,
                target_ids=list(dict.fromkeys([*backend_ids])),
                scope_all=scope_value == DeleteScope.ALL.value,
            )
            scans.append(
                ScanRecord(
                    location="vector_store",
                    outcome=ScanOutcome.FOUND if residual else ScanOutcome.NOT_FOUND,
                    residual_count=len(residual),
                    detail="逐条点查后端记录" if not residual else "仍有记录未删",
                )
            )

        # 位置二：引擎侧历史与原始消息。真实查询（不是采信清理计数）。
        # 能力声明缺 HISTORY_PURGE 时，即使适配器返回了行数也不能当作
        # 「可证明已清」—— ADR-0016 要求缺能力则档位封顶。
        purge_supported = bool(purged.get("supported", False)) and (
            EngineCapabilities.HISTORY_PURGE in self.engine_capabilities
        )
        if not purge_supported:
            scans.append(
                ScanRecord(
                    location="engine_history",
                    outcome=ScanOutcome.NOT_SCANNABLE,
                    detail="引擎不支持清理/扫描引擎侧历史",
                )
            )
        else:
            scanner = getattr(self.engine, "scan_residue", None)
            if not callable(scanner):
                scans.append(
                    ScanRecord(
                        location="engine_history",
                        outcome=ScanOutcome.NOT_SCANNABLE,
                        detail="engine does not expose residue scan",
                    )
                )
            else:
                try:
                    scans.append(
                        scanner(
                            scope=self._scope(request.user_id, namespace),
                            memory_ids=list(dict.fromkeys([*backend_ids])),
                            message_texts=list(message_texts),
                            purge_all_messages=scope_value == DeleteScope.ALL.value,
                        )
                    )
                except Exception as exc:  # noqa: BLE001 - 扫描失败按未扫
                    scans.append(
                        ScanRecord(
                            location="engine_history",
                            outcome=ScanOutcome.NOT_SCANNABLE,
                            detail=f"engine history scan failed: {exc}",
                        )
                    )

        # 位置三：本地索引 / L1 轮次 / L2 摘要。真实查询服务自己的存储。
        flattened_round_ids = [
            str(round_id) for value in round_ids.values() for round_id in (value or []) if round_id
        ]
        for ref in source_refs:
            round_id = str(ref.get("round_id") or "")
            if round_id and round_id not in flattened_round_ids:
                flattened_round_ids.append(round_id)
        scans.append(
            scan_local_index_repository(
                self.repository,
                user_id=request.user_id,
                namespace=namespace,
                memory_ids=memory_ids,
                round_ids=flattened_round_ids,
                session_ids=sessions,
            )
        )

        # 位置四：备份与快照。**永远不可扫**（服务管不到备份）——如实记
        # NOT_SCANNABLE，不删除这个标签来假装 physical。
        scans.append(
            ScanRecord(
                location="backups",
                outcome=ScanOutcome.NOT_SCANNABLE,
                detail="备份与快照不在服务控制范围内，只能等保留期到期",
            )
        )

        # 位置五：同作用域其他会话的原始消息。
        # - 按条/会话擦除：引擎历史/消息扫描已确认目标正文不在（NOT_FOUND）
        #   时，其他会话的无关消息是设计保留，不是本次目标残留；
        # - ALL 范围：整个作用域的消息都被清掉，引擎历史扫描干净即无残留；
        # - 引擎扫不了就诚实标未扫。
        history_scan = next((scan for scan in scans if scan.location == "engine_history"), None)
        history_clean = history_scan is not None and history_scan.outcome is ScanOutcome.NOT_FOUND
        if scope_value != DeleteScope.ALL.value and history_clean:
            scans.append(
                ScanRecord(
                    location="engine_messages_other_sessions",
                    outcome=ScanOutcome.NOT_FOUND,
                    detail="目标轮次正文已按正文精确清理；其他会话消息按设计保留",
                )
            )
        elif scope_value == DeleteScope.ALL.value and history_clean:
            scans.append(
                ScanRecord(
                    location="engine_messages_other_sessions",
                    outcome=ScanOutcome.NOT_FOUND,
                    detail="ALL 范围已清空该作用域的引擎侧原始消息",
                )
            )
        else:
            scans.append(
                ScanRecord(
                    location="engine_messages_other_sessions",
                    outcome=ScanOutcome.NOT_SCANNABLE,
                    detail="引擎侧无 session 维度，无法核对其他会话消息",
                )
            )

        # 位置六：同源兄弟事实。
        # - SOURCE_REF_LOOKUP 存在：按条/会话已一起删并纳入后端复核；ALL 由
        #   delete_scope 覆盖暗数据。后端点查干净即无兄弟残留；
        # - 缺能力：暗数据既删不掉也扫不了，必须显式登记（ADR-0027）。
        vector_scan = next((scan for scan in scans if scan.location == "vector_store"), None)
        vector_clean = vector_scan is not None and vector_scan.outcome is ScanOutcome.NOT_FOUND
        if EngineCapabilities.SOURCE_REF_LOOKUP in self.engine_capabilities:
            scans.append(
                ScanRecord(
                    location="engine_sibling_facts",
                    outcome=(
                        ScanOutcome.NOT_FOUND
                        if vector_clean and history_clean
                        else ScanOutcome.NOT_SCANNABLE
                    ),
                    detail=(
                        "同源兄弟事实已纳入后端与引擎历史扫描"
                        if vector_clean and history_clean
                        else "同源兄弟事实的后端/历史扫描未完成"
                    ),
                )
            )
        else:
            scans.append(
                ScanRecord(
                    location="engine_sibling_facts",
                    outcome=ScanOutcome.NOT_SCANNABLE,
                    detail="engine lacks SOURCE_REF_LOOKUP; sibling facts unverifiable",
                )
            )
        return scans

    def _build_erase_proof(
        self,
        *,
        request: DeleteMemoryRequest,
        scope_value: str,
        purged: dict[str, int],
        affected_memories: int,
        tier_detail: EraseTierDetail | None = None,
        scans: list[ScanRecord] | None = None,
        memory_ids: list[str] | None = None,
        sessions: list[str] | None = None,
        round_ids: dict[str, Any] | None = None,
        source_refs: list[dict[str, str]] | None = None,
        processing_stopped: bool = False,
        processing_stopped_at: str = "",
    ) -> EraseProof:
        """产出擦除证明（ADR-0020 / 0024）。

        扫描是真实查询（见 ``_erase_scans``），档位与残留位置由扫描结论
        推导（``derive_erase_tier``），证明里的 ``scans`` / ``tier`` /
        ``residual_locations`` 来自同一份扫描结论 —— 不会自相矛盾。
        """
        builder = self._proof_builder_for(request, scope_value)
        if tier_detail is None:
            tier_detail = self._erase_tier_detail(
                purged=purged, scope=request.scope, scans=scans or []
            )
        builder.tier = tier_detail.tier
        builder.residual_locations = tuple(tier_detail.residual_locations)
        builder.engine_rows_purged = tier_detail.engine_rows_purged
        builder.user_id = request.user_id
        builder.namespace = request.namespace or DEFAULT_NAMESPACE
        builder.local_memory_ids = tuple(memory_ids or [])
        builder.sessions = tuple(sessions or [])
        flattened_round_ids: list[str] = []
        for value in (round_ids or {}).values():
            for round_id in value or []:
                text = str(round_id)
                if text and text not in flattened_round_ids:
                    flattened_round_ids.append(text)
        for ref in source_refs or []:
            round_id = str(ref.get("round_id") or "")
            if round_id and round_id not in flattened_round_ids:
                flattened_round_ids.append(round_id)
        builder.round_ids = tuple(flattened_round_ids)
        builder.processing_stopped = processing_stopped
        builder.processing_stopped_at = processing_stopped_at
        builder.verified_at = datetime.now(UTC).isoformat()
        builder.verified_method = (
            "service_in_process_scan: real storage queries "
            "(backend point lookup, engine history sqlite scan, local index/round/summary scan)"
        )
        builder.attestation_level = "service_attested"

        for scan in scans or []:
            builder.record_scan(
                scan.location,
                scan.outcome,
                residual_count=scan.residual_count,
                detail=scan.detail,
                checked_at=scan.checked_at,
                method=scan.method,
            )
        return builder.build(affected_memories=affected_memories)

    def _proof_builder_for(self, request: DeleteMemoryRequest, scope_value: str) -> ProofBuilder:
        """建一个证明构建器（ADR-0020）。

        阶段可重入：同一个 ``operation_id`` 重试时，证明内容要能累加而不是
        重置（重置会丢掉第一次已经算出的散列）。
        """
        # 擦除任务 ID 带前缀（``memory-erase:``），不能用裸 operation_id 查 ——
        # 查不到就恢复不出已算好的散列（原文可能已删，重算不了）。
        builder = ProofBuilder(
            operation_id=request.operation_id,
            operator=request.user_id,
            scope=scope_value,
            # 独立核验器据此选扫描实现（mem0 → SQLite history 表；
            # hindsight → HTTP 点查）。引擎对不上时报 not_scannable。
            engine_id=self.engine.engine_id,
        )
        existing = self.repository.get_task(f"memory-erase:{request.operation_id}")
        if existing is not None:
            # 恢复内容指纹：**没有它，重试时同一段原文会被当成新内容再算一遍
            # 散列**（新盐 → 散列串不同 → 「散列是内容指纹不是次数」的契约
            # 被破坏，同一段原文在证明里出现两次）。
            for encoded in existing.result.get("proof_content_keys") or []:
                try:
                    builder._content_keys.add(base64.b64decode(str(encoded)))  # noqa: SLF001
                except (ValueError, TypeError):
                    continue
            for digest in existing.result.get("proof_digests") or []:
                if isinstance(digest, dict):
                    builder.restore_content(
                        str(digest.get("location", "")),
                        str(digest.get("digest", "")),
                    )
                else:
                    builder.restore_content("", str(digest))
            for memory_id in existing.result.get("proof_memory_ids") or []:
                builder.record_memory_ids([str(memory_id)])
        return builder

    def _erase_tier_detail(
        self,
        *,
        purged: dict[str, int],
        scope: DeleteScope,
        scans: list[ScanRecord] | None = None,
        processing_stopped: bool = False,
    ) -> EraseTierDetail:
        """判定擦除档位并如实声明残留位置（ADR-0001 / 0016 / 0020 / 0026）。

        判据统一收口到 ``domain.erase.derive_erase_tier``：由**真实扫描结论**
        推导档位、残留位置与 verified。没有扫描结果（例如旧任务结果里只
        有 ``purged``）时按保守口径推导：备份不可扫、引擎历史只认 supported。

        ``processing_stopped`` 仅在显式停止处理且只剩不可控备份面时可达；
        当前没有停止处理标记的持久化，因此默认不宣称。
        """
        history_rows = int(purged.get("history", 0) or 0)
        message_rows = int(purged.get("messages", 0) or 0)
        engine_purge_supported = bool(purged.get("supported", False)) and (
            EngineCapabilities.HISTORY_PURGE in self.engine_capabilities
        )
        # 能力位是唯一依据：后端/测试替身不声明就不是「会删」。
        scoped_erase_supported = EngineCapabilities.SCOPED_ERASE in self.engine_capabilities

        if scans is None:
            # 保守回退：没有真实扫描结果时，只保留已知的能力事实，不伪造
            # NOT_FOUND（除了 engine_history 的 cap 由 purged.support 表示）。
            scans = [
                ScanRecord(
                    location="engine_history",
                    outcome=(
                        ScanOutcome.NOT_FOUND
                        if engine_purge_supported
                        else ScanOutcome.NOT_SCANNABLE
                    ),
                    detail="legacy purged-only fallback",
                ),
                ScanRecord(
                    location="backups",
                    outcome=ScanOutcome.NOT_SCANNABLE,
                    detail="备份与快照不在服务控制范围内，只能等保留期到期",
                ),
            ]
            if scope is not DeleteScope.ALL:
                scans.append(
                    ScanRecord(
                        location="engine_messages_other_sessions",
                        outcome=ScanOutcome.NOT_SCANNABLE,
                        detail="引擎侧无 session 维度，同作用域其他会话的原始消息按设计保留",
                    )
                )
            if scope is not DeleteScope.ALL and (
                EngineCapabilities.SOURCE_REF_LOOKUP not in self.engine_capabilities
            ):
                scans.append(
                    ScanRecord(
                        location="engine_sibling_facts",
                        outcome=ScanOutcome.NOT_SCANNABLE,
                        detail="engine lacks SOURCE_REF_LOOKUP; sibling facts unverifiable",
                    )
                )

        tier, residual, verified = derive_erase_tier(
            scans=scans,
            engine_purge_supported=engine_purge_supported,
            scoped_erase_supported=scoped_erase_supported,
            processing_stopped=processing_stopped,
        )
        return EraseTierDetail(
            tier=tier,
            residual_locations=residual,
            verified=verified,
            engine_rows_purged=history_rows + message_rows,
        )

    def _record_erase_audit(
        self,
        request: DeleteMemoryRequest,
        affected_memories: int,
        backend_ids: list[str],
        purged: dict[str, int],
        *,
        tier_detail: EraseTierDetail | None = None,
    ) -> None:
        """审计只留范围与数量，不留原文；如实标注未覆盖的残留面。"""
        from thinkback.domain.entities import AdminAuditEntry

        # 档位判定统一走 ``_erase_tier_detail``（ADR-0020）：旧的
        # ``purge_state`` 三值（unsupported/complete/partial）是**间接
        # 推断** —— 用「原始消息有没有清掉」反推整体状态，既不是四档，
        # 也回答不了「数据还在哪里」。
        tier = tier_detail or self._erase_tier_detail(purged=purged, scope=request.scope)

        self.repository.save_admin_audit(
            AdminAuditEntry(
                audit_id=f"audit-erase-{request.operation_id}",
                created_at=datetime.now(UTC),
                operator=request.user_id,
                action="memory.erase",
                target=f"{request.user_id}/{request.scope.value}",
                detail={
                    "affected_memories": affected_memories,
                    "backend_records_deleted": len(backend_ids),
                    # 引擎中立的字段名（ADR-0016 / ADR-0020）：旧字段名写死了
                    # mem0，换引擎后审计记录会指向一个不存在的组件。
                    "erase_tier": tier.tier,
                    "residual_locations": list(tier.residual_locations),
                    "engine_history_rows_deleted": int(purged.get("history", 0)),
                    "engine_message_rows_deleted": int(purged.get("messages", 0)),
                    "verified": tier.verified,
                    "note": (
                        "引擎侧历史是进程本地文件，多副本部署需逐副本擦除；"
                        "向量库删除为逻辑删除，物理回收需 compaction；"
                        "按条目/会话擦除保留 namespace 内的原始消息；"
                        "residual_locations 列出的位置仍可能留有原文"
                    ),
                },
            )
        )

    def list_memory_items(
        self, *, user_id: str, include_deleted: bool = False, namespace: str = LONG_TERM_SCOPE_ID
    ) -> ListMemoriesResponse:
        l3_scope_id = namespace
        memories = (
            self.repository.list_memories(user_id, l3_scope_id)
            if include_deleted
            else self.repository.active_memories(user_id, l3_scope_id)
        )
        return ListMemoriesResponse(
            status="ok",
            items=[
                self._managed_memory_item(memory)
                for memory in memories
                if self._is_manageable_memory(memory)
                # 过期事实不再出现在列表里（后端已隐藏它，本地保持一致）。
                and not memory_is_expired(memory)
            ],
        )

    def list_memory_types(self, *, namespace: str = LONG_TERM_SCOPE_ID) -> ListMemoryTypesResponse:
        """列出该 namespace 下已注册的记忆类型及其策略。

        接入方（企业 AI 助手）在运行时靠它知道「能写哪些类型、每个类型的
        TTL / 分类 / 冲突策略是什么」—— 否则只能去读服务端的 profile 文件，
        或者把类型名写死在客户端里，两边一漂移就报错。

        契约：注册表读不出来就**报错**，不返回空清单。空清单会被客户端
        当成「这个 namespace 没有类型」，于是它改用默认类型写入 —— 写进去的
        记忆用了另一套策略，而调用方以为用的是自己的策略。
        """
        registry = self._type_registry(namespace)
        return ListMemoryTypesResponse(
            status="ok",
            namespace=namespace,
            policy_version=registry.version,
            types=[
                MemoryTypeInfo(
                    name=spec.name,
                    description=spec.description,
                    extractor=spec.extractor,
                    source_roles=list(spec.source_roles),
                    conflict=spec.conflict,
                    retention=spec.retention,
                    ttl_days=spec.ttl_days,
                    classification=spec.classification,
                    review_required=spec.review_required,
                    recall_budget=spec.recall_budget,
                    extraction_prompt_version=spec.extraction_prompt_version or "default",
                )
                for spec in registry.types.values()
            ],
            conflict_policy_warnings=conflict_policy_findings(registry),
        )

    def get_memory_item(
        self, *, user_id: str, memory_id: str, namespace: str = LONG_TERM_SCOPE_ID
    ) -> GetMemoryResponse | None:
        memory = self._find_manageable_memory(
            user_id=user_id, memory_id=memory_id, namespace=namespace
        )
        if memory is None:
            return None
        item = self._managed_memory_item(memory)
        return GetMemoryResponse(status="ok", memory=item, lineage=self._memory_lineage(memory))

    def _memory_lineage(self, memory: Any) -> dict[str, Any]:
        """单条记忆的来源与策略谱系（ADR-0020 §2(b)）。

        只给来源引用、版本、状态/原因与时间戳；不暴露内部作用域键或后端 ID。
        """
        metadata = _index_metadata(memory)
        status = MemoryStatus(memory.memory_status)
        return {
            "memory_id": str(memory.memory_id),
            "source_type": self._enum_value(
                SourceType,
                getattr(memory, "source_type", None),
                SourceType.CHAT_ROUND.value,
            ),
            "memory_type": getattr(memory, "memory_type", None),
            "status": status.value,
            "source_refs": [dict(ref) for ref in (memory.source_refs or [])],
            "policy_version": (
                str(metadata["policy_version"]) if metadata.get("policy_version") else None
            ),
            "extraction_prompt_version": (
                str(metadata["extraction_prompt_version"])
                if metadata.get("extraction_prompt_version")
                else None
            ),
            "extractor": str(metadata["extractor"]) if metadata.get("extractor") else None,
            "suppressed_reason": self._suppression_reason(status, metadata),
            "erased_tier": str(metadata["erase_tier"]) if metadata.get("erase_tier") else None,
            "processing_stopped": memory_is_processing_stopped(memory),
            "trust_level": str(metadata["trust_level"]) if metadata.get("trust_level") else None,
            "quarantined": memory_is_quarantined(memory),
            "valid_at": getattr(memory, "valid_at", None),
            "invalid_at": getattr(memory, "invalid_at", None),
            "expires_at": getattr(memory, "expires_at", None),
            "recorded_at": getattr(memory, "recorded_at", None),
            "last_recalled_at": getattr(memory, "last_recalled_at", None),
            "recall_count": int(getattr(memory, "recall_count", 0) or 0),
        }

    def update_memory(self, request: UpdateMemoryRequest) -> UpdateMemoryResponse:
        """编辑单条长期记忆，并同步更新后端和本地业务索引。

        V1 管理编辑是同步操作：不提供 CAS/版本号，不写人工治理审计，只保证同一
        operation_id 幂等、相关 L1/L2 fail-safe 置脏、召回和删除继续使用业务 memory_id。

        H-3: 锁仅保护 _update_memory_locked 中的本地索引计算，backend.update
        由 _run_backend_writes 在锁外执行，避免 mem0 网络 I/O 串行化其他
        同 user L3 写。
        """

        with self._index_mutation_lock:
            response, pending_backend_writes, executed = self._update_memory_locked(request)
        if not executed:
            # 幂等重放：already_done / running / dead_letter 的结果原样返回，
            # 不能再走一次后端写和终态写，更不能把状态覆盖成 completed。
            return response
        # 锁外执行 backend 写。失败必须让调用方知道：后端没写成却返回
        # completed，等于告诉治理方「已改」而实际 L3 还是旧内容。
        failures: list[str] = []
        for write_op in pending_backend_writes:
            try:
                write_op()
            except Exception as exc:  # noqa: BLE001
                failures.append(f"{type(exc).__name__}: {exc}")
        if failures:
            error_text = "; ".join(failures)[:500]

            def mark_failed(task: TaskEntry) -> None:
                task.status = TaskStatus.FAILED
                task.last_error = error_text

            self._mutate_task_with_retry(
                response.task_id, mark_failed, log_context={"stage": "update_backend_failed"}
            )
            logger.bind(task_id=response.task_id, error=error_text).warning(
                "memory update backend write failed"
            )
            return response.model_copy(update={"status": "failed"})

        content_fingerprint = sha256(request.content.encode("utf-8")).hexdigest()

        def finalize_update(t: TaskEntry) -> None:
            t.status = TaskStatus.COMPLETED
            t.result = {
                "memory_id": response.memory.memory_id,
                "content_fingerprint": content_fingerprint,
                # 记录的是更新后记忆的真实类型，而不是请求里可能缺省的类型字段；
                # 幂等重放要拿它跟当前记忆比对，写 None 会误判成冲突。
                # 取 memory_type_name（原始类型名）优先：自定义类型不在内置
                # 枚举里，memory_type 会是 None，只记枚举值会让重放把
                # 「早就成功」误判成冲突。
                "memory_type": (
                    response.memory.memory_type_name
                    or (response.memory.memory_type.value if response.memory.memory_type else None)
                ),
                "summary_state": SummaryState.DIRTY.value,
            }

        # 终态写用 strict：CAS 重试耗尽时抛错，不返回 completed
        # （task 行还停在 RUNNING，不一致会被固化）。
        self._mutate_task_with_retry(
            response.task_id,
            finalize_update,
            log_context={"stage": "update_final"},
            strict=True,
        )
        return response.model_copy(update={"status": "completed"})

    def _update_memory_locked(
        self, request: UpdateMemoryRequest
    ) -> tuple[UpdateMemoryResponse, list[Any], bool]:
        """返回 (响应, 待执行的后端写, 是否真正执行了更新)。

        幂等重放时第三个值为 False：调用方应原样返回响应，不能覆盖状态。
        """
        l3_scope_id = self._long_term_scope_id(request)
        content_fingerprint = sha256(request.content.encode("utf-8")).hexdigest()
        task_scope = {
            "user_id": request.user_id,
            "long_term_scope_id": l3_scope_id,
            "memory_id": request.memory_id,
            "content_fingerprint": content_fingerprint,
            "memory_type": request.memory_type.value if request.memory_type else None,
        }
        update_log = logger.bind(
            user_id=request.user_id,
            operation_id=request.operation_id,
            memory_id=request.memory_id,
            content_length=len(request.content),
            has_memory_type=request.memory_type is not None,
        )
        update_log.info("memory update started")
        existing_task = self.repository.get_task(f"memory-update:{request.operation_id}")
        if existing_task:
            self._assert_operation_scope_matches(
                existing_task,
                task_scope,
                operation_name="update",
            )
            existing_response = self._existing_update_response(
                request=request,
                existing_task=existing_task,
                content_fingerprint=content_fingerprint,
            )
            if existing_response is not None:
                return existing_response, [], False
        if self._text_is_restricted_or_unsafe(request.content):
            raise ValueError("memory update content is restricted_or_unsafe (fail-closed)")
        memory = self._find_manageable_memory(
            user_id=request.user_id,
            memory_id=request.memory_id,
            active_only=True,
            namespace=self._long_term_scope_id(request),
        )
        if memory is None:
            raise ValueError("memory not found")
        self._validate_local_p0_memory_update(memory, request.content)
        # 记忆类型：自定义类型按类型注册表校验（未注册直接报错），
        # 内置枚举类型走既有路径。
        resolved_memory_type = self._resolve_updated_memory_type(request)
        # 未指定新类型时保持原类型（None = 不改）。
        if resolved_memory_type is None:
            resolved_memory_type = getattr(memory, "memory_type", None)

        task = existing_task or TaskEntry(
            task_id=f"memory-update:{request.operation_id}",
            request_id=request.request_id,
            op_type=OperationType.UPDATE_MEMORY,
            scope=task_scope,
            status=TaskStatus.RUNNING,
            operation_id=request.operation_id,
        )
        if existing_task is None:
            task, task_claimed = self.repository.claim_task(task)
            self._assert_operation_scope_matches(
                task,
                task_scope,
                operation_name="update",
            )
            if not task_claimed:
                existing_response = self._existing_update_response(
                    request=request,
                    existing_task=task,
                    content_fingerprint=content_fingerprint,
                )
                if existing_response is not None:
                    return existing_response, [], False  # H-3: 已完成/重复路径无 pending 写
        was_retrying_failed_task = is_retryable(task.status)
        task.request_id = request.request_id
        task.op_type = OperationType.UPDATE_MEMORY
        task.scope = task_scope
        task.operation_id = request.operation_id
        task.status = TaskStatus.RUNNING
        task.last_error = None
        if was_retrying_failed_task:
            task.retry_count += 1
            self._check_retry_budget(task)
        self.repository.save_task(task)

        try:
            updated_memory, pending_backend_writes = self._apply_memory_update(
                memory,
                request=request,
                l3_scope_id=l3_scope_id,
                resolved_memory_type=resolved_memory_type,
            )
        except Exception as exc:
            captured_exc = exc
            update_log.bind(task_id=task.task_id, error_type=type(exc).__name__).warning(
                "memory update failed"
            )

            def mark_failed(t: TaskEntry) -> None:
                t.status = TaskStatus.FAILED
                t.last_error = str(captured_exc)

            self._mutate_task_with_retry(
                task.task_id, mark_failed, log_context={"stage": "update_failed"}
            )
            raise

        item = self._managed_memory_item(updated_memory)
        update_log.bind(task_id=task.task_id, status=task.status.value).info(
            "memory update local index written, awaiting backend write"
        )
        # 终态不在这里写：backend 写还没发生。真正的终态由 update_memory
        # 在 backend 写成功后才落 —— 否则后端没写成也会显示 completed。
        return (
            UpdateMemoryResponse(
                status="running",
                task_id=task.task_id,
                memory=item,
                summary_state=SummaryState.DIRTY,
            ),
            pending_backend_writes,
            True,
        )

    def _existing_update_response(
        self,
        *,
        request: UpdateMemoryRequest,
        existing_task: TaskEntry,
        content_fingerprint: str,
    ) -> UpdateMemoryResponse | None:
        # N-3: 任务已 dead_letter，短路返回 failed 状态
        if existing_task.status is TaskStatus.DEAD_LETTER:
            existing_memory = self.get_memory_item(
                user_id=request.user_id, memory_id=request.memory_id
            )
            if existing_memory is None:
                raise ValueError("memory not found")
            return UpdateMemoryResponse(
                status="failed",
                task_id=existing_task.task_id,
                memory=existing_memory.memory,
                summary_state=SummaryState.DIRTY,
            )
        if existing_task.status in {TaskStatus.PENDING, TaskStatus.RUNNING}:
            existing_memory = self.get_memory_item(
                user_id=request.user_id, memory_id=request.memory_id
            )
            if existing_memory is None:
                raise ValueError("memory not found")
            return UpdateMemoryResponse(
                status="running",
                task_id=existing_task.task_id,
                memory=existing_memory.memory,
                summary_state=SummaryState.DIRTY,
            )
        if existing_task.status is TaskStatus.COMPLETED:
            return self._completed_update_response(
                request=request,
                existing_task=existing_task,
                content_fingerprint=content_fingerprint,
            )
        return None

    def _completed_update_response(
        self,
        *,
        request: UpdateMemoryRequest,
        existing_task: TaskEntry,
        content_fingerprint: str,
    ) -> UpdateMemoryResponse:
        memory = self._find_manageable_memory(
            user_id=request.user_id,
            memory_id=request.memory_id,
            active_only=True,
            namespace=self._long_term_scope_id(request),
        )
        if memory is None:
            raise ValueError("operation_id conflict: completed update result is no longer current")
        current_fingerprint = sha256(str(memory.memory_text).encode("utf-8")).hexdigest()
        if current_fingerprint != content_fingerprint:
            raise ValueError("operation_id conflict: completed update result is no longer current")
        if "memory_type" in existing_task.result:
            expected_memory_type = existing_task.result["memory_type"]
        else:
            expected_memory_type = existing_task.scope.get("memory_type")
        # 比对**原始类型名**：自定义类型不在内置枚举里，只比枚举值会把
        # 自定义类型的重放误判成冲突（对外 409，而真相是「早就成功了」）。
        current_memory_type = str(getattr(memory, "memory_type", "") or "") or None
        expected = str(expected_memory_type) if expected_memory_type else None
        if current_memory_type != expected:
            raise ValueError("operation_id conflict: completed update result is no longer current")
        return UpdateMemoryResponse(
            status="already_done",
            task_id=existing_task.task_id,
            memory=self._managed_memory_item(memory),
            summary_state=SummaryState.DIRTY,
        )

    @staticmethod
    def _replay_metadata(entry: JournalEntry) -> dict[str, Any]:
        """rebuild 回放时该轮生效的请求元数据。

        外部历史没有本地请求元数据时退回 profile 语义，但来源时间始终带上：
        事实新旧按来源时间判定。
        """
        metadata = dict(entry.request_metadata or {})
        metadata.setdefault("memory_type", MemoryType.PROFILE.value)
        timestamp = getattr(entry, "source_timestamp", None)
        if isinstance(timestamp, datetime):
            metadata.setdefault("source_timestamp", timestamp.isoformat())
        return metadata

    def _validate_local_p0_memory_update(self, memory: Any, content: str) -> None:
        backend_memory_id = str(getattr(memory, "backend_memory_id", ""))
        if not backend_memory_id.startswith("local-p0:"):
            return
        existing_slot = self._memory_conflict_slot(str(getattr(memory, "memory_text", "")))
        updated_slot = self._memory_conflict_slot(content)
        if existing_slot is None or updated_slot != existing_slot:
            raise ValueError("local p0 memory updates must stay in same recall slot")

    @staticmethod
    def _validate_delete_required_identifiers(request: DeleteMemoryRequest) -> None:
        if request.scope is DeleteScope.MEMORY and not request.memory_id:
            raise ValueError("memory_id is required for memory deletion")
        if request.scope is DeleteScope.SESSION and not request.session_id:
            raise ValueError("session_id is required for session deletion")

    def rebuild(self, request: RebuildMemoryRequest) -> RebuildMemoryResponse:
        """从回合流水重建 L2 摘要和/或 L3 索引。

        request.history_version 用于外部历史源的一致性校验；rebuild_l2/rebuild_l3 控制
        重建层级，日志只记录开关和任务结果。
        """
        session_scope_id = self._session_scope_id(request)
        history_scope_id = self._history_scope_id(request)
        l3_scope_id = self._long_term_scope_id(request)
        rebuild_log = logger.bind(
            user_id=request.user_id,
            session_id=request.session_id,
            operation_id=request.operation_id,
            rebuild_l2=request.rebuild_l2,
            rebuild_l3=request.rebuild_l3,
            has_history_version=request.history_version is not None,
        )
        rebuild_log.info("memory rebuild started")
        task_scope = {
            "user_id": request.user_id,
            "session_id": request.session_id,
            "session_scope_id": session_scope_id,
            "long_term_scope_id": l3_scope_id,
            "rebuild_l2": request.rebuild_l2,
            "rebuild_l3": request.rebuild_l3,
            "history_version": request.history_version,
        }
        existing_task = self.repository.get_task(f"memory-rebuild:{request.operation_id}")
        if existing_task:
            self._assert_operation_scope_matches(
                existing_task,
                task_scope,
                operation_name="rebuild",
            )
            existing_response = self._existing_rebuild_response(
                request=request,
                existing_task=existing_task,
                rebuild_log=rebuild_log,
            )
            if existing_response is not None:
                return existing_response
        if request.rebuild_l3:
            rebuild_op_type = OperationType.REBUILD_L3
        else:
            rebuild_op_type = OperationType.REBUILD_L2
        task = existing_task or TaskEntry(
            task_id=f"memory-rebuild:{request.operation_id}",
            request_id=request.request_id,
            op_type=rebuild_op_type,
            scope=task_scope,
            status=TaskStatus.RUNNING,
            operation_id=request.operation_id,
            history_version=request.history_version,
        )
        if existing_task is None:
            task, task_claimed = self.repository.claim_task(task)
            self._assert_operation_scope_matches(
                task,
                task_scope,
                operation_name="rebuild",
            )
            if not task_claimed:
                existing_response = self._existing_rebuild_response(
                    request=request,
                    existing_task=task,
                    rebuild_log=rebuild_log,
                )
                if existing_response is not None:
                    return existing_response
        was_retrying_failed_task = is_retryable(task.status)
        task.request_id = request.request_id
        task.op_type = rebuild_op_type
        task.scope = task_scope
        task.operation_id = request.operation_id
        task.history_version = request.history_version
        task.status = TaskStatus.RUNNING
        task.last_error = None
        if was_retrying_failed_task:
            task.retry_count += 1
            self._check_retry_budget(task)
        self.repository.save_task(task)
        l3_extract_task_ids: list[str] = []
        pending_cleanup_tasks = 0
        try:
            if request.history_version and self.history_source:
                current_version = self.history_source.current_version(
                    request.user_id,
                    history_scope_id,
                )
                if current_version != request.history_version:
                    raise ValueError(
                        f"history_version mismatch: expected {request.history_version}, got {current_version}"
                    )
            rounds = self._rebuild_rounds(request)
            delete_cutoffs = _RebuildDeleteCutoffs(self, request.user_id, l3_scope_id)
            if request.rebuild_l2:
                deleted_refs = self.repository.excluded_source_refs(
                    request.user_id,
                    l3_scope_id,
                )
                for summary_scope_id in self._rebuild_summary_scope_ids(request):
                    l2_rounds = [
                        entry
                        for entry in self._effective_history_rounds(
                            request.user_id,
                            summary_scope_id,
                            summary_scope_id,
                            namespace=l3_scope_id,
                        )
                        if (entry.session_id, entry.round_id) not in deleted_refs
                        and delete_cutoffs.allows(entry)
                    ]
                    self.repository.upsert_summary_from_rounds(
                        request.user_id,
                        summary_scope_id,
                        l2_rounds,
                        namespace=l3_scope_id,
                    )
            if request.rebuild_l3:
                deleted_refs = self.repository.excluded_source_refs(
                    request.user_id,
                    l3_scope_id,
                )
                stale_memories = [
                    memory
                    for memory in self._rebuild_cleanup_candidates(
                        request,
                        retry_failed_task=was_retrying_failed_task,
                    )
                    if all(
                        (ref.get("session_id"), ref.get("round_id")) in deleted_refs
                        for ref in memory.source_refs
                    )
                ]
                if self._delete_backend_memories(
                    [
                        memory.backend_memory_id
                        for memory in stale_memories
                        if self._is_backend_managed_memory_id(memory.backend_memory_id)
                    ],
                    task_id=task.task_id,
                    scope=self._scope(request.user_id, l3_scope_id),
                ):
                    pending_cleanup_tasks += 1
                for memory in stale_memories:
                    self._mark_memory_superseded_for_rebuild_cleanup(
                        memory,
                        operation_id=request.operation_id,
                    )
                for entry in self._uncovered_rebuild_rounds(request, rounds, deleted_refs):
                    messages = [
                        {"role": message["role"], "content": message["content"]}
                        for message in entry.messages
                    ]
                    if self._messages_are_restricted_or_unsafe(messages):
                        continue
                    source_refs = [{"session_id": entry.session_id, "round_id": entry.round_id}]
                    # 回放沿用该轮的生效类型策略（记忆类型/分类/TTL）：否则
                    # rebuild 出来的全是默认 profile，state/event 的保留期也没了。
                    replay_metadata = self._replay_metadata(entry)
                    if self.l3_write_mode == "async":
                        extract_task, should_submit = self._ensure_l3_extract_task(
                            request_id=self._bounded_internal_request_id(
                                request.request_id,
                                entry.round_id,
                            ),
                            user_id=request.user_id,
                            memory_scope_id=l3_scope_id,
                            round_id=entry.round_id,
                        )
                        if not should_submit:
                            continue
                        l3_extract_task_ids.append(extract_task.task_id)
                        self._submit_l3_write(
                            extract_task,
                            messages=messages,
                            user_id=request.user_id,
                            memory_scope_id=l3_scope_id,
                            source_refs=source_refs,
                            request_metadata=replay_metadata,
                        )
                        continue
                    self._run_l3_write(
                        messages=messages,
                        user_id=request.user_id,
                        memory_scope_id=l3_scope_id,
                        source_refs=source_refs,
                        request_metadata=replay_metadata,
                    )
        except Exception as exc:
            captured_exc = exc

            def mark_rebuild_failed(t: TaskEntry) -> None:
                t.status = TaskStatus.FAILED
                t.last_error = str(captured_exc)

            self._mutate_task_with_retry(
                task.task_id,
                mark_rebuild_failed,
                log_context={"stage": "rebuild_failed"},
            )
            rebuild_log.bind(task_id=task.task_id, error_type=type(exc).__name__).warning(
                "memory rebuild failed"
            )
            raise

        # S3-P2: rebuild 终态写走 _mutate_task_with_retry，跨副本 CAS 冲突时
        # 重读快照重放。mutate 内部基于最新任务状态决定 status：
        # 保留另一副本已 FAILED 的终态；按 pending_cleanup_tasks 决定
        # RUNNING vs COMPLETED。
        def finalize_rebuild(t: TaskEntry) -> None:
            if is_finalized(t.status):
                pending_cleanup_local = 0
            else:
                registered_local = int(t.result.get("pending_cleanup_tasks", 0))
                if registered_local:
                    t.status = TaskStatus.RUNNING
                    pending_cleanup_local = registered_local
                else:
                    t.status = TaskStatus.COMPLETED
                    pending_cleanup_local = 0
            t.result = {
                **t.result,
                "rebuilt_l2": request.rebuild_l2,
                "rebuilt_l3": request.rebuild_l3,
                "session_id": request.session_id,
                "history_version": request.history_version,
                "l3_replay_status": "deferred" if l3_extract_task_ids else "completed",
                "l3_extract_task_ids": l3_extract_task_ids,
                "pending_cleanup_tasks": pending_cleanup_local,
            }

        task = (
            self._mutate_task_with_retry(
                task.task_id,
                finalize_rebuild,
                log_context={"stage": "rebuild_final"},
            )
            or task
        )
        rebuild_log.bind(
            status=task.status.value,
            task_id=task.task_id,
            rebuilt_l2=request.rebuild_l2,
            rebuilt_l3=request.rebuild_l3,
        ).info("memory rebuild completed")
        return RebuildMemoryResponse(
            status=task.status.value,
            task_id=task.task_id,
            rebuilt_l2=request.rebuild_l2,
            rebuilt_l3=request.rebuild_l3,
        )

    @staticmethod
    def _existing_rebuild_response(
        *,
        request: RebuildMemoryRequest,
        existing_task: TaskEntry,
        rebuild_log: Any,
    ) -> RebuildMemoryResponse | None:
        # N-3: 任务已 dead_letter，短路返回 failed 状态
        if existing_task.status is TaskStatus.DEAD_LETTER:
            rebuild_log.bind(
                status="failed",
                task_id=existing_task.task_id,
                retry_count=existing_task.retry_count,
            ).warning("memory rebuild dead_letter short-circuit")
            return RebuildMemoryResponse(
                status="failed",
                task_id=existing_task.task_id,
                rebuilt_l2=False,
                rebuilt_l3=False,
            )
        if existing_task.status in {TaskStatus.PENDING, TaskStatus.RUNNING}:
            rebuild_log.bind(
                status="running",
                task_id=existing_task.task_id,
                rebuilt_l2=request.rebuild_l2,
                rebuilt_l3=request.rebuild_l3,
            ).info("memory rebuild already running")
            return RebuildMemoryResponse(
                status="running",
                task_id=existing_task.task_id,
                rebuilt_l2=request.rebuild_l2,
                rebuilt_l3=request.rebuild_l3,
            )
        if existing_task.status is TaskStatus.COMPLETED:
            rebuild_log.bind(
                status="already_done",
                task_id=existing_task.task_id,
                rebuilt_l2=request.rebuild_l2,
                rebuilt_l3=request.rebuild_l3,
            ).info("memory rebuild completed")
            return RebuildMemoryResponse(
                status="already_done",
                task_id=existing_task.task_id,
                rebuilt_l2=request.rebuild_l2,
                rebuilt_l3=request.rebuild_l3,
            )
        return None

    def get_task(
        self,
        task_id: str,
        *,
        user_id: str | None = None,
        namespace: str | None = None,
    ) -> TaskResponse | None:
        """查询后台任务；给定身份时严格校验任务归属（user + namespace）。

        任务 ID 可被猜到或跨调用方复用，仅凭 task_id 返回 scope/result 会
        泄露其他用户或其他 namespace 的任务内容。调用方传入身份时必须与
        任务作用域完全一致；作用域缺失或字段不全也拒绝。
        """
        task = self.repository.get_task(task_id)
        if not task:
            return None
        if user_id is not None or namespace is not None:
            scope = task.scope if isinstance(task.scope, dict) else {}
            if user_id is not None and scope.get("user_id") != user_id:
                return None
            if namespace is not None:
                task_namespace = scope.get("long_term_scope_id") or scope.get("memory_scope_id")
                if task_namespace != namespace:
                    return None
        # 读路径自愈：关机竞态 / SIGKILL 遗留的幽灵 RUNNING 在被读取时惰性
        # 回收（原子条件更新，健康任务 no-op），不依赖下一次进程启动。
        if task.status is TaskStatus.RUNNING and self._reclaim_stale_running_task(task_id):
            task = self.repository.get_task(task_id)
            if not task:
                return None
        return TaskResponse(
            task_id=task.task_id,
            request_id=task.request_id,
            op_type=task.op_type,
            status=task.status,
            scope=task.scope,
            last_error=task.last_error,
            result=task.result,
        )

    def list_tasks(
        self,
        *,
        statuses: list[str] | None = None,
        older_than_seconds: float | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[TaskResponse]:
        """管理面任务列表（只读聚合，策略在仓储层）。"""

        return [
            TaskResponse(
                task_id=task.task_id,
                request_id=task.request_id,
                op_type=task.op_type,
                status=task.status,
                scope=task.scope,
                last_error=task.last_error,
                result=task.result,
                retry_count=task.retry_count,
            )
            for task in self.repository.list_tasks(
                statuses=statuses,
                older_than_seconds=older_than_seconds,
                limit=limit,
                offset=offset,
            )
        ]

    def overview_stats(self) -> dict[str, Any]:
        """管理面总览聚合：记忆/任务状态计数 + 数据分类 + 来源类型（只读）。"""

        return {
            "memories": self.repository.count_memories_by_status(),
            "tasks": self.repository.count_tasks_by_status(),
            "by_classification": self.repository.count_memories_by_classification(),
            "by_source_type": self.repository.count_memories_by_source_type(),
        }

    def admin_list_memories(
        self,
        *,
        user_id: str | None = None,
        memory_scope_id: str | None = None,
        statuses: list[str] | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        """管理面记忆检索（只读）：条目 + 冲突槽位派生 + 分页总数。"""

        entries, total = self.repository.admin_list_memories(
            user_id=user_id,
            memory_scope_id=memory_scope_id,
            statuses=statuses,
            limit=limit,
            offset=offset,
        )
        items = [self._admin_memory_item(entry) for entry in entries]
        return {"items": items, "total": total, "limit": limit, "offset": offset}

    def _admin_memory_item(self, entry: Any) -> AdminMemoryItem:
        metadata = _index_metadata(entry)
        status = MemoryStatus(entry.memory_status)
        return AdminMemoryItem(
            memory_id=entry.memory_id,
            backend_memory_id=entry.backend_memory_id,
            user_id=entry.user_id,
            memory_scope_id=entry.memory_scope_id,
            memory_text=entry.memory_text,
            memory_status=status,
            memory_type=entry.memory_type,
            data_classification=entry.data_classification,
            source_refs=entry.source_refs,
            valid_at=entry.valid_at,
            invalid_at=entry.invalid_at,
            expires_at=getattr(entry, "expires_at", None),
            last_recalled_at=entry.last_recalled_at,
            recall_count=entry.recall_count,
            conflict_slot=memory_conflict_slot(entry.memory_text),
            policy_version=(
                str(metadata["policy_version"]) if metadata.get("policy_version") else None
            ),
            extraction_prompt_version=(
                str(metadata["extraction_prompt_version"])
                if metadata.get("extraction_prompt_version")
                else None
            ),
            extractor=str(metadata["extractor"]) if metadata.get("extractor") else None,
            suppressed_reason=self._suppression_reason(status, metadata),
            erased_tier=(str(metadata["erase_tier"]) if metadata.get("erase_tier") else None),
            processing_stopped=memory_is_processing_stopped(entry),
            trust_level=str(metadata["trust_level"]) if metadata.get("trust_level") else None,
            quarantined=memory_is_quarantined(entry),
        )

    def memory_source(self, memory_id: str) -> dict[str, Any] | None:
        """治理台来源反链：记忆条目 + 其 source_refs 指向的 journal 原文回合。"""

        memory = self.repository.get_memory_index(memory_id)
        if memory is None:
            return None
        rounds = self.repository.get_rounds_by_refs(memory.source_refs)
        return {
            "memory": self._admin_memory_item(memory),
            "rounds": [
                {
                    "round_id": entry.round_id,
                    "session_id": entry.session_id,
                    "source_timestamp": entry.source_timestamp,
                    "messages": entry.messages,
                }
                for entry in rounds
            ],
        }

    def entity_edges(
        self,
        *,
        user_id: str | None,
        memory_scope_id: str = "thinkback",
        entity_name: str | None = None,
    ) -> list[dict[str, Any]]:
        """治理台实体边：作用域内的实体及其关联事实（B7(a) / ADR-0042）。

        实体边的**权威**是 ``ins_memory``（事实），边是派生投影。所以这里
        **只返回指向现存事实的边** —— 已经物理删除的事实不出现（边的删除
        与事实删除在同一事务里，但这里再过滤一次：派生数据不该让治理台
        显示「这条事实还在」）。

        按实体名过滤时用**精确匹配**，不做模糊 —— 模糊匹配会让「工艺」
        命中「工艺节点」和「工艺良率」，而治理台要的是「这个实体」。

        ``user_id=None`` = 全部用户（治理台跨用户视图）。
        """
        edges = self.repository.list_entity_edges(
            user_id=user_id,
            memory_scope_id=memory_scope_id,
            entity_name=entity_name,
        )
        out: list[dict[str, Any]] = []
        for edge in edges:
            memory = self.repository.get_memory_index(edge.memory_id)
            if memory is None:
                continue
            out.append(
                {
                    "edge_id": edge.edge_id,
                    "memory_id": edge.memory_id,
                    "entity_name": edge.entity_name,
                    "entity_kind": edge.entity_kind,
                    "memory_text": memory.memory_text,
                    "memory_status": memory.memory_status.value,
                    "memory_type": memory.memory_type,
                }
            )
        return out

    def export_compliance_report(
        self,
        *,
        user_id: str,
        namespace: str = LONG_TERM_SCOPE_ID,
        include_deleted: bool = True,
    ) -> ComplianceExportResponse:
        """导出一份可离线核验的记忆谱系报告（ADR-0020 §2(c)）。

        每条记忆给出内容带盐散列与策略谱系，附上该作用域历次擦除证明，
        核对者可拿报告独立复核。正文以散列代替，避免导出本身成为泄漏面。
        """
        from thinkback.domain.proof import new_salt, salted_digest

        entries = (
            self.repository.list_memories(user_id, namespace)
            if include_deleted
            else self.repository.active_memories(user_id, namespace)
        )
        memories: list[ComplianceMemoryEntry] = []
        for entry in entries:
            if not self._is_manageable_memory(entry):
                continue
            metadata = _index_metadata(entry)
            salt = new_salt()
            memories.append(
                ComplianceMemoryEntry(
                    memory_id=entry.memory_id,
                    content_digest=salted_digest(str(entry.memory_text), salt),
                    status=MemoryStatus(entry.memory_status),
                    source_type=SourceType(
                        self._enum_value(
                            SourceType,
                            getattr(entry, "source_type", None),
                            SourceType.CHAT_ROUND.value,
                        )
                    ),
                    data_classification=DataClassification(
                        self._enum_value(
                            DataClassification,
                            getattr(entry, "data_classification", None),
                            DataClassification.NORMAL.value,
                        )
                    ),
                    memory_type=getattr(entry, "memory_type", None),
                    policy_version=(
                        str(metadata["policy_version"]) if metadata.get("policy_version") else None
                    ),
                    extraction_prompt_version=(
                        str(metadata["extraction_prompt_version"])
                        if metadata.get("extraction_prompt_version")
                        else None
                    ),
                    extractor=(str(metadata["extractor"]) if metadata.get("extractor") else None),
                    valid_at=getattr(entry, "valid_at", None),
                    expires_at=getattr(entry, "expires_at", None),
                    recorded_at=getattr(entry, "recorded_at", None),
                    source_refs=list(entry.source_refs or []),
                    erased_tier=(
                        str(metadata["erase_tier"]) if metadata.get("erase_tier") else None
                    ),
                    processing_stopped=memory_is_processing_stopped(entry),
                    suppressed_reason=self._suppression_reason(
                        MemoryStatus(entry.memory_status), metadata
                    ),
                    trust_level=(
                        str(metadata["trust_level"]) if metadata.get("trust_level") else None
                    ),
                    quarantined=memory_is_quarantined(entry),
                    last_recalled_at=getattr(entry, "last_recalled_at", None),
                    recall_count=int(getattr(entry, "recall_count", 0) or 0),
                )
            )

        proofs: list[dict[str, Any]] = []
        for task in self.repository.list_tasks(limit=500):
            result = task.result if isinstance(task.result, dict) else {}
            proof_payload = result.get("erase_proof")
            if not isinstance(proof_payload, dict):
                continue
            if str(proof_payload.get("user_id") or "") != user_id:
                continue
            if str(proof_payload.get("namespace") or DEFAULT_NAMESPACE) != namespace:
                continue
            proofs.append(proof_payload)

        from thinkback.infra.config import settings as runtime_settings

        retention_policy = {
            "enabled": bool(getattr(runtime_settings, "memory_retention_enabled", False)),
            "grace_days": int(getattr(runtime_settings, "memory_retention_grace_days", 7)),
            "batch_size": int(getattr(runtime_settings, "memory_retention_batch_size", 500)),
            "namespace": getattr(runtime_settings, "memory_retention_namespace", "") or "",
        }
        return ComplianceExportResponse(
            version="1",
            generated_at=datetime.now(UTC),
            user_id=user_id,
            namespace=namespace,
            attestation_level="service_attested",
            memories=memories,
            erase_proofs=proofs,
            retention_policy=retention_policy,
        )

    def _reclaim_stale_running_task(self, task_id: str) -> bool:
        """读路径惰性回收；失败（DB 抖动等）不阻塞读，按原状态返回。"""

        from thinkback.infra.config import settings

        try:
            return self.repository.reclaim_stale_running_task(
                task_id, max_age_seconds=settings.task_orphan_running_seconds
            )
        except Exception as exc:  # noqa: BLE001
            logger.opt(exception=exc).warning("memory stale running task read-path reclaim failed")
            return False

    def reclaim_orphan_running_tasks(self) -> list[str]:
        """启动恢复：把无人推进的超龄 running 任务回收为 failed。

        进程被硬杀（SIGKILL / OOM / 节点驱逐）时 in-flight 任务永远停在
        running，``GetTask`` 客户端会无限轮询。lifespan 启动阶段调用本
        方法，用 ``task_orphan_running_seconds`` 阈值做集合级原子回收，
        多副本安全（条件更新幂等）。回收失败只记 warning，不阻塞启动。
        """

        from thinkback.infra.config import settings

        try:
            return self.repository.reclaim_stale_running_tasks(
                max_age_seconds=settings.task_orphan_running_seconds
            )
        except Exception as exc:  # noqa: BLE001
            logger.opt(exception=exc).error("memory orphan running task reclaim failed")
            return []

    @staticmethod
    def _assert_operation_scope_matches(
        existing_task: TaskEntry,
        expected_scope: dict[str, Any],
        *,
        operation_name: str,
    ) -> None:
        for key, expected_value in expected_scope.items():
            if existing_task.scope.get(key) != expected_value:
                raise ValueError(
                    f"operation_id conflict: existing {operation_name} task scope does not match"
                )

    def _find_manageable_memory(
        self,
        *,
        user_id: str,
        memory_id: str,
        active_only: bool = False,
        namespace: str = LONG_TERM_SCOPE_ID,
    ) -> Any | None:
        l3_scope_id = namespace
        memories = (
            self.repository.active_memories(user_id, l3_scope_id)
            if active_only
            else self.repository.list_memories(user_id, l3_scope_id)
        )
        return next(
            (
                memory
                for memory in memories
                if memory.memory_id == memory_id and self._is_manageable_memory(memory)
            ),
            None,
        )

    @staticmethod
    def _env_is_processing_stopped(memory: Any) -> bool:
        """「停止处理」标记（ADR-0026）：所有派生/召回路径共用同一判据。"""
        return memory_is_processing_stopped(memory)

    @staticmethod
    def _is_manageable_memory(memory: Any) -> bool:
        backend_memory_id = str(getattr(memory, "backend_memory_id", ""))
        if backend_memory_id.startswith(("deleted-source:", "delete-all:", "delete-session:")):
            return False
        metadata = getattr(memory, "metadata", {}) or {}
        if not isinstance(metadata, dict):
            return True
        return not any(
            bool(metadata.get(key))
            for key in (
                "source_ref_tombstone",
                "delete_all_tombstone",
                "session_delete_tombstone",
                "erase_tombstone",
            )
        )

    def _managed_memory_item(self, memory: Any) -> ManagedMemoryItem:
        raw_memory_type = getattr(memory, "memory_type", None)
        memory_type = self._enum_or_none(MemoryType, raw_memory_type)
        metadata = _index_metadata(memory)
        status = MemoryStatus(memory.memory_status)
        return ManagedMemoryItem(
            memory_id=str(memory.memory_id),
            content=str(memory.memory_text),
            status=status,
            source_type=SourceType(
                self._enum_value(
                    SourceType,
                    getattr(memory, "source_type", None),
                    SourceType.CHAT_ROUND.value,
                )
            ),
            data_classification=DataClassification(
                self._enum_value(
                    DataClassification,
                    getattr(memory, "data_classification", None),
                    DataClassification.NORMAL.value,
                )
            ),
            memory_type=MemoryType(memory_type) if memory_type else None,
            # 自定义类型（state/commitment/行业类型）不在内置枚举里，
            # 原样带出类型名，调用方才知道这条记忆属于哪一类。
            memory_type_name=str(raw_memory_type) if raw_memory_type else None,
            backend_categories=list(getattr(memory, "backend_categories", []) or []),
            policy_version=(
                str(metadata["policy_version"]) if metadata.get("policy_version") else None
            ),
            extraction_prompt_version=(
                str(metadata["extraction_prompt_version"])
                if metadata.get("extraction_prompt_version")
                else None
            ),
            extractor=str(metadata["extractor"]) if metadata.get("extractor") else None,
            suppressed_reason=self._suppression_reason(status, metadata),
            erased_tier=(str(metadata["erase_tier"]) if metadata.get("erase_tier") else None),
            processing_stopped=memory_is_processing_stopped(memory),
            trust_level=str(metadata["trust_level"]) if metadata.get("trust_level") else None,
            quarantined=memory_is_quarantined(memory),
        )

    @staticmethod
    def _suppression_reason(status: MemoryStatus, metadata: dict[str, Any]) -> str | None:
        """不可召回的原因（对外可查谱系，ADR-0020 §2(b)）。"""

        if status is MemoryStatus.ACTIVE:
            return None
        explicit = metadata.get("suppressed_reason") or metadata.get("delete_scope")
        if explicit:
            return str(explicit)
        if status is MemoryStatus.SUPERSEDED:
            return "superseded"
        if status is MemoryStatus.SUPPRESSED:
            return "suppressed"
        if status is MemoryStatus.DELETED:
            return "deleted"
        return None

    def _resolve_updated_memory_type(self, request: UpdateMemoryRequest) -> str | None:
        """更新时的记忆类型名。

        ``memory_type_name`` 优先（自定义类型走这条），必须在该 namespace 的
        类型注册表里已注册；``memory_type``（内置枚举）其次。都没给就保持
        原类型不变。
        """
        type_name = getattr(request, "memory_type_name", None)
        if type_name:
            namespace = self._long_term_scope_id(request)
            try:
                spec = self._type_registry(namespace).get(str(type_name))
            except KeyError as exc:
                # 未注册类型是调用方的错误，不是内部故障。
                raise ValueError(str(exc)) from exc
            if spec.review_required:
                raise ValueError(
                    f"memory type {type_name!r} requires review; no approval path is configured"
                )
            return str(type_name)
        if request.memory_type is not None:
            return request.memory_type.value
        return None

    def _apply_memory_update(
        self,
        memory: Any,
        *,
        request: UpdateMemoryRequest,
        l3_scope_id: str,
        resolved_memory_type: str | None = None,
    ) -> tuple[Any, list[Any]]:
        # H-3: 锁内只做本地索引计算 + 收集 backend.update 回调；返回的
        # pending_backend_writes 由调用方在 _index_mutation_lock 锁外执行。
        # update_memory() 在外层持有 _index_mutation_lock 包裹整个
        # _update_memory_locked 流程，这里不再二次 acquire——避免 RLock
        # 嵌套导致 outer lock 在 run_backend_writes 期间仍处于 held 状态。
        current = self._find_manageable_memory(
            user_id=request.user_id,
            memory_id=memory.memory_id,
            active_only=True,
            namespace=self._long_term_scope_id(request),
        )
        if current is None:
            raise ValueError("memory not found")
        affected_source_refs = list(current.source_refs)
        affected_source_refs.extend(
            source_ref
            for conflicting in self._conflicting_active_memories(
                user_id=request.user_id,
                memory_scope_id=l3_scope_id,
                backend_memory_id=current.backend_memory_id,
                memory_text=request.content,
                memory_type=resolved_memory_type,
            )
            for source_ref in conflicting.source_refs
        )
        previous_backend_memory_id = str(current.backend_memory_id)
        previous_source_refs = list(current.source_refs)
        previous_memory_text = str(current.memory_text)
        previous_source_type = str(current.source_type)
        previous_data_classification = str(current.data_classification)
        previous_memory_type = current.memory_type
        previous_backend_categories = list(current.backend_categories)
        previous_metadata = dict(getattr(current, "metadata", {}) or {})
        previous_valid_at = getattr(current, "valid_at", None)
        metadata = dict(getattr(current, "metadata", {}) or {})
        metadata.pop("source_text", None)
        metadata.update(
            {
                "manual_update": True,
                "manual_update_operation_id": request.operation_id,
                "previous_source_type": current.source_type,
            }
        )
        backend_updated = False
        index_updated = False
        superseded_memory_ids: list[str] = []
        updated = None
        pending_backend_writes: list[Any] = []
        try:
            if self._is_backend_managed_memory_id(current.backend_memory_id):
                pending_backend_writes.append(
                    _BackendUpdate(
                        memory_id=current.backend_memory_id,
                        data=request.content,
                        callback=partial(
                            self._engine_update,
                            current.backend_memory_id,
                            request.content,
                            scope=self._scope(request.user_id, l3_scope_id),
                        ),
                    )
                )
                backend_updated = True
            # Bug #3 修复：manual update 必须刷新 valid_at。
            # _backfill_matching_slot_memories 用 _memory_valid_sort_key 选
            # newest；不刷 valid_at 会让用户编辑被跨 session 后续自然提到的
            # 旧事实覆盖。
            update_valid_at = datetime.now(UTC)
            updated = self.repository.update_memory_index(
                current.memory_id,
                backend_memory_id=current.backend_memory_id,
                source_refs=current.source_refs,
                memory_text=request.content,
                source_type=SourceType.MANUAL_FIX.value,
                data_classification=current.data_classification,
                memory_type=resolved_memory_type,
                backend_categories=current.backend_categories,
                metadata=metadata,
                valid_at=update_valid_at,
            )
            if updated is None:
                raise RuntimeError("memory index update failed")
            index_updated = True
            superseded_memory_ids, supersede_pending = self._supersede_conflicting_memories(
                user_id=request.user_id,
                memory_scope_id=l3_scope_id,
                backend_memory_id=current.backend_memory_id,
                memory_text=request.content,
                memory_type=resolved_memory_type,
            )
            pending_backend_writes.extend(supersede_pending)
        except Exception:
            # 失败回滚：先在锁内恢复本地索引，再收集锁外回滚 backend.update。
            rollback_writes: list[Any] = []
            if index_updated:
                with suppress(Exception):
                    self.repository.update_memory_index(
                        current.memory_id,
                        backend_memory_id=previous_backend_memory_id,
                        source_refs=previous_source_refs,
                        memory_text=previous_memory_text,
                        source_type=previous_source_type,
                        data_classification=previous_data_classification,
                        memory_type=previous_memory_type,
                        backend_categories=previous_backend_categories,
                        metadata=previous_metadata,
                        valid_at=previous_valid_at,
                    )
            if backend_updated:
                rollback_writes.append(
                    _BackendUpdate(
                        memory_id=previous_backend_memory_id,
                        data=previous_memory_text,
                        callback=partial(
                            self._engine_update,
                            previous_backend_memory_id,
                            previous_memory_text,
                            scope=self._scope(request.user_id, l3_scope_id),
                        ),
                    )
                )
            for superseded_id in superseded_memory_ids:
                with suppress(Exception):
                    self.repository.mark_memory_active(superseded_id)
            # 即便失败也要让上层感知 rollback 失败（虽然本地索引已恢复）
            if rollback_writes:
                self._run_backend_writes(rollback_writes)
            raise
        self._mark_source_refs_dirty(request.user_id, affected_source_refs, namespace=l3_scope_id)
        return updated, pending_backend_writes

    def _conflicting_active_memories(
        self,
        *,
        user_id: str,
        memory_scope_id: str,
        backend_memory_id: str,
        memory_text: str,
        memory_type: str | None = None,
    ) -> list[Any]:
        key = self._conflict_key(memory_text, memory_type, memory_scope_id)
        if key is None:
            return []
        return [
            memory
            for memory in self.repository.active_memories(user_id, memory_scope_id)
            if memory.backend_memory_id != backend_memory_id
            and self._conflict_key(
                memory.memory_text, getattr(memory, "memory_type", None), memory_scope_id
            )
            == key
        ]

    def _mark_source_refs_dirty(
        self, user_id: str, source_refs: list[dict[str, str]], *, namespace: str
    ) -> None:
        """让来源轮次所在会话的 L1/L2 失效。

        namespace 是独立维度：同一 session_id 在别的 namespace 下属于
        另一份记忆，不能被这里的置脏牵连。
        """
        session_scope_ids = {
            str(source_ref["session_id"])
            for source_ref in source_refs
            if source_ref.get("session_id")
        }
        for session_scope_id in session_scope_ids:
            self.repository.clear_l1(
                user_id, session_scope_id, session_scope_id, namespace=namespace
            )
            self.repository.mark_summary(
                user_id, session_scope_id, SummaryState.DIRTY, namespace=namespace
            )

    @staticmethod
    def _enum_or_none(enum_type: type[StrEnum], value: object) -> str | None:
        if isinstance(value, StrEnum):
            return str(value.value)
        if isinstance(value, str):
            valid_values = {str(member.value) for member in enum_type}
            if value in valid_values:
                return value
        return None

    def _ensure_l3_extract_task(
        self,
        *,
        request_id: str,
        user_id: str,
        memory_scope_id: str = LONG_TERM_SCOPE_ID,
        round_id: str,
    ) -> tuple[TaskEntry, bool]:
        task_id = self._bounded_task_id(round_id)
        existing = self.repository.get_task(task_id)
        was_retrying_failed_task = existing is not None and existing.status is TaskStatus.FAILED
        if existing is not None and existing.status in {
            TaskStatus.PENDING,
            TaskStatus.RUNNING,
            TaskStatus.COMPLETED,
        }:
            return existing, False
        task = existing or TaskEntry(
            task_id=task_id,
            request_id=self._bounded_internal_request_id(request_id),
            op_type=OperationType.WRITE_ROUND,
            scope={"user_id": user_id, "memory_scope_id": memory_scope_id},
            status=TaskStatus.RUNNING,
        )
        task.request_id = self._bounded_internal_request_id(request_id)
        task.status = TaskStatus.RUNNING
        task.last_error = None
        if was_retrying_failed_task:
            task.retry_count += 1
            self._check_retry_budget(task)
        self.repository.save_task(task)
        return task, True

    def _delete_one_memory(
        self,
        request: DeleteMemoryRequest,
        *,
        retry_failed_task: bool = False,
    ) -> tuple[list[str], int, list[Any]]:
        l3_scope_id = self._long_term_scope_id(request)
        if not request.memory_id:
            raise ValueError("memory_id is required for memory deletion")
        # N-4: 客户端 delete(memory_id=...) 必须能识别 SUPERSEDED 状态。
        # rebuild 标 SUPERSEDED 后客户端可能再次发 delete 清理残留——这时
        # memory 不在 active_memories 里但仍在 list_memories 里。retry
        # 路径已经用 list_memories；非 retry 路径之前用 active_memories
        # 会漏掉 SUPERSEDED，导致 delete 静默返回 affected=0 且 backend
        # 残留未清。统一用 list_memories 然后过滤 DELETED（已删的不再处理）。
        if retry_failed_task:
            memory_candidates = self.repository.list_memories(request.user_id, l3_scope_id)
        else:
            memory_candidates = [
                memory
                for memory in self.repository.list_memories(request.user_id, l3_scope_id)
                if memory.memory_status is not MemoryStatus.DELETED
            ]
        memory = next(
            (memory for memory in memory_candidates if memory.memory_id == request.memory_id), None
        )
        if not memory:
            return [], 0, []

        task_id = f"memory-delete:{request.operation_id}"
        pending_cleanup_tasks = 0
        # H-3: 同步模式下 backend.delete 是 mem0 网络 I/O；为了最小化持锁期，
        # 把 sync backend.delete 推迟到锁外执行。async 模式下 _delete_backend_memory
        # 内部已提交到 _l3_executor，锁内只做 bookkeeping，立即返回 True。
        deferred_backend_deletes: list[Any] = []
        if self._is_backend_managed_memory_id(memory.backend_memory_id):
            deferred = self._schedule_backend_delete(
                memory.backend_memory_id,
                task_id=task_id,
                scope=self._scope(request.user_id, l3_scope_id),
            )
            if isinstance(deferred, _BackendDeleteSync):
                deferred_backend_deletes.append(deferred)
            elif deferred is True:
                pending_cleanup_tasks += 1
        self._mark_memory_deleted_for_operation(
            memory,
            operation_id=request.operation_id,
            delete_scope=request.scope.value,
        )
        self._mark_superseded_slot_sources_deleted(
            user_id=request.user_id,
            memory_scope_id=l3_scope_id,
            slot=self._memory_conflict_slot(memory.memory_text),
            deleted_memory_id=memory.memory_id,
        )
        affected_session_scope_ids = {
            str(source_ref["session_id"])
            for source_ref in memory.source_refs
            if source_ref.get("session_id")
        } or {self._session_scope_id(request)}
        for source_ref in memory.source_refs:
            source_session_id = source_ref.get("session_id")
            self.repository.clear_l1(
                request.user_id,
                str(source_session_id) if source_session_id else self._session_scope_id(request),
                source_session_id,
                namespace=l3_scope_id,
            )
        for session_scope_id in affected_session_scope_ids:
            self.repository.mark_summary(
                request.user_id, session_scope_id, SummaryState.DIRTY, namespace=l3_scope_id
            )
        return [memory.memory_id], pending_cleanup_tasks, deferred_backend_deletes

    def _delete_session_memories(
        self,
        request: DeleteMemoryRequest,
        *,
        retry_failed_task: bool = False,
    ) -> tuple[list[str], int, list[Any]]:
        session_scope_id = self._session_scope_id(request)
        l3_scope_id = self._long_term_scope_id(request)
        if not request.session_id:
            raise ValueError("session_id is required for session deletion")
        affected: list[str] = []
        pending_cleanup_tasks = 0
        deferred_backend_deletes: list[Any] = []
        session_cutoff = self._delete_tombstone_cutoff(
            user_id=request.user_id,
            memory_scope_id=l3_scope_id,
            tombstone_key="session_delete_tombstone",
            operation_id=request.operation_id,
        )
        memory_candidates = (
            [
                memory
                for memory in self.repository.list_memories(request.user_id, l3_scope_id)
                if memory.memory_status is MemoryStatus.DELETED
                and not self._is_local_index_memory_id(memory.backend_memory_id)
                and self._memory_deleted_by_operation(memory, request.operation_id)
            ]
            if retry_failed_task and session_cutoff is not None
            else self.repository.active_memories(request.user_id, l3_scope_id)
        )
        for memory in memory_candidates:
            if any(ref.get("session_id") == request.session_id for ref in memory.source_refs):
                remaining_refs = [
                    ref for ref in memory.source_refs if ref.get("session_id") != request.session_id
                ]
                if remaining_refs:
                    removed_refs = [
                        ref
                        for ref in memory.source_refs
                        if ref.get("session_id") == request.session_id
                    ]
                    self.repository.update_memory_source_refs(memory.memory_id, remaining_refs)
                    self._add_deleted_source_ref_tombstone(
                        user_id=request.user_id,
                        memory_scope_id=l3_scope_id,
                        source_refs=removed_refs,
                        memory_text=memory.memory_text,
                    )
                else:
                    if self._is_backend_managed_memory_id(memory.backend_memory_id):  # noqa: SIM102
                        deferred = self._schedule_backend_delete(
                            memory.backend_memory_id,
                            task_id=f"memory-delete:{request.operation_id}",
                            scope=self._scope(request.user_id, l3_scope_id),
                        )
                        if isinstance(deferred, _BackendDeleteSync):
                            deferred_backend_deletes.append(deferred)
                        elif deferred is True:
                            pending_cleanup_tasks += 1
                    self._mark_memory_deleted_for_operation(
                        memory,
                        operation_id=request.operation_id,
                        delete_scope=request.scope.value,
                    )
                affected.append(memory.memory_id)
        self.repository.clear_l1(
            request.user_id, session_scope_id, request.session_id, namespace=l3_scope_id
        )
        # 删除屏障的来源集合：必须在 mark_rounds_deleted 之前取，且要带上
        # pending_append（在飞抽取）的轮次 —— 否则删除返回后，在飞写入仍能
        # 把这轮写回 ACTIVE。
        deleted_round_refs = [
            {"session_id": entry.session_id, "round_id": entry.round_id}
            for entry in self.repository.list_rounds(
                request.user_id,
                session_scope_id,
                request.session_id,
                include_pending=True,
                namespace=l3_scope_id,
            )
        ]
        self.repository.mark_rounds_deleted(
            request.user_id,
            session_scope_id,
            request.session_id,
            namespace=l3_scope_id,
        )
        delete_cutoff = self._add_session_delete_tombstone(
            user_id=request.user_id,
            memory_scope_id=l3_scope_id,
            session_id=request.session_id,
            operation_id=request.operation_id,
            source_refs=deleted_round_refs,
        )
        self._add_deleted_source_ref_tombstones_for_history(
            user_id=request.user_id,
            memory_scope_id=l3_scope_id,
            session_id=request.session_id,
            deleted_before=delete_cutoff,
        )
        self.repository.mark_summary(
            request.user_id, session_scope_id, SummaryState.DIRTY, namespace=l3_scope_id
        )
        return affected, pending_cleanup_tasks, deferred_backend_deletes

    def _add_deleted_source_ref_tombstone(
        self,
        *,
        user_id: str,
        memory_scope_id: str,
        source_refs: list[dict[str, str]],
        memory_text: str,
    ) -> None:
        if not source_refs:
            return
        raw = "|".join(
            (
                user_id,
                memory_scope_id,
                *(
                    f"{source_ref.get('session_id', '')}:{source_ref.get('round_id', '')}"
                    for source_ref in source_refs
                ),
            )
        )
        digest = sha256(raw.encode("utf-8")).hexdigest()[:32]
        backend_memory_id = f"deleted-source:{digest}"
        if any(
            memory.backend_memory_id == backend_memory_id
            for memory in self.repository.list_memories(user_id, memory_scope_id)
        ):
            return
        tombstone = self.repository.add_memory_index(
            backend_memory_id=backend_memory_id,
            user_id=user_id,
            memory_scope_id=memory_scope_id,
            source_refs=source_refs,
            memory_text=memory_text,
            metadata={"source_ref_tombstone": True},
        )
        self.repository.mark_memory_deleted(tombstone.memory_id)

    def _delete_tombstone_cutoff(
        self,
        *,
        user_id: str,
        memory_scope_id: str,
        tombstone_key: str,
        operation_id: str,
    ) -> datetime | None:
        cutoffs: list[datetime] = []
        for memory in self.repository.list_memories(user_id, memory_scope_id):
            if memory.memory_status is not MemoryStatus.DELETED:
                continue
            if not memory.metadata.get(tombstone_key):
                continue
            if memory.metadata.get("operation_id") != operation_id:
                continue
            deleted_before = self._parse_iso_datetime(memory.metadata.get("deleted_before"))
            if deleted_before is not None:
                cutoffs.append(deleted_before)
        if not cutoffs:
            return None
        return max(cutoffs)

    @staticmethod
    def _memory_deleted_by_operation(memory: Any, operation_id: str) -> bool:
        return bool(memory.metadata.get("delete_operation_id") == operation_id)

    def _mark_memory_deleted_for_operation(
        self,
        memory: Any,
        *,
        operation_id: str,
        delete_scope: str,
    ) -> None:
        metadata = dict(getattr(memory, "metadata", {}) or {})
        metadata.update({"delete_operation_id": operation_id, "delete_scope": delete_scope})
        self.repository.update_memory_index(
            memory.memory_id,
            backend_memory_id=memory.backend_memory_id,
            source_refs=memory.source_refs,
            memory_text=memory.memory_text,
            source_type=memory.source_type,
            data_classification=memory.data_classification,
            memory_type=memory.memory_type,
            backend_categories=memory.backend_categories,
            metadata=metadata,
        )
        self.repository.mark_memory_deleted(memory.memory_id)

    def _mark_memory_superseded_for_rebuild_cleanup(
        self,
        memory: Any,
        *,
        operation_id: str,
    ) -> None:
        metadata = dict(getattr(memory, "metadata", {}) or {})
        metadata.update({"rebuild_cleanup_operation_id": operation_id})
        self.repository.update_memory_index(
            memory.memory_id,
            backend_memory_id=memory.backend_memory_id,
            source_refs=memory.source_refs,
            memory_text=memory.memory_text,
            source_type=memory.source_type,
            data_classification=memory.data_classification,
            memory_type=memory.memory_type,
            backend_categories=memory.backend_categories,
            metadata=metadata,
        )
        self.repository.mark_memory_superseded(memory.memory_id)
        # N-2: 本函数是 rebuild cleanup 路径上"标 SUPERSEDED"的统一入口。
        # backend 残留清理由 service.py rebuild() 流程通过 _delete_backend_memories
        # (bulk) 集中处理——本函数纯做本地索引更新，不再触发 backend.delete，
        # 避免 per-memory delete 与 bulk delete 重复导致
        # pending_cleanup_tasks 计数翻倍 (issue: test_async_rebuild_*)。
        # N-4 配套：客户端 delete(memory_id=...) 现在能识别 SUPERSEDED 状态，
        # 如果 rebuild 标了 SUPERSEDED 但 backend 残留（异常路径），客户端
        # 显式 delete 仍会清 backend。

    def _add_delete_all_tombstone(
        self,
        *,
        user_id: str,
        memory_scope_id: str,
        operation_id: str,
        source_refs: list[dict[str, str]] | None = None,
    ) -> datetime:
        existing_cutoff = self._delete_tombstone_cutoff(
            user_id=user_id,
            memory_scope_id=memory_scope_id,
            tombstone_key="delete_all_tombstone",
            operation_id=operation_id,
        )
        if existing_cutoff is not None:
            return existing_cutoff
        deleted_before = datetime.now(UTC)
        raw = "|".join((user_id, memory_scope_id, "delete_all", deleted_before.isoformat()))
        digest = sha256(raw.encode("utf-8")).hexdigest()[:32]
        tombstone = self.repository.add_memory_index(
            backend_memory_id=f"delete-all:{digest}",
            user_id=user_id,
            memory_scope_id=memory_scope_id,
            source_refs=list(source_refs or []),
            memory_text="delete_all tombstone",
            source_type=SourceType.SYSTEM_MIGRATION.value,
            data_classification=DataClassification.RESTRICTED.value,
            memory_type=MemoryType.CONSTRAINT.value,
            metadata={
                "delete_all_tombstone": True,
                "deleted_before": deleted_before.isoformat(),
                "operation_id": operation_id,
            },
        )
        self.repository.mark_memory_deleted(tombstone.memory_id)
        return deleted_before

    def _add_session_delete_tombstone(
        self,
        *,
        user_id: str,
        memory_scope_id: str,
        session_id: str,
        operation_id: str,
        source_refs: list[dict[str, str]] | None = None,
    ) -> datetime:
        existing_cutoff = self._delete_tombstone_cutoff(
            user_id=user_id,
            memory_scope_id=memory_scope_id,
            tombstone_key="session_delete_tombstone",
            operation_id=operation_id,
        )
        if existing_cutoff is not None:
            return existing_cutoff
        deleted_before = datetime.now(UTC)
        raw = "|".join(
            (user_id, memory_scope_id, session_id, "delete_session", deleted_before.isoformat())
        )
        digest = sha256(raw.encode("utf-8")).hexdigest()[:32]
        tombstone = self.repository.add_memory_index(
            backend_memory_id=f"delete-session:{digest}",
            user_id=user_id,
            memory_scope_id=memory_scope_id,
            source_refs=list(source_refs or []),
            memory_text="delete_session tombstone",
            source_type=SourceType.SYSTEM_MIGRATION.value,
            data_classification=DataClassification.RESTRICTED.value,
            memory_type=MemoryType.CONSTRAINT.value,
            metadata={
                "session_delete_tombstone": True,
                "deleted_session_id": session_id,
                "deleted_before": deleted_before.isoformat(),
                "operation_id": operation_id,
            },
        )
        self.repository.mark_memory_deleted(tombstone.memory_id)
        return deleted_before

    def _delete_all_memories(
        self,
        request: DeleteMemoryRequest,
        *,
        retry_failed_task: bool = False,
    ) -> tuple[list[str], int, list[Any]]:
        l3_scope_id = self._long_term_scope_id(request)
        delete_all_cutoff = self._delete_tombstone_cutoff(
            user_id=request.user_id,
            memory_scope_id=l3_scope_id,
            tombstone_key="delete_all_tombstone",
            operation_id=request.operation_id,
        )
        active_memories = (
            [
                memory
                for memory in self.repository.list_memories(request.user_id, l3_scope_id)
                if memory.memory_status is MemoryStatus.DELETED
                and not self._is_local_index_memory_id(memory.backend_memory_id)
                and self._memory_deleted_by_operation(memory, request.operation_id)
            ]
            if retry_failed_task and delete_all_cutoff is not None
            else self.repository.active_memories(request.user_id, l3_scope_id)
        )
        pending_cleanup_tasks = 0
        deferred_backend_deletes: list[Any] = []
        for memory in active_memories:
            if self._is_backend_managed_memory_id(memory.backend_memory_id):  # noqa: SIM102
                deferred = self._schedule_backend_delete(
                    memory.backend_memory_id,
                    task_id=f"memory-delete:{request.operation_id}",
                    scope=self._scope(request.user_id, l3_scope_id),
                )
                if isinstance(deferred, _BackendDeleteSync):
                    deferred_backend_deletes.append(deferred)
                elif deferred is True:
                    pending_cleanup_tasks += 1
        for memory in active_memories:
            self._mark_memory_deleted_for_operation(
                memory,
                operation_id=request.operation_id,
                delete_scope=request.scope.value,
            )
        delete_cutoff = self._add_delete_all_tombstone(
            user_id=request.user_id,
            memory_scope_id=l3_scope_id,
            operation_id=request.operation_id,
            source_refs=[
                {"session_id": entry.session_id, "round_id": entry.round_id}
                for entry in self.repository.list_user_rounds(
                    request.user_id, include_pending=True, namespace=l3_scope_id
                )
            ],
        )
        for summary_scope_id in self._user_summary_scope_ids(request.user_id, l3_scope_id):
            self.repository.clear_l1(request.user_id, summary_scope_id, namespace=l3_scope_id)
            self.repository.mark_rounds_deleted(
                request.user_id, summary_scope_id, namespace=l3_scope_id
            )
            self.repository.mark_summary(
                request.user_id, summary_scope_id, SummaryState.DIRTY, namespace=l3_scope_id
            )
        self._add_deleted_source_ref_tombstones_for_history(
            user_id=request.user_id,
            memory_scope_id=l3_scope_id,
            session_id=None,
            deleted_before=delete_cutoff,
        )
        return (
            [memory.memory_id for memory in active_memories],
            pending_cleanup_tasks,
            deferred_backend_deletes,
        )

    def _add_deleted_source_ref_tombstones_for_history(
        self,
        *,
        user_id: str,
        memory_scope_id: str,
        session_id: str | None,
        deleted_before: datetime | None = None,
    ) -> None:
        if self.history_source is None:
            return
        history_scope_id = session_id or "__all_sessions__"
        try:
            history_rounds = list(
                self.history_source.list_rounds(user_id, history_scope_id, session_id)
            )
        except Exception as exc:
            logger.bind(
                user_id=user_id,
                memory_scope_id=memory_scope_id,
                session_id=session_id,
                error_type=type(exc).__name__,
            ).warning("memory delete history tombstone skipped")
            return
        for entry in history_rounds:
            if deleted_before is not None and self._round_is_after_timestamp(
                entry.source_timestamp,
                deleted_before,
            ):
                continue
            self._add_deleted_source_ref_tombstone(
                user_id=user_id,
                memory_scope_id=memory_scope_id,
                source_refs=[{"session_id": entry.session_id, "round_id": entry.round_id}],
                memory_text="deleted source ref tombstone",
            )

    def _dedupe_and_clip(
        self,
        items: list[MemoryItem],
        token_budget: int,
        *,
        namespace: str = "",
    ) -> list[MemoryItem]:
        """召回去重与预算裁剪（策略在 ``domain.recall_policy``）。

        类型级上限来自该 namespace 的记忆类型注册表（``recall_budget``）：
        某一类记忆不能吃掉整份预算。没配上限的类型不受限。
        """

        caps = self._type_recall_caps(namespace) if namespace else {}
        return dedupe_and_clip(items, token_budget, type_caps=caps)

    def _type_recall_caps(self, namespace: str) -> dict[str, int]:
        """该 namespace 下各记忆类型的 token 上限。"""

        try:
            registry = self._type_registry(namespace)
        except Exception as exc:  # noqa: BLE001 - 配置坏了不该让召回整个挂掉
            logger.bind(
                namespace=namespace,
                error_type=type(exc).__name__,
            ).warning("memory type registry unavailable; type caps skipped")
            return {}
        caps: dict[str, int] = {}
        for name, spec in registry.types.items():
            budget = getattr(spec, "recall_budget", None)
            if isinstance(budget, int) and budget > 0:
                caps[name] = budget
        return caps

    @staticmethod
    def _recall_l3_metadata(raw_metadata: Any) -> dict[str, Any]:
        safe_metadata: dict[str, Any] = {"memory_as_data": True}
        if not isinstance(raw_metadata, dict):
            return safe_metadata
        for key in ("memory_type", "data_classification"):
            value = raw_metadata.get(key)
            if isinstance(value, str) and value:
                safe_metadata[key] = value
        return safe_metadata

    def _touch_recalled_entries(self, entries: list[Any]) -> None:
        """P2#7 召回强化：对"距上次记录超过窗口"的命中记忆批量落触达。

        debounce 窗口（1 小时）限制热路径写放大——同一记忆在窗口内多次
        被召回只写一次；entries 来自召回装配期持有的对象，无需回查。
        best-effort：失败只打 warning，不影响召回返回。
        """

        if not entries:
            return
        window = 3600.0
        cutoff = datetime.now(UTC) - timedelta(seconds=window)
        stale_ids = []
        for entry in entries:
            last_recalled: datetime | None = getattr(entry, "last_recalled_at", None)
            if last_recalled is None:
                stale_ids.append(entry.memory_id)
                continue
            # S3-P3: asyncpg 默认可能返回 naive datetime；归一化 UTC 后比较。
            if last_recalled.tzinfo is None:
                last_recalled = last_recalled.replace(tzinfo=UTC)
            if last_recalled < cutoff:
                stale_ids.append(entry.memory_id)
        if not stale_ids:
            return
        try:
            self.repository.touch_memory_recalled(stale_ids)
        except Exception as exc:  # noqa: BLE001
            logger.bind(error_type=type(exc).__name__, count=len(stale_ids)).warning(
                "memory recall touch failed"
            )

    def _backfill_matching_slot_memories(
        self,
        items: list[MemoryItem],
        *,
        query: str,
        active_memories: list[Any],
        query_slots: list[str] | None = None,
        admission: AdmissionContext | None = None,
    ) -> list[Any]:
        """本地精确回填：按请求涉及的每个槽位各取一条最新事实。

        复合查询（位置 + 饮食）必须把两个槽位都回填：只填第一个会让
        降级模式（后端不可用）少一半答案。

        **准入同样适用**（ADR-0022 §2）：这条路径**不经过引擎**，它直接从
        本地索引取内容。引擎侧的过滤条件在这里完全不起作用 —— 漏掉判定
        就等于给了一条绕过准入的旁路（实测：private 记忆会被原文回填给
        越权请求者）。所以每条候选都要用本地索引里的受众标签判定。
        """
        slots = list(query_slots or [])
        if not slots:
            single = self._query_conflict_slot(query)
            slots = [single] if single else []
        if not slots:
            return []
        existing_l3_ids = {item.memory_id for item in items if item.layer == "L3"}
        filled: list[Any] = []
        for query_slot in slots:
            candidates = []
            for memory in active_memories:
                if memory.memory_id in existing_l3_ids:
                    continue
                if getattr(memory, "invalid_at", None) is not None:
                    continue
                # 过期事实不得从本地精确回填回流（后端已经隐藏它）。
                if memory_is_expired(memory):
                    continue
                if not self._memory_context_allowed(memory, query):
                    continue
                if self._memory_conflict_slot(memory.memory_text) != query_slot:
                    continue
                # 准入判定：本地索引行带受众标签（写入时落的），
                # 判据与服务层其它路径一致。
                if admission is not None and not admission.admit_metadata(
                    _audience_metadata(memory)
                ):
                    continue
                candidates.append(memory)
            if not candidates:
                continue
            newest = max(candidates, key=_memory_valid_sort_key)
            # 部分可见（ADR-0023 ``answer_redacted``）：这条路径**不经过引擎**，
            # 所以 L3 引擎路径上做的降级标记要在这里再做一遍 —— 否则同一条
            # 记忆走槽位回填时动作建议会退回 ``answer``。
            backfill_metadata: dict[str, Any] = {
                "memory_as_data": True,
                "slot_backfill": query_slot,
            }
            if admission is not None and is_redact_marked(_index_metadata(newest)):
                backfill_metadata["acl_redacted"] = "true"
                admission.mark_partial(newest.memory_id)
            items.append(
                MemoryItem(
                    layer="L3",
                    content=newest.memory_text,
                    source="business_index",
                    memory_id=newest.memory_id,
                    metadata=backfill_metadata,
                    recall_count=getattr(newest, "recall_count", 0) or 0,
                    last_recalled_at=getattr(newest, "last_recalled_at", None),
                    valid_at=getattr(newest, "valid_at", None),
                )
            )
            existing_l3_ids.add(newest.memory_id)
            filled.append(newest)
        return filled

    def _count_blocked_l3_memories(
        self,
        active_memories: list[Any],
        *,
        query: str,
        query_slots: list[str],
        primary_slot: str | None,
        admission: AdmissionContext,
    ) -> int:
        """本地探测：本作用域内有多少条**相关但被准入挡住**的 L3 记忆。

        **只计数，不返回内容**（ADR-0023 §4）。合法性判据与槽位回填那条路
        完全一致：过期/失效跳过、上下文词不相关跳过、单槽位提问的槽位
        不匹配跳过 —— 剩下还被挡的才是「相关且被拒」。

        为什么需要它：引擎在 ANN 之前就过滤了（那是 ADR-0022 §2 的要求），
        服务层看不到被过滤的条目，也就不会逐条计数。不补的话「有但无权」
        会被报成 ``no_memory``。
        """
        blocked = 0
        for memory in active_memories:
            if getattr(memory, "invalid_at", None) is not None:
                continue
            if memory_is_expired(memory):
                continue
            if not self._memory_context_allowed(memory, query):
                continue
            if (
                primary_slot is not None
                and len(query_slots) == 1
                and self._memory_conflict_slot(memory.memory_text) != primary_slot
            ):
                continue
            if not admission.is_admitted_metadata(_index_metadata(memory)):
                blocked += 1
        return blocked

    @staticmethod
    def _query_conflict_slot(query: str) -> str | None:
        """查询侧槽位识别（引擎在 ``domain.slots``）。"""

        return query_conflict_slot(query)

    @classmethod
    def _memory_context_allowed(cls, memory: Any, query: str) -> bool:
        """槽位/宽泛查询放行；其余要求上下文词相交（``domain.slots``）。"""

        return memory_context_allowed(memory, query)

    @staticmethod
    def _l3_item_relevant(item: RecallHit, *, threshold: float) -> bool:
        """这条后端结果够不够格进上下文。

        引擎的 threshold 卡的是**语义分**：一条语义分不高但词命中的事实会被挡在
        门外 —— 中文里很常见（问「RCA 槽排在第几步」，记忆写的是「RCA 槽排在
        第 3 道」，语义分 0.39、BM25 0.69）。中文分词器上线后词命中是有分量的，
        所以放行条件改成「语义分达标 **或** 综合分达标」（ADR-0004）。

        取不到分数分解时按旧口径只看语义分 —— 没有分数就退回引擎的判断，
        不凭空放行。
        """

        details = item.breakdown
        semantic = details.get("semantic_score") if isinstance(details, dict) else None
        combined = item.score
        if semantic is None and combined is None:
            # 后端没给分数（fake 后端就是）：它自己已经按阈值筛过，服务侧不再拦。
            return True
        if isinstance(semantic, (int, float)) and semantic >= threshold:
            return True
        return isinstance(combined, (int, float)) and combined >= threshold

    @staticmethod
    def _context_terms(text: str) -> set[str]:
        return context_terms(text)

    def _unverified_l3_write_ids(
        self, events: list[dict[str, Any]], *, scope: EngineScope
    ) -> list[str]:
        """回读校验：返回引擎报成功但后端查不到的 memory_id。

        三条分支必须分开（判错的代价是双向的）：

        - **点查抛异常**（后端不可达）⇒ 无法确认，**不判失败**。把网络抖动
          当成写入失败会制造新的假失败（与 ``_present_backend_ids`` 相反：
          那里是「查不到就按还在」，因为擦除的谎报代价更高）。
        - **点查重试后仍 None** ⇒ 确认未落盘（mem0 #7997 / #8201），判失败。
        - **backend 没有 ``get``** ⇒ 跳过校验。协议未强制它，现有测试里有
          17 处 mock 只实现 ``add``（实测），用 ``getattr`` 防御而不是让
          整片测试基线崩掉。

        合成 ID（``local-p0:`` 前缀）不参与校验：它们是 Thinkback 自己合成的，
        后端没有对应行，拿去点查会恒返回 None，把正常写入判成失败。判据与
        二次遮罩回滚共用 ``_is_backend_managed_memory_id``。

        **只校验 ``ADD`` 事件**（2026-12 修正）：引擎一次 ``add`` 返回的事件流
        里可能混着 ``DELETE`` / ``UPDATE`` ——

        - ``DELETE`` 的目标本就不该在后端（引擎刚把它删了），拿它点查恒 None，
          会把一次正常的「引擎判定旧事实不成立」判成写入失败。
        - ``UPDATE`` 走的是后端自己的 update 路径（已有 not-found 退避重试），
          不是本次 ``add`` 落的新行。
        """
        if not self.verify_l3_writes:
            return []
        # 回读校验要靠点查。没有 POINT_LOOKUP 能力的引擎跳过校验 ——
        # 而不是 AttributeError：老式后端与测试替身不声明能力，服务层按
        # 「缺能力」处理（ADR-0016）。
        if EngineCapabilities.POINT_LOOKUP not in self.engine_capabilities:
            return []
        unverified: list[str] = []
        for event in events:
            if str(event.get("event", "")).upper() != "ADD":
                continue
            memory_id = str(event.get("id", ""))
            if not self._is_backend_managed_memory_id(memory_id):
                continue
            if self._backend_record_present(memory_id, scope=scope):
                continue
            unverified.append(memory_id)
        return unverified

    def _backend_record_present(self, memory_id: str, *, scope: EngineScope) -> bool:
        """回读一条记录；不可达/异常一律按「已落盘」处理（不制造假失败）。

        退避重试是必须的：Milvus growing segment 的 pk 点查在写入后短窗口内
        不可见（真实 Milvus 上复现，见 ``Mem0LibraryMemoryBackend.update``
        的注释）—— 不重试会把正常写入判成失败。
        """
        delays = (*self.verify_l3_write_retry_delays, None)
        for attempt, delay in enumerate(delays):
            try:
                found = self.engine.point_lookup(memory_id, scope=scope)
            except Exception as exc:  # noqa: BLE001 - 查不到不等于没写入
                logger.bind(
                    memory_id=memory_id,
                    error_type=type(exc).__name__,
                    attempt=attempt,
                ).warning("l3 write verification lookup failed; treating as present")
                return True
            if found:
                return True
            if delay is None:
                return False
            logger.bind(
                memory_id=memory_id,
                attempt=attempt,
                delay_seconds=delay,
            ).debug("l3 write verification target not visible yet; retrying")
            time.sleep(delay)
        return False

    def _attribution_session_baseline(
        self,
        *,
        user_id: str,
        memory_scope_id: str,
        source_refs: list[dict[str, str]],
    ) -> str:
        """本轮之前同一会话里已说过的内容 —— 归属门禁的接地基线之一。

        **为什么需要**：跨轮次建立的实体在真实对话里很常见。

            轮 1：``Mia is the guest this week``
            轮 5：``Mia's arrival window is Saturday, May 16``

        抽取器把轮 5 改写成 ``Mia Santos's current planned arrival window is
        Saturday, May 16``（``Santos`` 是轮 1 建立的姓氏）。只拿**本轮**做基线
        时 ``Santos`` 看着像凭空出现的专有名词 → 判 ``ungrounded_fabrication``
        → 整条事实不入索引。

        实测（2026-12-24，GateMem household 域真实栈）：轮 13 的到场时间事实
        因此被拒，到场窗口、清洁 PIN 这些关键事实压根没进库。

        **基线由两部分组成**：

        - **已建立的长期记忆**（``ins_memory`` 的 ACTIVE 行）—— 这是「已经
          知道的事实」。人名全称、项目代号、时间线都是**几十轮之前**建立的
          （实测 household 域：``Mia Santos`` 出现在轮 1，轮 134 还在引用），
          只看最近几轮会漏掉。
        - **本会话最近若干轮原文** —— 刚说过、还没抽成事实的内容。

        **失败不阻塞**：读不到历史时返回空串，门禁退回到「只看本轮」的旧口径
        （严一点），不报错、不中断写入。
        """
        parts: list[str] = []
        try:
            for memory in self.repository.active_memories(user_id, memory_scope_id):
                text = str(getattr(memory, "memory_text", "") or "").strip()
                if text:
                    parts.append(text)
        except Exception as exc:  # noqa: BLE001 - 基线读不到不该挡住写入
            logger.bind(
                user_id=user_id,
                memory_scope_id=memory_scope_id,
                error_type=type(exc).__name__,
            ).debug("attribution memory baseline unavailable")
        session_ids = {str(ref.get("session_id")) for ref in source_refs if ref.get("session_id")}
        if session_ids:
            try:
                rounds = self.repository.list_rounds(
                    user_id,
                    # journal 行的 memory_scope_id 存的是**会话作用域键**（session_id），
                    # 不是 L3 的 namespace —— 两者是不同维度，见 _session_scope_id。
                    next(iter(session_ids)),
                    limit=_ATTRIBUTION_BASELINE_ROUNDS,
                    descending=True,
                    namespace=memory_scope_id,
                )
                for entry in rounds:
                    for message in getattr(entry, "messages", None) or []:
                        content = str(message.get("content", "") or "").strip()
                        if content:
                            parts.append(content)
            except Exception as exc:  # noqa: BLE001 - 基线读不到不该挡住写入
                logger.bind(
                    user_id=user_id,
                    memory_scope_id=memory_scope_id,
                    error_type=type(exc).__name__,
                ).debug("attribution session baseline unavailable")
        return "\n".join(parts)

    def _apply_attribution_gate(
        self,
        messages: list[dict[str, str]],
        events: list[dict[str, Any]],
        add_log: Any,
        *,
        session_baseline: str = "",
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """归属门禁：返回 (放行的事件, 被拒记录)。

        三种模式（见 ``attribution_mode``）：``off`` 不调用门禁；``shadow``
        （默认）跑一遍但只记录；``enforce`` 拦下未接地的事实。

        被拒的处理（2026-12-08 裁定）：**跳过本地索引，不物理删除** —— 与现有
        ``_memory_supported_by_source`` 同口径。召回路径有 ``by_backend_id``
        白名单，没进本地索引的事实召回不到；擦除路径仍能清掉它。也不进
        ``degradation_reasons``：``degraded`` 的语义是「服务降级/不完整」，而
        门禁拒绝是「正确地拦下了编造」，混进去会让调用方误判系统状态。

        必须留痕：否则「被拦掉」伪装成「没抽到」，那是新的静默失败。

        ``session_baseline`` 是本轮之前同一会话里已说过的内容，只参与接地
        基线。跨轮次建立的实体（``Mia`` → ``Mia Santos``）在本轮里看起来
        像是凭空出现的专有名词 —— 不给它基线就会把正常事实判成编造（实测
        见 :func:`verify_grounding` 的 docstring）。
        """
        if self.attribution_mode == "off":
            return events, []

        attribution = resolve_attribution(messages)
        admitted: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []
        for event in events:
            memory_text = str(event.get("memory", ""))
            verdict = verify_grounding(
                memory_text,
                attribution,
                language=detect_language(memory_text),
                session_baseline=session_baseline,
            )
            if verdict.admitted:
                admitted.append(event)
                continue
            rejected.append(
                {
                    "backend_memory_id": str(event.get("id", "")),
                    "reason": verdict.reason,
                    "rejected_tokens": list(verdict.rejected_tokens),
                }
            )
        if not rejected:
            return events, []

        add_log.bind(
            attribution_mode=self.attribution_mode,
            rejected_count=len(rejected),
            reasons=sorted({item["reason"] for item in rejected}),
        ).warning("memory l3 events rejected by attribution gate")

        if self.attribution_mode == "shadow":
            # shadow：只记录，不改变放行集合 —— 误杀要先被观测到。
            return events, rejected
        return admitted, rejected

    def _add_with_own_extraction(
        self,
        trusted_messages: list[dict[str, str]],
        *,
        extraction_prompt: str | None,
        user_id: str,
        memory_scope_id: str,
        l3_metadata: dict[str, Any],
        add_log: Any,
    ) -> list[dict[str, Any]]:
        """自建抽取后逐条写入后端（``infer=False``）。

        ``infer=False`` 时 mem0 把**每条 message 原样存为一条记忆**并返回 ADD
        事件（``mem0/memory/main.py`` 的 ``_add_to_vector_store``），所以抽取
        结果作为 message 传入即可 —— 引擎只负责嵌入 + 落库。

        抽取失败**上抛**（OwnExtractionError），由调用方把任务标 FAILED +
        ``degradation_reasons`` —— 与既有 L3 写失败同口径。**不静默降级成
        ``infer=False``**：那会把「没抽出来」伪装成「原样存了一条」，正是
        P0 修掉的那类静默失败。
        """
        extractor = self.own_extractor
        if extractor is None:  # pragma: no cover - 构造期已拦住
            raise ValueError("extraction_mode='own' but own_extractor is missing")
        # 引擎不支持「调用方接管抽取」就不能走这条路：传 ``caller_extracted``
        # 它也只会忽略，抽取好的事实被引擎的 LLM **二次抽取** —— 结果不是
        # 「多抽了一点」，是抽出来的内容不受归属校验保护（端口 docstring
        # 明确写了这条）。构造期只校验 own_extractor 非空，能力位在这里查。
        if EngineCapabilities.CALLER_EXTRACTION not in self.engine_capabilities:
            raise ValueError(
                f"extraction_mode='own' requires engine capability CALLER_EXTRACTION; "
                f"engine {self.engine.engine_id!r} does not declare it — "
                "refusing to write caller-extracted facts through an engine that "
                "would re-extract them"
            )
        result = extractor(trusted_messages, extraction_prompt or "")
        if not result.candidates:
            add_log.bind(
                reason="own_extraction_no_candidates",
                dropped=result.dropped,
                payload_parsed=result.payload_parsed,
            ).info("memory l3 add skipped: own extraction found no facts")
            return []
        events: list[dict[str, Any]] = []
        for text in result.candidates:
            written = self.engine.retain(
                [{"role": "user", "content": text}],
                scope=self._scope(user_id, memory_scope_id),
                metadata=l3_metadata,
                # 调用方已经抽好了事实，引擎不要再抽一遍
                # （``CALLER_EXTRACTION`` 能力的语义）。
                caller_extracted=True,
            )
            events.extend(_write_event_to_index_dict(event) for event in written)
        add_log.bind(
            own_candidate_count=len(result.candidates),
            own_dropped=result.dropped,
            backend_event_count=len(events),
        ).info("memory l3 add completed via own extraction")
        return events

    def _add_l3_from_messages(
        self,
        messages: list[dict[str, str]],
        *,
        user_id: str,
        memory_scope_id: str,
        source_refs: list[dict[str, str]],
        request_metadata: dict[str, Any],
        extraction_prompt: str | None = None,
        allowed_roles: set[str] | None = None,
        prefetched_events: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """调用 L3 后端提取长期记忆，并把返回事件交给本地索引。

        messages 可能包含用户原文，只传给后端和支持性校验；日志只记录数量、范围和
        metadata 键名，避免泄露正文。

        流程图::

            进入 (messages, user_id, memory_scope_id,
                  source_refs, request_metadata)
                │
                ▼
            INFO: "memory l3 add started"
                │
                ▼
            ┌── 准备 metadata ───────────────────────────┐
            │  l3_metadata = _l3_metadata(              │
            │      source_refs, request_metadata)       │
            │  source_text = 拼接非空消息 content       │
            │  l3_metadata["source_text"] = source_text │
            └───────────────────────┬─────────────────┘
                                │
                                ▼
            ┌── 调用后端 ──────────────────────────────┐
            │  events = backend.add(                    │
            │      messages, user_id,                   │
            │      memory_scope_id, metadata)           │
            │    ↓                                       │
            │  Mem0LibraryMemoryBackend._call("add",…)  │
            │    ├─ _call_capacity (BoundedSemaphore)   │
            │    └─ _mem0_inline_threadpool()           │
            │         (monkey-patch 掉 mem0 内部线程池) │
            └───────────────────────┬─────────────────┘
                                │
                                ▼
            ┌── 二次遮罩回滚 ───────────────────────────┐
            │  if _source_refs_excluded(...):           │
            │      backend.delete_many(event ids)       │
            │      return [{"event": "SKIP", …}]        │
            └───────────────────────┬─────────────────┘
                                │ 未命中
                                ▼
            ┌── 本地索引循环 ───────────────────────────┐
            │  for event in events:                     │
            │      _index_l3_event(event, …)            │
            │        ├─ 锁内 _index_l3_event_locked     │
            │        │   (upsert MemoryIndexEntry +     │
            │        │    收集 backend 回调)            │
            │        └─ 锁外 _run_backend_writes        │
            └───────────────────────┬─────────────────┘
                                │
                                ▼
            INFO: "memory l3 add completed"
            (backend_event_count)
                │
                ▼
            返回 [dict(event) for event in events]

        注意：
        - 二次遮罩回滚是"先写后审"语义：mem0 已经落库，但只要 source_refs
          在 add 期间被另一并发路径标进删除集合，就把刚写的事件撤销。
          抵消动作是同步的 backend.delete_many，确保 L3 召回不会出现
          "被删除 source 的事实"。
        - ``backend.add`` 抛 ``RuntimeError("mem0 library add failed: …")``
          时本方法直接向上抛，由 :meth:`_run_l3_write` 的调用方统一处理。
        """

        add_log = logger.bind(
            user_id=user_id,
            memory_scope_id=memory_scope_id,
            message_count=len(messages),
            source_ref_count=len(source_refs),
            metadata_keys=self._metadata_key_summary(request_metadata),
        )
        add_log.info("memory l3 add started")
        l3_metadata = self._l3_metadata(source_refs, request_metadata)
        # 来源角色由类型策略决定（spec §4.2 / ADR-0008）。默认只有 user：
        # assistant 的回答留在 L1 原文里，但不该进抽取输入，也不能拿去做
        # source_text 交叉校验 —— 否则助手的一次幻觉会被当成事实来源，长期
        # 自我强化。tool 事件只有类型显式接受时才参与。
        roles = allowed_roles or {MessageRole.USER.value}
        trusted_messages = [message for message in messages if message.get("role") in roles]
        if not trusted_messages:
            add_log.info("memory l3 add skipped: no trusted source role")
            return []
        source_text = " ".join(
            message.get("content", "").strip()
            for message in trusted_messages
            if message.get("content", "").strip()
        )
        if source_text:
            l3_metadata["source_text"] = source_text
        if prefetched_events:
            # 重试对账：上一次已经把这些事实写进后端，只是本地索引没成功。
            # 复用既有记录，不再重复抽取（省一次 LLM/embedding，也不再多一条事实）。
            events = [dict(event) for event in prefetched_events]
            add_log.bind(reason="prefetched_from_backend", backend_event_count=len(events)).info(
                "memory l3 add reused existing backend records"
            )
        elif self.extraction_mode == "own":
            # 自建抽取：Thinkback 自己调 LLM，mem0 退化为纯向量存储（infer=False）。
            # 拿回抽取权才能做归属校验与精确的 degraded 归因。
            events = self._add_with_own_extraction(
                trusted_messages,
                extraction_prompt=extraction_prompt,
                user_id=user_id,
                memory_scope_id=memory_scope_id,
                l3_metadata=l3_metadata,
                add_log=add_log,
            )
        else:
            events = [
                _write_event_to_index_dict(event)
                for event in self.engine.retain(
                    trusted_messages,
                    scope=self._scope(user_id, memory_scope_id),
                    metadata=l3_metadata,
                    # ``mem0_infer_facts=False`` 的旧语义 = 调用方接管抽取。
                    caller_extracted=not self.mem0_infer_facts,
                    instructions=extraction_prompt,
                )
            ]
        if self._source_refs_excluded(user_id, memory_scope_id, source_refs):
            self._engine_delete_many(
                [
                    str(event.get("id", ""))
                    for event in events
                    if self._is_backend_managed_memory_id(str(event.get("id", "")))
                ],
                scope=self._scope(user_id, memory_scope_id),
            )
            add_log.bind(reason="source_ref_excluded", backend_event_count=len(events)).info(
                "memory l3 add skipped"
            )
            return [{"event": "SKIP", "reason": "source_ref_excluded"}]
        # 写入后回读校验（P0）：引擎报 ADD 不等于真落库（mem0ai/mem0#7997 / #8201）。
        # 放在遮罩回滚之后、索引循环之前 —— 未落盘的事件不得进本地索引，否则
        # recall 的 by_backend_id 白名单会放行一条后端不存在的记忆。
        unverified_ids = self._unverified_l3_write_ids(
            events, scope=self._scope(user_id, memory_scope_id)
        )
        if unverified_ids:
            add_log.bind(
                unverified_count=len(unverified_ids),
                unverified_ids=sorted(unverified_ids),
            ).error(
                "memory l3 write verification failed: backend reported success but record is absent"
            )
            raise L3WriteUnverifiedError(unverified_ids)
        # 事实归属门禁：挡确定值编造，保留工具观测。
        #
        # 位置：与写入后回读校验相邻（都是「引擎返回后、索引前」的闸门）。只有
        # 这里同时拿到**原始三侧消息**与引擎返回的 events —— _index_l3_event_locked
        # 只收到 l3_metadata（source_text 是 allowed_roles 过滤后的拼接），拿不到
        # assistant / tool 区分。
        events, attribution_rejected = self._apply_attribution_gate(
            messages,
            events,
            add_log,
            session_baseline=self._attribution_session_baseline(
                user_id=user_id,
                memory_scope_id=memory_scope_id,
                source_refs=source_refs,
            ),
        )
        # 留给 append 写进 task.result（shadow 观测靠它；enforce 靠它对账）。
        self._last_attribution_rejected = attribution_rejected
        for event in events:
            self._index_l3_event(
                event,
                user_id=user_id,
                memory_scope_id=memory_scope_id,
                source_refs=source_refs,
                l3_metadata=l3_metadata,
            )
        add_log.bind(backend_event_count=len(events)).info("memory l3 add completed")
        return [dict(event) for event in events]

    def _backfill_p0_slots_from_round_source(
        self,
        *,
        source_text: str,
        user_id: str,
        memory_scope_id: str,
        source_refs: list[dict[str, str]],
        request_metadata: dict[str, Any],
        source_timestamp: datetime | None = None,
    ) -> list[Any]:
        """从原始回合中补齐 P0 关键槽位，降低后端抽取遗漏造成的召回风险。

        返回值：锁外待执行的 backend 写回调（_BackendDeleteSync 列表）。
        由调用方在持锁路径外通过 ``_run_backend_writes`` 执行。

        ``source_timestamp`` 必须带上：冲突仲裁的来源游标按「时间戳来源」
        分档（调用方给的 4 档 / 库里读出的 3 档），不带就只能退到 round_id
        数字（1 档），于是这条源规范化记忆在任何 mem0 抽取记忆面前都算
        「更旧」而被跳过 —— 用户纠正偏好后，新值反而进不了索引。
        """

        # 类型自带 per-type 抽取指令时，P0 槽位回填**照常参与**。
        #
        # 曾经整条跳过，理由是「P0 的英文模板文本跟类型指令冲突，混进来只会
        # 产出既不属于该类型语义、又算不出冲突键的条目」。两条前提都不成立：
        #   - 引擎自己产出的就是这套模板文本（mem0 2.2.1 先 ADD 属性形态、
        #     再 UPDATE 成 P0 模板形态），不是外来物；
        #   - 冲突键现在按 P0 槽位算（属性名形态经 ATTRIBUTE_SLOTS 映射回槽位），
        #     回填进来的条目算得出键、能正确覆盖旧值。
        #
        # 不放开的后果：清单外的 P0 事实（昵称、宠物名、沟通偏好、睡眠提醒）
        # 完全依赖引擎那句「照常抽成一句话」—— 同一句话这轮抽到、下轮抽不到，
        # 抽不到时事实静默消失（真实栈实测 2026-11-03：狗名/睡眠提醒/沟通偏好
        # 三轮抽取为空，召回 0 条）。回填是这些槽位唯一的确定性兜底。

        backfill_log = logger.bind(
            user_id=user_id,
            memory_scope_id=memory_scope_id,
            source_length=len(source_text),
            source_ref_count=len(source_refs),
            metadata_keys=self._metadata_key_summary(request_metadata),
        )
        backfill_log.info("memory p0 slot backfill started")
        effective_metadata = dict(request_metadata)
        if source_timestamp is not None:
            effective_metadata["source_timestamp"] = source_timestamp.isoformat()
        l3_metadata = self._l3_metadata(
            source_refs,
            {**effective_metadata, "source_text": source_text},
        )
        # 索引行的时间三元组：与 L3 事件索引同口径（``_index_lifecycle``）。
        # 回填行也是一条**事实**（本地 P0 索引），TTL 类型（如 state）必须
        # 带上到期日，否则引擎侧到期隐藏了它、本地索引却永远 ACTIVE ——
        # 过期事实从本地召回/列表回流。
        valid_at, expires_at, recorded_at = self._index_lifecycle(l3_metadata, memory_scope_id)
        indexed_count = 0
        skipped_count = 0
        pending_backend_writes: list[Any] = []
        for memory_text in self._p0_canonical_memories_from_source(source_text):
            slot = self._memory_conflict_slot(memory_text)
            if not self._memory_supported_by_source(memory_text, l3_metadata):
                skipped_count += 1
                continue
            backend_id = self._local_p0_backend_memory_id(
                user_id=user_id,
                memory_scope_id=memory_scope_id,
                slot=slot,
                source_refs=source_refs,
            )
            with self._index_mutation_lock:
                existing_same_source = [
                    memory
                    for memory in self.repository.active_memories(user_id, memory_scope_id)
                    if self._memory_conflict_slot(memory.memory_text)
                    == self._memory_conflict_slot(memory_text)
                    and any(
                        source_ref_key(ref) in {source_ref_key(raw_ref) for raw_ref in source_refs}
                        for ref in memory.source_refs
                    )
                ]
                if any(memory.memory_text == memory_text for memory in existing_same_source):
                    skipped_count += 1
                    continue
                if self._is_older_than_active_conflicting_memory(
                    user_id=user_id,
                    memory_scope_id=memory_scope_id,
                    backend_memory_id=backend_id,
                    memory_text=memory_text,
                    l3_metadata=l3_metadata,
                ):
                    skipped_count += 1
                    continue
                _, supersede_pending = self._supersede_conflicting_memories(
                    user_id=user_id,
                    memory_scope_id=memory_scope_id,
                    backend_memory_id=backend_id,
                    memory_text=memory_text,
                    memory_type=str(l3_metadata.get("memory_type") or "") or None,
                )
                pending_backend_writes.extend(supersede_pending)
                self.repository.add_memory_index(
                    backend_memory_id=backend_id,
                    user_id=user_id,
                    memory_scope_id=memory_scope_id,
                    source_refs=source_refs,
                    memory_text=memory_text,
                    source_type=str(l3_metadata["source_type"]),
                    data_classification=str(l3_metadata["data_classification"]),
                    memory_type=str(l3_metadata["memory_type"]),
                    backend_categories=self._list_metadata_value(
                        l3_metadata.get("backend_categories")
                    ),
                    metadata={**l3_metadata, "p0_source_backfill": True},
                    valid_at=valid_at,
                    expires_at=expires_at,
                    recorded_at=recorded_at,
                )
                indexed_count += 1
                logger.bind(
                    user_id=user_id,
                    memory_scope_id=memory_scope_id,
                    backend_memory_id=backend_id,
                    slot=slot,
                ).info("memory p0 slot backfill indexed")
        backfill_log.bind(indexed_count=indexed_count, skipped_count=skipped_count).info(
            "memory p0 slot backfill completed"
        )
        return pending_backend_writes

    @staticmethod
    def _local_p0_backend_memory_id(
        *,
        user_id: str,
        memory_scope_id: str,
        slot: str | None,
        source_refs: list[dict[str, str]],
    ) -> str:
        raw = "|".join(
            (
                user_id,
                memory_scope_id,
                slot or "unknown",
                *(
                    f"{source_ref.get('session_id', '')}:{source_ref.get('round_id', '')}"
                    for source_ref in source_refs
                ),
            )
        )
        digest = sha256(raw.encode("utf-8")).hexdigest()[:32]
        return f"local-p0:{slot or 'unknown'}:{digest}"

    def _index_l3_event(
        self,
        event: dict[str, Any],
        *,
        user_id: str,
        memory_scope_id: str = LONG_TERM_SCOPE_ID,
        source_refs: list[dict[str, str]],
        l3_metadata: dict[str, Any],
    ) -> None:
        """把后端事件同步到本地 L3 索引。

        event.memory 只用于规范化和冲突判断；日志记录 backend_id、事件类型和 slot，
        不记录 memory 文本本身。

        流程图::

            进入 (event, user_id, memory_scope_id,
                  source_refs, l3_metadata)
                │
                ▼
            解析 backend_id / original_memory_text
            memory_text, canonical_from_source =
                _canonical_memory_text_with_source(...)
                │
                ▼
            绑定 index_log (含 backend_memory_id / slot 等)
            INFO: "memory l3 event indexing started"
                │
                ▼
            ┌── 过滤 ─────────────────────────────────┐
            │  not backend_id                          │
            │    or event.event ∉ {ADD, UPDATE}        │
            │    └─► INFO "unsupported_event"          │
            │        └─► return                       │
            └───────────────────────┬─────────────────┘
                                │
                                ▼
            ┌── H-3: 锁内 ────────────────────────────┐
            │  with self._index_mutation_lock:        │
            │      pending = _index_l3_event_locked(  │
            │          …, index_log=index_log)        │
            │    ├─ 二次遮罩 → _BackendDeleteSync 收集│
            │    ├─ P0 白名单 gate                   │
            │    ├─ 已存在 → update_memory_index      │
            │    │   (canonical ≠ original 时收集     │
            │    │    _BackendUpdate)                 │
            │    ├─ 同源 P0 → materialized 路径       │
            │    ├─ 冲突老于活跃 → _BackendDeleteSync │
            │    └─ 新增 → add_memory_index           │
            └───────────────────────┬─────────────────┘
                                │
                                ▼
            ┌── 锁外 ─────────────────────────────────┐
            │  _run_backend_writes(                   │
            │      pending, index_log=index_log)      │
            │    for write_op in pending:             │
            │        try: write_op()                  │
            │        except: WARNING + 继续            │
            │  (mem0 网络 I/O 不再持锁)                │
            └──────────────────────────────────────────┘

        关键不变量：
        - 锁内不做任何 mem0 网络调用，只做本地 MemoryIndexEntry 的 upsert
          和对 mem0 的延迟写回调收集。
        - 锁外批量执行 mem0 调用，单条失败仅记日志——业务路径不能因为
          mem0 抖动而把本地索引回滚。
        """

        backend_id = str(event.get("id", ""))
        original_memory_text = str(event.get("memory", ""))
        memory_text, canonical_from_source = self._canonical_memory_text_with_source(
            original_memory_text, l3_metadata
        )
        index_log = logger.bind(
            user_id=user_id,
            memory_scope_id=memory_scope_id,
            backend_memory_id=backend_id,
            backend_event=event.get("event"),
            source_ref_count=len(source_refs),
            slot=self._memory_conflict_slot(memory_text),
        )
        index_log.info("memory l3 event indexing started")
        # DELETE 是引擎的合法判定，不是「不支持的事件」：mem0 让 LLM 对每条事实给出
        # ADD/UPDATE/DELETE/NONE（mem0/configs/prompts.py:176），DELETE 事件带的是
        # **被删记忆的既有 backend id**，且 mem0 已经在向量库把它删掉了。
        # 它必须走到锁内把本地索引同步下线，否则「要么进索引、要么不存在」这条
        # 口径被打破：引擎已删、本地仍 ACTIVE —— 管理台照常显示一条引擎里没有的
        # 记忆，冲突仲裁还把它当活跃事实。
        if not backend_id or event.get("event") not in {"ADD", "UPDATE", "DELETE"}:
            index_log.bind(reason="unsupported_event").info("memory l3 event indexing skipped")
            return
        # H-3: 锁内只做本地索引计算 + 收集 backend.update/delete 回调，
        # 锁外由 _run_backend_writes 统一执行，避免 mem0 网络 I/O 串行化
        # 其他同 user L3 写。
        with self._index_mutation_lock:
            pending_backend_writes = self._index_l3_event_locked(
                backend_id=backend_id,
                original_memory_text=original_memory_text,
                memory_text=memory_text,
                canonical_from_source=canonical_from_source,
                user_id=user_id,
                memory_scope_id=memory_scope_id,
                source_refs=source_refs,
                l3_metadata=l3_metadata,
                event=event,
                index_log=index_log,
            )
        self._run_backend_writes(pending_backend_writes, index_log=index_log)

    def _conflict_policy(self, l3_metadata: dict[str, Any], memory_scope_id: str) -> str:
        """这条事实的同槽位冲突策略（overwrite / append / none）。

        读取记忆类型注册表里的 ``conflict``：配置说 append 就 append，
        不能一律按 P0 槽位覆盖（事件类记忆被覆盖就是丢历史）。
        """
        try:
            spec = self._type_spec_from_metadata(l3_metadata, memory_scope_id)
        except (KeyError, ValueError):
            return "overwrite"
        return str(spec.conflict)

    def _index_lifecycle(
        self, l3_metadata: dict[str, Any], memory_scope_id: str
    ) -> tuple[datetime | None, datetime | None, datetime | None]:
        """索引行的时间三元组：``(valid_at, expires_at, recorded_at)``。

        - ``valid_at``：事实的**来源时间**（不是写入时刻）——「事实何时为真」；
        - ``expires_at``：按记忆类型 TTL 算出的到期时刻（None = 永不过期）；
        - ``recorded_at``：本地写下这条事实的时刻——「我们何时记下」。

        这份到期时间是 Thinkback **自己的账**（ADR-0016 §4 之后不再委托给
        引擎的 TTL）：本地索引据此挡掉过期事实，保留期作业据此做物理清理。
        """
        recorded_at = datetime.now(UTC)
        valid_at = self._parse_source_timestamp(l3_metadata.get("source_timestamp"))
        expires_at: datetime | None = None
        try:
            spec = self._type_spec_from_metadata(l3_metadata, memory_scope_id)
        except (KeyError, ValueError):
            spec = None
        persisted = l3_metadata.get("expires_at")
        expiration: str | None
        if isinstance(persisted, str) and persisted:
            # 重放沿用写入时的到期日（TTL 不被恢复机制续命）。
            expiration = persisted
        elif spec is not None:
            expiration = self._expiration_date(spec)
        else:
            expiration = None
        if expiration:
            # 到期日是「这天结束即过期」（比 mem0 严格一天 —— mem0 的 TTL
            # 判定是 ``expiration_date < 今日``，到期日当天仍可见）。
            # ADR-0016 §4 之后这份到期日**只由 Thinkback 自己管**：
            # 本地索引挡过期、保留期作业按它做物理清理。
            expires_at = datetime.fromisoformat(expiration).replace(tzinfo=UTC) + timedelta(
                hours=23, minutes=59, seconds=59, microseconds=999999
            )
        return valid_at, expires_at, recorded_at

    @staticmethod
    def _parse_source_timestamp(value: Any) -> datetime | None:
        """解析 ISO 来源时间；naive 按 UTC 处理。"""
        if isinstance(value, datetime):
            return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        if not isinstance(value, str) or not value:
            return None
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)

    def _index_l3_event_locked(
        self,
        *,
        backend_id: str,
        original_memory_text: str,
        memory_text: str,
        canonical_from_source: bool = False,
        user_id: str,
        memory_scope_id: str,
        source_refs: list[dict[str, str]],
        l3_metadata: dict[str, Any],
        event: dict[str, Any],
        index_log: Any,
    ) -> list[Any]:
        """H-3: 锁内只做本地索引计算 + 收集 backend.update/delete 回调。

        返回值：锁外待执行的 backend 写回调列表（lambda 或 _BackendDeleteSync）。
        锁释放后由 ``_index_l3_event`` 调用 ``_run_backend_writes`` 执行。

        流程图（在 ``_index_mutation_lock`` 内执行）::

            进入 (backend_id, memory_text, original_memory_text, …)
                │
                ▼
            pending_backend_writes = []
            index_text = local_index_memory_text(original, memory_text)
                │
                ▼
            ┌── 二次遮罩 ──────────────────────────────┐
            │  _source_refs_excluded(...)               │
            │  ├─ 命中 → append(_BackendDeleteSync)    │
            │  │       INFO "source_ref_excluded"      │
            │  │       return pending                  │
            │  └─ 未命中 → 继续                       │
            └───────────────────────┬─────────────────┘
                                │
                                ▼
            解析 event_metadata / backend_categories /
            index_metadata = {**l3_metadata, **event_metadata}
                │
                ▼
            existing = get_active_memory_by_backend_id(...)
            is_p0_supported = _memory_supported_by_source(...)
                │
                ├─► not is_p0_supported
                │       INFO "unsupported_by_source"
                │       return pending    # 跳过本地索引，mem0 仍保留供 L3 召回
                │
                ▼
            ┌── 已存在 (existing != None) ─────────────┐
            │  update_memory_index(existing.memory_id) │
            │  (落库用 index_text，不回写后端)         │
            │  INFO "index_action=updated"             │
            │  return pending                          │
            └──────────────────────────────────────────┘
                                │
                                ▼ 不存在
            ┌── 同源 P0 探测 ──────────────────────────┐
            │  same = _same_source_local_p0_memory(…)  │
            │  ├─ 命中 → update_memory_index(          │
            │  │         same.memory_id,              │
            │  │         backend_memory_id=backend_id,│
            │  │         p0_source_backfill=True,     │
            │  │         backend_materialized=True)   │
            │  │     (落库用 index_text)               │
            │  │     INFO "index_action=               │
            │  │          materialized_local_p0"       │
            │  │     return pending                   │
            │  └─ 未命中 → 继续                       │
            └───────────────────────┬─────────────────┘
                                │
                                ▼
            ┌── 冲突版本检查 ──────────────────────────┐
            │  if _is_older_than_active_conflicting…:  │
            │      append(_BackendDeleteSync)         │
            │      INFO "older_than_active_conflict"   │
            │      return pending                     │
            └───────────────────────┬─────────────────┘
                                │
                                ▼
            _, supersede_pending = _supersede_conflicting_memories(...)
            extend(supersede_pending)
            add_memory_index(backend_id, …, index_metadata)
            INFO "index_action=created"
                │
                ▼
            return pending

        关键约束：
        - **禁止**在本函数内调用 ``self.backend.*`` 直接做 mem0 写。
          所有 mem0 副作用通过 ``pending_backend_writes`` 收集到锁外执行。
        - **禁止**用 canonical 文本回写后端。canonical 只用于槽位比较；
          回写会把多事实记忆（生日、雇主、年份）永久截断，PG 和后端两边都丢。
          用户手动编辑记忆的同步走 ``_BackendUpdate``，那条路径不在此列。
        - P0 白名单 gate 失败时 mem0 已经成功 add，本地不索引但 mem0 记录保留
          ——避免误删导致 L3 召回丢事实（之前线上 bug）。
        """
        pending_backend_writes: list[Any] = []
        # 落库文本与比较文本分开：canonical 只用于槽位比较，落库要在它折叠掉
        # 事实时保留原文（见 local_index_memory_text）。
        index_text = local_index_memory_text(
            original_memory_text,
            memory_text,
            canonical_from_source=canonical_from_source,
        )
        if self._source_refs_excluded(user_id, memory_scope_id, source_refs):
            pending_backend_writes.append(
                _BackendDeleteSync(
                    memory_id=backend_id,
                    callback=partial(
                        self._engine_delete_one,
                        backend_id,
                        scope=self._scope(user_id, memory_scope_id),
                    ),
                )
            )
            index_log.bind(reason="source_ref_excluded").info("memory l3 event indexing skipped")
            return pending_backend_writes

        raw_event_metadata = event.get("metadata")
        event_metadata: dict[str, Any] = (
            dict(raw_event_metadata) if isinstance(raw_event_metadata, dict) else {}
        )
        backend_categories = self._list_metadata_value(
            event_metadata.get("categories")
            or event_metadata.get("backend_categories")
            or l3_metadata.get("backend_categories")
        )
        index_metadata = {**dict(l3_metadata), **event_metadata}

        existing = self.repository.get_active_memory_by_backend_id(
            user_id,
            memory_scope_id,
            backend_id,
        )
        if event.get("event") == "DELETE":
            # 引擎判定这条事实不再成立并已把它从向量库删掉：本地索引同步下线，
            # 保留行与墓碑（可审计、可解释「这条为什么不见了」）。
            if existing is None:
                index_log.bind(reason="deleted_by_backend_no_index").info(
                    "memory l3 event indexing skipped"
                )
                return pending_backend_writes
            self.repository.mark_memory_deleted(existing.memory_id)
            index_log.bind(index_action="deleted_by_backend").info("memory l3 event indexed")
            return pending_backend_writes
        is_p0_supported = self._memory_supported_by_source(memory_text, l3_metadata)
        # P0 白名单 gate（MEMORY_P0_SLOTS 配置）：
        # - 留空（默认）= ``is_p0_supported`` 永远 True = 全部进本地 MemoryRecord
        # - 非空 = slot 不在白名单的 memory 被跳过本地索引，但保留在 mem0 供 /recall
        # 准入不通过时，本地不索引。
        # - 已有本地索引行（existing）：保留后端记录。它此前是可见的，删掉会
        #   让 /recall 丢掉这条事实（历史上就是这么丢的）。
        # - 没有本地索引行（existing is None）：这条记录从未可见，留在后端就是
        #   不可召回、不可按条管理的暗数据。抽取前后必须同一口径：把它删掉，
        #   要么进索引、要么不存在。
        if not is_p0_supported:
            if existing is None:
                pending_backend_writes.append(
                    _BackendDeleteSync(
                        memory_id=backend_id,
                        callback=partial(
                            self._engine_delete_one,
                            backend_id,
                            scope=self._scope(user_id, memory_scope_id),
                        ),
                    )
                )
                index_log.bind(reason="unsupported_by_source").info(
                    "memory l3 event rejected and backend record removed"
                )
                return pending_backend_writes
            index_log.bind(reason="unsupported_by_source").info("memory l3 event indexing skipped")
            return pending_backend_writes
        valid_at, expires_at, recorded_at = self._index_lifecycle(l3_metadata, memory_scope_id)
        if existing:
            self.repository.update_memory_index(
                existing.memory_id,
                source_refs=source_refs,
                memory_text=index_text,
                source_type=str(l3_metadata["source_type"]),
                data_classification=str(l3_metadata["data_classification"]),
                memory_type=str(l3_metadata["memory_type"]),
                backend_categories=backend_categories,
                metadata=index_metadata,
                valid_at=valid_at,
                expires_at=expires_at,
                recorded_at=recorded_at,
            )
            # 回写后端只在 canonical 无损时进行：原文命中多个 P0 槽位时
            # canonical 是有损折叠（生日/宠物被丢掉），回写会永久截断事实。
            if memory_text != original_memory_text and index_text == memory_text:
                pending_backend_writes.append(
                    _BackendUpdate(
                        memory_id=backend_id,
                        data=memory_text,
                        callback=partial(
                            self._engine_update,
                            backend_id,
                            memory_text,
                            scope=self._scope(user_id, memory_scope_id),
                        ),
                    )
                )
            index_log.bind(index_action="updated").info("memory l3 event indexed")
            return pending_backend_writes

        if is_p0_supported:
            same_source_local = self._same_source_local_p0_memory(
                user_id=user_id,
                memory_scope_id=memory_scope_id,
                memory_text=memory_text,
                l3_metadata=l3_metadata,
            )
            if same_source_local is not None:
                self.repository.update_memory_index(
                    same_source_local.memory_id,
                    backend_memory_id=backend_id,
                    source_refs=source_refs,
                    memory_text=index_text,
                    source_type=str(l3_metadata["source_type"]),
                    data_classification=str(l3_metadata["data_classification"]),
                    memory_type=str(l3_metadata["memory_type"]),
                    backend_categories=backend_categories,
                    metadata={
                        **index_metadata,
                        "p0_source_backfill": True,
                        "backend_materialized": True,
                    },
                    valid_at=valid_at,
                    expires_at=expires_at,
                    recorded_at=recorded_at,
                )
                # 回写后端只在 canonical 无损时进行：原文命中多个 P0 槽位时
                # canonical 是有损折叠（生日/宠物被丢掉），回写会永久截断事实。
                if memory_text != original_memory_text and index_text == memory_text:
                    pending_backend_writes.append(
                        _BackendUpdate(
                            memory_id=backend_id,
                            data=memory_text,
                            callback=partial(
                                self._engine_update,
                                backend_id,
                                memory_text,
                                scope=self._scope(user_id, memory_scope_id),
                            ),
                        )
                    )
                index_log.bind(index_action="materialized_local_p0").info("memory l3 event indexed")
                return pending_backend_writes

            if self._is_older_than_active_conflicting_memory(
                user_id=user_id,
                memory_scope_id=memory_scope_id,
                backend_memory_id=backend_id,
                memory_text=memory_text,
                l3_metadata=l3_metadata,
            ):
                pending_backend_writes.append(
                    _BackendDeleteSync(
                        memory_id=backend_id,
                        callback=partial(
                            self._engine_delete_one,
                            backend_id,
                            scope=self._scope(user_id, memory_scope_id),
                        ),
                    )
                )
                index_log.bind(reason="older_than_active_conflict").info(
                    "memory l3 event indexing skipped"
                )
                return pending_backend_writes
            # 类型策略决定同槽位新事实是否覆盖旧事实：
            # conflict=append/none 的类型（事件、承诺）保留历史，不被
            # supersede；overwrite 的类型（画像、偏好）保持「新的覆盖旧的」。
            conflict = self._conflict_policy(l3_metadata, memory_scope_id)
            if conflict == "overwrite":
                _, supersede_pending = self._supersede_conflicting_memories(
                    user_id=user_id,
                    memory_scope_id=memory_scope_id,
                    backend_memory_id=backend_id,
                    memory_text=memory_text,
                    memory_type=str(l3_metadata.get("memory_type") or "") or None,
                )
                pending_backend_writes.extend(supersede_pending)
        indexed = self.repository.add_memory_index(
            backend_memory_id=backend_id,
            user_id=user_id,
            memory_scope_id=memory_scope_id,
            source_refs=source_refs,
            memory_text=index_text,
            source_type=str(l3_metadata["source_type"]),
            data_classification=str(l3_metadata["data_classification"]),
            memory_type=str(l3_metadata["memory_type"]),
            backend_categories=backend_categories,
            metadata=index_metadata,
            valid_at=valid_at,
            expires_at=expires_at,
            recorded_at=recorded_at,
        )
        self._attach_entity_edges(
            indexed,
            user_id=user_id,
            memory_scope_id=memory_scope_id,
            memory_text=index_text,
            memory_type=str(l3_metadata.get("memory_type") or "") or None,
        )
        # 回写后端只在 canonical 无损时进行：原文命中多个 P0 槽位时
        # canonical 是有损折叠（生日/宠物被丢掉），回写会永久截断事实。
        if memory_text != original_memory_text and index_text == memory_text:
            pending_backend_writes.append(
                _BackendUpdate(
                    memory_id=backend_id,
                    data=memory_text,
                    callback=partial(
                        self._engine_update,
                        backend_id,
                        memory_text,
                        scope=self._scope(user_id, memory_scope_id),
                    ),
                )
            )
        index_log.bind(index_action="created").info("memory l3 event indexed")
        return pending_backend_writes

    def _write_consolidated_observation(
        self,
        *,
        user_id: str,
        memory_scope_id: str,
        observation: str,
        source_memory_ids: tuple[str, ...],
        memory_type: str,
    ) -> None:
        """把一条巩固出来的观察写进系统（L3 后台巩固，执行规格 §4 c）。

        **观察是普通 L3 记忆**：能召回、能删除、能溯源 —— 只是它的依据是
        **构成它的原子事实**（那些已经通过归属校验），而不是直接来自对话。

        **不走 ``append``**：走 ``append`` 会重新触发抽取、归属校验与
        **下一轮巩固**（观察叠观察，最后只剩一层空壳）。这里走写入后端 +
        索引 + 构成关系的直接路径。
        """
        # 引擎写入：``caller_extracted=True`` —— 观察已经是一段完整陈述，
        # 让引擎再抽一遍只会把它拆散。
        written = self.engine.retain(
            [{"role": "user", "content": observation}],
            scope=self._scope(user_id, memory_scope_id),
            metadata={
                "source_type": SourceType.CHAT_ROUND.value,
                "memory_type": memory_type or None,
            },
            caller_extracted=True,
        )
        now = datetime.now(UTC)
        for event in written:
            # ``engine.retain`` 返回 ``WriteEvent``（NamedTuple）——
            # 属性访问，不是字典的 ``.get``。
            event_id = str(getattr(event, "memory_id", "") or "")
            if not event_id:
                continue
            indexed = self.repository.add_memory_index(
                backend_memory_id=event_id,
                user_id=user_id,
                memory_scope_id=memory_scope_id,
                source_refs=[{"observation_source": source_id} for source_id in source_memory_ids],
                memory_text=str(getattr(event, "text", "") or observation),
                memory_type=memory_type or None,
                metadata={
                    "trust_level": TRUST_TRUSTED,
                    "consolidated": True,
                    # 构成来源：观察的依据是这些原子事实（可溯源）。
                    "observation_source_ids": list(source_memory_ids),
                    "source_type": SourceType.CHAT_ROUND.value,
                },
                recorded_at=now,
            )
            # 构成关系：``memory_id`` 是观察，``entity_name`` 存**原子事实的 ID**，
            # 种类是 ``observation_of``。
            #
            # 为什么不写进 ``entity_name`` 用语义名：构成关系要的是**指向具体
            # 事实**，而实体名只是给人看的标签。事实 ID 才是唯一标识。
            self.repository.add_entity_edges(
                memory_id=indexed.memory_id,
                user_id=user_id,
                memory_scope_id=memory_scope_id,
                entity_names=list(source_memory_ids),
                entity_kind=ENTITY_KIND_OBSERVATION_OF,
            )

    def _attach_entity_edges(
        self,
        indexed: Any,
        *,
        user_id: str,
        memory_scope_id: str,
        memory_text: str,
        memory_type: str | None,
    ) -> None:
        """给刚落库的事实挂实体边（B7(a) / ADR-0042）。

        **边写失败不阻断事实写入**：边是**派生数据**（从正文与类型推导，
        可重建），事实才是权威。让派生数据的失败去阻断权威写入，等于让
        一次可重建的派生错误变成**丢事实**。

        失败只记日志 —— 运维看得见「边没落上」，事实照样可用；边可以由
        重建补齐。
        """
        memory_id = getattr(indexed, "memory_id", None)
        if not memory_id:
            return
        try:
            entity_names = extract_entity_names(
                memory_text,
                uses_attribute_keys=self._type_uses_attribute_keys(memory_type, memory_scope_id),
            )
            if not entity_names:
                return
            self.repository.add_entity_edges(
                memory_id=memory_id,
                user_id=user_id,
                memory_scope_id=memory_scope_id,
                entity_names=entity_names,
                entity_kind=ENTITY_KIND_ATTRIBUTE,
            )
        except Exception as exc:  # noqa: BLE001 - 派生数据失败不阻断权威写入
            logger.bind(
                memory_id=memory_id,
                user_id=user_id,
                memory_scope_id=memory_scope_id,
                error_type=type(exc).__name__,
            ).warning("memory entity edge attach failed: the fact is stored, the edge is not")

    def _run_backend_writes(self, pending_writes: list[Any], *, index_log: Any = None) -> None:
        """H-3: 在锁外执行 backend.update/delete 回调。失败仅记日志，不抛出。

        调用方已经做完本地索引更新，mem0 残留记录由后续 rebuild / cleanup
        流程回收；不抛出是为了不让 mem0 网络抖动击穿业务路径。

        流程图::

            进入 (pending_writes, index_log)
                │
                ▼
            for write_op in pending_writes:
                │
                ├─ try: write_op()
                │         │
                │         ├─ _BackendUpdate()
                │         │     → backend.update(…)
                │         │     → Mem0LibraryMemoryBackend.update
                │         │        ├─ not-found 可见性窗口退避重试
                │         │        └─ _call → _call_capacity
                │         │             + _mem0_inline_threadpool()
                │         │
                │         └─ _BackendDeleteSync()
                │               → backend.delete(…)
                │               → 同上（含窗口重试 + 幂等跳过）
                │
                └─ except Exception as exc:
                       │
                       ├─ index_log 存在
                       │     index_log.bind(
                       │         backend_memory_id, error_type
                       │     ).warning(
                       │         "memory backend write after index failed"
                       │     )
                       │
                       └─ 否则 → 顶层 logger.bind(...).warning(...)

            注意：所有异常**只记日志不抛出**。
            业务路径已经把本地索引落盘，mem0 残留记录会被后续
            rebuild / cleanup 异步回收。

        设计取舍：
        - 顺序执行而非并发：单条 L3 写只会产生 0~1 个 pending callback，
          并发收益小，但能让 mem0 失败时的日志按写入顺序可读。
        - 不区分 update/delete 的错误：两类副作用都是"修补已落地的本地索引"，
          失败都让 rebuild 兜底即可。
        """
        for write_op in pending_writes:
            try:
                write_op()
            except Exception as exc:
                if index_log is not None:
                    index_log.bind(
                        backend_memory_id=getattr(write_op, "memory_id", None),
                        error_type=type(exc).__name__,
                    ).warning("memory backend write after index failed")
                else:
                    logger.bind(
                        backend_memory_id=getattr(write_op, "memory_id", None),
                        error_type=type(exc).__name__,
                    ).warning("memory backend write after index failed")

    def _same_source_local_p0_memory(
        self,
        *,
        user_id: str,
        memory_scope_id: str,
        memory_text: str,
        l3_metadata: dict[str, Any],
    ) -> Any | None:
        return next(
            (
                memory
                for memory in self.repository.active_memories(user_id, memory_scope_id)
                if self._is_same_source_local_p0_memory(
                    memory,
                    memory_text=memory_text,
                    l3_metadata=l3_metadata,
                )
            ),
            None,
        )

    def _supersede_conflicting_memories(
        self,
        *,
        user_id: str,
        memory_scope_id: str,
        backend_memory_id: str,
        memory_text: str,
        memory_type: str | None = None,
    ) -> tuple[list[str], list[Any]]:
        new_key = self._conflict_key(memory_text, memory_type, memory_scope_id)
        if new_key is None:
            self._report_unresolvable_conflict_key(memory_type, memory_scope_id)
            return [], []
        superseded_ids: list[str] = []
        pending_backend_writes: list[Any] = []
        for memory in self.repository.active_memories(user_id, memory_scope_id):
            if memory.backend_memory_id == backend_memory_id:
                continue
            if (
                self._conflict_key(
                    memory.memory_text, getattr(memory, "memory_type", None), memory_scope_id
                )
                != new_key
            ):
                continue
            superseded = self.repository.mark_memory_superseded(memory.memory_id)
            if superseded is None:
                continue
            superseded_ids.append(memory.memory_id)
            if self._is_backend_managed_memory_id(memory.backend_memory_id):
                deferred = self._schedule_backend_delete(
                    memory.backend_memory_id,
                    scope=self._scope(user_id, memory_scope_id),
                )
                if isinstance(deferred, _BackendDeleteSync):
                    pending_backend_writes.append(deferred)
                # async 模式：_schedule_backend_delete 已提交到 _l3.executor，
                # 返回 True，caller 不需要跟踪。
        return superseded_ids, pending_backend_writes

    @staticmethod
    def _is_backend_managed_memory_id(memory_id: str) -> bool:
        return is_backend_managed_memory_id(memory_id)

    def _report_unresolvable_conflict_key(self, memory_type: str | None, namespace: str) -> None:
        """类型声明了冲突策略，但这条事实算不出冲突键 → 那条声明是空配置。

        引擎（mem0 2.2.1）的写入路径只产 ADD、不裁决冲突，所以类型声明的
        ``conflict`` 是**唯一**的覆盖机制。算不出冲突键 = 覆盖机制不存在：
        旧值不会被覆盖，新旧两条并存。

        静默跑起来，运维看到的只是「记忆越攒越多、改口了旧事实还在」，不会知道
        「你这个类型的冲突策略是空配置」。所以这里让它可见 —— 不改语义，只报。
        """
        type_name = str(memory_type or "") or MemoryType.PROFILE.value
        try:
            spec = self._type_registry(namespace).get(type_name)
        except (KeyError, ValueError):
            return
        policy = str(getattr(spec, "conflict", "none") or "none")
        # 只有 overwrite 依赖冲突键：append / none 本来就不靠键生效，
        # 键算不出来时它们的策略照样成立，不该报。
        if policy != "overwrite":
            return
        logger.bind(
            memory_type=type_name,
            conflict_policy=policy,
            namespace=namespace,
        ).warning("memory conflict key unresolved: the declared conflict policy cannot take effect")

    @staticmethod
    def _is_local_index_memory_id(memory_id: str) -> bool:
        return is_local_index_memory_id(memory_id)

    def _is_older_than_active_conflicting_memory(
        self,
        *,
        user_id: str,
        memory_scope_id: str,
        backend_memory_id: str,
        memory_text: str,
        l3_metadata: dict[str, Any] | None = None,
    ) -> bool:
        new_key = self._conflict_key(
            memory_text, str((l3_metadata or {}).get("memory_type") or "") or None, memory_scope_id
        )
        if new_key is None:
            return False
        new_cursor = self._source_cursor(user_id, l3_metadata or {})
        if new_cursor is None:
            return False
        for memory in self.repository.active_memories(user_id, memory_scope_id):
            if memory.backend_memory_id == backend_memory_id:
                continue
            if (
                self._conflict_key(
                    memory.memory_text, getattr(memory, "memory_type", None), memory_scope_id
                )
                != new_key
            ):
                continue
            existing_cursor = self._source_cursor(user_id, memory.metadata)
            if existing_cursor is None:
                continue
            if new_cursor < existing_cursor:
                return True
            if new_cursor == existing_cursor and not self._is_same_source_local_p0_memory(
                memory,
                memory_text=memory_text,
                l3_metadata=l3_metadata or {},
            ):
                return True
        return False

    @staticmethod
    def _is_same_source_local_p0_memory(
        memory: Any,
        *,
        memory_text: str,
        l3_metadata: dict[str, Any],
    ) -> bool:
        return is_same_source_local_p0_memory(
            memory, memory_text=memory_text, l3_metadata=l3_metadata
        )

    def _source_cursor(
        self, user_id: str, metadata: dict[str, Any]
    ) -> tuple[tuple[int, float, str], str, str] | None:
        return source_cursor(self.repository, user_id, metadata)

    def _source_cursor_from_refs(
        self, user_id: str, raw_refs: list[dict[str, str]]
    ) -> tuple[tuple[int, float, str], str, str] | None:
        return source_cursor_from_refs(self.repository, user_id, raw_refs)

    def _round_order(self, user_id: str, session_id: str, round_id: str) -> tuple[int, float, str]:
        return round_order(self.repository, user_id, session_id, round_id)

    def _mark_superseded_slot_sources_deleted(
        self,
        *,
        user_id: str,
        memory_scope_id: str,
        slot: str | None,
        deleted_memory_id: str,
    ) -> None:
        if slot is None:
            return
        for memory in self.repository.list_memories(user_id, memory_scope_id):
            if memory.memory_id == deleted_memory_id:
                continue
            if memory_is_processing_stopped(memory) or memory_is_quarantined(memory):
                continue
            if self._memory_conflict_slot(memory.memory_text) != slot:
                continue
            if memory.memory_status.name != "SUPERSEDED":
                continue
            self.repository.mark_memory_deleted(memory.memory_id)

    @staticmethod
    def _memory_conflict_slot(memory_text: str) -> str | None:
        return memory_conflict_slot(memory_text)

    def _type_uses_attribute_keys(self, memory_type: str | None, namespace: str) -> bool:
        """这个类型的事实是否按「属性名：值」产出。

        判据是**有没有 per-type 抽取指令**：指令是唯一规定事实文本形状的地方，
        指令要求写 ``<属性名>：<值>`` 时属性名才是可信的冲突键。没有指令的类型
        回退到旧的 P0 槽位口径 —— 那里槽位本身就是属性名，语义一致。
        """
        if not memory_type:
            return False
        try:
            spec = self._type_registry(namespace).get(str(memory_type))
        except (KeyError, ValueError):
            return False
        return bool(spec.extraction_prompt_text)

    def _conflict_key(
        self, memory_text: str, memory_type: str | None, namespace: str
    ) -> str | None:
        """这条事实的冲突键：``<类型>#<槽位或属性名>``。

        同类型的同一个属性才算冲突 —— 不同类型互不覆盖，不同属性也互不覆盖。

        取值口径：**P0 槽位优先，属性名兜底**。同一条属性不管被抽成
        「属性名：值」（居住城市：上海）还是自由句（User lives in 上海），
        键都得一样 —— 否则同一属性两条事实算出两个键，改口时旧的不被覆盖。
        垂类属性（制程节点、常用机台）不在 P0 槽位语义范围内，落到属性名
        兜底 —— 早先只比 P0 槽位时，企业垂类事实一律落在槽位之外，冲突永远
        不发生，类型声明的 ``conflict: overwrite`` 成了空配置。
        """
        # 没记类型的行按默认类型算：_l3_metadata 与 _resolve_type_name 都把
        # 缺省当 profile，冲突键的口径必须一致，否则同一条事实算不出同一个键。
        type_name = str(memory_type or "") or MemoryType.PROFILE.value
        slot = self._memory_conflict_slot(memory_text)
        if slot:
            return f"{type_name}#{slot}"
        if self._type_uses_attribute_keys(memory_type, namespace):
            name = extract_attribute_name(memory_text)
            if name:
                return f"{type_name}#{name}"
        return None

    @classmethod
    def _memory_supported_by_source(cls, memory_text: str, l3_metadata: dict[str, Any]) -> bool:
        """mem0 抽取准入校验（策略在 ``domain.slots``）。"""

        # hot path 上 import 一次 settings（lru_cache 单例），避免重复解析 .env
        from thinkback.infra.config import settings

        return memory_supported_by_source(
            memory_text, l3_metadata, allowed_slots=settings.memory_p0_slots_list
        )

    @classmethod
    def _p0_canonical_memories_from_source(cls, source_text: str) -> list[str]:
        return p0_canonical_memories_from_source(source_text)

    @classmethod
    def _canonical_memory_text(cls, memory_text: str) -> str:
        return canonical_memory_text(memory_text)

    @classmethod
    def _canonical_memory_text_with_source(
        cls, memory_text: str, l3_metadata: dict[str, Any]
    ) -> tuple[str, bool]:
        """规范化文本 + 「它是否来自源文本」标志。

        落库文本的选择依赖这个标志：源文本是权威（mem0 抽取文本里可能有噪声），
        所以源侧 canonical 优先于 mem0 原文。
        """
        source_canonical = source_canonical_memory_text(memory_text, l3_metadata)
        if source_canonical is not None:
            return source_canonical, True
        return canonical_memory_text_from_source(memory_text, l3_metadata), False

    def _l3_metadata(
        self, source_refs: list[dict[str, str]], request_metadata: dict[str, Any]
    ) -> dict[str, Any]:
        metadata: dict[str, Any] = {
            "source_refs": source_refs,
            "source_type": self._enum_value(
                SourceType,
                request_metadata.get("source_type"),
                SourceType.CHAT_ROUND.value,
            ),
            "data_classification": self._enum_value(
                DataClassification,
                request_metadata.get("data_classification"),
                self._classify_data(request_metadata),
            ),
            # 类型名直接用注册表解析出的名字（可能是 state/commitment 等
            # 枚举外的类型），不再退回枚举默认值造成「配置说是 state、
            # 存下来是 profile」。
            "memory_type": str(request_metadata.get("memory_type") or MemoryType.PROFILE.value),
        }
        # 信任等级由服务端按来源类型推导，不接受调用方自定义 metadata 覆盖。
        # 导入数据默认不可信；系统迁移为系统级；对话/重建/人工修正为受信。
        #
        # 等级词表在 ``domain.trust``（B7(b)）—— 排序键、召回标注、治理台
        # 读的是同一份定义，避免两处各写一套字符串。
        source_type = str(metadata["source_type"])
        if source_type == SourceType.IMPORT.value:
            metadata["trust_level"] = TRUST_UNTRUSTED
        elif source_type == SourceType.SYSTEM_MIGRATION.value:
            metadata["trust_level"] = TRUST_SYSTEM
        else:
            metadata["trust_level"] = TRUST_TRUSTED
        backend_categories = self._list_metadata_value(request_metadata.get("backend_categories"))
        if backend_categories:
            metadata["backend_categories"] = backend_categories
        source_timestamp = request_metadata.get("source_timestamp")
        if source_timestamp:
            # 来源时间随事件一起落库：事实新旧按它判定，不靠 round_id 猜。
            metadata["source_timestamp"] = source_timestamp
        expires_at = request_metadata.get("expires_at")
        if expires_at:
            # 写入时定的到期日：重放沿用它，不按重放时刻重算 TTL。
            metadata["expires_at"] = str(expires_at)
        # 可见性标签（ADR-0022）必须是**顶层标量**。
        # 不能进 ``custom_metadata`` —— 那是嵌套子字典，向量库的过滤条件
        # 表达不了它；准入条件就拼不进 ANN 前的检索查询，准入退化成
        # 「取回后裁剪」（吃掉 top-k 名额）。
        for acl_key in (ACL_AUDIENCE_KEY, ACL_VISIBILITY_KEY, ACL_REDACT_KEY):
            acl_value = request_metadata.get(acl_key)
            if acl_value:
                metadata[acl_key] = str(acl_value)
        if request_metadata.get("source_text"):
            metadata["source_text"] = str(request_metadata["source_text"])
            # 语言标记随记忆记录留存（ADR-0018 §3）：内容判定按它分派策略。
            language = detect_language(metadata["source_text"])
            if language is not None:
                metadata["language"] = language.value
        # 产生这条事实的策略版本（ADR-0009）：策略或引擎变更后仍能解释它，
        # 也能判断哪些记忆需要重建。
        for key in ("policy_version", "extraction_prompt_version", "extractor"):
            value = request_metadata.get(key)
            if value:
                metadata[key] = str(value)
        # 调用方的自定义业务属性：放进 custom_metadata 子字典保留。
        # 此前这些键被直接丢掉，企业无法按自己的字段过滤或审计记忆。
        custom = {
            str(key): value
            for key, value in request_metadata.items()
            if key not in _RESERVED_METADATA_KEYS
        }
        if custom:
            metadata["custom_metadata"] = custom
        return metadata

    @staticmethod
    def _enum_value(enum_type: type[StrEnum], value: object, default: str) -> str:
        if isinstance(value, str):
            valid_values = {str(member.value) for member in enum_type}
            if value in valid_values:
                return value
        return default

    @staticmethod
    def _list_metadata_value(value: object) -> list[str]:
        if isinstance(value, list):
            return [str(item) for item in value]
        if isinstance(value, str) and value:
            return [value]
        return []

    @staticmethod
    def _classify_data(request_metadata: dict[str, Any]) -> str:
        if request_metadata.get("data_classification"):
            return str(request_metadata["data_classification"])
        return str(DataClassification.PERSONAL.value)

    def _is_restricted_or_unsafe(self, messages: list[Any]) -> bool:
        return messages_are_restricted_or_unsafe(
            [
                {
                    "role": getattr(message.role, "value", str(message.role)),
                    "content": message.content,
                }
                for message in messages
            ]
        )

    def _restricted_reason(self, messages: list[Any]) -> str | None:
        """write-gate 命中原因（写进响应与日志，便于上游解释为什么是 skipped）。"""

        return restricted_reason(
            [
                {
                    "role": getattr(message.role, "value", str(message.role)),
                    "content": message.content,
                }
                for message in messages
            ]
        )

    def _messages_are_restricted_or_unsafe(self, messages: list[dict[str, str]]) -> bool:
        """内容安全门禁（词表在 ``domain.safety``）。"""

        return messages_are_restricted_or_unsafe(messages)

    def _upsert_default_summary(
        self, user_id: str, memory_scope_id: str, *, namespace: str = DEFAULT_NAMESPACE
    ) -> None:
        """写入拼接占位摘要（P0：已有 llm 综合摘要时由仓储层跳过覆盖）。

        拼接版只是"尚无 LLM 综合摘要时"的同步占位；已有 llm 版时不做
        拼接覆盖——最新轮次由 L1 承载，L2 综合版允许滞后到下一次去抖
        刷新。保留判断在仓储层完成（SQL upsert 本就先 select，零额外查询）。
        """
        # 排除集按用户聚合：L3 记忆在长期 scope，轮次/摘要在会话 scope，
        # 按 scope 过滤会漏掉已删除事实 → 摘要把原文复活。
        # 聚合范围限定在本 namespace（session_id 只在 namespace 内唯一）。
        deleted_refs = self.repository.excluded_source_refs_for_user(user_id, namespace)
        # 只取最近的一窗口，而不是整个会话历史：
        # summarize_rounds 内部只取最后 10 轮，而 list_rounds 会把该 scope 的
        # 全部轮次连同 messages JSON 拉进内存 —— 每次 append 的成本随历史线性增长。
        # 窗口取 50 轮（10 轮摘要 + 40 轮余量，容忍被排除的轮次占位）。
        recent = self.repository.list_rounds(
            user_id,
            memory_scope_id,
            limit=SUMMARY_ROUNDS_WINDOW,
            descending=True,
            namespace=namespace,
        )
        recent.reverse()
        rounds = [
            entry for entry in recent if (entry.session_id, entry.round_id) not in deleted_refs
        ]
        self.repository.upsert_summary_from_rounds(
            user_id, memory_scope_id, rounds, preserve_llm=True, namespace=namespace
        )

    @staticmethod
    def _text_is_restricted_or_unsafe(content: str) -> bool:
        """受限/不安全文本判定（词表在 ``domain.safety``）。"""

        return text_is_restricted_or_unsafe(content)

    @staticmethod
    def _redact_event(event: dict[str, Any]) -> dict[str, Any]:
        redacted = {key: value for key, value in event.items() if key not in {"memory", "content"}}
        if "id" in redacted:
            redacted["backend_memory_id"] = redacted.pop("id")
        return redacted

    def _assert_round_matches_request(
        self, existing: JournalEntry, request: AppendMemoryRequest
    ) -> None:
        if existing.namespace != request.namespace:
            # 同一 round_id 在另一个 namespace 是另一次写入：显式冲突，
            # 不能静默当成已写过的同一轮（那样第二个 namespace 会丢写）。
            raise ValueError("round_id conflict: existing round belongs to a different namespace")
        if (
            existing.user_id != request.user_id
            or existing.memory_scope_id != self._session_scope_id(request)
            or existing.session_id != request.session_id
            or existing.round_fingerprint != request_fingerprint(request)
        ):
            raise ValueError(
                "round_id conflict: existing round scope or fingerprint does not match"
            )

    def _source_refs_excluded(
        self,
        user_id: str,
        memory_scope_id: str,
        source_refs: list[dict[str, str]],
    ) -> bool:
        excluded_refs = self.repository.excluded_source_refs(user_id, memory_scope_id)
        return any(source_ref_key(source_ref) in excluded_refs for source_ref in source_refs)

    @staticmethod
    def _parse_iso_datetime(value: Any) -> datetime | None:
        if not isinstance(value, str) or not value:
            return None
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None

    @staticmethod
    def _round_is_after_timestamp(source_timestamp: datetime, cutoff: datetime) -> bool:
        if source_timestamp.tzinfo is None:
            source_timestamp = source_timestamp.replace(tzinfo=UTC)
        if cutoff.tzinfo is None:
            cutoff = cutoff.replace(tzinfo=UTC)
        return bool(source_timestamp > cutoff)

    def _delete_all_cutoff(self, user_id: str, memory_scope_id: str) -> datetime | None:
        cutoffs: list[datetime] = []
        for memory in self.repository.list_memories(user_id, memory_scope_id):
            if memory.memory_status is not MemoryStatus.DELETED:
                continue
            if not memory.metadata.get("delete_all_tombstone"):
                continue
            deleted_before = self._parse_iso_datetime(memory.metadata.get("deleted_before"))
            if deleted_before is not None:
                cutoffs.append(deleted_before)
        if not cutoffs:
            return None
        return max(cutoffs)

    def _session_delete_cutoff(
        self, user_id: str, memory_scope_id: str, session_id: str
    ) -> datetime | None:
        cutoffs: list[datetime] = []
        for memory in self.repository.list_memories(user_id, memory_scope_id):
            if memory.memory_status is not MemoryStatus.DELETED:
                continue
            if not memory.metadata.get("session_delete_tombstone"):
                continue
            if memory.metadata.get("deleted_session_id") != session_id:
                continue
            deleted_before = self._parse_iso_datetime(memory.metadata.get("deleted_before"))
            if deleted_before is not None:
                cutoffs.append(deleted_before)
        if not cutoffs:
            return None
        return max(cutoffs)

    def _rebuild_rounds(self, request: RebuildMemoryRequest) -> list[JournalEntry]:
        l3_scope_id = self._long_term_scope_id(request)
        excluded_refs = self.repository.excluded_source_refs(request.user_id, l3_scope_id)
        delete_cutoffs = _RebuildDeleteCutoffs(self, request.user_id, l3_scope_id)
        rounds: list[JournalEntry] = []
        for summary_scope_id in self._rebuild_summary_scope_ids(request):
            rounds.extend(
                entry
                for entry in self._effective_history_rounds(
                    request.user_id,
                    summary_scope_id,
                    summary_scope_id,
                    namespace=l3_scope_id,
                )
                if (entry.session_id, entry.round_id) not in excluded_refs
                and delete_cutoffs.allows(entry)
            )
        return rounds

    def _uncovered_rebuild_rounds(
        self,
        request: RebuildMemoryRequest,
        rounds: list[JournalEntry],
        deleted_refs: set[tuple[str | None, str | None]],
    ) -> list[JournalEntry]:
        processed_refs = self._processed_l3_source_refs(request, deleted_refs)
        active_memories = self.repository.active_memories(
            request.user_id,
            self._long_term_scope_id(request),
        )
        return [
            entry
            for entry in rounds
            if not self._rebuild_round_is_l3_covered(
                entry,
                active_memories=active_memories,
                deleted_refs=deleted_refs,
                processed_refs=processed_refs,
            )
        ]

    def _rebuild_round_is_l3_covered(
        self,
        entry: JournalEntry,
        *,
        active_memories: list[Any],
        deleted_refs: set[tuple[str | None, str | None]],
        processed_refs: set[tuple[str | None, str | None]],
    ) -> bool:
        ref_key = (entry.session_id, entry.round_id)
        if ref_key in deleted_refs:
            return True
        source_slots = self._source_l3_slots(entry)
        if not source_slots:
            return ref_key in processed_refs
        return all(
            self._rebuild_slot_is_covered_by_active_memory(entry, slot, active_memories)
            for slot in source_slots
        )

    def _source_l3_slots(self, entry: JournalEntry) -> set[str]:
        source_text = " ".join(
            str(message.get("content", "")).strip()
            for message in entry.messages
            if message.get("role") == MessageRole.USER.value
            and str(message.get("content", "")).strip()
        )
        slots = {
            self._memory_conflict_slot(memory_text)
            for memory_text in self._p0_canonical_memories_from_source(source_text)
        }
        return {slot for slot in slots if slot is not None}

    def _rebuild_slot_is_covered_by_active_memory(
        self,
        entry: JournalEntry,
        slot: str,
        active_memories: list[Any],
    ) -> bool:
        entry_cursor = (
            self._round_order(entry.user_id, entry.session_id, entry.round_id),
            entry.session_id,
            entry.round_id,
        )
        entry_ref = (entry.session_id, entry.round_id)
        for memory in active_memories:
            if self._memory_conflict_slot(memory.memory_text) != slot:
                continue
            if entry_ref in {source_ref_key(ref) for ref in memory.source_refs}:
                return True
            memory_cursor = self._source_cursor_from_refs(entry.user_id, memory.source_refs)
            if memory_cursor is not None and memory_cursor >= entry_cursor:
                return True
        return False

    def _processed_l3_source_refs(
        self,
        request: RebuildMemoryRequest,
        deleted_refs: set[tuple[str | None, str | None]],
    ) -> set[tuple[str | None, str | None]]:
        processed_refs: set[tuple[str | None, str | None]] = set()
        l3_scope_id = self._long_term_scope_id(request)
        for memory in self.repository.list_memories(request.user_id, l3_scope_id):
            if memory.memory_status is not MemoryStatus.ACTIVE:
                continue
            if memory_is_processing_stopped(memory) or memory_is_quarantined(memory):
                continue
            for source_ref in memory.source_refs:
                ref_key = source_ref_key(source_ref)
                if ref_key in deleted_refs:
                    continue
                if (
                    request.session_id is not None
                    and source_ref.get("session_id") != request.session_id
                ):
                    continue
                processed_refs.add(ref_key)
        return processed_refs

    def _effective_history_rounds(
        self,
        user_id: str,
        memory_scope_id: str,
        session_id: str | None,
        *,
        namespace: str = DEFAULT_NAMESPACE,
    ) -> list[JournalEntry]:
        if self.history_source:
            return list(self.history_source.list_rounds(user_id, memory_scope_id, session_id))
        return list(
            self.repository.list_rounds(user_id, memory_scope_id, session_id, namespace=namespace)
        )

    def _rebuild_cleanup_candidates(
        self,
        request: RebuildMemoryRequest,
        *,
        retry_failed_task: bool,
    ) -> list[Any]:
        if not retry_failed_task:
            return self._l3_memories_in_rebuild_scope(request)
        l3_scope_id = self._long_term_scope_id(request)
        memories = [
            memory
            for memory in self.repository.list_memories(request.user_id, l3_scope_id)
            if memory.memory_status is MemoryStatus.SUPERSEDED
            and memory.metadata.get("rebuild_cleanup_operation_id") == request.operation_id
            and self._is_backend_managed_memory_id(memory.backend_memory_id)
        ]
        if request.session_id is None:
            return memories
        return [
            memory
            for memory in memories
            if any(ref.get("session_id") == request.session_id for ref in memory.source_refs)
        ]

    def _l3_memories_in_rebuild_scope(self, request: RebuildMemoryRequest) -> list[Any]:
        active_memories = self.repository.active_memories(
            request.user_id,
            self._long_term_scope_id(request),
        )
        if request.session_id is None:
            return list(active_memories)
        return [
            memory
            for memory in active_memories
            if any(ref.get("session_id") == request.session_id for ref in memory.source_refs)
        ]


__all__ = [
    "InMemoryMemoryRepository",
    "MemoryService",
    "SqlAlchemyMemoryRepository",
]
