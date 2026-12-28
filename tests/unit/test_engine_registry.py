"""L3 引擎注册表与 ``MEMORY_ENGINE`` 选择入口。"""

from __future__ import annotations

import pytest

from thinkback.api import dependencies
from thinkback.infra.config import Settings
from thinkback.memory.backends import registry
from thinkback.memory.backends.registry import (
    EngineFactory,
    UnknownEngineError,
    available_engines,
    register_engine,
    resolve_engine_factory,
)


def _settings(**overrides: object) -> Settings:
    return Settings(_env_file=None, **overrides)  # type: ignore[arg-type]


def test_default_engine_is_mem0() -> None:
    """不配置 MEMORY_ENGINE 时使用随包注册的默认引擎。"""
    assert _settings().memory_engine == "mem0"


@pytest.mark.parametrize("value", ["", "   "])
def test_empty_engine_name_is_rejected(value: str) -> None:
    with pytest.raises(ValueError, match="memory_engine"):
        _settings(memory_engine=value)


def test_engine_name_is_normalized_to_lowercase() -> None:
    assert _settings(memory_engine="  Mem0 ").memory_engine == "mem0"


def test_mem0_is_registered_with_its_readiness_checks() -> None:
    assert "mem0" in available_engines()
    factory = resolve_engine_factory("mem0")
    assert factory.name == "mem0"
    checks = factory.readiness_checks()
    assert set(checks) >= {"milvus", "mem0"}


def test_hindsight_is_registered_as_the_second_bundled_engine() -> None:
    """随包提供**两个**引擎适配器 —— 「可插拔」不是文档措辞。"""
    assert "hindsight" in available_engines()
    factory = resolve_engine_factory("hindsight")
    assert factory.name == "hindsight"
    assert "hindsight" in factory.readiness_checks()


def test_the_hindsight_factory_builds_an_engine_from_settings() -> None:
    """注册表的 ``build_backend`` + ``build_engine`` 对 hindsight 也成立。"""
    factory = resolve_engine_factory("hindsight")
    backend = factory.build_backend(_settings(memory_hindsight_url="http://hindsight.test:8899"))
    engine = factory.build_engine(backend)

    from thinkback.domain.engine import EngineCapabilities, MemoryEngine

    assert isinstance(engine, MemoryEngine)
    assert engine.engine_id == "hindsight"
    assert EngineCapabilities.RETAIN in engine.capabilities
    assert EngineCapabilities.RECALL in engine.capabilities
    assert EngineCapabilities.SCOPED_ERASE in engine.capabilities


def test_resolve_is_case_insensitive() -> None:
    assert resolve_engine_factory("MEM0") is resolve_engine_factory("mem0")


def test_unknown_engine_fails_instead_of_falling_back() -> None:
    with pytest.raises(UnknownEngineError, match="nope") as exc_info:
        resolve_engine_factory("nope")
    assert "mem0" in str(exc_info.value)


def test_register_engine_rejects_duplicates_and_empty_names() -> None:
    with pytest.raises(ValueError, match="already registered"):
        register_engine(resolve_engine_factory("mem0"))
    with pytest.raises(ValueError, match="empty"):
        register_engine(
            EngineFactory(
                name=" ",
                build_backend=lambda _settings: object(),
                build_engine=lambda backend: backend,  # type: ignore[arg-type,return-value]
                readiness_checks=lambda: {},
            )
        )


def test_get_memory_backend_and_engine_use_the_selected_factory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = object()
    engine = object()
    called: dict[str, object] = {}

    def _build_backend(settings: Settings) -> object:
        called["settings"] = settings
        return backend

    def _build_engine(value: object) -> object:
        called["backend"] = value
        return engine

    monkeypatch.setitem(
        registry._ENGINES,
        "stub",
        EngineFactory(
            name="stub",
            build_backend=_build_backend,
            build_engine=_build_engine,  # type: ignore[arg-type]
            readiness_checks=lambda: {},
        ),
    )
    settings = _settings(memory_engine="stub")

    assert dependencies.get_memory_backend(settings) is backend
    assert dependencies.get_memory_engine(backend, settings) is engine  # type: ignore[arg-type]
    assert called == {"settings": settings, "backend": backend}


def test_get_memory_backend_rejects_an_unregistered_engine() -> None:
    with pytest.raises(UnknownEngineError, match="ghost"):
        dependencies.get_memory_backend(_settings(memory_engine="ghost"))
