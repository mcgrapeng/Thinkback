"""受信调用方身份头（D1 接入层身份绑定）的 HTTP 面。

为什么需要它：D10（内网免鉴权）下 user_id 由调用方自报，接到服务上的
**任何一个**调用方都能读写任意用户的记忆 —— 这在内网单租户时成立，在
「被任何企业 AI 助手接入」的插件形态下是唯一的越权面。

启用方式：``TRUSTED_USER_HEADER=X-User-Id``（网关注入该头）。启用后：

- 请求体 / 查询串里的 ``user_id`` 必须与受信头**完全一致**，不一致 403；
- 头缺失也 403（配置承诺了绑定，缺失说明网关没配对，fail-closed）。

为什么是「校验」而不是「覆盖」：静默用头里的值覆盖请求值，会掩盖
「助手以为在写 A、实际写了 B」的配置错误 —— 响亮拒绝让错配当场暴露。
MCP 面的同能力是启动参数 ``--user-id``（``mcp/__main__.py``），gRPC 面是
``rpc/servicer.py`` 的 ``_check_trusted_user``：三面同一语义。
"""

from __future__ import annotations

import json
from typing import Any

from loguru import logger
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp

from thinkback.domain.admission import Requester


def parse_group_ids(value: str) -> frozenset[str]:
    """网关以逗号分隔组 ID；空白项不参与身份集合。"""
    return frozenset(part.strip() for part in value.split(",") if part.strip())


_REQUESTER_FIELDS = frozenset({"requester_id", "group_ids", "attributes"})


def requester_from_payload(payload: Any) -> Requester | None:
    """将协议层的 dict 显式转换为领域身份；结构错误交给边界拒绝。

    字符串 ``group_ids`` 会被 ``frozenset`` 逐字符拆组，未知字段若被静默
    丢弃也会掩盖协议错配；两类输入都在边界拒绝。
    """
    if payload is None:
        return None
    if not isinstance(payload, dict):
        raise ValueError("requester must be an object")
    unknown = set(payload) - _REQUESTER_FIELDS
    if unknown:
        raise ValueError(f"requester contains unknown fields: {sorted(unknown)}")
    requester_id = payload.get("requester_id", "")
    if not isinstance(requester_id, str):
        raise ValueError("requester.requester_id must be a string")
    raw_groups = payload.get("group_ids")
    if raw_groups is None:
        groups: frozenset[str] = frozenset()
    elif isinstance(raw_groups, (list, tuple, set, frozenset)):
        if not all(isinstance(group, str) for group in raw_groups):
            raise ValueError("requester.group_ids entries must be strings")
        groups = frozenset(raw_groups)
    else:
        raise ValueError("requester.group_ids must be an array of strings")
    raw_attributes = payload.get("attributes")
    if raw_attributes is None:
        attributes: dict[str, str] = {}
    elif isinstance(raw_attributes, dict):
        if not all(
            isinstance(key, str) and isinstance(value, str) for key, value in raw_attributes.items()
        ):
            raise ValueError("requester.attributes must map strings to strings")
        attributes = dict(raw_attributes)
    else:
        raise ValueError("requester.attributes must be an object")
    return Requester(requester_id=requester_id, group_ids=groups, attributes=attributes)


def bind_requester(
    claimed: Requester | None,
    *,
    trusted_requester: str,
    trusted_groups: str | None,
    requester_header: str,
    groups_header: str,
) -> None:
    """校验授权身份，不改写请求；请求者可合法地不同于记忆归属者。

    缺失的组头不能当作空组静默放行：网关必须显式注入请求者与组
    （空组用空字符串表示）。
    """
    if not trusted_requester.strip():
        raise ValueError(f"trusted requester header {requester_header!r} is required")
    if trusted_groups is None:
        raise ValueError(f"trusted groups header {groups_header!r} is required")
    if claimed is None:
        raise ValueError("requester is required when trusted requester binding is enabled")
    if claimed.requester_id != trusted_requester:
        raise ValueError(f"requester_id does not match the trusted {requester_header!r} header")
    groups = parse_group_ids(trusted_groups)
    if claimed.group_ids != groups:
        raise ValueError(f"requester.group_ids does not match the trusted {groups_header!r} header")


class TrustedUserHeaderMiddleware(BaseHTTPMiddleware):
    """校验 ``/v2/memory/*`` 的 user_id 与受信头一致；未启用时零开销直通。"""

    def __init__(self, app: ASGIApp, header_name: str, *, enabled: bool = True) -> None:
        super().__init__(app)
        self.header_name = header_name
        self.enabled = enabled

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if request.url.path != "/v2/memory" and not request.url.path.startswith("/v2/memory/"):
            # ``docs/API.md`` 定的口径是**业务面**（``/v2/memory/*``）——
            # 中间件是全局挂载的，不加 path 限定连 ``/health/live``
            # （kubelet 探针，不带任何请求头）也会被 403 挡下。
            # 管理面是 D10（信任边界=网络），同一语义：不校验 user_id。
            return await call_next(request)
        from thinkback.infra.config import settings

        payload = await self._json_object(request)
        claimed = self._payload_user_id(request, payload)
        if self.enabled:
            trusted = (request.headers.get(self.header_name) or "").strip()
            if not trusted:
                return self._forbidden(
                    request, f"trusted user header {self.header_name!r} is required"
                )
            if claimed is not None and claimed != request.headers.get(self.header_name):
                return self._forbidden(
                    request,
                    f"user_id does not match the trusted {self.header_name!r} header",
                )
        if request.url.path == "/v2/memory/recall" and settings.trusted_requester_header:
            claimed_requester = payload.get("requester")
            try:
                bind_requester(
                    requester_from_payload(claimed_requester),
                    trusted_requester=request.headers.get(settings.trusted_requester_header) or "",
                    trusted_groups=request.headers.get(settings.trusted_groups_header),
                    requester_header=settings.trusted_requester_header,
                    groups_header=settings.trusted_groups_header,
                )
            except (ValueError, TypeError) as exc:
                return self._forbidden(request, str(exc))
        return await call_next(request)

    @staticmethod
    async def _json_object(request: Request) -> dict[str, Any]:
        if request.method == "GET":
            return {}
        try:
            body = await request.body()
            if not body:
                return {}
            payload = json.loads(body)
        except Exception:  # noqa: BLE001 - 读不到 body 时按未自报处理
            return {}
        return payload if isinstance(payload, dict) else {}

    @staticmethod
    def _payload_user_id(request: Request, payload: dict[str, Any]) -> str | None:
        claimed = payload.get("user_id")
        if claimed is None:
            claimed = request.query_params.get("user_id")
        return str(claimed) if claimed is not None else None

    async def _claimed_user_id(self, request: Request) -> str | None:
        """调用方自报的 user_id：JSON 请求体优先，GET 退回查询串。"""
        return self._payload_user_id(request, await self._json_object(request))

    @staticmethod
    def _forbidden(request: Request, message: str) -> JSONResponse:
        logger.warning(f"trusted_user.rejected path={request.url.path} reason={message}")
        return JSONResponse(
            status_code=403,
            content={
                "error": {
                    "code": "TB-1003",
                    "message": message,
                    "request_id": getattr(request.state, "request_id", "unknown"),
                }
            },
        )
