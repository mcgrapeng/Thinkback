"""D1 接入层身份绑定：受信 user 头（HTTP）与受信 metadata（gRPC）。

内网免鉴权（D10）下 user_id 由调用方自报 —— 接到服务上的任何调用方都能
读写任意用户。插件形态（任何企业 AI 助手可接入）要求把边界从「网络」挪到
「接入层的一个字段」：网关注入受信头，服务校验自报值与之一致。

三面同一语义（MCP 面是启动参数 ``--user-id``，见 test_mcp_server.py）：
- 头缺失 → 403 / PERMISSION_DENIED（配置承诺了绑定，缺失 = 网关没配对）；
- 自报 user_id 与头不一致 → 403 / PERMISSION_DENIED；
- 一致 → 正常放行；
- 未配置（默认）→ 中间件不挂 / 守卫直通，行为与从前一致。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any

import grpc
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from thinkback.api.trusted_user import TrustedUserHeaderMiddleware


def _app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(TrustedUserHeaderMiddleware, header_name="x-user-id")

    @app.post("/v2/memory/append")
    async def append(request: Request) -> dict[str, bool]:
        # 不解析 body：这个文件测的是中间件的行为（放行 / 403），
        # 端点解析与否属于 FastAPI 自己的职责。
        return {"ok": True}

    @app.get("/v2/memory/items")
    async def items(user_id: str = "") -> dict[str, str | bool]:
        return {"ok": True, "user_id": user_id}

    return app


def test_idempotent_replay_cannot_bypass_trusted_identity() -> None:
    from thinkback.api.idempotency import IdempotencyCache, IdempotencyMiddleware

    cache = IdempotencyCache()
    app = FastAPI()
    # Starlette 后注册先执行：这个顺序必须与应用生产接线一致。
    app.add_middleware(IdempotencyMiddleware, cache=cache)
    app.add_middleware(TrustedUserHeaderMiddleware, header_name="x-user-id")

    @app.post("/v2/memory/update")
    async def update() -> dict[str, Any]:
        return {"memory": {"content": "sensitive-memory"}}

    payload = {
        "request_id": "r1",
        "user_id": "alice",
        "operation_id": "op1",
        "memory_id": "m1",
        "content": "sensitive-memory",
    }
    with TestClient(app) as client:
        first = client.post(
            "/v2/memory/update",
            json=payload,
            headers={"x-user-id": "alice", "idempotency-key": "replay-1"},
        )
        missing = client.post(
            "/v2/memory/update", json=payload, headers={"idempotency-key": "replay-1"}
        )
        forged = client.post(
            "/v2/memory/update",
            json=payload,
            headers={"x-user-id": "attacker", "idempotency-key": "replay-1"},
        )

    assert first.status_code == 200
    assert missing.status_code == 403
    assert forged.status_code == 403
    assert "sensitive-memory" not in missing.text
    assert "sensitive-memory" not in forged.text


@pytest.mark.parametrize("user_id", ["alice ", " alice"])
def test_identity_matching_does_not_normalize_business_keys(user_id: str) -> None:
    with TestClient(_app()) as client:
        response = client.get(
            "/v2/memory/items", params={"user_id": user_id}, headers={"x-user-id": "alice"}
        )

    assert response.status_code == 403


def test_missing_trusted_header_is_rejected_fail_closed() -> None:
    """配置承诺了绑定而头没来：网关没配对，403 而不是放行。"""
    with TestClient(_app()) as client:
        response = client.post("/v2/memory/append", json={"user_id": "u1", "payload": "hi"})

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "TB-1003"


def test_claimed_user_id_must_match_the_trusted_header() -> None:
    """助手自报别人时响亮拒绝：静默改写会掩盖「以为在写 A 实际写了 B」。"""
    with TestClient(_app()) as client:
        ok = client.post(
            "/v2/memory/append",
            json={"user_id": "u1", "payload": "hi"},
            headers={"x-user-id": "u1"},
        )
        rejected = client.post(
            "/v2/memory/append",
            json={"user_id": "someone-else", "payload": "hi"},
            headers={"x-user-id": "u1"},
        )

    assert ok.status_code == 200
    assert rejected.status_code == 403
    assert "does not match" in rejected.json()["error"]["message"]


def test_get_requests_verify_the_query_user_id() -> None:
    """GET 的 user_id 在查询串里，同样要过校验。"""
    with TestClient(_app()) as client:
        ok = client.get("/v2/memory/items", params={"user_id": "u1"}, headers={"x-user-id": "u1"})
        rejected = client.get(
            "/v2/memory/items", params={"user_id": "u2"}, headers={"x-user-id": "u1"}
        )

    assert ok.status_code == 200
    assert rejected.status_code == 403


def test_malformed_body_falls_back_to_the_header_only() -> None:
    """非 JSON 请求体不该炸中间件：按未自报处理，端点正常收到请求。"""
    with TestClient(_app()) as client:
        response = client.post(
            "/v2/memory/append",
            content=b"\xff\xfe not json",
            headers={"x-user-id": "u1"},
        )

    # 中间件放行（没有 403 / 500），端点照常 200。
    assert response.status_code == 200


def test_app_wires_the_middleware_only_when_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    """未配置（默认）不挂中间件：D10 内网前提下的行为一字不变。"""
    from thinkback.api.app import create_app
    from thinkback.infra.config import settings

    monkeypatch.setattr(settings, "trusted_user_header", "")
    app_plain = create_app()
    assert not any(
        middleware.cls is TrustedUserHeaderMiddleware for middleware in app_plain.user_middleware
    )

    monkeypatch.setattr(settings, "trusted_user_header", "x-user-id")
    app_bound = create_app()
    assert any(
        middleware.cls is TrustedUserHeaderMiddleware for middleware in app_bound.user_middleware
    )
    names = [middleware.cls.__name__ for middleware in app_bound.user_middleware]
    assert names.index("TrustedUserHeaderMiddleware") < names.index("IdempotencyMiddleware")
    assert names.index("TrustedUserHeaderMiddleware") < names.index("RateLimitMiddleware")


# ---------------------------------------------------------------------------
# 请求者身份（ADR-0030）
# ---------------------------------------------------------------------------


def _recall_app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(TrustedUserHeaderMiddleware, header_name="x-user-id")

    @app.post("/v2/memory/recall")
    async def recall(request: Request) -> dict[str, Any]:
        return {"ok": True, "requester": (await request.json()).get("requester")}

    @app.get("/v2/memoryevil")
    async def unrelated() -> dict[str, bool]:
        return {"ok": True}

    return app


@pytest.fixture
def trusted_requester_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    from thinkback.infra.config import settings

    monkeypatch.setattr(settings, "trusted_requester_header", "x-requester-id")
    monkeypatch.setattr(settings, "trusted_groups_header", "x-group-ids")


def _recall(
    client: TestClient,
    *,
    requester_id: str = "doctor-7",
    groups: list[str] | None = None,
    trusted_requester: str = "doctor-7",
    trusted_groups: str = "cardiology,on-call",
) -> object:
    return client.post(
        "/v2/memory/recall",
        json={
            "user_id": "patient-9",
            "requester": {
                "requester_id": requester_id,
                "group_ids": groups if groups is not None else ["on-call", "cardiology"],
            },
        },
        headers={
            "x-user-id": "patient-9",
            "x-requester-id": trusted_requester,
            "x-group-ids": trusted_groups,
        },
    )


@pytest.mark.usefixtures("trusted_requester_settings")
def test_trusted_requester_can_act_for_another_users_memory() -> None:
    """医生访问患者是合法代理：不强制 requester_id == user_id。"""
    with TestClient(_recall_app()) as client:
        response = _recall(client)

    assert response.status_code == 200


@pytest.mark.usefixtures("trusted_requester_settings")
@pytest.mark.parametrize(
    ("requester_id", "groups"),
    [("attacker", ["cardiology", "on-call"]), ("doctor-7", ["admin"])],
)
def test_forged_requester_or_groups_are_rejected(requester_id: str, groups: list[str]) -> None:
    with TestClient(_recall_app()) as client:
        response = _recall(client, requester_id=requester_id, groups=groups)

    assert response.status_code == 403


@pytest.mark.usefixtures("trusted_requester_settings")
def test_missing_trusted_requester_header_is_rejected() -> None:
    with TestClient(_recall_app()) as client:
        response = client.post(
            "/v2/memory/recall",
            json={"user_id": "patient-9", "requester": {"requester_id": "doctor-7"}},
            headers={"x-user-id": "patient-9", "x-group-ids": ""},
        )

    assert response.status_code == 403


def test_prefix_lookalike_route_is_not_a_business_surface() -> None:
    with TestClient(_recall_app()) as client:
        response = client.get("/v2/memoryevil")

    assert response.status_code == 200


@pytest.mark.parametrize(
    ("requester_header", "groups_header"),
    [("x-requester-id", ""), ("", "x-group-ids"), ("x-requester-id", " ")],
)
def test_trusted_requester_headers_require_a_complete_pair(
    requester_header: str, groups_header: str
) -> None:
    from thinkback.infra.config import Settings

    with pytest.raises(ValueError, match="must be set together|must not be whitespace"):
        Settings(
            trusted_requester_header=requester_header,
            trusted_groups_header=groups_header,
        )


def test_trusted_requester_headers_parse_from_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from thinkback.infra.config import Settings

    monkeypatch.setenv("TRUSTED_REQUESTER_HEADER", "X-Requester-Id")
    monkeypatch.setenv("TRUSTED_GROUPS_HEADER", "X-Group-Ids")
    configured = Settings()
    assert configured.trusted_requester_header == "X-Requester-Id"
    assert configured.trusted_groups_header == "X-Group-Ids"


# ---------------------------------------------------------------------------
# gRPC 面
# ---------------------------------------------------------------------------


@pytest.fixture
def trusted_stub(monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    """启了受信头校验的进程内 gRPC 服务（function 级，别污染共享 fixture）。"""
    from thinkback.infra.config import settings
    from thinkback.memory.backends import FakeMemoryBackend
    from thinkback.memory.repositories import InMemoryMemoryRepository
    from thinkback.memory.service import MemoryService
    from thinkback.rpc import memory_pb2_grpc
    from thinkback.rpc.servicer import MemoryServicer

    monkeypatch.setattr(settings, "trusted_user_header", "x-user-id")

    svc = MemoryService(
        repository=InMemoryMemoryRepository(),
        backend=FakeMemoryBackend(),
        l3_write_mode="sync",
    )
    server = grpc.server(ThreadPoolExecutor(max_workers=2))
    memory_pb2_grpc.add_MemoryServiceServicer_to_server(MemoryServicer(svc), server)  # type: ignore[no-untyped-call]
    port = server.add_insecure_port("127.0.0.1:0")
    server.start()
    channel = grpc.insecure_channel(f"127.0.0.1:{port}", options=[("grpc.enable_http_proxy", 0)])
    yield memory_pb2_grpc.MemoryServiceStub(channel)  # type: ignore[no-untyped-call]
    channel.close()
    server.stop(grace=0)


def _grpc_append(user_id: str) -> object:
    from thinkback.rpc import memory_pb2 as pb

    return pb.AppendEventRequest(
        request_id="req-1",
        user_id=user_id,
        session_id="s1",
        event=pb.SourceEvent(
            event_id="event-1",
            source="chat_round",
            role=pb.MESSAGE_ROLE_USER,
            payload="hello",
            occurred_at="2026-01-01T00:00:00+00:00",
        ),
    )


def test_grpc_rejects_a_user_id_that_does_not_match_trusted_metadata(
    trusted_stub: object,
) -> None:
    """gRPC 面同一语义：metadata 与自报 user_id 不一致 → PERMISSION_DENIED。"""
    with pytest.raises(grpc.RpcError) as excinfo:
        trusted_stub.AppendEvent(  # type: ignore[attr-defined]
            _grpc_append("someone-else"), metadata=(("x-user-id", "u1"),)
        )

    assert excinfo.value.code() == grpc.StatusCode.PERMISSION_DENIED


def test_grpc_requires_the_trusted_metadata_when_configured(trusted_stub: object) -> None:
    """配置了绑定而 metadata 没带：网关没配对，fail-closed。"""
    with pytest.raises(grpc.RpcError) as excinfo:
        trusted_stub.AppendEvent(_grpc_append("u1"))  # type: ignore[attr-defined]

    assert excinfo.value.code() == grpc.StatusCode.PERMISSION_DENIED


def test_grpc_spoofed_identity_does_not_consume_the_victims_quota(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import Mock

    from thinkback.infra.config import settings
    from thinkback.rpc.servicer import MemoryServicer

    monkeypatch.setattr(settings, "trusted_user_header", "x-user-id")
    limiter = Mock()
    servicer = MemoryServicer(Mock(), limiter)
    context = Mock()
    context.invocation_metadata.return_value = (("x-user-id", "attacker"),)
    context.abort.side_effect = grpc.RpcError("permission denied")

    with pytest.raises(grpc.RpcError):
        servicer.AppendEvent(_grpc_append("victim"), context)

    context.abort.assert_called_once()
    limiter.check.assert_not_called()


def test_grpc_allows_matching_metadata(trusted_stub: object) -> None:
    """一致时正常放行 —— 绑定不是把面堵死。"""
    response = trusted_stub.AppendEvent(  # type: ignore[attr-defined]
        _grpc_append("u1"), metadata=(("x-user-id", "u1"),)
    )

    assert response.status == "completed"


def _grpc_recall(requester_id: str, group_ids: list[str]) -> object:
    from thinkback.rpc import memory_pb2 as pb

    return pb.RecallRequest(
        user_id="patient-9",
        session_id="session-1",
        query="medication",
        requester=pb.Requester(requester_id=requester_id, group_ids=group_ids),
    )


@pytest.fixture
def trusted_requester_stub(trusted_stub: object, monkeypatch: pytest.MonkeyPatch) -> object:
    from thinkback.infra.config import settings

    monkeypatch.setattr(settings, "trusted_requester_header", "x-requester-id")
    monkeypatch.setattr(settings, "trusted_groups_header", "x-group-ids")
    return trusted_stub


def test_grpc_rejects_forged_requester_identity(trusted_requester_stub: object) -> None:
    # metadata 必须带齐 x-user-id：否则先被受信用户门拦下，requester 校验没走到。
    with pytest.raises(grpc.RpcError) as excinfo:
        trusted_requester_stub.Recall(
            _grpc_recall("attacker", []),
            metadata=(
                ("x-user-id", "patient-9"),
                ("x-requester-id", "doctor-7"),
                ("x-group-ids", ""),
            ),
        )

    assert excinfo.value.code() == grpc.StatusCode.PERMISSION_DENIED
    assert "requester_id does not match" in (excinfo.value.details() or "")


def test_grpc_rejects_forged_group_membership(trusted_requester_stub: object) -> None:
    with pytest.raises(grpc.RpcError) as excinfo:
        trusted_requester_stub.Recall(
            _grpc_recall("doctor-7", ["admin"]),
            metadata=(
                ("x-user-id", "patient-9"),
                ("x-requester-id", "doctor-7"),
                ("x-group-ids", "cardiology"),
            ),
        )

    assert excinfo.value.code() == grpc.StatusCode.PERMISSION_DENIED
    assert "group_ids does not match" in (excinfo.value.details() or "")


def test_grpc_allows_a_trusted_proxy_requester(trusted_requester_stub: object) -> None:
    response = trusted_requester_stub.Recall(
        _grpc_recall("doctor-7", ["cardiology"]),
        metadata=(
            ("x-user-id", "patient-9"),
            ("x-requester-id", "doctor-7"),
            ("x-group-ids", "cardiology"),
        ),
    )

    assert response.status == "ok"


def test_trusted_requester_requires_complete_gateway_configuration() -> None:
    from thinkback.api.app import create_app
    from thinkback.infra.config import settings

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(settings, "trusted_user_header", "")
        patch.setattr(settings, "trusted_requester_header", "x-requester-id")
        patch.setattr(settings, "trusted_groups_header", "")
        with pytest.raises(ValueError, match="must be set together"):
            create_app()


def test_settings_parse_the_trusted_user_header_from_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from thinkback.infra.config import Settings

    monkeypatch.setenv("TRUSTED_USER_HEADER", "X-User-Id")
    assert Settings().trusted_user_header == "X-User-Id"


def test_trusted_header_does_not_gate_health_probes() -> None:
    """健康探针与网络保护的管理面不属于受信 user 绑定范围。"""
    app = FastAPI()
    app.add_middleware(TrustedUserHeaderMiddleware, header_name="x-user-id")

    @app.get("/health/live")
    async def live() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/health/ready")
    async def ready() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/admin/api/audit")
    async def audit() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/v2/memory/items")
    async def items() -> dict[str, bool]:
        return {"ok": True}

    with TestClient(app) as client:
        assert client.get("/health/live").status_code == 200
        assert client.get("/health/ready").status_code == 200
        assert client.get("/admin/api/audit").status_code == 200
        # 业务面仍 fail-closed：没有头就 403。
        assert client.get("/v2/memory/items").status_code == 403


@pytest.mark.usefixtures("trusted_requester_settings")
def test_missing_trusted_groups_header_is_rejected_even_for_empty_groups() -> None:
    """网关漏注入组头不能当成空组静默放行；空组必须显式传空字符串。"""
    with TestClient(_recall_app()) as client:
        response = client.post(
            "/v2/memory/recall",
            json={
                "user_id": "patient-9",
                "requester": {"requester_id": "doctor-7", "group_ids": []},
            },
            headers={"x-user-id": "patient-9", "x-requester-id": "doctor-7"},
        )

    assert response.status_code == 403


@pytest.mark.usefixtures("trusted_requester_settings")
@pytest.mark.parametrize(
    "requester_payload",
    [
        {"requester_id": "doctor-7", "group_ids": "admin"},
        {"requester_id": "doctor-7", "group_ids": [123]},
        {"requester_id": "doctor-7", "group_ids": ["cardiology"], "extra": True},
        {"requester_id": 7, "group_ids": []},
        {"requester_id": "doctor-7", "group_ids": [], "attributes": {"role": 1}},
    ],
)
def test_malformed_requester_payload_is_rejected(requester_payload: dict[str, Any]) -> None:
    """字符串组会被逐字符拆组；未知字段被静默丢弃会掩盖协议错配。"""
    with TestClient(_recall_app()) as client:
        response = client.post(
            "/v2/memory/recall",
            json={"user_id": "patient-9", "requester": requester_payload},
            headers={
                "x-user-id": "patient-9",
                "x-requester-id": "doctor-7",
                "x-group-ids": "cardiology",
            },
        )

    assert response.status_code == 403


@pytest.mark.usefixtures("trusted_requester_settings")
def test_trusted_requester_is_compared_without_normalization() -> None:
    """请求者头按原值比较：空白差异不静默归一。"""
    with TestClient(_recall_app()) as client:
        response = _recall(client, trusted_requester=" doctor-7 ")

    assert response.status_code == 403


def test_grpc_missing_trusted_groups_metadata_is_rejected(
    trusted_requester_stub: object,
) -> None:
    with pytest.raises(grpc.RpcError) as excinfo:
        trusted_requester_stub.Recall(  # type: ignore[attr-defined]
            _grpc_recall("doctor-7", []),
            metadata=(("x-requester-id", "doctor-7"),),
        )

    assert excinfo.value.code() == grpc.StatusCode.PERMISSION_DENIED


def test_grpc_get_task_requires_the_owner_and_namespace(
    trusted_stub: object,
) -> None:
    from thinkback.rpc import memory_pb2 as pb

    appended = trusted_stub.AppendEvent(  # type: ignore[attr-defined]
        _grpc_append("u1"), metadata=(("x-user-id", "u1"),)
    )
    owned = trusted_stub.GetTask(  # type: ignore[attr-defined]
        pb.GetTaskRequest(task_id=appended.task_id, user_id="u1"),
        metadata=(("x-user-id", "u1"),),
    )
    with pytest.raises(grpc.RpcError) as foreign:
        trusted_stub.GetTask(  # type: ignore[attr-defined]
            pb.GetTaskRequest(task_id=appended.task_id, user_id="u2"),
            metadata=(("x-user-id", "u2"),),
        )
    with pytest.raises(grpc.RpcError) as missing_user:
        trusted_stub.GetTask(  # type: ignore[attr-defined]
            pb.GetTaskRequest(task_id=appended.task_id),
            metadata=(("x-user-id", "u1"),),
        )
    with pytest.raises(grpc.RpcError) as wrong_namespace:
        trusted_stub.GetTask(  # type: ignore[attr-defined]
            pb.GetTaskRequest(task_id=appended.task_id, user_id="u1", namespace="hr"),
            metadata=(("x-user-id", "u1"),),
        )

    assert owned.task_id == appended.task_id
    assert foreign.value.code() == grpc.StatusCode.NOT_FOUND
    assert missing_user.value.code() == grpc.StatusCode.INVALID_ARGUMENT
    assert wrong_namespace.value.code() == grpc.StatusCode.NOT_FOUND
