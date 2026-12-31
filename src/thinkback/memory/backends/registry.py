"""L3 记忆引擎注册表与选择入口。

Thinkback 的定位是「企业 AI 助手的可插拔记忆服务」：

- 三层记忆与治理契约（来源、保留、可见性、擦除、诚实降级）归服务层；
- L3 事实抽取与语义检索归引擎，引擎放在带能力声明的 ``MemoryEngine``
  端口后面（ADR-0016）；
- 用 ``MEMORY_ENGINE`` 选择引擎（默认 ``mem0``）。未知名字不静默回落，
  在装配/启动期直接报错；
- 接入新引擎时实现 ``MemoryEngine`` 与能力声明，再注册一个
  ``EngineFactory``，不需要改治理层。

当前随包注册两个适配器：``mem0``（默认）与 ``hindsight``。两者声明的能力位不对等
（B3 起 hindsight 已声明 ``RETRIEVE_FILTERS_BEFORE_TOPK``，但仍不声明
``HISTORY_PURGE`` 与 ``CALLER_EXTRACTION``），换引擎即治理强度可见降级。``EngineFactory`` 把
「构造后端实例」与「构造引擎适配器」分开，是因为既有 ``MemoryService`` 仍保留一个
``backend`` 引用（预热、兼容路径与测试观测），而 ``engine`` 是服务层真正调用的端口。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any

from thinkback.domain.engine import MemoryEngine
from thinkback.domain.ports import MemoryBackend
from thinkback.infra.config import Settings

ReadinessCheck = Callable[[], Awaitable[dict[str, str]]]


@dataclass(frozen=True)
class EngineFactory:
    """一个已注册引擎的构造方式。

    ``build_backend`` 按配置构造引擎后端实例（通常也承载预热等生命周期），
    ``build_engine`` 把它适配到引擎中立端口 ``MemoryEngine``。
    ``readiness_checks`` 返回该引擎依赖的 readiness 探针（名字 → 探针）。
    """

    name: str
    build_backend: Callable[[Settings], MemoryBackend]
    build_engine: Callable[[MemoryBackend], MemoryEngine]
    readiness_checks: Callable[[], Mapping[str, ReadinessCheck]]
    description: str = ""


class UnknownEngineError(ValueError):
    """``MEMORY_ENGINE`` 指向一个未注册的引擎。"""


_ENGINES: dict[str, EngineFactory] = {}


def _normalize_engine_name(name: str) -> str:
    return name.strip().lower()


def register_engine(factory: EngineFactory) -> None:
    """注册一个 L3 引擎。名字规范化后不可重复注册。"""
    name = _normalize_engine_name(factory.name)
    if not name:
        raise ValueError("engine name must not be empty")
    if name in _ENGINES:
        raise ValueError(f"memory engine {name!r} is already registered")
    _ENGINES[name] = replace(factory, name=name)


def available_engines() -> tuple[str, ...]:
    """已注册引擎名（排序后返回，便于报错与运维查看）。"""
    return tuple(sorted(_ENGINES))


def resolve_engine_factory(name: str) -> EngineFactory:
    """按 ``MEMORY_ENGINE`` 取引擎工厂；未知名字直接失败，不回落。"""
    key = _normalize_engine_name(name)
    factory = _ENGINES.get(key)
    if factory is None:
        options = ", ".join(available_engines()) or "(none)"
        raise UnknownEngineError(
            f"unknown memory engine {name!r} (MEMORY_ENGINE); registered engines: {options}"
        )
    return factory


def _build_mem0_backend(config: Settings) -> Any:
    from thinkback.infra.milvus_admin import MilvusVectorStoreAdmin
    from thinkback.infra.milvus_collection import MilvusMirror
    from thinkback.memory.backends.mem0_library import (
        Mem0LibraryMemoryBackend,
        build_mem0_library_config,
    )

    # 向量库后端名与运维端口**同一个来源**（B4，ADR-0019 §1）：硬编码
    # ``"provider": "milvus"`` 散在两处时，改后端会漏一处 —— 而漏的那处
    # 会让 mem0 用默认后端、运维端口用另一个后端，两边指向不同的库。
    vector_store_admin = MilvusVectorStoreAdmin(
        url=config.milvus_url,
        database=config.milvus_database,
        collection=config.memory_milvus_collection,
        token=config.milvus_password or "",
        mirror_collection=config.memory_milvus_mirror_collection,
        analyzer=config.memory_milvus_analyzer,
    )

    mem0_config = build_mem0_library_config(
        llm_api_key=config.llm_api_key or "not-required",
        llm_base_url=config.memory_llm_base_url,
        embedding_api_key=config.memory_embedding_api_key,
        embedding_base_url=config.memory_embedding_base_url,
        milvus_url=config.milvus_url,
        milvus_token=config.milvus_token,
        milvus_database=config.milvus_database,
        collection_name=config.memory_milvus_collection,
        llm_model=config.memory_llm_model,
        embedding_model=config.memory_embedding_model,
        embedding_model_dims=config.memory_embedding_dims,
        history_db_path=config.mem0_history_db_path,
        http_client_proxies=config.internal_endpoint_proxy or None,
        llm_max_tokens=config.memory_llm_max_tokens,
        vector_store_provider=vector_store_admin.provider,
    )
    mirror = None
    if config.memory_milvus_mirror_collection:
        mirror = MilvusMirror(
            url=config.milvus_url,
            database=config.milvus_database,
            collection=config.memory_milvus_mirror_collection,
            token=config.milvus_token,
        )
    return Mem0LibraryMemoryBackend(
        config=mem0_config,
        max_concurrent_writes=config.memory_backend_max_concurrent_writes,
        max_concurrent_reads=config.memory_backend_max_concurrent_reads,
        collection_analyzer=config.memory_milvus_analyzer,
        mirror=mirror,
    )


def _build_mem0_engine(backend: Any) -> MemoryEngine:
    from thinkback.memory.backends.mem0_adapter import Mem0EngineAdapter

    return Mem0EngineAdapter(backend)


def _mem0_readiness_checks() -> Mapping[str, ReadinessCheck]:
    # 延迟 import：readiness 在收集探针时会导入本模块，模块级导入会成环。
    # 每次收集都从模块属性取函数，测试替换 readiness.check_milvus /
    # check_mem0_library 仍然生效。
    from thinkback.infra import readiness

    return {
        "milvus": readiness.check_milvus,
        "mem0": readiness.check_mem0_library,
    }


def _build_hindsight_backend(config: Settings) -> Any:
    """构造 Hindsight 适配器。

    Hindsight 没有「后端 + 适配器」两层 —— 它的 REST 客户端就是适配器的
    依赖。所以这里直接造适配器，让注册表的 ``build_backend`` /
    ``build_engine`` 两步保持统一形状。
    """
    from thinkback.memory.backends.hindsight_adapter import HindsightEngineAdapter
    from thinkback.memory.backends.hindsight_client import HindsightApiClient

    client = HindsightApiClient(
        config.memory_hindsight_url,
        api_key=config.memory_hindsight_api_key,
        timeout_seconds=config.memory_hindsight_timeout_seconds,
        proxy=config.memory_hindsight_proxy or None,
    )
    return HindsightEngineAdapter(client)


def _build_hindsight_engine(backend: Any) -> MemoryEngine:
    """Hindsight 的适配器**就是**引擎端口本身（不需要再套一层）。"""
    if not isinstance(backend, MemoryEngine):
        raise TypeError(f"hindsight backend is not a MemoryEngine: {type(backend).__name__}")
    return backend


def _hindsight_readiness_checks() -> Mapping[str, ReadinessCheck]:
    from thinkback.infra import readiness

    return {"hindsight": readiness.check_hindsight}


register_engine(
    EngineFactory(
        name="mem0",
        build_backend=_build_mem0_backend,
        build_engine=_build_mem0_engine,
        readiness_checks=_mem0_readiness_checks,
        description="Mem0 Library + Milvus（默认 L3 引擎适配器）",
    )
)

register_engine(
    EngineFactory(
        name="hindsight",
        build_backend=_build_hindsight_backend,
        build_engine=_build_hindsight_engine,
        readiness_checks=_hindsight_readiness_checks,
        description="Hindsight HTTP API（第二个随包 L3 引擎适配器）",
    )
)
