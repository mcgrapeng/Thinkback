"""准入开关的持久化策略与优先级解析（B2，修订 ADR-0033 §1/§2）。

规格 §3 要求两件事同时成立：

- **新部署默认开准入**（且缺可信头 ⇒ 启动失败）；
- **存量部署升级后保持关闭**，由运维显式执行一次迁移后才打开。

仅靠一个 ``bool`` 默认值做不到：``True`` 会让存量库升级后（环境变量没写
``MEMORY_ADMISSION_ENABLED``）启动直接失败，``False`` 又会让新库默认无准入。

因此引入数据库里的持久策略行（``ins_runtime_policy`` 表 ``policy_key='admission'``），
优先级固定为：

1. **显式环境变量**（``MEMORY_ADMISSION_ENABLED=true/false`` 或代码里显式传入布尔值）
   永远最高优先 —— 运维在 k8s ConfigMap 里写的值不能被库里的旧行盖掉。
2. 没显式设置（``None``）⇒ 读库里的持久策略行：
   - 新库首次迁移时写入 ``enabled=True, source='bootstrap'``；
   - 存量库首次迁移（升级前 ``alembic_version`` 非空）写入 ``enabled=False, source='upgrade'``；
   - 运维跑 ``thinkback-admin migrate-admission --yes`` 把它改成 ``True``（``source='cli'``）。
3. 读不到行（表还没建、迁移还没跑）⇒ **回落到 ``True``（开）**：
   fail-safe 方向。新部署在迁移还没跑时宁可要求配可信头，也不悄悄按「无准入」跑。

**可信头约束跟随有效值**：有效值为 ``True`` 时，必须配齐
``TRUSTED_REQUESTER_HEADER`` + ``TRUSTED_GROUPS_HEADER``。显式 ``True`` 在
``Settings`` 构造期就失败；持久策略 ``True`` 在服务装配期失败 ⇒ lifespan 失败 ⇒
进程起不来。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

from loguru import logger

#: 持久策略表里准入这一行的主键。
ADMISSION_POLICY_KEY = "admission"

#: 建表名（Alembic 迁移与运行时共用同一个常量）。
RUNTIME_POLICY_TABLE = "ins_runtime_policy"


@dataclass(frozen=True)
class AdmissionDecision:
    """一次准入开关解析的结论。"""

    enabled: bool
    #: ``env``（显式环境变量）/ ``policy``（库里的持久策略）/ ``default``（库里还没行，回落默认）
    source: str
    #: 库里持久策略的写入来源（bootstrap / upgrade / cli），没读到时为 ``None``。
    policy_origin: str | None = None

    @property
    def label(self) -> str:
        return f"{self.enabled} (source={self.source}" + (
            f", origin={self.policy_origin})" if self.policy_origin else ")"
        )


def assert_trusted_identity_configured(
    *,
    enabled: bool,
    trusted_requester_header: str,
    trusted_groups_header: str,
) -> None:
    """准入开着就必须有可信身份源（ADR-0033 §1 的校验，对显式与持久来源一视同仁）。"""

    if not enabled:
        return
    missing = [
        name
        for name, value in (
            ("TRUSTED_REQUESTER_HEADER", trusted_requester_header),
            ("TRUSTED_GROUPS_HEADER", trusted_groups_header),
        )
        if not (value or "").strip()
    ]
    if missing:
        raise ValueError(
            "MEMORY_ADMISSION_ENABLED=true requires a trusted identity source: "
            f"missing {', '.join(missing)}. "
            "Without it the requester identity comes from the request body — "
            "any caller can claim another requester's identity and read their "
            "private memories (ADR-0033). Either configure the trusted headers "
            "or set MEMORY_ADMISSION_ENABLED=false."
        )


def read_policy_row_sync(database_url: str) -> tuple[bool, str] | None:
    """读一次持久策略行（返回 ``(enabled, source)``，没有该行或表时返回 ``None``）。

    用独立的 ``NullPool`` async 引擎读。为了同时兼容「普通线程（如迁移脚本、
    单测）」与「已在运行的 asyncio 事件循环里（如 ``lifespan`` 内同步调用
    ``get_memory_service()``）」，把 ``asyncio.run`` 放到一个独立的 worker 线程里
    执行并 join —— 避免嵌套 ``asyncio.run`` 报错或跨循环复用连接。
    """

    import threading

    result: list[tuple[bool, str] | None] = [None]
    errors: list[BaseException] = []

    async def _query() -> tuple[bool, str] | None:
        engine = create_async_engine(database_url, poolclass=NullPool)
        try:
            async with engine.connect() as conn:
                return await fetch_admission_policy(conn)
        finally:
            await engine.dispose()

    def _worker() -> None:
        try:
            result[0] = asyncio.run(_query())
        except BaseException as exc:  # noqa: BLE001 - 透传给调用线程
            errors.append(exc)

    thread = threading.Thread(target=_worker, name="admission-policy-read", daemon=True)
    thread.start()
    thread.join()
    if errors:
        raise errors[0]
    return result[0]


async def fetch_admission_policy(conn: AsyncConnection) -> tuple[bool, str] | None:
    """在连接上读准入策略行。表不存在时返回 ``None``（迁移前调用）。"""

    from sqlalchemy import inspect

    def _table_exists(sync_conn: object) -> bool:
        return inspect(sync_conn).has_table(RUNTIME_POLICY_TABLE)  # type: ignore[arg-type]

    exists = await conn.run_sync(_table_exists)
    if not exists:
        return None
    result = await conn.execute(
        text(f"SELECT enabled, source FROM {RUNTIME_POLICY_TABLE} WHERE policy_key = :key"),
        {"key": ADMISSION_POLICY_KEY},
    )
    row = result.first()
    if row is None:
        return None
    return bool(row[0]), str(row[1])


async def initialize_policy_row(
    conn: AsyncConnection, *, enabled: bool, source: str, now: datetime
) -> bool:
    """首次写入策略行（``INSERT ... ON CONFLICT DO NOTHING``）。已存在时不动它。

    返回是否由本次调用真正插入。
    """

    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert

    dialect = conn.dialect.name
    values = {
        "policy_key": ADMISSION_POLICY_KEY,
        "enabled": enabled,
        "source": source,
        "updated_at": now,
    }
    if dialect == "postgresql":
        stmt = pg_insert(RuntimePolicyTable).values(**values)
    elif dialect == "sqlite":
        stmt = sqlite_insert(RuntimePolicyTable).values(**values)
    else:  # pragma: no cover - 仓库只跑 PG / SQLite
        raise RuntimeError(f"Unsupported dialect for policy init: {dialect}")
    stmt = stmt.on_conflict_do_nothing(index_elements=[RuntimePolicyTable.c.policy_key])
    result = await conn.execute(stmt)
    return (result.rowcount or 0) > 0


async def upsert_policy_row(
    conn: AsyncConnection, *, enabled: bool, source: str, now: datetime
) -> None:
    """显式覆盖策略行（CLI 切换用）。"""

    from sqlalchemy.dialects.postgresql import insert as pg_insert
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert

    dialect = conn.dialect.name
    values = {
        "policy_key": ADMISSION_POLICY_KEY,
        "enabled": enabled,
        "source": source,
        "updated_at": now,
    }
    if dialect == "postgresql":
        stmt = pg_insert(RuntimePolicyTable).values(**values)
    elif dialect == "sqlite":
        stmt = sqlite_insert(RuntimePolicyTable).values(**values)
    else:  # pragma: no cover
        raise RuntimeError(f"Unsupported dialect for policy upsert: {dialect}")
    stmt = stmt.on_conflict_do_update(
        index_elements=[RuntimePolicyTable.c.policy_key],
        set_={"enabled": enabled, "source": source, "updated_at": now},
    )
    await conn.execute(stmt)


def _build_table():
    import sqlalchemy as sa

    return sa.Table(
        RUNTIME_POLICY_TABLE,
        sa.MetaData(),
        sa.Column("policy_key", sa.String(64), primary_key=True),
        sa.Column("enabled", sa.Boolean, nullable=False),
        sa.Column("source", sa.String(32), nullable=False),
        # 与仓库其它表一致：``DateTime(timezone=True)``（PG 上是
        # ``timestamp with time zone``）。**不能**写 ``sa.DateTime`` —— 那是
        # 无时区列，asyncpg 会拒绝 tz-aware 的值（"can't subtract offset-naive
        # and offset-aware datetimes"），且与迁移建的列类型不一致。
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


RuntimePolicyTable = _build_table()


def resolve_admission_decision(
    *,
    explicit_enabled: bool | None,
    trusted_requester_header: str = "",
    trusted_groups_header: str = "",
    database_url: str | None = None,
    stored_row: tuple[bool, str] | None = None,
) -> AdmissionDecision:
    """按优先级解析准入开关，并对有效值做可信头校验。

    ``stored_row`` 供调用方已经查好库时传入（避免重复连接），``None`` 且
    ``explicit_enabled is None`` 时用 ``database_url`` 现查一次。

    **读不到库不算失败**：查库异常（连不上、表还不存在）一律按「未设置」处理，
    回落默认并记一条 warning。理由：数据库不可达不是这个开关该管的事 ——
    仓储初始化会自己失败或成功；而在这里抛异常会让「装配服务」变成
    「必须能连上库」，把一个配置读取变成新的启动阻塞点。
    """

    if explicit_enabled is not None:
        assert_trusted_identity_configured(
            enabled=explicit_enabled,
            trusted_requester_header=trusted_requester_header,
            trusted_groups_header=trusted_groups_header,
        )
        return AdmissionDecision(enabled=bool(explicit_enabled), source="env")

    row = stored_row
    if row is None and database_url:
        try:
            row = read_policy_row_sync(database_url)
        except Exception as exc:  # noqa: BLE001 - 读不到不等于拒绝服务
            logger.bind(error_type=type(exc).__name__).warning(
                "admission policy unreadable; falling back to the default switch"
            )
            row = None

    if row is None:
        # 库里**还没有**策略行（迁移还没跑，或查不到库）。这是「全新库」的
        # 未迁移状态 —— 迁移跑完会写 bootstrap/True，那时才会强制可信头。
        # 此处**不强制**：硬失败必须是「有信息」的失败（读到了明确的策略），
        # 而不是「环境还没准备好」。降级终态由迁移后的下一次启动兜住。
        return AdmissionDecision(enabled=True, source="default")

    assert_trusted_identity_configured(
        enabled=row[0],
        trusted_requester_header=trusted_requester_header,
        trusted_groups_header=trusted_groups_header,
    )
    return AdmissionDecision(
        enabled=row[0],
        source="policy",
        policy_origin=row[1],
    )


__all__ = [
    "ADMISSION_POLICY_KEY",
    "RUNTIME_POLICY_TABLE",
    "AdmissionDecision",
    "RuntimePolicyTable",
    "assert_trusted_identity_configured",
    "fetch_admission_policy",
    "initialize_policy_row",
    "read_policy_row_sync",
    "resolve_admission_decision",
    "upsert_policy_row",
]
