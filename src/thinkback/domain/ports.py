"""端口协议（hexagonal ports）。

应用层编排只依赖这里的三个协议，不依赖任何具体实现：
- ``MemoryRepository``: L1/L2/L3 本地索引与任务存储端口
- ``MemoryBackend``: L3 长期记忆后端（mem0 + Milvus）端口
- ``HistorySource``: 外部会话历史回放端口（rebuild 用）

实现位于 ``thinkback.infra`` 与 ``thinkback.memory.backends``；
测试用 ``InMemoryMemoryRepository`` / ``FakeMemoryBackend`` 替换。

**``MemoryBackend`` 已被取代**（ADR-0016）。它是 mem0 形状的：``add`` 返回
``{"id","memory","event"}`` 字典、``search`` 的 ``explain`` 拿的是 mem0 的
三路分数分解、``purge_history`` 直接操作 mem0 的 SQLite 内部表。引擎中立
的端口在 ``thinkback.domain.engine``（``MemoryEngine`` + 能力声明）。

服务层切换是 ADR-0016 第 3 步的事；在那之前本协议仍是服务层实际依赖的
契约 —— 所以它保留完整实现，**不要**在切换前删掉。
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import TYPE_CHECKING, Any, Protocol

from thinkback.domain.engine import EngineCapabilities
from thinkback.domain.entities import (
    AdminAuditEntry,
    AdminAuditView,
    JournalEntry,
    MemoryEntityEdge,
    MemoryIndexEntry,
    RecallInputs,
    SummaryEntry,
    TaskEntry,
)
from thinkback.domain.enums import SummaryState
from thinkback.domain.keys import DEFAULT_NAMESPACE

# ``MemoryBackend.get_all`` 的单页上限。
# mem0 的 get_all 内部按 top_k * 4 取数，而 Milvus 单次 query 的结果窗口
# 上限是 16384：top_k 超过 4096 会直接报错（"invalid max query result
# window"）。服务层与后端实现共用这一个数，避免「服务以为取全了、后端只
# 取了一半」这种静默截断。
MEMORY_LIST_PAGE_LIMIT = 4096

if TYPE_CHECKING:
    from thinkback.memory.schemas import AppendMemoryRequest


class MemoryRepository(Protocol):
    def get_round(self, round_id: str) -> JournalEntry | None: ...

    def save_round(
        self, request: AppendMemoryRequest, *, request_metadata: dict[str, Any] | None = None
    ) -> JournalEntry:
        """落一条 L1 轮次。

        ``request_metadata`` 是该轮的**生效**请求元数据（记忆类型、分类等
        策略）：rebuild 回放时要靠它还原原始类型策略，不能退回默认 profile。
        """
        ...

    def update_l1(self, entry: JournalEntry, limit: int = 10) -> None: ...

    def clear_l1(
        self,
        user_id: str,
        memory_scope_id: str,
        session_id: str | None = None,
        *,
        namespace: str = DEFAULT_NAMESPACE,
    ) -> None:
        """清掉 L1 缓存/轮次。

        ``namespace`` 是 L1 的隔离维度：同一 session_id 在不同 namespace
        下是两份互不可见的记忆空间，清缓存不能跨 namespace。
        """
        ...

    def get_l1(
        self,
        user_id: str,
        memory_scope_id: str,
        session_id: str,
        *,
        namespace: str = DEFAULT_NAMESPACE,
    ) -> list[JournalEntry]:
        """读 L1 轮次（按 namespace 隔离）。"""
        ...

    def upsert_summary_from_journal(
        self, user_id: str, memory_scope_id: str, *, namespace: str = DEFAULT_NAMESPACE
    ) -> SummaryEntry:
        """按 journal 重建 L2 摘要（按 namespace 隔离）。"""
        ...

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
    ) -> SummaryEntry:
        """``preserve_llm=True`` 时，若当前摘要已是 llm 版则跳过 concat 覆盖。

        G4: ``structured_sections`` 是 schema 化的 4 段画像（llm 综合版填，
        concat 降级版保持空 dict）。

        ``expected_row_version`` 非 None 时是乐观锁：只有当前行版本仍等于它
        才写入，否则不写并返回当前行（调用方据此判断自己被覆盖了）。

        ``namespace`` 是 L2 的隔离维度：不同 namespace 的同名 session
        不得共用一条摘要行。
        """
        ...

    def get_summary(
        self, user_id: str, memory_scope_id: str, *, namespace: str = DEFAULT_NAMESPACE
    ) -> SummaryEntry | None:
        """读 L2 摘要（按 namespace 隔离）。"""
        ...

    def mark_summary(
        self,
        user_id: str,
        memory_scope_id: str,
        state: SummaryState,
        *,
        namespace: str = DEFAULT_NAMESPACE,
    ) -> None:
        """置摘要状态（按 namespace 隔离）。"""
        ...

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
        """列出轮次。``include_pending=True`` 时同时返回 ``pending_append`` 的轮次。

        删除屏障要用到在飞轮次（sync 模式下它们是 ``pending_append``，
        默认的 active 过滤会漏掉），所以这个维度必须可显式打开。

        ``namespace`` 是 L1 的隔离维度：不同 namespace 的同名 session
        不得互相看到对方的轮次。
        """
        ...

    def list_user_rounds(
        self, user_id: str, *, include_pending: bool = False, namespace: str | None = None
    ) -> list[JournalEntry]:
        """列出该用户的全部轮次；``include_pending`` 语义同 :meth:`list_rounds`。

        ``namespace`` 非 None 时只返回该 namespace 的轮次（跨 namespace
        删除/重建必须按 namespace 分区）。
        """
        ...

    def mark_rounds_deleted(
        self,
        user_id: str,
        memory_scope_id: str,
        session_id: str | None = None,
        *,
        namespace: str = DEFAULT_NAMESPACE,
    ) -> int:
        """批量墓碑化轮次（按 namespace 隔离）。"""
        ...

    def mark_round_deleted(self, round_id: str) -> bool: ...

    def mark_round_active(self, round_id: str) -> bool: ...

    def mark_round_pending_append(self, round_id: str) -> bool: ...

    def add_memory_index(
        self,
        *,
        backend_memory_id: str,
        user_id: str,
        memory_scope_id: str = "thinkback",
        source_refs: list[dict[str, str]],
        memory_text: str,
        source_type: str = "chat_round",
        data_classification: str = "normal",
        memory_type: str | None = None,
        backend_categories: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        valid_at: datetime | None = None,
        expires_at: datetime | None = None,
        recorded_at: datetime | None = None,
    ) -> MemoryIndexEntry: ...

    def active_memories(self, user_id: str, memory_scope_id: str) -> list[MemoryIndexEntry]: ...

    def recall_inputs(
        self,
        *,
        user_id: str,
        session_scope_id: str,
        session_id: str,
        l3_scope_id: str,
    ) -> RecallInputs:
        """一次性取回召回所需的四处数据（排除集 / L1 / 摘要 / L3 索引）。

        四处互不依赖，实现可以并发取回：串行时每处都是一次完整往返，
        PG 争用下会串成秒级延迟（实测见 ``RecallInputs`` 的说明）。
        """
        ...

    def list_memories(self, user_id: str, memory_scope_id: str) -> list[MemoryIndexEntry]: ...

    # ── 实体-事实边（B7(a) / ADR-0042）──────────────────────────────────
    #
    # 边是**派生数据**（可重建）：它不参与删除的权威判据（权威是
    # ``ins_memory``），但必须跟着删除一起消失 —— 否则图上留下悬空边。

    def add_entity_edges(
        self,
        *,
        memory_id: str,
        user_id: str,
        memory_scope_id: str = "thinkback",
        entity_names: tuple[str, ...] | list[str],
        entity_kind: str = "attribute",
    ) -> list[MemoryEntityEdge]:
        """落这条事实的边（**幂等**：同一目标只留一条）。"""
        ...

    def list_entity_edges(
        self,
        *,
        user_id: str | None,
        memory_scope_id: str = "thinkback",
        entity_name: str | None = None,
    ) -> list[MemoryEntityEdge]:
        """列作用域内的边（``user_id=None`` = 全部用户）。"""
        ...

    def delete_entity_edges_for_memories(self, memory_ids: list[str]) -> int:
        """删掉这些事实的边（事实删除时调用；事实本身不在这里删）。"""
        ...

    def get_active_memory_by_backend_id(
        self, user_id: str, memory_scope_id: str, backend_memory_id: str
    ) -> MemoryIndexEntry | None: ...

    def update_memory_index(
        self,
        memory_id: str,
        *,
        backend_memory_id: str | None = None,
        source_refs: list[dict[str, str]],
        memory_text: str,
        source_type: str = "chat_round",
        data_classification: str = "normal",
        memory_type: str | None = None,
        backend_categories: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        valid_at: datetime | None = None,
        expires_at: datetime | None = None,
        recorded_at: datetime | None = None,
    ) -> MemoryIndexEntry | None: ...

    def mark_memory_deleted(self, memory_id: str) -> MemoryIndexEntry | None: ...

    def list_expired_memories(
        self,
        *,
        before: datetime,
        limit: int = 500,
        memory_scope_id: str | None = None,
        user_id: str | None = None,
    ) -> list[MemoryIndexEntry]:
        """列出到期时刻早于 ``before`` 的记忆索引行（保留期物理清理用）。

        只看 ACTIVE 行：墓碑行与已抑制行不由保留期作业处理 —— 抑制是遗忘
        信号，与删除在审计上必须能分开看。

        ``memory_scope_id`` 与 ``user_id`` 都是收敛范围：共享库里跑作业时
        必须能限定到某个作用域或某个用户，否则一次运行会清掉别人的到期数据。
        """
        ...

    def delete_memory_rows(self, memory_ids: list[str]) -> int:
        """物理删除 L3 业务索引行（erase 语义）。返回删除行数。"""
        ...

    def delete_rounds(
        self,
        user_id: str,
        memory_scope_id: str,
        session_id: str | None = None,
        round_ids: list[str] | None = None,
        *,
        namespace: str = DEFAULT_NAMESPACE,
    ) -> int:
        """物理删除 L1 轮次原文行（erase 语义）。返回删除行数。

        ``round_ids`` 非空时只删这些轮次（单条记忆擦除时用）；否则删该
        scope 下的全部轮次。``namespace`` 限定隔离范围。
        """
        ...

    def clear_summary(
        self, user_id: str, memory_scope_id: str, *, namespace: str = DEFAULT_NAMESPACE
    ) -> None:
        """清空 L2 会话摘要正文（erase 语义，按 namespace 隔离）。"""
        ...

    def mark_memory_suppressed(self, memory_id: str) -> MemoryIndexEntry | None:
        """P2#7 decay：置 SUPPRESSED（不可达而非删除）并幂等落失效时刻。"""
        ...

    def touch_memory_recalled(self, memory_ids: list[str]) -> int:
        """P2#7：批量记录召回触达（last_recalled_at=now，recall_count+1）。"""
        ...

    def mark_memory_superseded(self, memory_id: str) -> MemoryIndexEntry | None: ...

    def mark_memory_active(self, memory_id: str) -> MemoryIndexEntry | None: ...

    def update_memory_source_refs(
        self, memory_id: str, source_refs: list[dict[str, str]]
    ) -> MemoryIndexEntry | None: ...

    def deleted_source_refs(
        self, user_id: str, memory_scope_id: str
    ) -> set[tuple[str | None, str | None]]: ...

    def excluded_source_refs(
        self, user_id: str, memory_scope_id: str
    ) -> set[tuple[str | None, str | None]]: ...

    def excluded_source_refs_for_user(
        self, user_id: str, namespace: str
    ) -> set[tuple[str | None, str | None]]:
        """该用户**全部 scope** 下已删除/被取代/被遗忘记忆的来源轮次。

        跨表聚合口径：L3 记忆存在长期 scope（``thinkback``），L1 回合与 L2 摘要
        存在会话 scope，两侧 scope key 根本不同。按单一 scope 过滤排除集，
        会漏掉「记忆已删除、摘要里却还留着原文」的情况 —— 被删除/被遗忘的
        事实从 L2 摘要里复活。

        聚合范围是**该 namespace 内的全部 scope**（L3 行的 memory_scope_id 就是
        namespace）。不带 namespace 维度的话，同一 user 在两个 namespace 复用
        同一 ``(session_id, round_id)`` 时，A 空间里删除的来源会把 B 空间里
        仍活跃的同名轮次也排除掉 —— B 的摘要静默丢内容。

        来源引用自带 ``(session_id, round_id)``，因此可以安全地跨 scope 聚合：
        排除的是**具体轮次**，不会误伤同一用户的其它会话。
        """
        ...

    def save_task(self, task: TaskEntry) -> TaskEntry: ...

    def claim_task(self, task: TaskEntry) -> tuple[TaskEntry, bool]: ...

    def get_task(self, task_id: str) -> TaskEntry | None: ...

    def reclaim_stale_running_tasks(self, *, max_age_seconds: float) -> list[str]: ...

    def reclaim_stale_running_task(self, task_id: str, *, max_age_seconds: float) -> bool: ...

    def list_tasks(
        self,
        *,
        statuses: list[str] | None = None,
        older_than_seconds: float | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[TaskEntry]:
        """管理面任务列表：按状态/年龄过滤，updated_at 倒序分页。"""
        ...

    def count_tasks_by_status(self) -> dict[str, int]:
        """管理面聚合：各状态任务计数。"""
        ...

    def count_memories_by_status(self) -> dict[str, int]:
        """管理面聚合：各状态本地索引记忆计数。"""
        ...

    def count_memories_by_classification(self) -> dict[str, int]:
        """管理面聚合：按数据分类（normal/personal/sensitive/restricted）计数。"""
        ...

    def count_memories_by_source_type(self) -> dict[str, int]:
        """管理面聚合：按 source_type（chat_round/manual_fix/...）计数。"""
        ...

    def admin_list_memories(
        self,
        *,
        user_id: str | None = None,
        memory_scope_id: str | None = None,
        statuses: list[str] | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[MemoryIndexEntry], int]:
        """管理面记忆检索：过滤 + 分页，返回 (条目, 匹配总数)。"""
        ...

    def get_memory_index(self, memory_id: str) -> MemoryIndexEntry | None:
        """按本地记忆 ID 直查索引条目（治理台详情用）。"""
        ...

    def get_rounds_by_refs(self, refs: list[dict[str, str]]) -> list[JournalEntry]:
        """按 source_refs 批量取 journal 原文回合（缺失的静默跳过）。"""
        ...

    def save_admin_audit(self, entry: AdminAuditEntry) -> None:
        """治理台审计留痕（只追加）。"""

    def list_admin_audit(
        self,
        *,
        action: str | None = None,
        operator: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[AdminAuditView]:
        """审计查询：created_at 倒序分页。

        返回**只读视图**（``AdminAuditView``）而不是写入形态
        （``AdminAuditEntry``）：读出来的条目一定有时间戳，而写入形态
        的 ``created_at`` 可以为空（交给仓储在锁内生成）。两者语义不同，
        合成一个类型会让读路径不得不做掩盖式的兜底。
        """
        ...

    def close(self, timeout: float = 5.0) -> None: ...


class MemoryBackend(Protocol):
    r"""L3 长期记忆后端统一接口协议（**已取代**，见 ADR-0016）

    **新端口是 ``thinkback.domain.engine.MemoryEngine``** —— 引擎中立、带
    能力声明、擦除档位由服务层判定。本协议是 mem0 形状的过渡形态：服务层
    在 ADR-0016 第 3 步之前仍依赖它，所以实现保留完整。

    新旧映射：

    | 旧 | 新 |
    | --- | --- |
    | ``add`` → ``list[dict]`` | ``retain`` → ``list[WriteEvent]`` |
    | ``search`` → ``list[dict]`` | ``recall`` → ``list[RecallHit]`` |
    | ``get`` → ``dict \| None`` | ``point_lookup`` → ``WriteEvent \| None`` |
    | ``get_all`` → ``list[dict]`` | ``bulk_list`` → ``list[WriteEvent]`` |
    | ``delete`` / ``delete_many`` / ``delete_all`` | ``erase`` → ``EraseReceipt`` |
    | ``purge_history`` → ``dict`` | ``purge_residue`` → ``EraseReceipt`` |
    | — | ``capabilities`` / ``native``（新增） |

    定义 ``MemoryService`` 与后端实现之间的契约。所有实现必须：
    - 在 add/search/delete/update/delete_all 等入口保证 user_id + memory_scope_id
      维度的隔离，防止跨用户或跨范围污染。
    - 对异常做"统一包装"（mem0 实现已封装为 ``RuntimeError``），让
      ``_BackendDeleteSync`` / ``_BackendUpdate`` 等锁外回调能稳定捕获。

    ``_call`` 是显式声明的统一异常包装入口：服务层的锁外回调
    （``_BackendUpdate``）必须经由它触发，才能拿到一致的
    ``RuntimeError("mem0 library <op> failed: ...")`` 包装语义。
    """

    def _call(self, operation: str, *args: Any, **kwargs: Any) -> Any:
        """统一的后端调用入口：懒构造客户端 + 并发限流 + 异常包装。"""
        ...

    @property
    def engine_capabilities(self) -> EngineCapabilities:
        """本后端支持哪些引擎能力（ADR-0016）。

        **默认实现返回“无强制能力”** —— 这是保守的：老式后端与测试替身
        不声明能力，服务层就按「缺能力」处理（跳过回读校验、擦除档位封顶
        为「逻辑删除」），而不是假装它什么都会。

        真实后端（``Mem0LibraryMemoryBackend``）通过
        ``Mem0EngineAdapter`` 声明完整能力集；适配器是声明的来源，因为
        能力是「引擎能做到什么」，不是「某个类有哪些方法」。
        """
        return EngineCapabilities(0)

    def add(
        self,
        messages: list[dict[str, str]],
        *,
        user_id: str,
        memory_scope_id: str,
        metadata: dict[str, Any] | None = None,
        infer: bool = True,
        expiration_date: str | None = None,
        prompt: str | None = None,
    ) -> list[dict[str, Any]]:
        """写入若干条消息并返回抽取出的事件摘要列表。

        ``infer=False`` 跳过 LLM 事实抽取：raw message 落地为一条记忆，
        适用于 LLM endpoint 不可用 / 故意退化的场景。

        ``expiration_date``（YYYY-MM-DD）是**旧端口遗留**：ADR-0016 §4 之后
        Thinkback 自己执行过期（到期日落进 ``metadata["expires_at"]``，本地
        索引挡掉过期事实，保留期作业做物理清理），服务层**不再传这个参数**。
        保留它只为兼容既有后端与测试替身。

        ``prompt`` 是本次写入的抽取指令。引擎每次写入只能带一份指令，且是
        **覆盖**配置级默认值，所以全局默认与类型指令由 Thinkback 拼好再传
        （ADR-0014）。传 None 时引擎用配置级默认值。

        返回列表的元素通常形如 ``{"id": ..., "memory": ..., "event": "ADD|UPDATE"}``。
        """
        ...

    def search(
        self,
        query: str,
        *,
        user_id: str,
        memory_scope_id: str,
        limit: int,
        threshold: float | None = None,
        explain: bool = False,
        filters: Mapping[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """语义检索：按 query 在 user+scope 范围内找最相关的 limit 条记忆。

        ``explain=True`` 让引擎返回分数分解（semantic / bm25 / entity），
        否则 BM25 与 entity 的贡献在服务侧不可观测（ADR-0003）。

        ``filters`` 是**准入条件**（ADR-0022）：顶层标量等值，必须在 ANN
        检索**之前**生效 —— 先按 top-k 取回再裁剪会把名额浪费在越权记录上。
        引擎必须把它拼进检索查询；不支持的引擎不声明
        ``RETRIEVE_FILTERS_BEFORE_TOPK`` 能力位。
        """
        ...

    def update(self, memory_id: str, data: str) -> None:
        """更新一条后端记忆内容；data 不会被日志记录。"""
        ...

    def delete(self, memory_id: str) -> None:
        """删除单条后端记忆；缺失 ID 必须视为幂等成功。"""
        ...

    def delete_many(self, memory_ids: list[str]) -> int:
        """批量删除，返回实际尝试删除的条数（不含空 ID）。"""
        ...

    def get_all(
        self, *, user_id: str, memory_scope_id: str, limit: int = 200
    ) -> list[dict[str, Any]]:
        """列出该 user+scope 下的后端记忆（含 metadata）。

        重试对账用：上一次写入可能已经把事实写进后端、只是本地索引失败，
        重试时按来源引用找回那些记录，避免重复抽取与重复计费。
        """
        ...

    def get(self, memory_id: str) -> dict[str, Any] | None:
        """按 ID 查一条后端记忆；不存在返回 ``None``。

        擦除复核用：``get_all`` 一次只列一页，用户的后端记录超过一页时，
        「目标还在不在」没法从列表里判断（列表满了不等于目标还在）。
        逐个点查才能证明「已删除」。
        """
        ...

    def delete_all(self, *, user_id: str, memory_scope_id: str) -> list[str]:
        """删除指定 user+scope 范围内所有后端记忆，返回被删除的记忆 ID。

        返回 ID 而不是条数：调用方要按这些 ID 清理引擎侧历史（mem0 的
        delete 会把原文写进 history 表）。本地索引里没有对应行的「暗数据」
        也在这个列表里 —— 只按本地索引清历史会漏掉它们，原文就永久留在
        引擎侧，而擦除却报「已完成」。
        """
        ...

    def purge_history(
        self,
        *,
        user_id: str,
        memory_ids: list[str],
        namespace: str,
        message_texts: list[str],
        purge_all_messages: bool,
    ) -> dict[str, int]:
        """物理擦除引擎侧残留：事实抽取历史 + 原始消息。

        ``memory_ids`` 是被擦除的后端记忆 ID（对应引擎历史里的 memory_id）。
        ``namespace`` 是被擦除的记忆作用域（引擎按 user+namespace 存原始
        消息，**没有 session 维度**）。
        ``message_texts`` 是被擦除轮次的原始消息正文：会话级擦除靠它精确
        删除自己那几条原文，不必连别的会话一起删。
        ``purge_all_messages=True``（ALL 范围）清掉该作用域下的全部原始
        消息。

        返回 ``{"history": n, "messages": n, "supported": bool}``：实际删除的
        行数，以及该后端是否真的支持清理引擎历史（没有 history 库时为 false）。
        """
        ...


class HistorySource(Protocol):
    """外部会话历史回放源（rebuild 输入）。

    用于从外部系统（而非本地 journal）读取回合历史，重建 L2/L3。
    """

    def current_version(self, user_id: str, session_id: str) -> str: ...

    def list_rounds(
        self,
        user_id: str,
        memory_scope_id: str,
        session_id: str | None = None,
    ) -> list[JournalEntry]: ...
