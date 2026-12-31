"""Database migration utilities for automatic schema upgrades on startup.

Mirrors ``upstream-service``'s ``migration::Migrator::up()`` call during app
startup: on FastAPI lifespan entry we block until ``alembic upgrade head``
has applied all pending revisions, then proceed to serve traffic.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from alembic.config import Config
from loguru import logger

from alembic import command

_PROJECT_ROOT = Path(__file__).resolve().parents[4]


def _build_alembic_config() -> Config:
    """构建指向项目根目录的 Alembic ``Config``。"""

    alembic_ini = _PROJECT_ROOT / "alembic.ini"
    if not alembic_ini.exists():
        raise FileNotFoundError(
            f"alembic.ini not found at {alembic_ini}. "
            "Cannot run migrations without Alembic configuration."
        )
    cfg = Config(str(alembic_ini))
    cfg.set_main_option("script_location", str(_PROJECT_ROOT / "alembic"))
    return cfg


def run_migrations() -> None:
    """执行 ``alembic upgrade head``：把数据库升到最新版本。

    Raises:
        Exception: If migration fails for any reason.
    """
    logger.info("Starting database migration")
    try:
        cfg = _build_alembic_config()
        logger.info("Executing alembic upgrade head")
        command.upgrade(cfg, "head")
        logger.info("Database migration completed successfully")
    except Exception as exc:
        logger.error(f"Database migration failed: {exc}")
        raise


async def run_migrations_async() -> None:
    """FastAPI lifespan 兼容的异步包装。

    Alembic 的 Python API 是同步的，而 ``env.py`` 通过 ``asyncio.run()``
    驱动 async 引擎——后者拒绝在已有事件循环中运行（FastAPI lifespan
    就是这种情况）。因此把同步 ``run_migrations`` 丢到工作线程（没有
    事件循环）里跑，再 ``await`` 结果。
    """
    await asyncio.to_thread(run_migrations)


async def run_migrations_serialized_async() -> None:
    """带 PostgreSQL advisory lock 的迁移执行（多进程启动时串行化）。

    部署拓扑里最多有三个进程同时对同一个库跑 DDL：FastAPI lifespan（每次
    启动都跑）、``k8s/job-migrate.yaml`` 的迁移 Job、以及多副本 Deployment。
    alembic 默认不加锁，并发 ``create_index`` / ``add_column`` 会撞
    「already exists」（Pod 启动失败）或死锁。

    advisory lock 是会话级的：拿不到锁就说明别的进程正在迁移 —— 等它。
    拿不到锁的等待上限由 ``pg_advisory_lock`` 的等待语义保证（阻塞直到可用）。
    """
    await asyncio.to_thread(run_migrations_with_advisory_lock)


# 固定一把 advisory lock 的 key（应用内唯一即可）。
_MIGRATION_LOCK_ID = 0x7E1BA6C0


def sa_inspect_has_table(sync_conn: object, table_name: str) -> bool:
    """在同步连接上判断表是否存在（``run_sync`` 的回调）。"""

    from sqlalchemy import inspect

    return bool(inspect(sync_conn).has_table(table_name))


async def database_already_migrated(conn: object) -> bool:
    """跑 Alembic **之前**判断：库里是否已经有旧迁移记录（= 存量库）。"""

    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import AsyncConnection

    assert isinstance(conn, AsyncConnection)
    exists = await conn.run_sync(lambda sc: sa_inspect_has_table(sc, "alembic_version"))
    if not exists:
        return False
    result = await conn.execute(text("SELECT version_num FROM alembic_version LIMIT 1"))
    return result.first() is not None


async def apply_upgrade_policy_for_existing_db(conn: object) -> None:
    """存量升级：把迁移刚写的 ``bootstrap`` 首值改成 ``False / upgrade``。

    **只改 ``source == 'bootstrap'`` 的行**：如果运维已经用 CLI 把准入打开
    （``source == 'cli'``），后续重启/Job 重跑迁移绝不能把它关回去。
    """

    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import AsyncConnection

    from thinkback.infra.admission_policy import (
        ADMISSION_POLICY_KEY,
        RUNTIME_POLICY_TABLE,
        upsert_policy_row,
    )

    assert isinstance(conn, AsyncConnection)
    if not await conn.run_sync(lambda sc: sa_inspect_has_table(sc, RUNTIME_POLICY_TABLE)):
        return
    row = (
        await conn.execute(
            text(f"SELECT enabled, source FROM {RUNTIME_POLICY_TABLE} WHERE policy_key = :k"),
            {"k": ADMISSION_POLICY_KEY},
        )
    ).first()
    if row is not None and row[1] == "bootstrap":
        from datetime import UTC, datetime

        await upsert_policy_row(conn, enabled=False, source="upgrade", now=datetime.now(UTC))


def run_migrations_with_advisory_lock() -> None:
    """拿 advisory lock 再跑迁移（同步版本，供 lifespan 与迁移 Job 使用）。

    在跑 Alembic **之前**记录「库里是否已有旧迁移版本」，据此把准入的初始策略
    区分成「新库默认开 / 存量库默认保持关」（规格 §3、B2）。
    """
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from thinkback.infra.config import settings

    # 独立引擎（NullPool）：锁连接与业务池彻底隔离，且事件循环归属干净 ——
    # 本函数跑在自己的 asyncio.run() 里，业务池的连接绑在别的循环上。
    lock_engine = create_async_engine(settings.database_url, poolclass=NullPool)
    is_postgres = lock_engine.dialect.name == "postgresql"

    async def _with_lock() -> None:
        try:
            async with lock_engine.connect() as conn:
                if is_postgres:
                    logger.info("acquiring migration advisory lock")
                    await conn.execute(
                        text("SELECT pg_advisory_lock(:lock_id)"),
                        {"lock_id": _MIGRATION_LOCK_ID},
                    )
                try:
                    is_upgrade = await database_already_migrated(conn)
                    logger.info("migration advisory lock acquired")
                    # 迁移在 worker 线程里跑（alembic 的 env.py 自己 asyncio.run）。
                    await asyncio.to_thread(run_migrations)
                    if is_upgrade:
                        await apply_upgrade_policy_for_existing_db(conn)
                        await conn.commit()
                finally:
                    if is_postgres:
                        await conn.execute(
                            text("SELECT pg_advisory_unlock(:lock_id)"),
                            {"lock_id": _MIGRATION_LOCK_ID},
                        )
                        await conn.commit()
        finally:
            await lock_engine.dispose()

    asyncio.run(_with_lock())


__all__ = [
    "run_migrations",
    "run_migrations_async",
    "run_migrations_serialized_async",
    "run_migrations_with_advisory_lock",
]


if __name__ == "__main__":  # pragma: no cover - 供 k8s 迁移 Job 调用
    # python -m thinkback.infra.database.migration
    # 迁移 Job 必须走这一条路径（而不是裸 alembic upgrade head）——
    # 否则 Job 与应用 lifespan 各跑各的 DDL，并发时撞「already exists」。
    run_migrations_with_advisory_lock()
