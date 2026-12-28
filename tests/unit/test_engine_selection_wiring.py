"""引擎选择与 readiness 的装配行为。"""

from __future__ import annotations

import asyncio

import pytest

from thinkback.infra import readiness
from thinkback.infra.config import Settings
from thinkback.memory.backends import registry
from thinkback.memory.backends.registry import EngineFactory


def test_readiness_checks_come_from_the_selected_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """换引擎后只跑该引擎声明的探针，不固定检查 mem0/Milvus。"""

    async def ready() -> dict[str, str]:
        return {"status": "ready", "detail": "ok"}

    monkeypatch.setitem(
        registry._ENGINES,
        "stub",
        EngineFactory(
            name="stub",
            build_backend=lambda _settings: object(),
            build_engine=lambda backend: backend,  # type: ignore[arg-type,return-value]
            readiness_checks=lambda: {"stub_engine": ready},
        ),
    )
    monkeypatch.setattr(readiness, "check_database", ready)
    monkeypatch.setattr(readiness, "settings", Settings(_env_file=None, memory_engine="stub"))

    payload = asyncio.run(readiness.collect_readiness(timeout_seconds=0.1))

    assert payload["status"] == "ready"
    dependencies = payload["dependencies"]
    assert isinstance(dependencies, dict)
    assert set(dependencies) == {"database", "stub_engine"}
