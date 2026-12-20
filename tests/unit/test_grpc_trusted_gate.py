"""gRPC 面可信身份门的跨 RPC 守卫。

不引入 schemathesis[grpc] 的轻方案：把「受信用户 metadata 校验必须先于
限流与业务」钉成行为断言 —— 遍历 proto 里 ``MemoryService`` 的全部 RPC，
开启 ``trusted_user_header`` 后不带 metadata 调用必须直接 PERMISSION_DENIED，
且限流器与域服务一次都不许被调用（漏一个就是一个静默的越权面）。

同时补上 requester 绑定在 gRPC 面的两条失败路径：半配置（配了 requester
头没配 groups 头）与 metadata 缺失。
"""

from __future__ import annotations

from typing import Any, cast
from unittest.mock import Mock

import grpc
import pytest

from thinkback.rpc import memory_pb2 as pb
from thinkback.rpc.servicer import MemoryServicer

_RPC_METHODS = list(pb.DESCRIPTOR.services_by_name["MemoryService"].methods)


class _Aborted(grpc.RpcError):
    """context.abort 的替身异常：带 code()/details() 便于断言。"""

    def __init__(self, code: grpc.StatusCode, detail: str) -> None:
        super().__init__(detail)
        self._code = code
        self._detail = detail

    def code(self) -> grpc.StatusCode:
        return self._code

    def details(self) -> str:
        return self._detail


class _AbortingContext:
    """最小 ServicerContext：metadata 可注入，abort 抛 _Aborted。"""

    def __init__(self, metadata: tuple[tuple[str, str], ...] = ()) -> None:
        self._metadata = metadata

    def invocation_metadata(self) -> tuple[tuple[str, str], ...]:
        return self._metadata

    def abort(self, code: grpc.StatusCode, detail: str) -> None:
        raise _Aborted(code, detail)


@pytest.mark.parametrize("method", _RPC_METHODS, ids=lambda method: method.name)
def test_every_rpc_requires_trusted_user_metadata(
    method: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """proto 里的每个 RPC 都必须先校验受信用户 metadata，再进限流与业务。"""
    from thinkback.infra.config import settings

    monkeypatch.setattr(settings, "trusted_user_header", "x-user-id")
    monkeypatch.setattr(settings, "trusted_requester_header", "")
    service = Mock()
    limiter = Mock()
    servicer = MemoryServicer(service, limiter)
    request = getattr(pb, method.input_type.name)()

    with pytest.raises(_Aborted) as excinfo:
        getattr(servicer, method.name)(request, _AbortingContext())

    assert excinfo.value.code() is grpc.StatusCode.PERMISSION_DENIED
    assert "x-user-id" in excinfo.value.details()
    limiter.check.assert_not_called()
    assert service.mock_calls == []


def test_requester_header_without_groups_header_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """配了受信 requester 头却没配 groups 头：拒绝，不是静默降级成空组。"""
    from thinkback.infra.config import settings

    monkeypatch.setattr(settings, "trusted_user_header", "")
    monkeypatch.setattr(settings, "trusted_requester_header", "x-requester-id")
    monkeypatch.setattr(settings, "trusted_groups_header", "")
    servicer = MemoryServicer(Mock(), Mock())

    with pytest.raises(_Aborted) as excinfo:
        servicer.Recall(
            pb.RecallRequest(user_id="u1", session_id="s1", query="q"),
            cast("grpc.ServicerContext", _AbortingContext()),
        )

    assert excinfo.value.code() is grpc.StatusCode.PERMISSION_DENIED
    assert "without trusted groups header" in excinfo.value.details()


def test_missing_requester_metadata_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """启用了 requester 绑定但请求没带受信 requester 头：PERMISSION_DENIED。"""
    from thinkback.infra.config import settings

    monkeypatch.setattr(settings, "trusted_user_header", "")
    monkeypatch.setattr(settings, "trusted_requester_header", "x-requester-id")
    monkeypatch.setattr(settings, "trusted_groups_header", "x-group-ids")
    servicer = MemoryServicer(Mock(), Mock())

    with pytest.raises(_Aborted) as excinfo:
        servicer.Recall(
            pb.RecallRequest(
                user_id="u1",
                session_id="s1",
                query="q",
                requester=pb.Requester(requester_id="r1", group_ids=[]),
            ),
            cast("grpc.ServicerContext", _AbortingContext(metadata=(("x-group-ids", ""),))),
        )

    assert excinfo.value.code() is grpc.StatusCode.PERMISSION_DENIED
    assert "trusted requester header" in excinfo.value.details()
