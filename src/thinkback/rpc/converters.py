"""Proto ↔ pydantic schema conversion helpers.

集中放置 protobuf 与 pydantic schema 之间的转换函数，目的是：
- 把 enum 映射放在文件顶部，避免散落各处；
- 让 servicer 层只关心业务编排，不再纠缠数据类型转换；
- 单元测试可以脱离 gRPC 直接覆盖转换函数。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from thinkback.domain.admission import AccessGrant, Requester, Visibility
from thinkback.infra.config import get_settings
from thinkback.memory.schemas import (
    DEFAULT_NAMESPACE,
    AppendEventRequest,
    DataClassification,
    DeleteMemoryRequest,
    DeleteScope,
    GetMemoryResponse,
    ListMemoriesResponse,
    ListMemoryTypesResponse,
    ManagedMemoryItem,
    MemoryStatus,
    MemoryType,
    OperationType,
    RebuildMemoryRequest,
    RebuildMemoryResponse,
    RecallMemoryRequest,
    SourceEvent,
    SourceType,
    SummaryState,
    TaskResponse,
    TaskStatus,
    UpdateMemoryRequest,
)
from thinkback.rpc import memory_pb2 as pb

# ── gRPC ↔ HTTP 的取值口径（必须与 memory/schemas.py 的 RecallMemoryRequest 一致）──
#
# proto3 的标量字段没有 presence：分不清「客户端没传」与「客户端传了 0」。
# 约定：**0 / 0.0 一律按「没传」处理**，取 HTTP 侧的默认值；越界值直接报错
# （HTTP 侧是 422，gRPC 侧是 INVALID_ARGUMENT），不静默夹取 —— 静默夹取会让
# 调用方以为自己拿到了 50 条，实际拿到的是被悄悄改过的值。
L3_LIMIT_DEFAULT = 5
L3_LIMIT_MAX = 50
L3_SCORE_THRESHOLD_DEFAULT = 0.5
TOKEN_BUDGET_DEFAULT = 1200
TOKEN_BUDGET_MIN = 100
TOKEN_BUDGET_MAX = 12000


def resolve_l3_limit(value: int) -> int:
    """gRPC 的 l3_limit → HTTP 同口径（默认 5、上限 50）。"""

    if value == 0:
        return L3_LIMIT_DEFAULT
    if value < 0 or value > L3_LIMIT_MAX:
        raise ValueError(f"l3_limit must be between 0 and {L3_LIMIT_MAX}, got {value}")
    return value


def resolve_l3_score_threshold(value: float) -> float:
    """gRPC 的 l3_score_threshold → HTTP 同口径（默认 0.5、范围 0-1）。

    原实现直接透传 proto 的 0.0 默认值，等于「不过滤」—— HTTP 侧是 0.5，
    两边对同一条记忆的召回结果不同。
    """

    if value == 0.0:
        return L3_SCORE_THRESHOLD_DEFAULT
    if value < 0.0 or value > 1.0:
        raise ValueError(f"l3_score_threshold must be between 0.0 and 1.0, got {value}")
    return value


def resolve_token_budget(value: int) -> int:
    """gRPC 的 token_budget → HTTP 同口径（默认 1200、范围 100-12000）。"""

    if value == 0:
        return TOKEN_BUDGET_DEFAULT
    if value < TOKEN_BUDGET_MIN or value > TOKEN_BUDGET_MAX:
        raise ValueError(
            f"token_budget must be between {TOKEN_BUDGET_MIN} and {TOKEN_BUDGET_MAX}, got {value}"
        )
    return value


# ── enum maps (proto → domain) ──────────────────────────────────────────────

_ROLE = {
    pb.MESSAGE_ROLE_USER: "user",
    pb.MESSAGE_ROLE_ASSISTANT: "assistant",
    pb.MESSAGE_ROLE_SYSTEM: "system",
    pb.MESSAGE_ROLE_TOOL: "tool",
}
_DELETE_SCOPE = {
    pb.DELETE_SCOPE_MEMORY: DeleteScope.MEMORY,
    pb.DELETE_SCOPE_SESSION: DeleteScope.SESSION,
    pb.DELETE_SCOPE_ALL: DeleteScope.ALL,
}
_MEMORY_TYPE_FROM_PB = {
    pb.MEMORY_TYPE_PROFILE: MemoryType.PROFILE,
    pb.MEMORY_TYPE_PREFERENCE: MemoryType.PREFERENCE,
    pb.MEMORY_TYPE_EVENT: MemoryType.EVENT,
    pb.MEMORY_TYPE_PLAN: MemoryType.PLAN,
    pb.MEMORY_TYPE_CONSTRAINT: MemoryType.CONSTRAINT,
}


def _enum_value[T](mapping: Mapping[Any, T], value: int, field: str) -> T:
    """proto3 的 enum 允许未知值（客户端版本比服务端新就会遇到）。

    直接查字典会抛 ``KeyError``，而它既不是 ValueError 也不是 RuntimeError，
    一路落到「未知异常 → INTERNAL」：客户端看到 INTERNAL 会当成服务端故障去重试，
    实际是它自己发错了枚举值。转成 ValueError 才是客户端错误该有的状态码。
    """

    try:
        return mapping[value]
    except KeyError as exc:
        raise ValueError(f"unknown {field} enum value: {value}") from exc


# ── enum maps (domain → proto) ──────────────────────────────────────────────

_MEMORY_STATUS_TO_PB = {
    MemoryStatus.ACTIVE: pb.MEMORY_STATUS_ACTIVE,
    MemoryStatus.DELETED: pb.MEMORY_STATUS_DELETED,
    MemoryStatus.SUPPRESSED: pb.MEMORY_STATUS_SUPPRESSED,
    MemoryStatus.SUPERSEDED: pb.MEMORY_STATUS_SUPERSEDED,
}
_SOURCE_TYPE_TO_PB = {
    SourceType.CHAT_ROUND: pb.SOURCE_TYPE_CHAT_ROUND,
    SourceType.SESSION_REBUILD: pb.SOURCE_TYPE_SESSION_REBUILD,
    SourceType.MANUAL_FIX: pb.SOURCE_TYPE_MANUAL_FIX,
    SourceType.IMPORT: pb.SOURCE_TYPE_IMPORT,
    SourceType.SYSTEM_MIGRATION: pb.SOURCE_TYPE_SYSTEM_MIGRATION,
}
_DATA_CLASS_TO_PB = {
    DataClassification.NORMAL: pb.DATA_CLASSIFICATION_NORMAL,
    DataClassification.PERSONAL: pb.DATA_CLASSIFICATION_PERSONAL,
    DataClassification.SENSITIVE: pb.DATA_CLASSIFICATION_SENSITIVE,
    DataClassification.RESTRICTED: pb.DATA_CLASSIFICATION_RESTRICTED,
}
_MEMORY_TYPE_TO_PB = {
    MemoryType.PROFILE: pb.MEMORY_TYPE_PROFILE,
    MemoryType.PREFERENCE: pb.MEMORY_TYPE_PREFERENCE,
    MemoryType.EVENT: pb.MEMORY_TYPE_EVENT,
    MemoryType.PLAN: pb.MEMORY_TYPE_PLAN,
    MemoryType.CONSTRAINT: pb.MEMORY_TYPE_CONSTRAINT,
}
_TASK_STATUS_TO_PB = {
    TaskStatus.PENDING: pb.TASK_STATUS_PENDING,
    TaskStatus.RUNNING: pb.TASK_STATUS_RUNNING,
    TaskStatus.COMPLETED: pb.TASK_STATUS_COMPLETED,
    TaskStatus.FAILED: pb.TASK_STATUS_FAILED,
    TaskStatus.DEAD_LETTER: pb.TASK_STATUS_DEAD_LETTER,
}
_OP_TYPE_TO_PB = {
    OperationType.WRITE_ROUND: pb.OPERATION_TYPE_WRITE_ROUND,
    OperationType.UPDATE_MEMORY: pb.OPERATION_TYPE_UPDATE_MEMORY,
    OperationType.DELETE_MEMORY: pb.OPERATION_TYPE_DELETE_MEMORY,
    OperationType.DELETE_SESSION: pb.OPERATION_TYPE_DELETE_SESSION,
    OperationType.DELETE_ALL: pb.OPERATION_TYPE_DELETE_ALL,
    OperationType.REBUILD_L2: pb.OPERATION_TYPE_REBUILD_L2,
    OperationType.REBUILD_L3: pb.OPERATION_TYPE_REBUILD_L3,
    OperationType.ERASE: pb.OPERATION_TYPE_ERASE,
}
_SUMMARY_STATE_TO_PB = {
    SummaryState.ACTIVE: pb.SUMMARY_STATE_ACTIVE,
    SummaryState.STALE: pb.SUMMARY_STATE_STALE,
    SummaryState.DIRTY: pb.SUMMARY_STATE_DIRTY,
    SummaryState.REBUILDING: pb.SUMMARY_STATE_REBUILDING,
}


# ── request converters ───────────────────────────────────────────────────────


def _namespace(value: str) -> str:
    """proto3 标量没有 presence：空串按「没传」处理，取默认作用域。"""
    return value or DEFAULT_NAMESPACE


def _served_namespace(value: str) -> str:
    """取请求的 namespace，并确认本部署服务它。

    为什么检查落在这里：本模块的 ``_namespace`` 是 gRPC 面上**唯一**的
    namespace 解析入口 —— 所有带 namespace 的 RPC 都经过它。落点少一个，
    绕过路径就少一条；所以 fail-closed 检查只需要在这里做一次。

    失败抛 ``ValueError``（带 ``fail-closed`` 前缀）：servicer 的
    ``_handle_error`` 把它映射成 PERMISSION_DENIED，与 HTTP 面的 403 同义。
    """

    namespace = _namespace(value)
    get_settings().require_namespace(namespace)
    return namespace


def to_append_event_request(req: pb.AppendEventRequest) -> AppendEventRequest:
    """v2 写入契约：一次一条原始事件（与 HTTP /v2/memory/events 同形）。

    事件 ID 同时是幂等锚点（ADR-0005 / ADR-0008）；一条事件 = 内部一轮的
    一条消息，转换交给领域模型的 ``to_internal``，不在传输层另造一套。
    """
    from datetime import datetime

    event = req.event
    return AppendEventRequest(
        request_id=req.request_id,
        user_id=req.user_id,
        session_id=req.session_id,
        event=SourceEvent(
            event_id=event.event_id,
            source=event.source,
            role=_enum_value(_ROLE, event.role, "role"),
            payload=event.payload,
            occurred_at=datetime.fromisoformat(event.occurred_at),
            subject_ref=event.subject_ref if event.HasField("subject_ref") else None,
            provenance=dict(event.provenance),
        ),
        namespace=_served_namespace(req.namespace),
        memory_type=req.memory_type if req.HasField("memory_type") else None,
        round_index=req.round_index if req.HasField("round_index") else None,
        metadata=dict(req.metadata),
        access_grant=_to_access_grant(req) if req.HasField("access_grant") else None,
    )


def _to_access_grant(req: pb.AppendEventRequest) -> AccessGrant:
    """proto 的 AccessGrant → 领域模型（ADR-0022）。

    可见性取字符串（不是枚举）：proto 侧不用 enum 是为了将来加取值
    不必改线格式；非法值在这里直接报错，而不是静默落成某个默认可见性。
    """
    grant = req.access_grant
    try:
        visibility = Visibility(grant.visibility)
    except ValueError as exc:
        raise ValueError(
            f"access_grant.visibility must be one of private/group/public: {grant.visibility!r}"
        ) from exc
    return AccessGrant(
        visibility=visibility,
        owner_id=grant.owner_id,
        group_id=grant.group_id,
        redact=grant.redact,
    )


def to_recall_request(req: pb.RecallRequest) -> RecallMemoryRequest:
    # intent 轴在域模型里已删除，proto 里也一并撤掉（字段 4 保留）。
    return RecallMemoryRequest(
        user_id=req.user_id,
        session_id=req.session_id,
        query=req.query,
        l3_limit=resolve_l3_limit(req.l3_limit),
        l3_score_threshold=resolve_l3_score_threshold(req.l3_score_threshold),
        token_budget=resolve_token_budget(req.token_budget),
        namespace=_served_namespace(req.namespace),
        requester=_to_requester(req),
    )


def _to_requester(req: pb.RecallRequest) -> Requester | None:
    """把 proto 的 requester 翻成域模型（ADR-0022）。

    没传就是「没启用准入层」—— 调用方的显式选择，不是错误。

    传了但 ``requester_id`` 为空是**错误**：空身份会让准入无法判定，
    而准入判定不了时最安全的做法是拒绝，而「拒绝」在这里等于整个请求
    报错，不是静默降级成不过滤。所以直接抛。
    """
    if not req.HasField("requester"):
        return None
    requester = req.requester
    if not requester.requester_id.strip():
        raise ValueError("requester.requester_id must be non-empty when requester is provided")
    return Requester(
        requester_id=requester.requester_id,
        group_ids=frozenset(requester.group_ids),
        attributes=dict(requester.attributes),
    )


def to_delete_request(
    req: pb.DeleteRequest | pb.SuppressRequest | pb.EraseRequest,
) -> DeleteMemoryRequest:
    return DeleteMemoryRequest(
        request_id=req.request_id,
        user_id=req.user_id,
        scope=_enum_value(_DELETE_SCOPE, req.scope, "delete scope"),
        operation_id=req.operation_id,
        memory_id=req.memory_id if req.HasField("memory_id") else None,
        session_id=req.session_id if req.HasField("session_id") else None,
        namespace=_served_namespace(req.namespace),
    )


def to_update_request(req: pb.UpdateMemoryRequest) -> UpdateMemoryRequest:
    # 未知枚举值必须报错（与本文件其它枚举同一口径）：客户端版本比服务端新
    # 时会发来服务端不认的值，`.get()` 会把它悄悄丢掉 —— 更新照常成功、
    # 类型保持旧值，调用方以为改了类型而实际没改。
    memory_type = (
        _enum_value(_MEMORY_TYPE_FROM_PB, req.memory_type, "memory type")
        if req.HasField("memory_type")
        else None
    )
    return UpdateMemoryRequest(
        request_id=req.request_id,
        user_id=req.user_id,
        operation_id=req.operation_id,
        memory_id=req.memory_id,
        content=req.content,
        memory_type=memory_type,
        memory_type_name=req.memory_type_name or None,
        namespace=_served_namespace(req.namespace),
    )


def to_rebuild_request(req: pb.RebuildRequest) -> RebuildMemoryRequest:
    return RebuildMemoryRequest(
        request_id=req.request_id,
        user_id=req.user_id,
        operation_id=req.operation_id,
        session_id=req.session_id if req.HasField("session_id") else None,
        history_version=req.history_version if req.HasField("history_version") else None,
        rebuild_l2=req.rebuild_l2,
        rebuild_l3=req.rebuild_l3,
        namespace=_served_namespace(req.namespace),
    )


# ── response converters ──────────────────────────────────────────────────────


def _managed_item_to_pb(item: ManagedMemoryItem) -> pb.ManagedMemoryItem:
    kwargs: dict[str, Any] = {
        "memory_id": item.memory_id,
        "content": item.content,
        "status": _MEMORY_STATUS_TO_PB[item.status],
        "source_type": _SOURCE_TYPE_TO_PB[item.source_type],
        "data_classification": _DATA_CLASS_TO_PB[item.data_classification],
        "backend_categories": list(item.backend_categories),
    }
    if item.memory_type is not None:
        kwargs["memory_type"] = _MEMORY_TYPE_TO_PB[item.memory_type]
    # 完整类型名：自定义类型不在枚举里，必须原样带给调用方。
    if item.memory_type_name:
        kwargs["memory_type_name"] = item.memory_type_name
    return pb.ManagedMemoryItem(**kwargs)


def task_response_to_pb(task: TaskResponse) -> pb.TaskResponse:
    kwargs: dict[str, Any] = {
        "task_id": task.task_id,
        "request_id": task.request_id,
        "op_type": _OP_TYPE_TO_PB[task.op_type],
        "status": _TASK_STATUS_TO_PB[task.status],
        "scope": json.dumps(task.scope, default=str),
        "result": json.dumps(task.result, default=str),
        "retry_count": task.retry_count,
    }
    if task.last_error is not None:
        kwargs["last_error"] = task.last_error
    return pb.TaskResponse(**kwargs)


def list_response_to_pb(resp: ListMemoriesResponse) -> pb.ListMemoriesResponse:
    return pb.ListMemoriesResponse(
        status=resp.status,
        items=[_managed_item_to_pb(item) for item in resp.items],
    )


def types_response_to_pb(resp: ListMemoryTypesResponse) -> pb.ListMemoryTypesResponse:
    """类型清单 → proto。

    ``ttl_days`` / ``recall_budget`` 是 ``optional``：proto3 的标量字段没有
    presence，0 与「没配」分不开。语义上「没配」与「配了 0」也不同
    （配置校验里 ttl_days=0 是非法的），所以用 optional 表达。
    """
    items: list[pb.MemoryTypeInfo] = []
    for item in resp.types:
        kwargs: dict[str, Any] = {
            "name": item.name,
            "description": item.description,
            "extractor": item.extractor,
            "source_roles": list(item.source_roles),
            "conflict": item.conflict,
            "retention": item.retention,
            "classification": item.classification,
            "review_required": item.review_required,
            "extraction_prompt_version": item.extraction_prompt_version,
        }
        if item.ttl_days is not None:
            kwargs["ttl_days"] = item.ttl_days
        if item.recall_budget is not None:
            kwargs["recall_budget"] = item.recall_budget
        items.append(pb.MemoryTypeInfo(**kwargs))
    return pb.ListMemoryTypesResponse(
        status=resp.status,
        namespace=resp.namespace,
        policy_version=resp.policy_version,
        types=items,
    )


def get_response_to_pb(resp: GetMemoryResponse) -> pb.GetMemoryResponse:
    return pb.GetMemoryResponse(
        status=resp.status,
        memory=_managed_item_to_pb(resp.memory),
    )


def rebuild_response_to_pb(resp: RebuildMemoryResponse) -> pb.RebuildResponse:
    """RebuildMemoryRequest → RebuildResponse（与 proto 字段一一对应）。"""

    return pb.RebuildResponse(
        status=resp.status,
        task_id=resp.task_id,
        rebuilt_l2=resp.rebuilt_l2,
        rebuilt_l3=resp.rebuilt_l3,
    )
