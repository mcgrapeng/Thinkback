"""gRPC MemoryService servicer — delegates to the domain MemoryService.

薄包装层：每个 RPC 方法接收 pb.Request → 转 pydantic → 调 ``MemoryService``
同步方法 → 转回 pb.Response。错误统一走 ``_handle_error`` 映射到 gRPC 状态码。

错误处理契约：``_handle_error`` 通过 ``context.abort`` 抛 ``grpc.RpcError``，
因此错误路径**不会**返回到本函数的末尾。本模块所有 RPC 方法都把响应构造
放在 ``try`` 块内，错误路径只负责 abort，成功路径返回 pb.Response。

not-found 类找不到处理（resp is None → NOT_FOUND）放在 try 块外，
避免 ``context.abort`` 抛出的 RpcError 被外层 except 吞掉再被映射成 INTERNAL。
"""

from __future__ import annotations

import json
from typing import Any

import grpc
from loguru import logger

from thinkback.api.trusted_user import bind_requester
from thinkback.memory.service import MemoryService
from thinkback.rpc import memory_pb2 as pb
from thinkback.rpc import memory_pb2_grpc
from thinkback.rpc.converters import (
    _SUMMARY_STATE_TO_PB,
    _managed_item_to_pb,
    _served_namespace,
    _to_requester,
    get_response_to_pb,
    list_response_to_pb,
    rebuild_response_to_pb,
    task_response_to_pb,
    to_append_event_request,
    to_delete_request,
    to_rebuild_request,
    to_recall_request,
    to_update_request,
    types_response_to_pb,
)
from thinkback.rpc.ratelimit import GrpcRateLimiter


def _handle_error(exc: Exception, context: grpc.ServicerContext) -> None:
    """把域层异常映射到 gRPC 状态码（与 HTTP 映射保持同义）。

    - ``ValueError`` 含 ``fail-closed`` → PERMISSION_DENIED；``conflict`` → ABORTED；
      ``not found`` → NOT_FOUND；其它 → INVALID_ARGUMENT。
    - ``RuntimeError`` 含 ``dead_letter`` → ABORTED（HTTP 侧为 409，客户端应停止重试）；
      含 ``queue full`` / ``timed out`` → UNAVAILABLE；
      含 ``mem0`` / ``memory backend`` → INTERNAL；其它 → INTERNAL。
    - 未知异常 → INTERNAL。

    异常路径**永远**走 ``context.abort``，本函数不会正常返回。
    """

    detail = str(exc)
    if isinstance(exc, ValueError):
        if "fail-closed" in detail:
            context.abort(grpc.StatusCode.PERMISSION_DENIED, detail)
        elif "conflict" in detail:
            context.abort(grpc.StatusCode.ABORTED, detail)
        elif "not found" in detail:
            context.abort(grpc.StatusCode.NOT_FOUND, detail)
        else:
            context.abort(grpc.StatusCode.INVALID_ARGUMENT, detail)
    elif isinstance(exc, RuntimeError):
        if "dead_letter" in detail or "stale write" in detail:
            context.abort(grpc.StatusCode.ABORTED, detail)
        elif "optimistic lock contention exhausted" in detail:
            # 终态写没落库：调用方必须看到失败并重试，不能当成功。
            context.abort(grpc.StatusCode.ABORTED, detail)
        elif "queue full" in detail or "timed out" in detail:
            context.abort(grpc.StatusCode.UNAVAILABLE, detail)
        elif "mem0 library" in detail or "memory backend" in detail:
            context.abort(grpc.StatusCode.INTERNAL, detail)
        else:
            context.abort(grpc.StatusCode.INTERNAL, detail)
    else:
        context.abort(grpc.StatusCode.INTERNAL, detail)


class MemoryServicer(memory_pb2_grpc.MemoryServiceServicer):
    """gRPC MemoryService 实现。

    业务逻辑全部委托给 ``MemoryService``，本类只负责：
    - 接收 protobuf 请求 → 转 pydantic
    - 调用同步域方法
    - 把 pydantic 响应 → 转 protobuf
    - 异常映射 + 日志

    所有 RPC 方法统一采用「业务调用 + 响应构造全在 try 内，错误路径 abort」
    模式：避免 ``resp`` 在错误分支后未绑定的潜在崩溃，让控制流对读代码者
    一目了然（成功路径走 try 末尾、错误路径直接终结于 context.abort）。
    """

    def __init__(
        self,
        service: MemoryService,
        limiter: GrpcRateLimiter | None = None,
    ) -> None:
        self._svc = service
        # 限额与 HTTP 面同一份配置 —— 换个协议不该绕开限流。
        self._limiter = limiter or GrpcRateLimiter.from_settings()

    def _check_trusted_user(self, request: Any, context: grpc.ServicerContext) -> None:
        """D1 接入层身份绑定（与 HTTP 面 ``api/trusted_user.py`` 同一语义）。

        ``TRUSTED_USER_HEADER`` 配了受信 metadata 键名时，请求自报的
        user_id 必须与之完全一致；头缺失或不一致一律 PERMISSION_DENIED。
        与限流一样必须在 try 块**外**调用：abort 抛出的 RpcError 落进
        ``except Exception`` 会被改写成 INTERNAL —— 拒绝就变成了「服务端
        内部错误」。gRPC metadata 键一律小写（``x-user-id``），HTTP 头
        大小写不敏感，两面配同一个名字即可。
        """
        from thinkback.infra.config import settings

        header_name = settings.trusted_user_header
        if not header_name:
            return
        trusted = ""
        trusted_raw: str | None = None
        for key, value in context.invocation_metadata() or ():
            if key == header_name.lower() and value:
                trusted = value.strip()
                trusted_raw = value
                break
        user = getattr(request, "user_id", "") or ""
        if not trusted:
            context.abort(
                grpc.StatusCode.PERMISSION_DENIED,
                f"trusted user metadata {header_name!r} is required",
            )
        if user and user != trusted_raw:
            context.abort(
                grpc.StatusCode.PERMISSION_DENIED,
                f"user_id does not match the trusted {header_name!r} metadata",
            )

    def _check_trusted_requester(self, request: Any, context: grpc.ServicerContext) -> None:
        """准入身份来自网关；不强制代理请求者等于记忆归属者。"""
        from thinkback.infra.config import settings

        if not settings.trusted_requester_header:
            return
        if not settings.trusted_groups_header:
            context.abort(
                grpc.StatusCode.PERMISSION_DENIED,
                "trusted requester header configured without trusted groups header",
            )
        metadata = {
            key.lower(): value
            for key, value in (context.invocation_metadata() or ())
            if value is not None
        }
        try:
            bind_requester(
                _to_requester(request),
                trusted_requester=metadata.get(settings.trusted_requester_header.lower(), ""),
                trusted_groups=metadata.get(settings.trusted_groups_header.lower()),
                requester_header=settings.trusted_requester_header,
                groups_header=settings.trusted_groups_header,
            )
        except ValueError as exc:
            context.abort(grpc.StatusCode.PERMISSION_DENIED, str(exc))

    def AppendEvent(
        self, request: pb.AppendEventRequest, context: grpc.ServicerContext
    ) -> pb.AppendEventResponse:
        """v2 写入契约：一次一条原始事件（与 HTTP /v2/memory/events 同形）。"""
        self._check_trusted_user(request, context)
        self._limiter.check(request, context)
        try:
            resp = self._svc.append(to_append_event_request(request).to_internal())
            return pb.AppendEventResponse(
                status=resp.status,
                task_id=resp.task_id,
                round_id=resp.round_id,
                l3_events=[json.dumps(e, default=str) for e in (resp.l3_events or [])],
            )
        except Exception as exc:
            logger.bind(rpc="AppendEvent", error=str(exc)).warning("grpc append event failed")
            _handle_error(exc, context)
            raise RuntimeError("unreachable: _handle_error must abort")  # pragma: no cover

    def Recall(self, request: pb.RecallRequest, context: grpc.ServicerContext) -> pb.RecallResponse:
        self._check_trusted_user(request, context)
        self._check_trusted_requester(request, context)
        self._limiter.check(request, context)
        try:
            resp = self._svc.recall(to_recall_request(request))
            items = []
            for item in resp.items:
                kw: dict[str, Any] = {
                    "layer": item.layer,
                    "content": item.content,
                    "source": item.source,
                    "metadata": {k: str(v) for k, v in (item.metadata or {}).items()},
                }
                if item.memory_id is not None:
                    kw["memory_id"] = item.memory_id
                if item.score is not None:
                    kw["score"] = item.score
                items.append(pb.MemoryItem(**kw))
            return pb.RecallResponse(
                status=resp.status,
                degraded=resp.degraded,
                degradation_reasons=resp.degradation_reasons,
                items=items,
                # 四态动作语义与准入计数（ADR-0023）：gRPC 客户端也要能看到，
                # 否则这条契约在 gRPC 面上等于不存在。
                suggested_action=str(resp.suggested_action),
                filtered_out=resp.filtered_out,
            )
        except Exception as exc:
            logger.bind(rpc="Recall", error=str(exc)).warning("grpc recall failed")
            _handle_error(exc, context)
            raise RuntimeError("unreachable: _handle_error must abort")  # pragma: no cover

    def Delete(self, request: pb.DeleteRequest, context: grpc.ServicerContext) -> pb.DeleteResponse:
        self._check_trusted_user(request, context)
        self._limiter.check(request, context)
        try:
            resp = self._svc.delete(to_delete_request(request))
            kw: dict[str, Any] = {
                "status": resp.status,
                "task_id": resp.task_id,
                "affected_memories": resp.affected_memories,
            }
            if resp.summary_state is not None:
                kw["summary_state"] = _SUMMARY_STATE_TO_PB[resp.summary_state]
            return pb.DeleteResponse(**kw)
        except Exception as exc:
            logger.bind(rpc="Delete", error=str(exc)).warning("grpc delete failed")
            _handle_error(exc, context)
            raise RuntimeError("unreachable: _handle_error must abort")  # pragma: no cover

    def Suppress(
        self, request: pb.SuppressRequest, context: grpc.ServicerContext
    ) -> pb.SuppressResponse:
        """逻辑下架：不可召回，保留原文与墓碑。"""
        self._check_trusted_user(request, context)
        self._limiter.check(request, context)
        try:
            resp = self._svc.suppress_memory(to_delete_request(request))
            kw: dict[str, Any] = {
                "status": resp.status,
                "task_id": resp.task_id,
                "affected_memories": resp.affected_memories,
            }
            if resp.summary_state is not None:
                kw["summary_state"] = _SUMMARY_STATE_TO_PB[resp.summary_state]
            return pb.SuppressResponse(**kw)
        except Exception as exc:
            logger.bind(rpc="Suppress", error=str(exc)).warning("grpc suppress failed")
            _handle_error(exc, context)
            raise RuntimeError("unreachable: _handle_error must abort")  # pragma: no cover

    def Erase(self, request: pb.EraseRequest, context: grpc.ServicerContext) -> pb.EraseResponse:
        """物理擦除：原文不可恢复。"""
        self._check_trusted_user(request, context)
        self._limiter.check(request, context)
        try:
            resp = self._svc.erase(to_delete_request(request))
            kw: dict[str, Any] = {
                "status": resp.status,
                "task_id": resp.task_id,
                "affected_memories": resp.affected_memories,
            }
            if resp.summary_state is not None:
                kw["summary_state"] = _SUMMARY_STATE_TO_PB[resp.summary_state]
            return pb.EraseResponse(**kw)
        except Exception as exc:
            logger.bind(rpc="Erase", error=str(exc)).warning("grpc erase failed")
            _handle_error(exc, context)
            raise RuntimeError("unreachable: _handle_error must abort")  # pragma: no cover

    def ListMemories(
        self, request: pb.ListMemoriesRequest, context: grpc.ServicerContext
    ) -> pb.ListMemoriesResponse:
        self._check_trusted_user(request, context)
        self._limiter.check(request, context)
        try:
            resp = self._svc.list_memory_items(
                user_id=request.user_id,
                include_deleted=request.include_deleted,
                namespace=_served_namespace(request.namespace),
            )
            return list_response_to_pb(resp)
        except Exception as exc:
            logger.bind(rpc="ListMemories", error=str(exc)).warning("grpc list_memories failed")
            _handle_error(exc, context)
            raise RuntimeError("unreachable: _handle_error must abort")  # pragma: no cover

    def GetMemory(
        self, request: pb.GetMemoryRequest, context: grpc.ServicerContext
    ) -> pb.GetMemoryResponse:
        self._check_trusted_user(request, context)
        self._limiter.check(request, context)
        try:
            resp = self._svc.get_memory_item(
                user_id=request.user_id,
                memory_id=request.memory_id,
                namespace=_served_namespace(request.namespace),
            )
        except Exception as exc:
            logger.bind(rpc="GetMemory", error=str(exc)).warning("grpc get_memory failed")
            _handle_error(exc, context)
            raise RuntimeError("unreachable: _handle_error must abort")  # pragma: no cover
        # not-found 在 try 块外处理：context.abort() 抛 RpcError，若放在 try 内
        # 会被外层 except 再次捕获并被 _handle_error 错映成 INTERNAL。
        if resp is None:
            context.abort(grpc.StatusCode.NOT_FOUND, "memory not found")
        return get_response_to_pb(resp)  # type: ignore[arg-type]

    def UpdateMemory(
        self, request: pb.UpdateMemoryRequest, context: grpc.ServicerContext
    ) -> pb.UpdateMemoryResponse:
        self._check_trusted_user(request, context)
        self._limiter.check(request, context)
        try:
            resp = self._svc.update_memory(to_update_request(request))
            kw: dict[str, Any] = {
                "status": resp.status,
                "task_id": resp.task_id,
                "memory": _managed_item_to_pb(resp.memory),
            }
            if resp.summary_state is not None:
                kw["summary_state"] = _SUMMARY_STATE_TO_PB[resp.summary_state]
            return pb.UpdateMemoryResponse(**kw)
        except Exception as exc:
            logger.bind(rpc="UpdateMemory", error=str(exc)).warning("grpc update_memory failed")
            _handle_error(exc, context)
            raise RuntimeError("unreachable: _handle_error must abort")  # pragma: no cover

    def Rebuild(
        self, request: pb.RebuildRequest, context: grpc.ServicerContext
    ) -> pb.RebuildResponse:
        self._check_trusted_user(request, context)
        self._limiter.check(request, context)
        try:
            resp = self._svc.rebuild(to_rebuild_request(request))
            return rebuild_response_to_pb(resp)
        except Exception as exc:
            logger.bind(rpc="Rebuild", error=str(exc)).warning("grpc rebuild failed")
            _handle_error(exc, context)
            raise RuntimeError("unreachable: _handle_error must abort")  # pragma: no cover

    def GetTask(self, request: pb.GetTaskRequest, context: grpc.ServicerContext) -> pb.TaskResponse:
        self._check_trusted_user(request, context)
        self._limiter.check(request, context)
        try:
            user_id = request.user_id or ""
            if not user_id.strip():
                raise ValueError("user_id is required to query a task")
            namespace = _served_namespace(request.namespace)
            resp = self._svc.get_task(
                request.task_id,
                user_id=user_id,
                namespace=namespace,
            )
        except Exception as exc:
            logger.bind(rpc="GetTask", error=str(exc)).warning("grpc get_task failed")
            _handle_error(exc, context)
            raise RuntimeError("unreachable: _handle_error must abort")  # pragma: no cover
        # not-found 在 try 块外处理（同 GetMemory）。
        if resp is None:
            context.abort(grpc.StatusCode.NOT_FOUND, "task not found")
        return task_response_to_pb(resp)  # type: ignore[arg-type]

    def GetL3BackgroundStatus(
        self,
        request: pb.L3BackgroundStatusRequest,  # noqa: ARG002
        context: grpc.ServicerContext,
    ) -> pb.L3BackgroundStatusResponse:
        self._check_trusted_user(request, context)
        self._limiter.check(request, context)
        try:
            s = self._svc.l3_background_status()
            return pb.L3BackgroundStatusResponse(
                write_mode=s["write_mode"],
                executor_workers=s["executor_workers"],
                max_pending_tasks=s["max_pending_tasks"],
                pending_write_tasks=s["pending_write_tasks"],
                cleanup_tasks=s["cleanup_tasks"],
                available_capacity=s["available_capacity"],
            )
        except Exception as exc:
            logger.bind(rpc="GetL3BackgroundStatus", error=str(exc)).warning(
                "grpc l3_background_status failed"
            )
            _handle_error(exc, context)
            raise RuntimeError("unreachable: _handle_error must abort")  # pragma: no cover

    def ListMemoryTypes(
        self,
        request: pb.ListMemoryTypesRequest,
        context: grpc.ServicerContext,
    ) -> pb.ListMemoryTypesResponse:
        """已注册的记忆类型清单（与 HTTP /v2/memory/types 同形）。"""
        self._check_trusted_user(request, context)
        self._limiter.check(request, context)
        try:
            resp = self._svc.list_memory_types(namespace=_served_namespace(request.namespace))
            return types_response_to_pb(resp)
        except Exception as exc:
            logger.bind(rpc="ListMemoryTypes", error=str(exc)).warning(
                "grpc list_memory_types failed"
            )
            _handle_error(exc, context)
            raise RuntimeError("unreachable: _handle_error must abort")  # pragma: no cover
