"""持久化无关的领域实体。

- JournalEntry: 对话回合日志（L1），记录完整消息内容
- SummaryEntry: 会话摘要（L2），递进式摘要文本
- MemoryIndexEntry: 长期记忆索引（L3），记录后端 ID 和反链信息
- TaskEntry: 后台异步任务，追踪删除/重建等长期操作

实体只依赖领域枚举，仓储实现负责与数据库行互转。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from thinkback.domain.enums import (
    DataClassification,
    MemoryStatus,
    OperationType,
    SourceType,
    SummaryState,
    TaskStatus,
)


@dataclass
class JournalEntry:
    """对话流水账簿条目（L1 短期记忆）

    L1 是对话的完整记录，存储消息原文，用于后续分析和故障排查。
    每一条 JournalEntry 对应一轮完整的 user-assistant 对话。

    属性：
      journal_id: 流水账编号（唯一），用于幂等去重
      user_id: 用户维度，用于隔离
      memory_scope_id: 通常是 session_id，标记所属会话
      session_id: 会话 ID，同上
      round_id: 调用方提供的回合 ID，用于链路追踪
      messages: 完整消息列表 [user_msg, assistant_msg]
      source_timestamp: 回合发生的时间戳
      round_fingerprint: 消息内容的摘要指纹，用于冲突检测
      round_state: 状态机 [active|pending_append|deleted_tombstone]
      round_index: 可选的序号，用于排序或版本化
      namespace: 该轮写入的长期记忆作用域（append 幂等的组成部分）
      request_metadata: 该轮的生效请求元数据（记忆类型/分类等策略），
        rebuild 回放时按它还原原始类型策略，而不是退回默认 profile
    """

    journal_id: str
    user_id: str
    memory_scope_id: str
    session_id: str
    round_id: str
    messages: list[dict[str, Any]]
    source_timestamp: datetime
    round_fingerprint: str
    round_index: int | None = None
    round_state: str = "active"
    namespace: str = "thinkback"
    request_metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class RecallInputs:
    """召回在进引擎前要取的四处数据。

    四处互不依赖（L1 的排除过滤在服务层做，不在仓储层），所以仓储可以
    一次性并发取回：串行时每处都是一次完整往返，PG 一卡就串起来 ——
    实测（2026-11-03）PG 争用时每次往返 75-250ms，四处串起来 2.5s，
    而引擎调用本身只要 327ms，召回延迟全被这串往返吃掉。
    """

    excluded_refs: set[tuple[str | None, str | None]]
    l1_entries: list[JournalEntry]
    summary: SummaryEntry | None
    active_memories: list[MemoryIndexEntry]


@dataclass
class SummaryEntry:
    """会话摘要条目（L2 中期记忆）

    L2 是周期性编译的摘要文本，包含最近 N 轮的用户关键信息。
    通过摘要削减调用 L3 的频率，加快召回速度。

    属性：
      summary_id: 摘要编号（唯一）
      user_id: 用户维度
      memory_scope_id: 会话维度
      namespace: 命名空间维度（同一 session_id 在不同 namespace 下是
        两份互不可见的摘要）
      summary_text: 摘要正文（向后兼容视图，供召回端消费）
      summary_cursor_round: 最后处理过的回合 ID
      latest_source_round_id: 最新源回合 ID（用于版本号）
      latest_source_timestamp: 最新源回合的时间戳
      summary_state: 状态机 [ACTIVE|STALE|DIRTY|REBUILDING]
      summary_kind: 生成方式 [concat(拼接降级)|llm(LLM 综合摘要)]
      structured_sections: G4 schema 化 4 段画像（主题/进行中事项/
        行为偏好/近期状态）。llm 综合版本填；concat 降级版本保持空 dict。
        强 schema 比四段提示稳，下游可机器消费各段（"行为偏好高亮"等
        读路径零成本用例）。
    """

    summary_id: str
    user_id: str
    memory_scope_id: str
    summary_text: str
    summary_cursor_round: str | None
    latest_source_round_id: str | None
    latest_source_timestamp: datetime | None
    namespace: str = "thinkback"
    summary_state: SummaryState = SummaryState.ACTIVE
    summary_kind: str = "concat"
    structured_sections: dict[str, str] = field(default_factory=dict)
    # 摘要的受众（ADR-0022）。摘要是**聚合产物** —— 它由多轮对话合成，
    # 那些轮的可见性可能不同，所以摘要取交集（最严的那个）。空串表示
    # 「谁都看不到」（fail-closed）：多轮受众互不相容时用它。
    acl_audience: str = ""
    # 摘要里是否含「可见但明细受限」的内容（ADR-0023 ``answer_redacted``）。
    # 聚合口径是**任意一轮打了 redact 标记** ⇒ 摘要也算 redact ——
    # 摘要由那几轮的原文合成，只要含一轮受限内容，就不能当正常作答。
    acl_redact: bool = False
    # 乐观锁版本：每次成功写入 +1。删除、状态变更同样 +1，
    # 于是基于旧快照的在飞刷新写不进来（避免旧快照覆盖删除结果）。
    row_version: int = 0


@dataclass
class MemoryIndexEntry:
    """长期记忆索引条目（L3）

    L3 是 L3 后端（向量库）中存储的实际记忆的本地代理。
    此条目记录了指向后端记忆的反链信息（source_refs）和元数据。

    属性：
      memory_id: 本地业务记忆 ID（唯一）
      backend_memory_id: 后端（如 mem0）中的记忆 ID
      user_id: 用户维度
      memory_scope_id: 范围维度（通常是 "thinkback"）
      source_refs: 来源引用列表 [{session_id, round_id}, ...]
      memory_text: 记忆原文（用于本地召回和验证）
      memory_status: 状态机 [ACTIVE|DELETED|SUPERSEDED]
      source_type: 来源类型
      data_classification: 敏感等级
      memory_type: 记忆分类 [profile|preference|event|...]
      backend_categories: 后端自定义分类标签列表
      metadata: 任意附加元数据（不含密钥）
      expires_at: TTL 到期时刻（None = 永不过期）
      recorded_at: 本地记录该事实的时刻（与 valid_at 区分：
        「事实何时为真」vs「我们何时记下」）
    """

    memory_id: str
    backend_memory_id: str
    user_id: str
    memory_scope_id: str
    source_refs: list[dict[str, str]]
    memory_text: str
    memory_status: MemoryStatus = MemoryStatus.ACTIVE
    source_type: str = SourceType.CHAT_ROUND.value
    data_classification: str = DataClassification.NORMAL.value
    memory_type: str | None = None
    backend_categories: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    # P2#6 轻量双时态：事实生效/失效时间（None=未知/未设置，不影响既有语义）。
    valid_at: datetime | None = None
    invalid_at: datetime | None = None
    # P2#7 遗忘信号：最近召回时刻与累计召回次数（None=从未被召回过）。
    last_recalled_at: datetime | None = None
    recall_count: int = 0
    # TTL 到期时刻（None = 永不过期）。后端 Mem0 会隐藏过期记忆，本地索引
    # 必须记同一份到期时间，否则过期事实会从本地召回/列表回流。
    expires_at: datetime | None = None
    # 记录时刻（本地索引写入这条事实的时刻）。
    recorded_at: datetime | None = None


def memory_is_expired(entry: Any, *, now: datetime | None = None) -> bool:
    """本地索引行的 TTL 判定：``expires_at`` 非空且已到期。

    naive 时间按 UTC 处理（asyncpg/SQLite 可能丢掉 tzinfo）。
    """
    expires_at = getattr(entry, "expires_at", None)
    if expires_at is None:
        return False
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    deadline = now or datetime.now(UTC)
    return bool(expires_at <= deadline)


def memory_is_processing_stopped(entry: Any) -> bool:
    """ADR-0026「停止处理」标记：召回/摘要/派生/冲突裁决统一判据。

    标记可以落在 ``processing_stopped`` 布尔或 ``processing_stopped_at``
    时间戳任一字段上；两者任一为真都表示停止处理。存储层与派生路径共用，
    漏掉一处就会让「已停止处理」的记忆重新进入处理链路。
    """
    metadata = getattr(entry, "metadata", None)
    if not isinstance(metadata, dict):
        return False
    return bool(metadata.get("processing_stopped")) or bool(metadata.get("processing_stopped_at"))


def memory_is_quarantined(entry: Any) -> bool:
    """信任治理：被隔离/标记投毒的记忆不得进入召回或派生链路。"""
    metadata = getattr(entry, "metadata", None)
    if not isinstance(metadata, dict):
        return False
    # 缺键时 ``get`` 给 None，``str(None)`` 是 "none" —— 不是我们要的判据。
    # 显式写成 ``or ""``：缺键与空串都归一化成空串，两者是同一个意思。
    trust = str(metadata.get("trust_level") or "").strip().lower()
    return trust in {"quarantined", "poisoned"} or bool(metadata.get("quarantined"))


@dataclass
class MemoryEntityEdge:
    """实体-事实边（B7(a) / ADR-0042）：一条事实讲哪个实体。

    **边是派生数据**：从 ``memory_text`` + ``memory_type`` 推导，可重建。
    不参与删除的权威判据（权威是 ``ins_memory``），但必须跟着删除一起消失。
    """

    edge_id: str
    memory_id: str
    user_id: str
    memory_scope_id: str
    entity_name: str
    entity_kind: str = "attribute"
    created_at: datetime | None = None


@dataclass
class TaskEntry:
    """后台异步任务条目

    任务表用于追踪长期操作的进度，支持重试和断点续传。

    属性：
      task_id: 任务 ID（唯一）
      request_id: 创建该任务的调用方请求 ID
      op_type: 操作类型 [WRITE_ROUND|DELETE_*|REBUILD_*]
      scope: 任务作用域摘要（user_id, session_id 等）
      status: 状态机 [PENDING|RUNNING|COMPLETED|FAILED]
      operation_id: 操作级幂等 ID（删除/重建时使用）
      history_version: 外部历史版本号（重建时的一致性校验）
      retry_count: 重试次数计数
      last_error: 最后一次失败的错误信息
      result: 任务完成后的结果摘要（JSON）
      row_version: 乐观锁版本（P1a）：save_task 按 WHERE row_version=? CAS 写入，
        冲突抛 TaskStaleWriteError；每次成功写 +1
    """

    task_id: str
    request_id: str
    op_type: OperationType
    scope: dict[str, Any]
    status: TaskStatus
    operation_id: str | None = None
    history_version: str | None = None
    retry_count: int = 0
    last_error: str | None = None
    result: dict[str, Any] = field(default_factory=dict)
    row_version: int = 0


@dataclass
class AdminAuditEntry:
    """治理台操作审计条目（admin POST 动作留痕，只追加不修改）。

    ``created_at`` 可以是 ``None`` —— 那表示「**由仓储在写链的临界区内
    生成**」。这不是可选的方便，是**正确性要求**（ADR-0036）：

    审计链靠 ``prev_hash`` 串成一条线，而「上一条是谁」必须在**锁内**
    判定。同时，时间戳若在锁外生成（调用方构造条目时），它反映的是
    「请求到达的时刻」，不是「这条记录真正被写进链的时刻」——并发写
    时两者顺序会颠倒。于是按时间戳选链头就会选错，链分叉，核验器误报
    篡改（真实库实测：4 处分叉，死枝的时间戳都比它的前驱早）。

    所以：**时间戳与链头必须在同一个临界区里产生**。调用方不传
    ``created_at``（默认 ``None``）⇒ 仓储在持锁后生成 ⇒ 时间戳顺序
    == 加锁写入顺序 == 链序。

    显式传值仍被支持 —— 那用于**测试**（要构造确定的链）和**历史
    兼容**（把已有条目按原时间戳重新接入链）。但生产写入路径应当
    留空，让仓储生成。
    """

    audit_id: str
    operator: str
    action: str
    target: str
    detail: dict[str, Any] = field(default_factory=dict)
    created_at: datetime | None = None


@dataclass(frozen=True)
class AdminAuditView:
    """审计条目的**只读**形态（从库里读出来的样子）。

    与 :class:`AdminAuditEntry` 分开是有意的：两者的 ``created_at``
    语义不同。

    - ``AdminAuditEntry`` 是**写入侧**的形态，``created_at`` 可以是
      ``None`` —— 那表示「交给仓储在写链的临界区内生成」（ADR-0036）。
    - ``AdminAuditView`` 是**读出侧**的形态，``created_at`` **一定
      有值**（库里存着的那个时刻）。

    把两者合成一个类型，就得让读路径做「万一为 None」的兜底 ——
    而那种兜底是掩盖：读出来的值不可能为 None，兜底只会把一个类型
    缺陷藏起来。分开建模，「读出来的条目一定有时间戳」就成了类型
    层面的保证。
    """

    audit_id: str
    created_at: datetime
    operator: str
    action: str
    target: str
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class AdminAuditChainEntry:
    """审计条目在哈希链上的形态（ADR-0036）。

    与 :class:`AdminAuditEntry` 的差别：**多了链的两环**（``prev_hash`` /
    ``entry_hash``），且 ``created_at`` 是**字符串**而不是 ``datetime``。

    时间戳用字符串是有意的：散列的输入必须**唯一**，而 ``datetime`` 在
    数据库往返后可能与写入时的对象不完全相同（时区归一、精度差异）。
    字符串（ISO 8601，UTC）没有这个歧义 —— 两边用同一个格式化函数
    （``audit_chain.format_timestamp``）生成它。
    """

    audit_id: str
    created_at: str
    operator: str
    action: str
    target: str
    detail: dict[str, Any]
    prev_hash: str
    entry_hash: str
