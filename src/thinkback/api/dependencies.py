"""API dependency accessors.

提供 FastAPI Depends 注入所需的工厂：
- ``get_settings``：返回单例 ``Settings``，常用于业务端点按环境分支。
- ``get_memory_backend``：按 ``MEMORY_ENGINE`` 从引擎注册表构造后端实例。
- ``get_memory_engine``：把后端实例适配成当前引擎选择的 ``MemoryEngine``。
- ``get_memory_service``：单例 ``MemoryService``，懒加载 + 双重检查锁。

单例生命周期与 FastAPI lifespan 绑定；lifespan 退出时会调用
``shutdown_l3_executor`` / ``repository.close()`` 释放线程资源。
"""

import json
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from loguru import logger

from thinkback.domain.admission import DefaultAdmissionLayer
from thinkback.domain.audit_anchor import parse_secret
from thinkback.domain.engine import MemoryEngine
from thinkback.domain.keys import DEFAULT_NAMESPACE
from thinkback.domain.memory_types import (
    MemoryTypeRegistry,
    default_registry,
    has_profile,
    load_registry,
)
from thinkback.domain.policy_validation import conflict_policy_findings
from thinkback.domain.summarization import SummaryComposer
from thinkback.infra.admission_policy import resolve_admission_decision
from thinkback.infra.config import Settings, settings
from thinkback.infra.llm import OpenAICompatibleLLMClient
from thinkback.memory.backends import MemoryBackend
from thinkback.memory.backends.registry import resolve_engine_factory
from thinkback.memory.consolidator import MemoryConsolidator
from thinkback.memory.decay import MemoryDecaySweeper
from thinkback.memory.l2_refresh import build_default_composer_with
from thinkback.memory.own_extraction import OwnExtractionResult, extract_with_own_llm
from thinkback.memory.repositories import SqlAlchemyMemoryRepository
from thinkback.memory.service import MemoryService, OwnExtractor

_memory_service: MemoryService | None = None
_memory_service_lock = threading.Lock()


def get_settings() -> Settings:
    """返回当前进程共享的 ``Settings`` 单例。"""

    logger.bind(environment=settings.environment).debug("settings dependency requested")
    return settings


def _build_shared_executor(settings: Settings) -> ThreadPoolExecutor:
    """后台 LLM/清扫共享的线程池（与 service 内部 L3 executor 同参数）。"""

    global _shared_bg_executor, _shared_bg_executor_lock
    with _shared_bg_executor_lock:
        if _shared_bg_executor is None:
            _shared_bg_executor = ThreadPoolExecutor(
                max_workers=settings.memory_l3_executor_workers,
                thread_name_prefix="thinkback-bg",
            )
        return _shared_bg_executor


_shared_bg_executor: ThreadPoolExecutor | None = None
_shared_bg_executor_lock = threading.Lock()


def build_decay_sweeper(
    config: Settings | None = None, repository: Any = None
) -> MemoryDecaySweeper | None:
    """按配置构造遗忘清扫器；``memory_decay_enabled=false`` 返回 None（默认）。"""

    current_settings = config or settings
    if not current_settings.memory_decay_enabled:
        logger.info("memory decay disabled: keeping all ACTIVE memories reachable")
        return None
    assert repository is not None
    return MemoryDecaySweeper(
        repository=repository,
        executor=_build_shared_executor(current_settings),
        min_age_days=current_settings.memory_decay_min_age_days,
        unrecalled_days=current_settings.memory_decay_unrecalled_days,
        sweep_interval_seconds=current_settings.memory_decay_sweep_interval_seconds,
    )


def get_l2_summary_composer(config: Settings | None = None) -> SummaryComposer | None:
    """按配置构造 L2 LLM 综合摘要合成器；``memory_l2_llm_enabled=false`` 时返回 None（拼接降级）。"""

    current_settings = config or settings
    if not current_settings.memory_l2_llm_enabled:
        logger.info("memory l2 llm summary disabled: keeping concat fallback")
        return None
    client = OpenAICompatibleLLMClient(
        base_url=current_settings.memory_llm_base_url,
        api_key=current_settings.llm_api_key or "not-required",
        model=current_settings.memory_llm_model,
        timeout_seconds=current_settings.memory_l2_llm_timeout_seconds,
        max_tokens=current_settings.memory_l2_llm_max_tokens,
    )
    return build_default_composer_with(client.complete)


def get_own_extractor(config: Settings | None = None) -> OwnExtractor | None:
    """按配置构造自建抽取入口（ADR-0038 第 3 步）。

    ``memory_extraction_mode="mem0"`` 时返回 None —— 引擎自己抽，不需要
    自建抽取器。**不返回 None 冒充成功**：调用方在 ``mem0`` 模式下根本不会
    调它。

    ``min_candidates=0`` 的理由：寒暄本来就抽不出事实，把「没抽到」判成失败
    会让整轮写入失败、**丢事实**。「该抽却没抽」是质量信号，不是失败 ——
    它由 ``payload_parsed`` 与 ``dropped`` 落进结构化日志，可观测但不阻断。
    """
    current_settings = config or settings
    if current_settings.memory_extraction_mode == "mem0":
        return None
    client = OpenAICompatibleLLMClient(
        base_url=current_settings.memory_llm_base_url,
        api_key=current_settings.llm_api_key or "not-required",
        model=current_settings.memory_llm_model,
        timeout_seconds=current_settings.memory_extraction_llm_timeout_seconds,
        max_tokens=current_settings.memory_extraction_llm_max_tokens,
    )

    def _extract(messages: list[dict[str, str]], instructions: str) -> OwnExtractionResult:
        return extract_with_own_llm(
            messages,
            instructions=instructions,
            complete=client.complete,
            min_candidates=0,
        )

    return _extract


def get_memory_backend(config: Settings | None = None) -> MemoryBackend:
    """按 ``MEMORY_ENGINE`` 从引擎注册表构造后端实例。

    每次调用都会返回一个新实例（依赖图层面），但多数引擎内部客户端构造
    昂贵，因此生产调用方应复用 ``get_memory_service`` 的后端引用。
    未注册的引擎名直接报错，不静默回落。
    """

    current_settings = config or settings
    factory = resolve_engine_factory(current_settings.memory_engine)
    backend_log = logger.bind(
        engine=current_settings.memory_engine,
        backend_type=factory.name,
        milvus_database=current_settings.milvus_database,
        milvus_collection=current_settings.memory_milvus_collection,
        llm_model=current_settings.memory_llm_model,
        embedding_model=current_settings.memory_embedding_model,
        embedding_dims=current_settings.memory_embedding_dims,
        max_concurrent_writes=current_settings.memory_backend_max_concurrent_writes,
        max_concurrent_reads=current_settings.memory_backend_max_concurrent_reads,
    )
    backend_log.debug("memory backend initialization started")
    backend = factory.build_backend(current_settings)
    backend_log.debug("memory backend initialized")
    return backend


def get_memory_engine(backend: MemoryBackend, config: Settings | None = None) -> MemoryEngine:
    """把后端实例适配到当前选择引擎的 ``MemoryEngine`` 端口。"""
    current_settings = config or settings
    factory = resolve_engine_factory(current_settings.memory_engine)
    return factory.build_engine(backend)


def build_registry_provider(
    config: Settings | None = None,
) -> Callable[[str], MemoryTypeRegistry]:
    """按 namespace 加载记忆类型注册表。

    profile 目录约定：``<dir>/<namespace>.json``。``memory_type_profile_dir``
    可以是逗号分隔的多个目录（按顺序找第一个命中的）—— 企业自己的 profile
    挂在一个目录、镜像内置的在另一个目录，企业新增记忆类型不必重建镜像。

    两种失败分开处理：
    - **配置缺失**（该 namespace 在所有目录里都没有 profile 文件）：生产环境
      报错；开发环境回落默认注册表，因为开发期 namespace 可能还没配。
    - **配置非法**（解析失败、字段未知、取值非法）：**任何环境都报错**。
      静默换一套策略等于让企业以为在跑自己的记忆类型规则，实际跑的是
      内置默认规则 —— 这类「配置看起来生效了」比启动失败危险得多。
      ADR-0004 / D29。
    """
    current_settings = config or settings
    profile_dir = current_settings.memory_type_profile_dir
    strict = current_settings.environment == "production"
    # 每个 (namespace, 类型) 只报一次：注册表是按请求读的（无缓存），不去重
    # 会把启动提示变成日志洪水。
    warned_inert_conflicts: set[tuple[str, str]] = set()

    def provider(namespace: str) -> MemoryTypeRegistry:
        if not has_profile(profile_dir, namespace):
            if strict and namespace != DEFAULT_NAMESPACE:
                # 非默认 namespace 却没有任何 profile：说明部署漏了配置。
                # 静默用默认注册表 = 行业类型全部「未注册」，而调用方以为
                # 自己的类型规则在生效。
                raise RuntimeError(
                    f"no memory type profile for namespace {namespace!r} in {profile_dir}"
                )
            registry = default_registry()
        else:
            try:
                registry = load_registry(profile_dir, namespace)
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                logger.bind(
                    namespace=namespace,
                    profile_dir=str(profile_dir),
                    error_type=type(exc).__name__,
                ).error("memory type profile load failed")
                raise RuntimeError(
                    f"memory type profile for namespace {namespace!r} could not be loaded: {exc}"
                ) from exc
        _warn_inert_conflict_policies(registry, namespace, warned_inert_conflicts)
        return registry

    return provider


def _warn_inert_conflict_policies(
    registry: MemoryTypeRegistry,
    namespace: str,
    warned: set[tuple[str, str]],
) -> None:
    """声明了 overwrite 却算不出冲突键的类型 → 那条覆盖策略是空配置。

    引擎（mem0 2.2.1）的写入路径只产 ADD、不裁决冲突，所以类型声明的
    ``conflict`` 是**唯一**的覆盖机制。冲突键取自事实文本的「属性名：值」形状，
    而文本形状由 per-type 抽取指令规定：指令要求写成 ``工艺节点：3nm``，
    属性名「工艺节点」才是可信的冲突键。没有指令的类型回退到 9 个固定 P0
    槽位（中文消费级：昵称 / 宠物 / 住址 / 生日 …）—— 企业垂类事实基本落
    在这之外，于是 ``conflict: overwrite`` 只对命中槽位的事实生效。

    这类问题在配置里看不出来：``conflict: overwrite`` 写得规规矩矩，校验也
    全过。所以在这里点名 —— 运维改配置（补一份抽取指令）比在运行日志里猜
    要快得多。

    只报不改：补抽取指令会改变抽取形状与既有行为，那是独立一批。
    """

    for finding in conflict_policy_findings(registry):
        type_name = str(finding["type"])
        key = (namespace, type_name)
        if key in warned:
            continue
        warned.add(key)
        logger.bind(namespace=namespace, memory_type=type_name).warning(
            "memory type declares conflict='overwrite' but has no per-type extraction "
            "prompt: the overwrite policy can only take effect for facts matching the "
            "fixed P0 slots. Add an extraction_prompt that writes facts as "
            "'<attribute>: <value>' to make it effective."
        )


def build_consolidator(
    config: Settings | None,
    service: MemoryService,
    repository: Any,
) -> MemoryConsolidator | None:
    """构造 L3 巩固器（执行规格 §4 c）；``memory_consolidation_enabled=false`` 返回 None。

    巩固器需要三个「只有服务层才给得出」的能力，所以由这里**延迟绑定**到
    已构造好的 service 上，而不是在 service 构造里 new 出来：
    - ``complete``：LLM 调用（巩固要调 LLM）；
    - ``conflict_key_of``：冲突键（需要类型注册表）；
    - ``write_observation``：把观察写成一条 L3 记忆（走服务层的写入与索引）。
    """
    current_settings = config or settings
    if not current_settings.memory_consolidation_enabled:
        return None
    client = OpenAICompatibleLLMClient(
        base_url=current_settings.memory_llm_base_url,
        api_key=current_settings.llm_api_key or "not-required",
        model=current_settings.memory_llm_model,
        timeout_seconds=current_settings.memory_extraction_llm_timeout_seconds,
        max_tokens=current_settings.memory_extraction_llm_max_tokens,
    )

    def _conflict_key(memory_text: str, memory_type: str, memory_scope_id: str) -> str | None:
        """冲突键由服务层算 —— 与写入路径**同一个函数**。

        为什么必须同一个：巩固把「同一冲突键的事实」合并成观察。如果巩固
        这里算的键和写入路径算的键不一样，会出现「写入时判它们不冲突、
        巩固时却把它们当成同一件事」—— 一条观察合并了两件不同的事。
        """
        return service._conflict_key(memory_text, memory_type or None, memory_scope_id)

    return MemoryConsolidator(
        repository=repository,
        executor=_build_shared_executor(current_settings),
        complete=client.complete,
        write_observation=service._write_consolidated_observation,
        conflict_key_of=_conflict_key,
        min_facts=current_settings.memory_consolidation_min_facts,
        max_facts=current_settings.memory_consolidation_max_facts,
        sweep_interval_seconds=current_settings.memory_consolidation_interval_seconds,
    )


def get_memory_service() -> MemoryService:
    """懒加载 ``MemoryService`` 单例。

    使用双重检查锁保证：
    - 第一次访问触发真实构造（包含 SQLAlchemy 后端 + Mem0 客户端）。
    - 后续访问零成本命中。
    """

    global _memory_service
    if _memory_service is None:
        with _memory_service_lock:
            if _memory_service is None:  # double-checked locking
                service_log = logger.bind(
                    repository_type="sqlalchemy",
                    engine=settings.memory_engine,
                    backend_type=settings.memory_engine,
                    l3_write_mode=settings.memory_l3_write_mode,
                    l3_executor_workers=settings.memory_l3_executor_workers,
                    l3_max_pending_tasks=settings.memory_l3_max_pending_tasks,
                    l3_queue_wait_seconds=settings.memory_l3_queue_wait_seconds,
                    l2_llm_enabled=settings.memory_l2_llm_enabled,
                )
                service_log.info("memory service initialization started")
                p0_slots_warning = settings.memory_p0_slots_warning
                if p0_slots_warning:
                    logger.bind(
                        allowed_slots=settings.memory_p0_slots_list,
                    ).warning(p0_slots_warning)
                namespace_warning = settings.memory_namespace_boundary_warning
                if namespace_warning:
                    logger.warning(namespace_warning)
                repository = SqlAlchemyMemoryRepository(
                    l1_cache_enabled=settings.memory_l1_cache_enabled,
                    # 审计链的库外锚（ADR-0036）。路径与密钥都空 = 不锚定，
                    # 核验器会明确报「无锚 ⇒ unverifiable」，不会报通过。
                    #
                    # 密钥用**同一个解码函数**（``parse_secret``）—— 仓库里有
                    # 两条路径读同一个密钥（这里与核验器），口径必须一致：
                    # 两边算出不同的 HMAC ⇒ 链没动却报「锚被替换」。
                    audit_anchor_path=settings.memory_audit_anchor_file,
                    audit_anchor_secret=parse_secret(settings.memory_audit_anchor_secret),
                )
                backend = get_memory_backend(settings)
                _memory_service = MemoryService(
                    repository=repository,
                    backend=backend,
                    engine=get_memory_engine(backend, settings),
                    mem0_infer_facts=settings.memory_infer_facts,
                    rerank_enabled=settings.memory_rerank_enabled,
                    # 谁来做 L3 事实抽取（ADR-0038 第 3 步）。
                    #
                    # own 模式下 own_extractor 必填 —— 服务层构造期就会拦住
                    # 「声明了 own 却没给抽取器」，不允许静默回退到 mem0
                    # （那会把「自建抽取没接上」伪装成「mem0 抽取正常」）。
                    extraction_mode=settings.memory_extraction_mode,
                    own_extractor=get_own_extractor(settings),
                    registry_provider=build_registry_provider(settings),
                    l3_write_mode=settings.memory_l3_write_mode,
                    l3_executor_workers=settings.memory_l3_executor_workers,
                    l3_max_pending_tasks=settings.memory_l3_max_pending_tasks,
                    l3_queue_wait_seconds=settings.memory_l3_queue_wait_seconds,
                    l2_summary_composer=get_l2_summary_composer(settings),
                    l2_refresh_interval_rounds=settings.memory_l2_refresh_interval_rounds,
                    decay_sweeper=build_decay_sweeper(settings, repository),
                    # 心跳必须显著快于孤儿回收阈值：否则健康的长任务会被
                    # 误判成孤儿并被标成 failed。
                    task_heartbeat_seconds=max(5.0, settings.task_orphan_running_seconds / 3.0),
                    # 召回准入层（ADR-0022）。默认关（存量数据没有受众标签，
                    # 打开会看起来像「记忆全丢了」）；接入方确认数据已带标签后
                    # 显式打开。开了之后请求必须带 requester —— 不带的请求
                    # 一律 fail-closed 拒绝。
                    admission_layer=(
                        DefaultAdmissionLayer()
                        if resolve_admission_decision(
                            explicit_enabled=settings.memory_admission_enabled,
                            trusted_requester_header=settings.trusted_requester_header,
                            trusted_groups_header=settings.trusted_groups_header,
                            database_url=settings.database_url,
                        ).enabled
                        else None
                    ),
                )
                _memory_service._consolidator = build_consolidator(
                    settings, _memory_service, repository
                )
                service_log.info("memory service initialized")
    return _memory_service


def reset_memory_service() -> None:
    """lifespan 退出时重置 ``MemoryService`` 单例。

    shutdown 已把旧单例的 repository 事件循环关闭、L3 executor 释放；
    若单例残留，同进程的下一次生命周期（测试逐用例的 app、开发期
    reload）会在 startup 复用已关闭的仓储 —— reclaim 等首次调用拿到
    "event loop is closed" 而静默失效。旧对象引用（如 gRPC servicer
    持有的）行为不变：关闭后调用本就应 fail-fast。
    """

    global _memory_service
    with _memory_service_lock:
        _memory_service = None
