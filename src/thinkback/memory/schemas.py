"""Memory API schemas and architecture enums.

核心数据结构定义，支撑三层记忆架构：
- L1 (短期）：回合日志流，保留最近 N 轮对话
- L2 (中期）：会话摘要，周期性编译为递进式文本摘要
- L3 (长期）：后端向量索引，支持语义检索与跨会话回忆

领域枚举已下沉到 ``thinkback.domain.enums``；本模块 re-export
保持 ``from thinkback.memory.schemas import MemoryStatus`` 兼容。
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Annotated, Any

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from thinkback.domain.admission import AccessGrant, Requester, SuggestedAction
from thinkback.domain.enums import (
    DataClassification,
    DeleteScope,
    MemoryStatus,
    MemoryType,
    MessageRole,
    OperationType,
    SourceType,
    SummaryState,
    TaskStatus,
)

__all__ = [
    "DataClassification",
    "DeleteScope",
    "MessageRole",
    "MemoryStatus",
    "MemoryType",
    "OperationType",
    "SourceType",
    "SummaryState",
    "TaskStatus",
]

# PG model 端 id 字段统一为 String(128)；schema 端必须先于 DB 拒绝超长 id，
# 否则客户端 bug 就会直接触发 PG DataError 500。
# min_length=1 同步进 OpenAPI schema：运行时校验拒绝空 id，schema 必须如实声明
# （schemathesis fuzz 发现：未声明时会生成 schema 合规的空串，被 422 拒绝）。
ID_MAX_LENGTH = 128
IdStr = Annotated[str, StringConstraints(min_length=1, max_length=ID_MAX_LENGTH)]

# AppendMemoryRequest.metadata 软上限：避免超大 JSON 触发 PG JSONB TOAST / 失败。
# 64KB 既能覆盖合理 metadata，也能在请求体层早期失败。
METADATA_MAX_BYTES = 65536

# namespace：记忆的作用域标签（企业/应用/助手/垂类）。
# 取代固定的 "thinkback" 常量：同一 user 在不同 namespace 下的长期记忆互不可见。
# 禁 ':' —— 它会与 user_id 拼接产生跨作用域碰撞。
NAMESPACE_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
DEFAULT_NAMESPACE = "thinkback"


def _validate_namespace(value: str) -> str:
    if not NAMESPACE_PATTERN.match(value):
        raise ValueError("namespace must match [A-Za-z0-9_.-]{1,64}")
    return value


def _validate_metadata_size(value: dict[str, Any]) -> dict[str, Any]:
    """校验 metadata 序列化后大小 <= 64KB。"""
    if value is None:
        return value
    encoded = json.dumps(value, default=str, ensure_ascii=False)
    encoded_bytes = encoded.encode("utf-8")
    if len(encoded_bytes) > METADATA_MAX_BYTES:
        raise ValueError(
            f"metadata must be at most {METADATA_MAX_BYTES} bytes when serialized "
            f"(actual: {len(encoded_bytes)} bytes)"
        )
    return value


class MemoryMessage(BaseModel):
    """单条消息。对话回合中的原子单位"""

    model_config = ConfigDict(populate_by_name=True, use_enum_values=False, extra="forbid")

    message_id: IdStr = Field(description="上游消息 ID，用于定位一轮对话中的单条消息。")
    role: MessageRole = Field(description="消息角色；append 必须按 user -> assistant 顺序提交。")
    content: str = Field(
        description="消息正文；兼容 normalized_content 入参别名，服务端会去除首尾空白。",
        validation_alias=AliasChoices("content", "normalized_content"),
    )
    timestamp: datetime = Field(description="消息产生时间，使用 ISO 8601 时间格式。")

    @field_validator("content", mode="before")
    @classmethod
    def accept_content_alias(cls, value: Any) -> Any:
        """支持 normalized_content 别名入参"""
        return value

    @field_validator("content")
    @classmethod
    def strip_content(cls, value: str) -> str:
        """去除首尾空白字符，确保内容规范化"""
        return value.strip()


class SourceEvent(BaseModel):
    """一条原始事件：写入契约的原子单位。

    一次 append 收一条事件（ADR-0008），事件 ID 同时是幂等锚点。角色放开到
    user / assistant / tool / system：工具结果与单向事实是企业助手的实际
    形态，"只接受完整问答轮次"会把它们全挡在门外。哪类角色能成为某个记忆
    类型的事实，由类型的 ``source_roles`` 决定。
    """

    model_config = ConfigDict(populate_by_name=True, use_enum_values=False, extra="forbid")

    event_id: IdStr = Field(description="事件 ID；全局唯一，同时是幂等锚点。")
    source: str = Field(
        default="chat_round",
        description="事件来源标识，如 chat_round / tool_result / import。",
    )
    role: MessageRole = Field(description="事件角色；能否成为用户事实由类型的 source_roles 决定。")
    payload: str = Field(description="事件正文。")
    occurred_at: datetime = Field(description="事件在源头发生的时间，使用 ISO 8601 格式。")
    subject_ref: str | None = Field(
        default=None,
        description="事件指向的主体；缺省即 user_id。",
    )
    provenance: dict[str, Any] = Field(
        default_factory=dict,
        description="来源链路信息（上游系统、工具名、原始引用）。",
    )

    @field_validator("event_id")
    @classmethod
    def _reject_empty_event_id(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("required id field must be non-empty")
        return value

    @field_validator("source")
    @classmethod
    def _reject_empty_source(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("source must be non-empty")
        return value

    @field_validator("payload")
    @classmethod
    def _require_payload(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("payload must be non-empty")
        return value.strip()

    @field_validator("provenance", mode="before")
    @classmethod
    def enforce_provenance_size(cls, value: Any) -> Any:
        if value is None:
            return value
        if not isinstance(value, dict):
            return value
        return _validate_metadata_size(value)


class AppendMemoryRequest(BaseModel):
    """内部写入模型：一轮 journal 记录（对外契约见 :class:`AppendEventRequest`）。

    这是**存储模型**，不是对外契约：L1 的 journal 行就是「一轮 + 若干条
    消息」。对外的写入契约是事件模型（一次 append 一条事件），由 API 层
    把事件翻译成这里的轮次。

    消息条数不再强制「恰好 user → assistant 两条」：工具结果与单向事实是
    企业助手的实际形态。哪类角色能成为某个记忆类型的事实，由类型的
    ``source_roles`` 决定（spec §4.2 / ADR-0008）。
    """

    model_config = ConfigDict(populate_by_name=True, use_enum_values=False, extra="forbid")

    request_id: IdStr = Field(description="调用方请求 ID，用于链路追踪和幂等排查。")
    user_id: IdStr = Field(description="用户 ID；L1/L2/L3 读写都以该用户维度隔离。")
    session_id: IdStr = Field(description="会话 ID；L1/L2 使用该会话维度维护上下文和摘要。")
    round_id: IdStr = Field(description="轮次 ID；同一 round_id 重复提交会做幂等或冲突校验。")
    messages: list[MemoryMessage] = Field(description="本轮消息；至少一条。")
    source_timestamp: datetime = Field(description="该轮对话的源事件时间，使用 ISO 8601 格式。")
    round_index: int | None = Field(default=None, description="会话内轮次序号；无序号时可为空。")
    namespace: str = Field(
        default=DEFAULT_NAMESPACE,
        description="记忆作用域标签（企业/应用/助手/垂类），同一 user 的不同 namespace 互不可见。",
    )
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="调用方附加元数据；只用于索引和后端 metadata，不应放入密钥或大对象。",
    )
    access_grant: AccessGrant | None = Field(
        default=None,
        description=(
            "可见性标签（ADR-0022）；不传则按 private 处理（fail-closed）。"
            "落到 metadata 的顶层标量上，因此能拼进向量库的检索过滤条件。"
        ),
    )

    @field_validator("namespace")
    @classmethod
    def _check_namespace(cls, value: str) -> str:
        return _validate_namespace(value)

    @field_validator("user_id", "session_id", "round_id", "request_id")
    @classmethod
    def _reject_empty_or_whitespace(cls, value: str) -> str:
        """防御纵深：阻断空串/纯空白 user_id / session_id / round_id / request_id。

        历史上仅 IdStr.max_length=128 兜底，导致空串也能写入。gRPC / curl / SDK 等
        非 web 入口绕过前端表单校验时，service.append 会创建 round_id='' 的空
        主键记录并触发 idempotency 冲突——早失败更安全。
        """
        if not value or not value.strip():
            raise ValueError("required id field must be non-empty")
        return value

    @field_validator("metadata", mode="before")
    @classmethod
    def enforce_metadata_size(cls, value: Any) -> Any:
        """metadata 序列化大小 <= 64KB，防止 PG JSONB 静默 TOAST/失败。"""
        if value is None:
            return value
        if not isinstance(value, dict):
            return value
        return _validate_metadata_size(value)

    @property
    def scope_key(self) -> str:
        """用户-会话维度的组合键，用于范围查询和隔离"""
        return f"{self.user_id}:{self.session_id}"

    @model_validator(mode="after")
    def validate_round(self) -> AppendMemoryRequest:
        """至少一条消息，且每条正文非空。"""
        if not self.messages:
            raise ValueError("append requires at least one message")
        if not all(message.content for message in self.messages):
            raise ValueError("append requires non-empty content for each message in the round")
        return self


class AppendEventRequest(BaseModel):
    """对外写入契约（v2）：一次 append 一条原始事件。

    事件的 ``event_id`` 同时是幂等锚点，必须全局唯一（ADR-0005 /
    ADR-0008）。批量写入用多次 append 实现，不引入批次 ID。
    """

    model_config = ConfigDict(populate_by_name=True, use_enum_values=False, extra="forbid")

    request_id: IdStr = Field(description="调用方请求 ID，用于链路追踪和幂等排查。")
    user_id: IdStr = Field(description="用户 ID；L1/L2/L3 读写都以该用户维度隔离。")
    session_id: IdStr = Field(description="会话 ID；L1/L2 使用该会话维度维护上下文和摘要。")
    event: SourceEvent = Field(description="要写入的原始事件。")
    namespace: str = Field(
        default=DEFAULT_NAMESPACE,
        description="记忆作用域标签（企业/应用/助手/垂类），同一 user 的不同 namespace 互不可见。",
    )
    memory_type: str | None = Field(
        default=None,
        description="记忆类型名；必须是该 namespace 已注册的类型，未注册直接报错。",
    )
    round_index: int | None = Field(default=None, description="会话内序号；无序号时可为空。")
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="调用方附加元数据；只用于索引和后端 metadata，不应放入密钥或大对象。",
    )
    access_grant: AccessGrant | None = Field(
        default=None,
        description=(
            "可见性标签（ADR-0022）。落成 metadata 的顶层标量，因此能拼进"
            "向量库的检索过滤条件。不传 = 未打标（准入开启时对所有人不可见）。"
        ),
    )

    @field_validator("namespace")
    @classmethod
    def _check_namespace(cls, value: str) -> str:
        return _validate_namespace(value)

    @field_validator("user_id", "session_id", "request_id")
    @classmethod
    def _reject_empty_or_whitespace(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("required id field must be non-empty")
        return value

    @field_validator("metadata", mode="before")
    @classmethod
    def enforce_metadata_size(cls, value: Any) -> Any:
        if value is None:
            return value
        if not isinstance(value, dict):
            return value
        return _validate_metadata_size(value)

    def to_internal(self) -> AppendMemoryRequest:
        """翻译成内部轮次模型：一条事件 = 一轮一条消息。

        记忆类型走 metadata，内部的类型解析优先读请求字段、其次读
        metadata，两者等价。
        """
        metadata = dict(self.metadata)
        if self.memory_type:
            metadata["memory_type"] = self.memory_type
        return AppendMemoryRequest(
            request_id=self.request_id,
            user_id=self.user_id,
            session_id=self.session_id,
            round_id=self.event.event_id,
            messages=[
                MemoryMessage(
                    message_id=self.event.event_id,
                    role=self.event.role,
                    content=self.event.payload,
                    timestamp=self.event.occurred_at,
                )
            ],
            source_timestamp=self.event.occurred_at,
            round_index=self.round_index,
            namespace=self.namespace,
            metadata=metadata,
            access_grant=self.access_grant,
        )


class RecallMemoryRequest(BaseModel):
    """召回请求。

    原来有 intent 轴（CHAT / SENSITIVE），已删除：枚举只有两个值，
    SENSITIVE 在 service 里无条件 raise —— 连本地安全的 L1/L2 都不返回。
    那是 fail-useless 不是 fail-closed（把「更安全」和「什么都不给」混为一谈）。
    隐私诉求由调用方自己决定要不要带上敏感内容，Phase 2 用「负面记忆标记」实现。

    ``requester`` 是**请求者的授权身份**（ADR-0022）：准入层靠它判定
    「哪些记忆对这个人可见」。授权模型由调用方提供 —— Thinkback 不内置
    「医疗」「办公」这类领域规则（ADR-0022 §3）。

    **装了准入层但不传 ``requester`` ⇒ fail-closed**：短路返回空 ``items`` +
    ``suggested_action: refuse`` + ``degraded``（原因
    ``admission_requester_missing``），且**不碰引擎** —— 没身份就拼不出过滤
    条件，发一次查询就是越权召回。

    这与「压根没装准入层」（部署方显式选择不启用，行为不变）是两件事：
    装了就要求身份，不给就拒绝。
    """

    model_config = ConfigDict(extra="forbid")

    user_id: IdStr = Field(description="用户 ID；召回结果只返回该用户范围内的记忆。")
    session_id: IdStr = Field(description="当前会话 ID；用于召回 L1 和 L2 会话上下文。")
    query: str = Field(description="本次召回查询文本；会传给 L3 后端做语义检索。")
    l3_limit: int = Field(default=5, ge=0, le=50, description="L3 语义检索最多返回条数。")
    l3_score_threshold: float = Field(
        default=0.5,
        ge=0.0,
        le=1.0,
        description="L3 语义检索分数阈值，范围 0 到 1。",
    )
    token_budget: int = Field(
        default=1200,
        ge=100,
        le=12000,
        description="返回记忆内容的粗略 token 预算，用于裁剪召回结果。",
    )
    namespace: str = Field(
        default=DEFAULT_NAMESPACE,
        description="记忆作用域标签；只召回该 namespace 下的长期记忆。",
    )
    requester: Requester | None = Field(
        default=None,
        description=(
            "请求者的授权身份；不传则不启用准入层。"
            "启用后，可见性判定由注入的准入层执行（ADR-0022）。"
        ),
    )

    @field_validator("namespace")
    @classmethod
    def _check_namespace(cls, value: str) -> str:
        return _validate_namespace(value)

    @field_validator("user_id", "session_id")
    @classmethod
    def _reject_empty_or_whitespace(cls, value: str) -> str:
        """防御纵深：阻断空 user_id / session_id（query 允许空，向后端传空查询）。"""
        if not value or not value.strip():
            raise ValueError("required id field must be non-empty")
        return value


class DeleteMemoryRequest(BaseModel):
    """删除请求

    三种 ``scope``：
    - ``MEMORY``：单条删除，必须提供 ``memory_id``，不允许带 ``session_id``。
    - ``SESSION``：单会话删除，必须提供 ``session_id``，不允许带 ``memory_id``。
    - ``ALL``：用户全局删除，``memory_id`` 和 ``session_id`` 都必须为空。

    ``operation_id`` 是删除级幂等键，重复提交会被合并到同一后台任务。
    """

    model_config = ConfigDict(extra="forbid")

    request_id: IdStr = Field(description="调用方请求 ID，用于链路追踪。")
    user_id: IdStr = Field(description="用户 ID；删除操作只能影响该用户范围内的记忆。")
    scope: DeleteScope = Field(description="删除范围：单条记忆、单会话或用户全局。")
    operation_id: IdStr = Field(description="删除操作 ID；重复提交同一 operation_id 会做幂等处理。")
    memory_id: IdStr | None = Field(default=None, description="单条删除时必填的业务记忆 ID。")
    session_id: IdStr | None = Field(default=None, description="会话删除时使用的会话 ID。")
    namespace: str = Field(
        default=DEFAULT_NAMESPACE,
        description="记忆作用域标签；只删除该 namespace 下的记忆。",
    )
    stop_processing: bool = Field(
        default=False,
        description=(
            "显式声明停止处理（ADR-0026）：不召回、不派生、不进摘要；"
            "擦除时与指纹扫描组合可声明 processing_stopped 档。"
        ),
    )

    @field_validator("namespace")
    @classmethod
    def _check_namespace(cls, value: str) -> str:
        return _validate_namespace(value)

    @field_validator("user_id", "request_id", "operation_id")
    @classmethod
    def _reject_empty_or_whitespace(cls, value: str) -> str:
        """防御纵深：阻断空串/纯空白 user_id / request_id / operation_id。

        admin web govern.tsx 已在 UI 层 trim 后判 length>0（deleteReady 校验），
        但 gRPC、curl、SDK 等非 web 入口可能绕过；这里 server-side 兜底。
        """
        if not value or not value.strip():
            raise ValueError("required id field must be non-empty")
        return value

    @model_validator(mode="after")
    def validate_scope_identifiers(self) -> DeleteMemoryRequest:
        if self.scope is DeleteScope.MEMORY and not self.memory_id:
            raise ValueError("memory_id is required for memory deletion")
        if self.scope is DeleteScope.MEMORY and self.session_id is not None:
            raise ValueError("memory deletion must not include session_id")
        if self.scope is DeleteScope.SESSION and not self.session_id:
            raise ValueError("session_id is required for session deletion")
        if self.scope is DeleteScope.SESSION and self.memory_id is not None:
            raise ValueError("session deletion must not include memory_id")
        if self.scope is DeleteScope.ALL and self.memory_id is not None:
            raise ValueError("all deletion must not include memory_id")
        if self.scope is DeleteScope.ALL and self.session_id is not None:
            raise ValueError("all deletion must not include session_id")
        return self


class UpdateMemoryRequest(BaseModel):
    """编辑请求

    通过 ``operation_id`` 实现幂等；``content`` 必须非空（去除首尾空白后判断）。
    编辑同步写入后端 + 本地索引，并把相关 L1/L2 fail-safe 置脏。
    """

    model_config = ConfigDict(extra="forbid")

    request_id: IdStr = Field(description="调用方请求 ID，用于链路追踪。")
    user_id: IdStr = Field(description="用户 ID；编辑只能影响该用户范围内的长期记忆。")
    operation_id: IdStr = Field(description="编辑操作 ID；重复提交同一 operation_id 会做幂等处理。")
    memory_id: IdStr = Field(description="要编辑的业务记忆 ID，必须来自管理列表或召回结果。")
    content: str = Field(
        min_length=1,
        description="编辑后的长期记忆正文；服务端会去除首尾空白。",
    )
    memory_type: MemoryType | None = Field(default=None, description="可选的新记忆分类。")
    memory_type_name: str | None = Field(
        default=None,
        description="完整记忆类型名（namespace 类型注册表里的名称，如 state "
        "或行业自定义类型）。与 memory_type 同时给出时以此为准。",
    )
    namespace: str = Field(
        default=DEFAULT_NAMESPACE,
        description="记忆作用域标签；只更新该 namespace 下的记忆。",
    )

    @field_validator("namespace")
    @classmethod
    def _check_namespace(cls, value: str) -> str:
        return _validate_namespace(value)

    @field_validator("user_id", "request_id", "operation_id", "memory_id")
    @classmethod
    def _reject_empty_or_whitespace(cls, value: str) -> str:
        """防御纵深：阻断空串/纯空白 ID。

        admin web govern.tsx 已在 UI 层做 length>0 校验（updateReady），
        但 gRPC / curl / SDK 等非 web 入口可能绕过；这里 server-side 兜底。
        """
        if not value or not value.strip():
            raise ValueError("required id field must be non-empty")
        return value

    @field_validator("content")
    @classmethod
    def strip_and_validate_content(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("memory update requires non-empty content")
        return stripped


class RebuildMemoryRequest(BaseModel):
    """重建请求

    用于从回合流水重新生成 L2 摘要和/或 L3 索引。可通过 ``history_version``
    与外部历史源做一致性校验，避免读到陈旧历史。
    """

    model_config = ConfigDict(extra="forbid")

    request_id: IdStr = Field(description="调用方请求 ID，用于链路追踪。")
    user_id: IdStr = Field(description="用户 ID；重建只处理该用户范围内的记忆。")
    operation_id: IdStr = Field(description="重建操作 ID；重复提交同一 operation_id 会做幂等处理。")
    session_id: IdStr | None = Field(
        default=None, description="指定会话重建；为空时按用户范围重建。"
    )
    history_version: str | None = Field(
        default=None,
        description="外部历史源版本；提供时会与当前历史版本校验一致性。",
    )
    rebuild_l2: bool = Field(default=True, description="是否重建 L2 阶段摘要。")
    rebuild_l3: bool = Field(default=True, description="是否重建 L3 长期记忆索引。")
    namespace: str = Field(
        default=DEFAULT_NAMESPACE,
        description="记忆作用域标签；只重建该 namespace 下的记忆。",
    )

    @field_validator("namespace")
    @classmethod
    def _check_namespace(cls, value: str) -> str:
        return _validate_namespace(value)

    @field_validator("user_id", "request_id", "operation_id")
    @classmethod
    def _reject_empty_or_whitespace(cls, value: str) -> str:
        """防御纵深：阻断空串/纯空白 user_id / request_id / operation_id。

        前端 govern.tsx 已经在 UI 层做了 trim+length>0 校验（rebuildReady / deleteReady），
        但 admin web 之外的入口（gRPC、curl、SDK）依然可能发空串进来。
        这里再补一刀避免 backend 静默接受空 user_id 触发空范围重建任务。
        """
        if not value or not value.strip():
            raise ValueError(
                f"{cls.__name__.replace('MemoryRequest', '').lower()} field must be non-empty"
            )
        return value


class MemoryItem(BaseModel):
    """单条召回记忆项

    ``layer`` 表示来源层级（L1/L2/L3），``content`` 为记忆正文。
    Thinkback **不做自动脱敏**：正文是调用方写入时的原文，调用方若需要
    脱敏必须在写入前完成。
    L3 召回额外提供 ``memory_id`` 与 ``score``，用于调用方做来源回溯和置信度筛选。
    ``recall_count`` / ``last_recalled_at`` 仅 L3 有值，用于 S1 强度排序
    (recency × frequency)。
    """

    layer: str = Field(description="记忆来源层级：L1、L2 或 L3。")
    content: str = Field(description="召回给上游模型使用的记忆文本。")
    source: str = Field(
        default="",
        max_length=ID_MAX_LENGTH,
        description="记忆来源标识，例如 round_id、summary_id 或 mem0。",
    )
    memory_id: IdStr | None = Field(
        default=None, description="L3 记忆的业务记忆 ID；非 L3 可为空。"
    )
    score: float | None = Field(default=None, description="L3 语义检索分数；非 L3 可为空。")
    rerank_score: float | None = Field(
        default=None,
        description=(
            "L3 引擎给出的重排分（ADR-0038）。**只有引擎自己给了才非空** —— "
            "服务层不自己编相关性判断。没有它时 L3 仍按引擎综合分排序。"
        ),
    )
    metadata: dict[str, Any] = Field(default_factory=dict, description="召回项附加元数据。")
    recall_count: int = Field(
        default=0,
        ge=0,
        description="累计召回次数；非 L3 为 0。S1 强度排序 (recency × frequency) 输入。",
    )
    last_recalled_at: datetime | None = Field(
        default=None,
        description="最近一次召回时间；非 L3 为 None。S1 强度排序 (recency × frequency) 输入。",
    )
    valid_at: datetime | None = Field(
        default=None,
        description="事实生效时间；仅 L3 有值。同槽位冲突消解的仲裁依据（最新事实胜出）。",
    )


class ManagedMemoryItem(BaseModel):
    """可管理的长期记忆详情

    用于 ``/items``、``/items/{id}`` 与 ``/update`` 的返回结构，
    暴露给客户端做"我的记忆"列表查看与人工编辑。
    """

    memory_id: IdStr = Field(description="L3 业务记忆 ID，可用于编辑或删除。")
    content: str = Field(description="当前长期记忆正文。")
    status: MemoryStatus = Field(description="业务索引状态；只有 ACTIVE 会进入召回。")
    source_type: SourceType = Field(description="记忆来源类型。")
    data_classification: DataClassification = Field(description="数据敏感等级。")
    memory_type: MemoryType | None = Field(
        default=None, description="内置记忆分类；自定义类型为空。"
    )
    memory_type_name: str | None = Field(
        default=None,
        description="完整记忆类型名（namespace 类型注册表里的原始名称，"
        "如 state / commitment / 行业自定义类型）。",
    )
    backend_categories: list[str] = Field(
        default_factory=list,
        description="后端返回或调用方提供的分类标签。",
    )
    policy_version: str | None = Field(
        default=None,
        description="产生这条记忆时的类型注册表策略版本（ADR-0009）；旧数据可能为空。",
    )
    extraction_prompt_version: str | None = Field(
        default=None,
        description="产生这条记忆时的抽取指令版本（ADR-0009）；未知时为空。",
    )
    extractor: str | None = Field(
        default=None,
        description="产生这条记忆的抽取方式（mem0 / none 等）。",
    )
    suppressed_reason: str | None = Field(
        default=None,
        description=(
            "为何不可召回（例如同槽位被新事实覆盖、decay 抑制、人工下架）；ACTIVE 记忆为空。"
        ),
    )
    erased_tier: str | None = Field(
        default=None,
        description="若这条记忆已被擦除，留下的是哪一档（如 logical / backup_expiry）；否则为空。",
    )
    processing_stopped: bool = Field(
        default=False,
        description="是否已显式停止处理（ADR-0026）：不可召回、不派生、不参与冲突裁决。",
    )
    trust_level: str | None = Field(
        default=None,
        description="服务端推导的信任等级（trusted / untrusted / system / quarantined）。",
    )
    quarantined: bool = Field(
        default=False,
        description="是否被隔离/标记投毒（信任治理）：不进入召回与派生链路。",
    )


class AppendMemoryResponse(BaseModel):
    """写入响应

    同步模式下 ``status`` 反映 L3 真实落盘结果（completed / already_done）；
    异步模式下返回 ``accepted``：写入已受理并在后台执行，完成状态要查任务。
    """

    status: str = Field(
        description="写入结果状态：completed（同步落盘完成）/accepted（异步已受理）/already_done/running/failed。"
    )
    task_id: str = Field(description="对应的记忆写入任务 ID。")
    round_id: str = Field(description="本次写入的对话轮次 ID。")
    l3_events: list[dict[str, Any]] = Field(default_factory=list, description="L3 写入事件摘要。")


class RecallMemoryResponse(BaseModel):
    """召回响应

    ``degraded=True`` 时表示发生了降级（典型场景：L3 后端不可用，只返回 L1/L2）；
    ``degradation_reasons`` 给出降级原因供调用方排查。

    **动作语义**（``suggested_action``，ADR-0023）是**建议**，不是决定：最终
    说什么由调用方决定，因为「这次该不该答」是业务判断，只有应用知道。
    Thinkback 提供的是「召回到什么、请求者有权看多少」的依据。

    ``degraded`` 与 ``suggested_action`` 是**两个正交维度**：前者说「服务没
    做好」（引擎挂了、召回不全），后者说「服务做好了，且明确告知这次该
    怎么说」。两者可以同时发生（降级召回 + 建议 no_memory）。
    """

    status: str = Field(description="召回结果状态。")
    degraded: bool = Field(default=False, description="是否发生降级召回。")
    degradation_reasons: list[str] = Field(default_factory=list, description="降级原因列表。")
    items: list[MemoryItem] = Field(default_factory=list, description="召回到的记忆条目。")
    suggested_action: SuggestedAction = Field(
        default=SuggestedAction.NO_MEMORY,
        description=(
            "建议的作答动作（ADR-0023）。"
            "answer=正常作答；answer_redacted=只给高层摘要；"
            "refuse=请求者无权访问（我知道但你不能看）；"
            "no_memory=没有相关记忆（我没记住）。"
        ),
    )
    filtered_out: int = Field(
        default=0,
        ge=0,
        description=(
            "因准入被挡掉的条数（ADR-0022）。**只含条数，不含内容** —— "
            "被挡的内容绝不能出现在响应里。但条数本身也是信息：严格的场景"
            "连条数都不该给，那一档由准入层决定。"
        ),
    )


class EraseProofDetail(BaseModel):
    """擦除证明的对外形态（ADR-0020）。

    这份东西的用途是**给第三方核验**，所以形态按「核对者需要什么」组织：

    - ``content_digests``：被擦内容的带盐 SHA-256，**按存储位置分列**。
      每条标明它对应哪个位置的哪段内容（向量库里是抽取后的事实，L1 轮次里
      是用户原话 —— 两者内容不同，不分列就对不上）。
    - ``scans``：每个存储位置的扫描结论，**三态**（未找到 / 找到 / 扫不了）。
      「扫不了」必须说出来 —— 把「没找到」与「没看」混成一个状态，
      证明就失去了意义。
    - ``residual_locations``：仍可能留有原文的位置。**这是最重要的一栏**，
      它决定这份证明能不能用来回应「删干净了吗」。

    证明**不含原文**，也不含可反推原文的信息。
    """

    version: str = Field(default="1", description="证明格式版本。")
    operation_id: str = Field(description="擦除操作 ID，可回溯到任务与审计行。")
    operator: str = Field(description="操作人。")
    scope: str = Field(description="擦除范围：MEMORY / SESSION / ALL。")
    generated_at: str = Field(description="生成时刻（UTC，ISO 8601）。")
    affected_memories: int = Field(default=0, description="被擦除的记忆条数。")
    memory_ids: list[str] = Field(default_factory=list, description="被擦除的后端记录 ID。")
    content_digests: list[dict[str, str]] = Field(
        default_factory=list,
        description="被擦内容的带盐散列，按存储位置分列（location + salt:hexdigest）。",
    )
    scans: list[dict[str, Any]] = Field(
        default_factory=list,
        description=(
            "各存储位置的扫描结论（location / outcome / residual_count / detail / "
            "checked_at / method）。"
        ),
    )
    residual_locations: list[str] = Field(
        default_factory=list, description="仍可能留有原文的存储位置。"
    )
    tier: str = Field(
        description=(
            "达成的擦除档位（unreachable / logical / physical / backup_expiry / processing_stopped）。"
        )
    )
    engine_rows_purged: int = Field(default=0, description="引擎侧实际清除的行数。")
    verified_at: str = Field(
        default="", description="复核时刻（UTC ISO 8601）——结论在什么时刻成立。"
    )
    verified_method: str = Field(default="", description="复核方法——怎么验的。")
    attestation_level: str = Field(
        default="service_attested",
        description=(
            "证明等级：service_attested = 服务进程内自证；"
            "independently_verifiable = 可由独立扫描器复算。"
        ),
    )
    user_id: str = Field(default="", description="擦除作用域的用户 ID（独立扫描定位用）。")
    namespace: str = Field(default="", description="擦除作用域的 namespace（独立扫描定位用）。")
    local_memory_ids: list[str] = Field(
        default_factory=list, description="被擦除的本地业务记忆 ID 列表。"
    )
    round_ids: list[str] = Field(default_factory=list, description="被擦除的 L1 轮次 ID 列表。")
    sessions: list[str] = Field(default_factory=list, description="被擦除的会话作用域 ID 列表。")
    engine_id: str = Field(
        default="",
        description=(
            "产出这份证明的引擎 id（mem0 / hindsight / …）。"
            "独立核验器据此选扫描实现 —— 引擎对不上时报「扫不了」，"
            "不能拿另一个引擎的扫描器冒充「没找到」。"
        ),
    )
    scanner_version: str = Field(default="1", description="扫描器与证明生成协议版本。")
    processing_stopped: bool = Field(
        default=False, description="本次擦除是否显式声明停止处理（ADR-0026）。"
    )
    processing_stopped_at: str = Field(
        default="", description="停止处理生效时刻（UTC ISO 8601）；未声明时为空。"
    )
    notes: list[str] = Field(default_factory=list, description="补充说明。")


class ComplianceMemoryEntry(BaseModel):
    """记忆谱系导出中的一条记忆（ADR-0020 §2(c)，可离线核验）。"""

    memory_id: str = Field(description="本地业务记忆 ID。")
    content_digest: str = Field(
        description="记忆正文的带盐 SHA-256（salt:hexdigest）；证明不含原文。"
    )
    status: MemoryStatus = Field(description="记忆状态。")
    source_type: SourceType = Field(description="记忆来源类型。")
    data_classification: DataClassification = Field(description="数据敏感等级。")
    memory_type: str | None = Field(default=None, description="记忆类型名。")
    policy_version: str | None = Field(default=None, description="产生该记忆的策略版本。")
    extraction_prompt_version: str | None = Field(
        default=None, description="产生该记忆的抽取指令版本。"
    )
    extractor: str | None = Field(default=None, description="抽取方式。")
    valid_at: datetime | None = Field(default=None, description="事实生效时刻。")
    expires_at: datetime | None = Field(default=None, description="TTL 到期时刻。")
    recorded_at: datetime | None = Field(default=None, description="写入本地索引的时刻。")
    source_refs: list[dict[str, str]] = Field(
        default_factory=list, description="来源回合引用（session_id / round_id）。"
    )
    erased_tier: str | None = Field(default=None, description="该记忆已被擦除时记录的擦除档位。")
    processing_stopped: bool = Field(default=False, description="是否已停止处理（ADR-0026）。")
    suppressed_reason: str | None = Field(default=None, description="不可召回原因。")
    trust_level: str | None = Field(default=None, description="服务端推导的信任等级。")
    quarantined: bool = Field(default=False, description="是否被隔离/标记投毒。")
    last_recalled_at: datetime | None = Field(default=None, description="最近一次被召回的时刻。")
    recall_count: int = Field(default=0, description="累计被召回次数。")


class ComplianceExportResponse(BaseModel):
    """记忆谱系导出：一次调用导出一份可离线核验的记忆谱系报告（ADR-0020 §2(c)）。

    报告回答四件事：有哪些记忆、各自由哪版策略产生、保留到什么时候、
    擦除到什么档位。擦除证明以原样 proof 附上，核对者可独立复算散列。
    """

    version: str = Field(default="1", description="报告格式版本。")
    generated_at: datetime = Field(description="生成时刻（UTC）。")
    user_id: str = Field(description="导出的用户 ID。")
    namespace: str = Field(description="导出的 namespace。")
    attestation_level: str = Field(
        default="service_attested",
        description="报告等级；服务生成时固定为 service_attested。",
    )
    memories: list[ComplianceMemoryEntry] = Field(
        default_factory=list, description="该作用域内的记忆条目与谱系。"
    )
    erase_proofs: list[dict[str, Any]] = Field(
        default_factory=list, description="该作用域的擦除证明（原样附上，供离线核验）。"
    )
    retention_policy: dict[str, Any] = Field(
        default_factory=dict, description="保留期作业配置摘要（宽限期 / 批次等）。"
    )


class EraseTierDetail(BaseModel):
    """擦除档位的对外声明（ADR-0020）。

    四档与 ADR-0001 一致：

    - ``unreachable``：**不可召回**。记录仍在（可能带墓碑），但不再能被检索到。
    - ``logical``：**逻辑删除**。记录已标记删除，原始内容可能仍在某个存储
      位置（引擎历史、trace、备份）。
    - ``physical``：**物理擦除**。原文已从服务可控的**每一个**存储位置清除，
      且经复核确认不再存在。
    - ``backup_expiry``：**备份过期**。服务侧已尽力清除，但备份/快照里的
      原文只能等保留期到期。**这是第四档，且它不宣称「已擦除」。**
    - ``processing_stopped``：**停止处理**（ADR-0026）。原文可能仍在存储/
      备份中，但已被显式标记为停止除存储外的全部处理（不召回、不派生）。
      仅在服务可控位置扫描干净、只剩不可控备份面且确有停止处理标记时使用。

    ``residual_locations`` 列出**已知仍可能留有原文的位置**。这是这份声明
    存在的意义：只说「擦除完成」而不说清哪里还有，等于没说。
    """

    tier: str = Field(
        description=(
            "擦除档位：unreachable / logical / physical / backup_expiry / processing_stopped。"
        )
    )
    #: 已知仍可能留有原文的位置（引擎历史、LLM trace、备份快照…）。
    residual_locations: list[str] = Field(
        default_factory=list, description="已知仍可能留有原文的存储位置。"
    )
    #: 复核结论：True = 已确认目标不可召回；False = 未能证明；None = 未复核。
    verified: bool | None = Field(default=None, description="是否已复核确认不可召回。")
    #: 本次清掉的引擎侧历史行数（事实抽取历史 / 原始消息）。
    engine_rows_purged: int = Field(default=0, description="引擎侧实际清除的历史行数。")


class DeleteMemoryResponse(BaseModel):
    """删除响应

    ``status`` 取值：
    - ``completed``：本次删除已成功完成。
    - ``running``：删除任务仍在后台运行（异步或重试路径）。
    - ``already_done``：同 ``operation_id`` 之前已经完成，复用结果。
    - ``failed``：重试预算耗尽（dead_letter），客户端应停止重试。

    ``erase_tier`` 是**擦除到什么档的对外声明**（ADR-0020）。它不是「删成功
    了吗」——``status`` 回答那个；它回答的是「数据现在还在哪些地方」。
    """

    status: str = Field(description="删除结果状态，例如 completed、running 或 already_done。")
    task_id: str = Field(description="对应的删除任务 ID。")
    affected_memories: int = Field(default=0, description="本次删除影响的记忆数量。")
    summary_state: SummaryState | None = Field(default=None, description="删除后的摘要状态。")
    erase_tier: EraseTierDetail | None = Field(
        default=None,
        description="擦除档位的对外声明（ADR-0020）。抑制操作不涉及物理擦除，故为 None。",
    )
    erase_proof: EraseProofDetail | None = Field(
        default=None,
        description=(
            "擦除证明（ADR-0020 / ADR-0024）：服务签发、带盐散列与逐位置扫描结论；"
            "attestation_level=service_attested 时由独立核验器（thinkback-verify-erase）"
            "离线复算。"
        ),
    )


class ListMemoriesResponse(BaseModel):
    """记忆管理列表响应

    返回用户在 L3 范围内的所有可管理长期记忆（含 ACTIVE 之外的状态），
    系统级墓碑（delete-all / delete-session / deleted-source）会被服务端过滤掉。
    """

    status: str = Field(description="查询结果状态。")
    items: list[ManagedMemoryItem] = Field(default_factory=list, description="可管理长期记忆列表。")


class GetMemoryResponse(BaseModel):
    """单条记忆详情响应。"""

    status: str = Field(description="查询结果状态。")
    memory: ManagedMemoryItem = Field(description="可管理长期记忆详情")
    lineage: dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "单条记忆的来源谱系：source_refs、来源回合引用、策略/抽取版本、"
            "当前状态与抑制原因、擦除档位、时间戳。"
        ),
    )


class UpdateMemoryResponse(BaseModel):
    """编辑响应

    返回编辑后的记忆详情，并将相关 L2 摘要标记为 ``DIRTY`` 以触发下一次重建。
    """

    status: str = Field(description="编辑结果状态，例如 completed、running 或 already_done。")
    task_id: str = Field(description="对应的编辑任务 ID。")
    memory: ManagedMemoryItem = Field(description="编辑后的长期记忆详情。")
    summary_state: SummaryState | None = Field(default=None, description="编辑后的摘要状态。")


class RebuildMemoryResponse(BaseModel):
    """重建响应

    ``rebuilt_l2`` / ``rebuilt_l3`` 反映请求参数中实际触发的层级；
    当任务处于 running 状态时返回请求参数值，完成后再返回真实结果。
    """

    status: str = Field(description="重建结果状态，例如 completed、running 或 already_done。")
    task_id: str = Field(description="对应的重建任务 ID。")
    rebuilt_l2: bool = Field(description="本次请求是否重建了 L2。")
    rebuilt_l3: bool = Field(description="本次请求是否重建了 L3。")


class TaskResponse(BaseModel):
    """后台任务查询响应

    适用于写、删、改、重建等长生命周期任务的查询；
    ``result`` 中包含任务特有的结果字段（例如 affected_count、l3_extract_task_ids）。
    """

    task_id: str = Field(description="后台任务 ID。")
    request_id: str = Field(description="创建该任务的调用方请求 ID。")
    op_type: OperationType = Field(description="任务操作类型。")
    status: TaskStatus = Field(description="任务当前状态。")
    scope: dict[str, Any] = Field(description="任务作用域摘要，例如 user_id、session_id。")
    last_error: str | None = Field(default=None, description="任务失败时记录的错误信息。")
    result: dict[str, Any] = Field(default_factory=dict, description="任务完成后的结果摘要。")
    retry_count: int = Field(default=0, description="重试次数（治理台 retry 色阶用）。")


class AdminMemoryItem(BaseModel):
    """治理台记忆检索条目（本地索引视图，只读）。"""

    memory_id: str = Field(description="本地业务记忆 ID。")
    backend_memory_id: str = Field(description="L3 后端（mem0）记忆 ID 反链。")
    user_id: str = Field(description="用户维度。")
    memory_scope_id: str = Field(description="范围维度。")
    memory_text: str = Field(description="记忆文本。")
    memory_status: MemoryStatus = Field(description="记忆状态。")
    memory_type: str | None = Field(default=None, description="记忆分类。")
    data_classification: str = Field(default="normal", description="敏感等级。")
    source_refs: list[dict[str, str]] = Field(default_factory=list, description="来源回合引用。")
    valid_at: datetime | None = Field(default=None, description="事实生效时刻（双时态）。")
    invalid_at: datetime | None = Field(default=None, description="事实失效时刻（双时态）。")
    expires_at: datetime | None = Field(
        default=None,
        description=(
            "TTL 到期时刻（None=永不过期）。治理台保留过期条目以便查看与擦除，"
            "但状态不会自动变成 DELETED——是否已到期看这个字段。"
        ),
    )
    last_recalled_at: datetime | None = Field(
        default=None, description="最近召回时刻（None=从未召回）。"
    )
    recall_count: int = Field(default=0, description="累计召回次数。")
    conflict_slot: str | None = Field(
        default=None, description="冲突槽位（由记忆文本派生，治理台展示用）。"
    )
    policy_version: str | None = Field(default=None, description="产生该记忆的策略版本。")
    extraction_prompt_version: str | None = Field(
        default=None, description="产生该记忆的抽取指令版本。"
    )
    extractor: str | None = Field(default=None, description="抽取方式。")
    suppressed_reason: str | None = Field(
        default=None, description="不可召回的原因（ACTIVE 为空）。"
    )
    erased_tier: str | None = Field(default=None, description="该记忆被擦除时记录的档位。")
    processing_stopped: bool = Field(default=False, description="是否已停止处理（ADR-0026）。")
    trust_level: str | None = Field(default=None, description="服务端推导的信任等级。")
    quarantined: bool = Field(default=False, description="是否被隔离/标记投毒。")


class L3BackgroundStatusResponse(BaseModel):
    """L3 后台队列状态响应

    用于运维/监控端点查看 L3 写入线程池、待处理任务数和剩余容量，
    方便判断是否需要扩容或是否被 mem0 拖慢。
    """

    write_mode: str = Field(description="L3 写入模式，例如 async 或 sync。")
    executor_workers: int = Field(description="L3 后台执行器线程数。")
    max_pending_tasks: int = Field(description="L3 后台写入队列最大容量。")
    pending_write_tasks: int = Field(description="当前待完成的 L3 后台写入任务数。")
    cleanup_tasks: int = Field(description="当前待完成的 L3 后台清理任务数。")
    available_capacity: int = Field(description="L3 后台写入队列剩余容量。")


class MemoryTypeInfo(BaseModel):
    """一个已注册的记忆类型的策略摘要。

    供接入方（企业 AI 助手）在**运行时**发现「这个 namespace 能写哪些类型、
    各自的策略是什么」—— 否则它只能去读服务端的 profile 文件或写死了类型名。
    """

    name: str = Field(description="记忆类型名；写入时作为 memory_type 传入。")
    description: str = Field(description="类型说明（仅供人阅读，不参与行为）。")
    extractor: str = Field(description="抽取方式：mem0 = 交给引擎抽取；none = 不抽取。")
    source_roles: list[str] = Field(description="允许作为该类型来源的事件角色。")
    conflict: str = Field(description="同属性冲突策略：overwrite / append / none。")
    retention: str = Field(description="保留策略：forever / ttl。")
    ttl_days: int | None = Field(default=None, description="TTL 天数（retention=ttl 时有值）。")
    classification: str = Field(
        description="数据分类：normal / personal / sensitive / restricted。"
    )
    review_required: bool = Field(description="是否需要审批后才能被召回。")
    recall_budget: int | None = Field(default=None, description="该类型的 token 预算上限。")
    extraction_prompt_version: str = Field(description="抽取指令版本（无指令文件时为 default）。")


class ListMemoryTypesResponse(BaseModel):
    """某 namespace 下已注册的记忆类型清单。"""

    status: str = Field(description="查询结果状态。")
    namespace: str = Field(description="该清单所属的命名空间。")
    policy_version: str = Field(description="类型注册表的策略版本。")
    types: list[MemoryTypeInfo] = Field(default_factory=list, description="已注册的记忆类型。")
    conflict_policy_warnings: list[dict[str, Any]] = Field(
        default_factory=list,
        description="机器可读的冲突策略告警（overwrite 但缺少 per-type 抽取指令）。",
    )
