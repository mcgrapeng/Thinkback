"""thinkback FastAPI application factory."""

from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from threading import Thread
from time import perf_counter, time
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.routing import APIRoute
from loguru import logger

from thinkback.api.health import router as health_router
from thinkback.api.memory import router as memory_router
from thinkback.domain.engine import EngineCapabilities, validate_required_capabilities
from thinkback.infra.config import settings
from thinkback.infra.logging import clear_trace_id, configure_logging, set_trace_id

# 进程启动时间戳（_lifespan 内赋值，admin/api/health/detail 用）
PROCESS_STARTED_AT: float = 0.0

OPENAPI_DESCRIPTION = """
thinkback 首版主链路记忆服务 API。

图形化 API 文档：

- Swagger UI: `/docs`
- ReDoc: `/redoc`
- OpenAPI JSON: `/openapi.json`

本 API 覆盖记忆写入、召回、管理、删除、后台任务查询和健康检查。
真实质量、性能与稳定性结论应以脚本输出和发布归档为准。
"""

OPENAPI_TAGS = [
    {
        "name": "health",
        "description": "服务健康、存活和依赖就绪检查。",
    },
    {
        "name": "memory",
        "description": "记忆写入、召回、管理、删除和后台任务查询。",
    },
]


def _validate_engine_capabilities(service: Any) -> None:
    """启动期校验引擎的强制能力（ADR-0016）。

    缺能力就抛 ``MissingCapabilityError`` 阻止启动。失败信息要能直接指向
    运维动作：缺哪个能力、为什么非要它。
    """
    capabilities = getattr(service, "engine_capabilities", None)
    if not isinstance(capabilities, EngineCapabilities):
        capabilities = EngineCapabilities(0)
    backend = getattr(service, "backend", None)
    engine_id = getattr(backend, "engine_id", None) or type(backend).__name__
    validate_required_capabilities(str(engine_id), capabilities)
    logger.bind(
        engine_id=str(engine_id),
        capabilities=sorted(
            c.name for c in EngineCapabilities if c in capabilities and c.name is not None
        ),
    ).info("engine capabilities validated")


def _build_lifespan(
    *, run_startup_tasks: bool
) -> Callable[[FastAPI], AbstractAsyncContextManager[None]]:
    """按开关构造 lifespan。

    ``run_startup_tasks=False``（单测用）：跳过迁移、Milvus 建库与启动恢复，
    也不起内嵌 gRPC server。单测必须能在没有 PG / Milvus / LLM 的机器上跑。
    """

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:  # noqa: ARG001
        """FastAPI 生命周期管理。

        启动阶段：
        1. 运行 Alembic 迁移，确保数据库结构已对齐；
        2. lazy-create Milvus 数据库（避免 mem0 在写时碰到 code=800）；
        3. 如启用 gRPC，则启动内置 gRPC server 并开启 reflection。

        退出阶段：
        1. 排空 L3 后台队列；
        2. 关闭 L3 executor（仅当 service 自身拥有时）；
        3. 关闭 SqlAlchemyMemoryRepository 的 worker 事件循环；
        4. 关闭 gRPC server（带 grace）；
        5. 释放 asyncpg 连接池。

        任何步骤失败都不应阻塞其它步骤 —— 全部用 try/except + warning 兜底。
        """

        logger.info("memory service lifespan startup started")
        # 进程启动时刻（Overview 服务身份卡需要：uptime）
        import thinkback.api.app as _app_module

        _app_module.PROCESS_STARTED_AT = time()

        if run_startup_tasks:
            # 引擎能力校验（ADR-0016）：缺强制能力就**硬失败**，不让服务带着
            # 无法兑现的记忆契约跑起来。
            #
            # 只在生产路径校验：``run_startup_tasks=False`` 是单测模式，测试
            # 替身不代表真实引擎，强制它声明能力会让替身变成负载 —— 单测要
            # 测的是 lifespan 的流程，不是引擎的能力集。
            #
            # 失败抛 ``MissingCapabilityError`` 阻止 lifespan 完成，进程退出。
            # 这是刻意的：缺 SCOPED_ERASE 的引擎会让服务看起来健康，直到第一次
            # 擦除才发现原文还在 —— 那是合规事故，不是可用性问题。

            # Run database migrations on startup
            from thinkback.infra.database.migration import run_migrations_serialized_async

            try:
                # 带 advisory lock：部署里最多三个进程会同时跑 DDL（lifespan + 迁移 Job
                # + 多副本），alembic 默认不加锁，并发迁移会撞「already exists」或死锁。
                await run_migrations_serialized_async()
                logger.info("memory service database migrations applied")
            except Exception as exc:
                logger.error(f"Failed to run database migrations: {exc}")
                raise

            # 多副本前置检查：宣称多副本但前置没齐时硬失败。
            # 静默跑起来的后果是重试被当成新写入、限流额度按副本数放大、
            # 别的副本追加的轮次本副本看不见。
            from thinkback.infra.replica_guard import assert_multi_replica_ready

            assert_multi_replica_ready(settings)

            # Make sure the configured Milvus database exists; mem0 won't create it
            # itself and would otherwise fail every append with code 800 once it tries
            # to write. Best-effort: log a warning if the lazy-create fails so the
            # service still boots in degraded mode.
            from thinkback.infra.milvus import ensure_milvus_database

            ensure_milvus_database(
                milvus_url=settings.milvus_url,
                milvus_database=settings.milvus_database,
                milvus_token=settings.milvus_password or None,
            )
        else:
            # 单测模式：不碰任何外部依赖。关停流程照常执行（排空队列、
            # 关 executor、重置单例），否则测试里的后台线程会泄漏。
            logger.info("memory service lifespan startup tasks skipped")

        # 启动恢复：回收上一个进程实例被硬杀时遗留的孤儿 running 任务，
        # 避免 GetTask 客户端永远轮询。内部已按阈值做条件回收并吞掉失败。
        from thinkback.api.dependencies import get_memory_service

        # 服务单例在 lifespan 内**同步**构造：构造只碰 PG 引擎与 Mem0 客户端，
        # 不发网络请求，代价可忽略。不这样做的话单例由后台线程懒构造，
        # 启动完成时可能还没建好 —— 首个请求会与恢复线程竞争同一个单例。
        service = get_memory_service()

        # 引擎能力校验（ADR-0016）：缺强制能力就**硬失败**，不让服务带着
        # 无法兑现的记忆契约跑起来。放在服务构造之后（要先拿到能力声明）。
        #
        # 只在生产路径校验：``run_startup_tasks=False`` 是单测模式，测试
        # 替身不代表真实引擎，强制它声明能力会让替身变成负载 —— 单测要
        # 测的是 lifespan 的流程，不是引擎的能力集。
        if run_startup_tasks:
            _validate_engine_capabilities(service)

        # 预热后端客户端：mem0 客户端懒构造，``Memory.from_config`` 要 3-4 秒。
        # 放在启动期做，首个用户请求就不用等这 4 秒（实测真实栈首个 append
        # 延迟 4.5s，其中 3.7s 花在客户端构造上）。
        warmup = getattr(getattr(service, "backend", None), "warmup", None)
        if callable(warmup):
            try:
                warmup()
            except Exception as exc:  # noqa: BLE001 - 预热失败不该挡住启动
                logger.bind(error_type=type(exc).__name__).warning(
                    "memory backend warmup failed on startup"
                )

        # 已接受（async 返回 accepted）但没写完的 L3 写入：按 journal 重放，
        # 否则进程崩溃后那条长期记忆会永久缺失。必须在孤儿回收之前跑：
        # 回收会把超龄 RUNNING 标成 failed，回收后就认不出「待重放」的工作了。
        #
        # 放后台线程：重放最多 200 次 LLM 抽取，卡在 lifespan 里会让就绪探针
        # 超时 → Pod 被判定不健康 → CrashLoopBackOff（要恢复的 Pod 自己起不来）。
        def _recover_pending_writes() -> None:
            # 用 lifespan 已构造好的实例：后台线程里再调 get_memory_service()
            # 会在服务关闭后把单例重新造出来（关停后仍持有仓储）。
            try:
                recovered = service.recover_pending_writes()
            except Exception as exc:  # noqa: BLE001 - 恢复失败不该挡住启动
                logger.bind(error_type=type(exc).__name__).warning(
                    "memory pending write recovery failed on startup"
                )
                return
            if recovered:
                logger.bind(recovered_count=recovered).warning(
                    "memory pending writes recovered on startup"
                )
            # 回收排在重放之后：回收会把超龄 RUNNING 标成 failed，认不出
            # 「待重放」的工作了。
            try:
                reclaimed = service.reclaim_orphan_running_tasks()
            except Exception as exc:  # noqa: BLE001 - 回收失败不该挡住启动
                logger.bind(error_type=type(exc).__name__).warning(
                    "memory orphan running task reclaim failed on startup"
                )
                return
            if reclaimed:
                logger.bind(reclaimed_count=len(reclaimed)).warning(
                    "memory orphan running tasks reclaimed on startup"
                )

        if run_startup_tasks:
            Thread(
                target=_recover_pending_writes, name="pending-write-recovery", daemon=True
            ).start()

        grpc_server = None
        if run_startup_tasks and settings.grpc_enabled:
            from thinkback.rpc.server import create_server

            grpc_server, address = create_server(
                service,
                host=settings.grpc_host,
                port=settings.grpc_port,
                max_workers=settings.grpc_max_workers,
                max_concurrent_rpcs=settings.grpc_max_concurrent_rpcs or None,
            )
            grpc_server.start()
            logger.bind(address=address).info("grpc server started")
        logger.info("memory service lifespan startup completed")
        yield
        # Drain in-flight L3 background tasks before shutting down executors,
        # so async-mode append/delete/rebuild tasks don't get stuck in RUNNING.
        # Then explicitly shutdown the L3 executor (for owned executors) so
        # SIGTERM exits promptly instead of hanging on idle workers.
        from thinkback.api.dependencies import _memory_service, reset_memory_service

        if _memory_service is not None:
            try:
                _memory_service.drain_l3_background_tasks(timeout=30)
            except Exception as exc:  # noqa: BLE001
                # drain 会把在途任务的失败抛出来；但它不能挡住 executor 关闭：
                # 否则异常直接冒到 lifespan 之外，SIGTERM 会挂在在途任务上。
                logger.warning(f"memory l3 drain failed during shutdown: {exc}")
            _memory_service.shutdown_l3_executor(wait=False)
            logger.info("memory l3 background tasks drained")
            # 防御性关闭 SqlAlchemyMemoryRepository 的 worker 事件循环，
            # 避免 daemon=True 丢弃 in-flight run_coroutine_threadsafe 任务、
            # 导致 DB session 未 close 而泄漏。
            try:
                _memory_service.repository.close(timeout=5.0)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"memory repository close failed: {exc}")
        if grpc_server is not None:
            grpc_server.stop(grace=settings.grpc_shutdown_grace_seconds)
            logger.info("grpc server stopped")

        from thinkback.infra.database.engine import engine as db_engine
        from thinkback.infra.database.engine import readiness_engine

        try:
            await db_engine.dispose()
            await readiness_engine.dispose()
            logger.info("database engine connection pool disposed")
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"database engine dispose failed: {exc}")

        # 最后一步：重置服务单例。旧单例的 repository/executor 均已关闭，
        # 残留会让同进程的下一次生命周期（测试逐用例 app、开发期 reload）
        # 在 startup 复用已关闭仓储而静默失效。
        reset_memory_service()
        logger.info("memory service singleton reset")

    return lifespan


# 生产 lifespan（跑迁移/建库/恢复/起 gRPC）。保留这个名字：外部代码与测试
# 直接构造 FastAPI(lifespan=...) 时用它。
_lifespan = _build_lifespan(run_startup_tasks=True)


def _register_request_middleware(app: FastAPI) -> None:
    """注册 trace_id + 访问日志中间件。

    - 从请求头 ``X-Trace-Id`` / ``X-Request-Id`` 取 trace_id，没有则生成；
    - 写入 ContextVar，让所有 loguru 日志自动带上 ``trace_id``；
    - 响应回写 ``X-Trace-Id``，方便调用方串联链路；
    - finally 中清空 ContextVar，避免下一个请求误继承 trace_id。
    """

    @app.middleware("http")
    async def trace_and_access_log(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        incoming_trace_id = request.headers.get("X-Trace-Id") or request.headers.get("X-Request-Id")
        trace_id = set_trace_id(incoming_trace_id.strip() if incoming_trace_id else None)
        started_at = perf_counter()
        response: Response | None = None
        try:
            response = await call_next(request)
            response.headers["X-Trace-Id"] = trace_id
            return response
        finally:
            duration_ms = (perf_counter() - started_at) * 1000
            logger.debug(
                "HTTP request completed",
                method=request.method,
                path=request.url.path,
                status_code=response.status_code if response else 500,
                duration_ms=round(duration_ms, 2),
            )
            clear_trace_id()


def _declare_readiness_overload_response(app: FastAPI) -> None:
    """把 ``/health/ready`` 的 503（依赖未就绪）写进 OpenAPI 契约。

    就绪探针在数据库 / Milvus / Mem0 任一不可用时返回 503 让上游摘流——
    这是**契约内的合法答案**。不写进 schema 的话，schemathesis 的
    status_code_conformance 会判成"未声明状态码"（契约比实现窄）。
    """

    for route in app.routes:
        if isinstance(route, APIRoute) and route.path == "/health/ready":
            route.responses = {
                **route.responses,
                503: {"description": "依赖未就绪（数据库 / Milvus / Mem0 任一不可用），上游应摘流"},
            }


def create_app(*, run_startup_tasks: bool = True) -> FastAPI:
    """创建并配置 FastAPI 应用实例。

    流程：
    1. 配置 loguru 日志；
    2. 构造 FastAPI（挂 lifespan、中间件、OpenAPI 元数据）；
    3. 注册 trace_id 中间件；
    4. include health + memory 路由；
    5. 添加根路径的 ``/`` 探活接口。

    ``run_startup_tasks=False`` 跳过迁移、Milvus 建库与启动恢复这三件
    碰外部依赖的事，并不起内嵌 gRPC server。单测用它构造应用：单测必须
    不依赖真实 PG / Milvus / LLM，否则同一份代码在有数据库的机器上绿、
    在 CI 上红。
    """

    configure_logging()
    logger.bind(
        app_name=settings.app_name,
        app_version=settings.app_version,
        environment=settings.environment,
        debug=settings.debug,
    ).info("memory service app creation started")
    app = FastAPI(
        lifespan=_build_lifespan(run_startup_tasks=run_startup_tasks),
        title=f"{settings.app_name} Memory Service API",
        summary="Thinkback 记忆服务接口文档",
        version=settings.app_version,
        description=OPENAPI_DESCRIPTION,
        openapi_tags=OPENAPI_TAGS,
        servers=[
            {"url": "http://localhost:8000", "description": "本地调试"},
            {"url": "/", "description": "当前部署环境"},
        ],
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        debug=settings.debug,
    )
    _register_request_middleware(app)

    # 接入协议:限流(按客户端 IP)+ 幂等(写操作)+ 标准化错误。
    # 内网部署（方案二）：业务面免鉴权，不再注册 v1 与密钥管理路由。
    from thinkback.api.errors_standard import register_exception_handlers
    from thinkback.api.idempotency import IdempotencyMiddleware
    from thinkback.api.ratelimit import RateLimitMiddleware
    from thinkback.api.trusted_user import TrustedUserHeaderMiddleware

    register_exception_handlers(app)
    app.add_middleware(IdempotencyMiddleware)
    app.add_middleware(
        RateLimitMiddleware,
        rate_limit_per_minute=settings.memory_rate_limit_per_minute,
        burst=settings.memory_rate_limit_burst,
    )
    if bool(settings.trusted_requester_header) != bool(settings.trusted_groups_header):
        raise ValueError("trusted_requester_header and trusted_groups_header must be set together")
    if settings.trusted_user_header or settings.trusted_requester_header:
        # Starlette 后注册的中间件先执行。身份必须最外层：否则缓存重放或
        # 按自报 user 限流会绕开绑定，造成正文泄漏或冒名耗尽额度。
        app.add_middleware(
            TrustedUserHeaderMiddleware,
            header_name=settings.trusted_user_header,
            enabled=bool(settings.trusted_user_header),
        )
        logger.warning(
            "trusted identity binding 已启用：user_header={} requester_header={} groups_header={}",
            settings.trusted_user_header or "(off)",
            settings.trusted_requester_header or "(off)",
            settings.trusted_groups_header or "(off)",
        )

    app.include_router(health_router)
    _declare_readiness_overload_response(app)
    app.include_router(memory_router)

    # 治理台 M1：只读聚合端点（免鉴权，D10），见 docs/管理后台设计方案。
    from thinkback.api.admin import router as admin_router

    app.include_router(admin_router)
    # D10：管理面不校验调用方，信任边界是网络边界（k8s/networkpolicy.yaml）。
    # 治理面能删任意用户的全部记忆、列出全库，所以每次启动都把这件事说在
    # 日志里 —— 「以为还有鉴权」这个心智模型比漏洞本身更危险。
    logger.warning(
        "admin api 已挂载且不校验调用方（D10）：/admin/api/* —— "
        "信任边界是网络边界，请确认集群的 NetworkPolicy 生效且 CNI 支持"
    )
    cors_origins = [
        origin.strip() for origin in settings.admin_cors_allow_origins.split(",") if origin.strip()
    ]
    if cors_origins:
        from fastapi.middleware.cors import CORSMiddleware

        app.add_middleware(
            CORSMiddleware,
            allow_origins=cors_origins,
            allow_methods=["GET", "POST"],
            allow_headers=["Authorization"],
        )

    @app.get("/")
    async def root() -> dict[str, str]:
        """根路径探活：返回服务名 + 版本号 + 状态，不依赖任何外部依赖。"""

        return {
            "name": settings.app_name,
            "version": settings.app_version,
            "status": "running",
            "scope": "memory-service",
        }

    logger.info("memory service app created")
    return app


app = create_app()

__all__ = ["app", "create_app"]
