"""MCP 接入层：把 Thinkback 的记忆能力投影成 MCP 工具。

薄适配层：工具直接调用 ``MemoryService``，不重写业务逻辑 —— 语义、校验、
幂等、预算裁剪、擦除口径与 ``/v2/memory/*`` 完全一致（同一个服务实例）。

工具面刻意克制：读 3（召回 / 列表 / 类型清单）、写 1（追加）、删 1（删除）、
状态 1（查任务）。MCP 客户端靠工具清单做发现，工具一多就没人看得完 ——
Cognee 只 pin 3 个是最好参照。

namespace 由**服务端**决定，不作为工具参数暴露：namespace 是租户/业务分组
的边界，让调用方自己传等于任何助手都能换租户。user_id 同理可以绑定
（``create_mcp_server(..., user_id=...)``）：绑定后助手不再能挑用户读写，
这是接入层身份绑定（D1）在 MCP 面的落点。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from thinkback.api.memory import _run_read_memory_call, _run_write_memory_call
from thinkback.api.trusted_user import (
    bind_requester,
    parse_group_ids,
    requester_from_payload,
)
from thinkback.domain.admission import AccessGrant, Requester
from thinkback.domain.keys import DEFAULT_NAMESPACE
from thinkback.memory.schemas import (
    AppendEventRequest,
    AppendMemoryResponse,
    DeleteMemoryRequest,
    DeleteMemoryResponse,
    DeleteScope,
    ListMemoriesResponse,
    ListMemoryTypesResponse,
    MessageRole,
    RecallMemoryRequest,
    RecallMemoryResponse,
    SourceEvent,
    TaskResponse,
)
from thinkback.memory.service import MemoryService

__all__ = ["create_mcp_server"]


def _parse_datetime(value: str | None, *, field: str) -> datetime:
    if value is None:
        return datetime.now(UTC)
    try:
        return datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{field} must be an ISO 8601 datetime") from exc


def create_mcp_server(
    service: MemoryService,
    namespace: str = DEFAULT_NAMESPACE,
    *,
    user_id: str | None = None,
    requester_id: str | None = None,
    group_ids: str = "",
    rate_limit_per_minute: int | None = None,
    rate_limit_burst: int | None = None,
) -> FastMCP:
    """构造绑定到某个 namespace（可选绑定 user_id）的 MCP 服务器。

    一个服务器实例 = 一个 namespace。部署方决定挂哪个 namespace，助手
    侧无法切换。

    ``user_id`` 绑定后（D1 接入层身份绑定）：工具不再要求助手传 user_id；
    传了但不等于绑定值会响亮报错 —— 接到同一个 server 上的助手读写不了
    别的用户的记忆。不绑定时（默认）行为与从前一致：user_id 由调用方传
    （内网信任边界 = 网络边界，D10）。

    ``rate_limit_per_minute``：MCP 面的限流，缺省与 HTTP/gRPC 同一份限额。
    MCP 工具直连 ``MemoryService``，不走那两面的限流中间件 —— 不补这一道，
    MCP 就是绕开限流的口子（一次写入触发 L1/L2/L3 沉淀，可能产生 LLM 调用）。
    传 0 关闭（仅测试用）。
    """
    from thinkback.infra.config import settings as _settings
    from thinkback.infra.token_bucket import BucketRegistry

    # 本部署不服务这个 namespace 就不开这个 server：MCP 面是助手唯一的通用
    # 接入协议，让它在绑定时就拒掉，比事后在每个工具里判一次更难绕过。
    _settings.require_namespace(namespace)
    if requester_id is not None and not requester_id.strip():
        raise ValueError("requester_id must be non-empty when configured on this MCP deployment")
    if requester_id is None and group_ids.strip():
        raise ValueError("group_ids require requester_id on this MCP deployment")

    server = FastMCP("thinkback-memory")

    per_minute = (
        _settings.memory_rate_limit_per_minute
        if rate_limit_per_minute is None
        else rate_limit_per_minute
    )
    burst = _settings.memory_rate_limit_burst if rate_limit_burst is None else rate_limit_burst
    _buckets = BucketRegistry(per_minute, burst) if per_minute > 0 else None

    def _effective_user(caller_user: str | None) -> str:
        """工具入参里的 user_id → 实际生效的 user_id（绑定优先，且要响亮）。"""
        if user_id is not None:
            if caller_user is not None and caller_user != user_id:
                raise ValueError(
                    "user_id is bound server-side on this MCP deployment; "
                    f"got {caller_user!r}, expected {user_id!r}"
                )
            return user_id
        if caller_user is None or not caller_user.strip():
            raise ValueError("user_id is required")
        return caller_user

    def _gate(caller_user: str | None) -> str:
        """每个工具调用的第一道门：user 归一 + 限流。"""
        effective = _effective_user(caller_user)
        if _buckets is not None:
            ok, wait = _buckets.consume(f"{namespace}:{effective}")
            if not ok:
                # 措辞避开 "queue full" / "timed out"：那两个子串在 HTTP/gRPC
                # 映射里有重试语义，这里只是限流拒绝。
                raise RuntimeError(
                    f"mcp rate limit exceeded for {namespace}:{effective}; "
                    f"retry after {max(1, int(wait) + 1)}s"
                )
        return effective

    def _effective_requester(caller: dict[str, Any] | None) -> Requester | None:
        claimed = requester_from_payload(caller)
        if requester_id is not None:
            if claimed is None:
                return Requester(
                    requester_id=requester_id,
                    group_ids=parse_group_ids(group_ids),
                )
            bind_requester(
                claimed,
                trusted_requester=requester_id,
                trusted_groups=group_ids,
                requester_header="--requester-id",
                groups_header="--group-ids",
            )
        return claimed

    @server.tool(
        name="append_memory",
        title="写入一条记忆事件",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True),
    )
    async def append_memory(
        session_id: Annotated[str, Field(description="会话 ID；L1/L2 上下文与摘要按会话维护。")],
        payload: Annotated[str, Field(description="事件正文：用户说了什么，或工具返回了什么。")],
        event_id: Annotated[
            str,
            Field(description="幂等锚点，必须全局唯一。同一事件重试请传同一个值。"),
        ],
        role: Annotated[
            str,
            Field(description="事件角色：user / assistant / tool / system。"),
        ] = "user",
        memory_type: Annotated[
            str | None,
            Field(description="记忆类型名；必须是本 namespace 已注册的类型，未注册直接报错。"),
        ] = None,
        occurred_at: Annotated[
            str | None,
            Field(description="事件发生时间（ISO 8601）；缺省按当前时间。"),
        ] = None,
        source: Annotated[
            str,
            Field(description="事件来源标识，如 mcp / chat_round / tool_result。"),
        ] = "mcp",
        user_id: Annotated[
            str | None,
            Field(
                description=(
                    "用户 ID；记忆读写都以该用户维度隔离。"
                    "本部署绑定了 user_id 时可不传（传了必须与绑定值一致）。"
                )
            ),
        ] = None,
        access_grant: Annotated[
            dict[str, Any] | None,
            Field(
                description=(
                    "可见性标签（ADR-0022）：visibility / owner_id / group_id / redact。"
                    "不传 = 未打标（准入开启时对所有人不可见）。"
                )
            ),
        ] = None,
    ) -> AppendMemoryResponse:
        """写入一条原始事件，触发 L1/L2 更新与 L3 沉淀。

        返回的是**后台任务**句柄：写成功不等于全链路成功，用 get_operation
        查最终状态。

        ``event_id`` 是**必填**的幂等锚点（ADR-0005 / ADR-0008）：
        它由调用方生成、全局唯一，重试同一个事件要传同一个值。
        之前这里是可选的、缺省就现场造一个 UUID —— 那样每次重试都会写成
        一条新记忆，而这个工具却对外声明 ``idempotentHint=True``：
        声明与行为对不上，助手侧按「可安全重试」用就会重复写入。
        """
        effective_user = _gate(user_id)
        request = AppendEventRequest(
            request_id=f"mcp-{uuid.uuid4()}",
            user_id=effective_user,
            session_id=session_id,
            event=SourceEvent(
                event_id=event_id,
                source=source,
                role=MessageRole(role),
                payload=payload,
                occurred_at=_parse_datetime(occurred_at, field="occurred_at"),
            ),
            namespace=namespace,
            memory_type=memory_type,
            access_grant=(AccessGrant(**access_grant) if access_grant is not None else None),
        )
        return await _run_write_memory_call(service.append, request.to_internal())

    @server.tool(
        name="list_memory_types",
        title="列出可用的记忆类型",
        annotations=ToolAnnotations(readOnlyHint=True, idempotentHint=True),
    )
    async def list_memory_types() -> ListMemoryTypesResponse:
        """列出本 namespace 下可写入的记忆类型及其策略。

        接入方在写之前先问这个：写 ``memory_type="process_preference"`` 之前
        得知道它存在、TTL 多久、什么角色能当它的来源。把类型名写死在客户端里
        的话，服务端一改 profile 就断了。
        """
        return await _run_read_memory_call(service.list_memory_types, namespace=namespace)

    @server.tool(
        name="recall_memories",
        title="召回用户相关记忆",
        annotations=ToolAnnotations(readOnlyHint=True, idempotentHint=True),
    )
    async def recall_memories(
        session_id: Annotated[str, Field(description="当前会话 ID；用于召回 L1 与 L2 上下文。")],
        query: Annotated[str, Field(description="召回查询文本；会传给后端做语义检索。")],
        token_budget: Annotated[
            int,
            Field(description="返回记忆内容的 token 预算（100~12000）。", ge=100, le=12000),
        ] = 1200,
        l3_limit: Annotated[
            int, Field(description="L3 语义检索最多返回条数（0~50）。", ge=0, le=50)
        ] = 5,
        l3_score_threshold: Annotated[
            float,
            Field(description="L3 语义检索分数阈值（0~1）。", ge=0.0, le=1.0),
        ] = 0.5,
        user_id: Annotated[
            str | None,
            Field(
                description=(
                    "用户 ID；只返回该用户范围内的记忆。"
                    "本部署绑定了 user_id 时可不传（传了必须与绑定值一致）。"
                )
            ),
        ] = None,
        requester: Annotated[
            dict[str, Any] | None,
            Field(
                description=(
                    "请求者身份（ADR-0022）：requester_id / group_ids / attributes。"
                    "准入层启用时**必须**传 —— 不传一律拒绝（fail-closed）。"
                )
            ),
        ] = None,
    ) -> RecallMemoryResponse:
        """按 user、session 与 query 召回 L1/L2/L3 记忆。

        返回带降级状态与降级原因：召回为空时也要看 degradation 字段，
        区分「没有记忆」与「记忆还没写进去」。
        """
        # 先校验受信请求者身份，再进入限流：伪造身份不得消耗用户的限流额度
        # （与 HTTP/gRPC 的「身份先于限流」同一语义，ADR-0030）。
        effective_requester = _effective_requester(requester)
        effective_user = _gate(user_id)
        request = RecallMemoryRequest(
            user_id=effective_user,
            session_id=session_id,
            query=query,
            token_budget=token_budget,
            l3_limit=l3_limit,
            l3_score_threshold=l3_score_threshold,
            namespace=namespace,
            requester=effective_requester,
        )
        return await _run_read_memory_call(service.recall, request)

    @server.tool(
        name="list_memories",
        title="列出长期记忆",
        annotations=ToolAnnotations(readOnlyHint=True, idempotentHint=True),
    )
    async def list_memories(
        include_deleted: Annotated[
            bool, Field(description="是否包含已删除或已取代的记忆。")
        ] = False,
        user_id: Annotated[
            str | None,
            Field(
                description=(
                    "用户 ID；只返回该用户范围内的长期记忆。"
                    "本部署绑定了 user_id 时可不传（传了必须与绑定值一致）。"
                )
            ),
        ] = None,
    ) -> ListMemoriesResponse:
        """列出可管理的长期记忆（默认只返回 ACTIVE）。"""
        effective_user = _gate(user_id)
        return await _run_read_memory_call(
            service.list_memory_items,
            user_id=effective_user,
            include_deleted=include_deleted,
            namespace=namespace,
        )

    @server.tool(
        name="delete_memory",
        title="删除一条长期记忆",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True),
    )
    async def delete_memory(
        memory_id: Annotated[str, Field(description="要删除的记忆 ID（先 list_memories 取）。")],
        operation_id: Annotated[
            str | None,
            Field(description="删除级幂等键；重复提交同一 operation_id 会合并到同一后台任务。"),
        ] = None,
        user_id: Annotated[
            str | None,
            Field(
                description=(
                    "用户 ID；只能影响该用户范围内的记忆。"
                    "本部署绑定了 user_id 时可不传（传了必须与绑定值一致）。"
                )
            ),
        ] = None,
    ) -> DeleteMemoryResponse:
        """删除一条长期记忆（不可召回，保留原文与墓碑）。

        这是**逻辑删除**。要物理擦除各层原文，需要走管理面 /v2/memory/erase。
        """
        effective_user = _gate(user_id)
        request = DeleteMemoryRequest(
            request_id=f"mcp-{uuid.uuid4()}",
            user_id=effective_user,
            scope=DeleteScope.MEMORY,
            operation_id=operation_id or f"mcp-{uuid.uuid4()}",
            memory_id=memory_id,
            namespace=namespace,
        )
        return await _run_write_memory_call(service.delete, request)

    @server.tool(
        name="get_operation",
        title="查询后台任务状态",
        annotations=ToolAnnotations(readOnlyHint=True, idempotentHint=True),
    )
    async def get_operation(
        task_id: Annotated[str, Field(description="任务 ID，来自 append_memory / delete_memory。")],
        user_id: Annotated[
            str | None,
            Field(
                description=(
                    "用户 ID；只能查询该用户在本 namespace 内的任务。"
                    "本部署绑定了 user_id 时可不传（传了必须与绑定值一致）。"
                )
            ),
        ] = None,
    ) -> TaskResponse | dict[str, Any]:
        """查询记忆后台任务的最终状态。

        写工具返回的是任务句柄：只有这里能确认「真的写进去了」。
        任务不存在或不属于当前用户/namespace 时**报错**而不是返回
        not_found 响应 —— 与 HTTP（404）、gRPC（NOT_FOUND）同一语义，
        客户端按错误分支处理，不会把「查无此任务」当成功。
        """
        effective_user = _gate(user_id)
        task = await _run_read_memory_call(
            service.get_task,
            task_id,
            user_id=effective_user,
            namespace=namespace,
        )
        if task is None:
            raise ValueError(f"task not found: {task_id}")
        return task

    return server
