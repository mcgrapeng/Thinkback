"""Hindsight readiness 探针的测试。

探针要确认两件事：服务端可达，以及**适配器要用的路由存在** ——
``PATCH /v1/default/banks/{bank_id}/memories/{memory_id}``（单条失效走它）。
路由对不上时启动期就该报 ``not_ready``，而不是等到第一次单条擦除才 404。
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from thinkback.infra import readiness

# ── readiness 探针 ────────────────────────────────────────────────────


def _readiness_settings(**overrides: object) -> Any:
    from thinkback.infra.config import Settings

    return Settings(_env_file=None, **overrides)  # type: ignore[arg-type]


def _patch_httpx(monkeypatch: pytest.MonkeyPatch, handler: Any) -> None:
    """把 readiness 内部建的 httpx.Client 换成 MockTransport 客户端。"""
    import httpx

    real_client = httpx.Client

    def _client(**kwargs: Any) -> httpx.Client:
        kwargs.pop("transport", None)
        return real_client(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(httpx, "Client", _client)


def _spec(with_curate_route: bool) -> Any:
    paths = {
        "/v1/default/banks/{bank_id}/memories/list": {},
    }
    if with_curate_route:
        paths["/v1/default/banks/{bank_id}/memories/{memory_id}"] = {}
    return {"paths": paths}


@pytest.mark.asyncio
async def test_the_hindsight_probe_is_ready_when_the_needed_routes_exist(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "healthy"})
        if request.url.path == "/openapi.json":
            return httpx.Response(200, json=_spec(with_curate_route=True))
        return httpx.Response(404)

    _patch_httpx(monkeypatch, handler)
    monkeypatch.setattr(
        readiness,
        "settings",
        _readiness_settings(memory_hindsight_url="http://hindsight.test:8888"),
    )

    payload = await readiness.check_hindsight()

    assert payload["status"] == "ready"


@pytest.mark.asyncio
async def test_the_hindsight_probe_fails_when_the_curate_route_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """适配器的单条失效走 ``PATCH /memories/{id}`` —— 缺了要拦住，别让擦除运行时才 404。"""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "healthy"})
        if request.url.path == "/openapi.json":
            return httpx.Response(200, json=_spec(with_curate_route=False))
        return httpx.Response(404)

    _patch_httpx(monkeypatch, handler)
    monkeypatch.setattr(
        readiness,
        "settings",
        _readiness_settings(memory_hindsight_url="http://hindsight.test:8888"),
    )

    payload = await readiness.check_hindsight()

    assert payload["status"] == "not_ready"
    assert "memories/{memory_id}" in payload["detail"]


@pytest.mark.asyncio
async def test_the_hindsight_probe_fails_when_the_server_is_unreachable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    _patch_httpx(monkeypatch, handler)
    monkeypatch.setattr(
        readiness,
        "settings",
        _readiness_settings(memory_hindsight_url="http://hindsight.test:8888"),
    )

    payload = await readiness.check_hindsight()

    assert payload["status"] == "not_ready"
