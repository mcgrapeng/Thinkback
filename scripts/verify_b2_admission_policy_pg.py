"""B2 端到端验证（真实 PostgreSQL，临时库，跑完即删）。

验证两条路径：
- 全新空库 ⇒ 迁移后策略行为 ``enabled=True, source='bootstrap'``；
- 存量库（``alembic_version`` 已有旧 revision）⇒ ``enabled=False, source='upgrade'``；
- 运维 CLI 打开后（``source='cli'``）重跑迁移入口 ⇒ **不被冲掉**。

用真实 PG 跑是因为 SQLite 的 ``ON CONFLICT`` 与方言细节与 PG 不同，
而这段逻辑的落点正是「迁移入口 + 真实数据库」。
"""

from __future__ import annotations

import asyncio
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import create_async_engine  # noqa: E402
from sqlalchemy.pool import NullPool  # noqa: E402

from thinkback.infra import admission_policy as ap  # noqa: E402
from thinkback.infra.database import migration as migration_module  # noqa: E402

PG_BASE = "postgresql+asyncpg://postgres:postgres@localhost:5433"


async def _reset_db(db: str) -> None:
    admin = create_async_engine(
        f"{PG_BASE}/postgres", poolclass=NullPool, isolation_level="AUTOCOMMIT"
    )
    try:
        async with admin.connect() as conn:
            await conn.execute(text(f"DROP DATABASE IF EXISTS {db}"))
            await conn.execute(text(f"CREATE DATABASE {db}"))
    finally:
        await admin.dispose()


async def _seed_existing_data(db: str, revision: str) -> None:
    """把库造成「存量库」的样子：真实的老 schema + **已有业务数据**。

    存量部署必然写过记忆/审计。判据是「业务表里有没有数据」，所以这里必须
    真的插一行 —— 空表不算存量（那是全新库）。

    用 ``alembic upgrade <旧 revision>`` 建出**真实的老 schema**（而不是手工
    stamp —— stamp 会让后续 0036 的 add_column 撞上「列已存在」）。
    """

    import thinkback.infra.config as config_module
    from alembic import command

    os.environ["DATABASE_URL"] = f"postgres://postgres:postgres@localhost:5433/{db}"
    os.environ["POSTGRES_HOST"] = "localhost"
    os.environ["POSTGRES_PORT"] = "5433"
    os.environ["POSTGRES_USER"] = "postgres"
    os.environ["POSTGRES_PASSWORD"] = "postgres"
    os.environ["POSTGRES_DATABASE"] = db
    config_module.get_settings.cache_clear()
    config_module.settings = config_module.get_settings()

    cfg = migration_module._build_alembic_config()
    import threading

    errors: list[BaseException] = []

    def _run() -> None:
        try:
            command.upgrade(cfg, revision)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    thread = threading.Thread(target=_run, name="tb-b2-seed", daemon=True)
    thread.start()
    thread.join()
    if errors:
        raise errors[0]

    # 插一条记忆 ⇒ 这个库「有历史」⇒ 判据应为存量。
    engine = create_async_engine(f"{PG_BASE}/{db}", poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO ins_memory (memory_id, backend_memory_id, user_id, "
                    "memory_scope_id, source_refs, source_type, memory_status, "
                    "data_classification, memory_text, backend_categories, metadata, "
                    "created_at, updated_at, recall_count) "
                    "VALUES ('m-seed', 'bm-seed', 'u-seed', 's-seed', '[]'::json, "
                    "'IMPORT', 'ACTIVE', 'INTERNAL', '存量记忆', '[]'::json, '{}'::json, "
                    "now(), now(), 0)"
                )
            )
    finally:
        await engine.dispose()


async def _policy_row(db: str) -> tuple[bool, str] | None:
    engine = create_async_engine(f"{PG_BASE}/{db}", poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            return await ap.fetch_admission_policy(conn)
    finally:
        await engine.dispose()


def _run_migrations_for(db: str) -> None:
    """用**唯一迁移入口**跑一遍（与 lifespan / k8s Job 同一条路径）。

    同步入口（``run_migrations_with_advisory_lock``）内部用 ``asyncio.run``，
    不能在已有事件循环里调用 —— lifespan 走的是 ``run_migrations_serialized_async``
    （内部 ``to_thread``）。这里同理：丢到 worker 线程里跑。
    """

    import threading

    os.environ["DATABASE_URL"] = f"postgres://postgres:postgres@localhost:5433/{db}"
    os.environ["POSTGRES_HOST"] = "localhost"
    os.environ["POSTGRES_PORT"] = "5433"
    os.environ["POSTGRES_USER"] = "postgres"
    os.environ["POSTGRES_PASSWORD"] = "postgres"
    os.environ["POSTGRES_DATABASE"] = db
    # 让 Settings 重新构造（模块级单例已缓存）。
    import thinkback.infra.config as config_module

    config_module.get_settings.cache_clear()
    config_module.settings = config_module.get_settings()

    errors: list[BaseException] = []

    def _run() -> None:
        try:
            migration_module.run_migrations_with_advisory_lock()
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    thread = threading.Thread(target=_run, name="tb-b2-migrate", daemon=True)
    thread.start()
    thread.join()
    if errors:
        raise errors[0]


async def main() -> int:
    failures: list[str] = []

    fresh_db = "tb_b2_fresh"
    upgrade_db = "tb_b2_upgrade"

    await _reset_db(fresh_db)
    await _reset_db(upgrade_db)

    # ── 路径一：全新空库 ──────────────────────────────────────────────
    _run_migrations_for(fresh_db)
    row = await _policy_row(fresh_db)
    if row != (True, "bootstrap"):
        failures.append(f"fresh: expected (True, 'bootstrap'), got {row}")

    # ── 路径二：存量库（升级前 alembic_version 非空）────────────────────
    await _seed_existing_data(upgrade_db, "20261217_0018")
    _run_migrations_for(upgrade_db)
    row = await _policy_row(upgrade_db)
    if row != (False, "upgrade"):
        failures.append(f"upgrade: expected (False, 'upgrade'), got {row}")

    # ── 路径三：运维 CLI 打开后，重跑迁移入口不得冲掉 ──────────────────
    engine = create_async_engine(f"{PG_BASE}/{upgrade_db}", poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            await ap.upsert_policy_row(
                conn, enabled=True, source="cli", now=datetime.now(UTC)
            )
    finally:
        await engine.dispose()
    _run_migrations_for(upgrade_db)
    row = await _policy_row(upgrade_db)
    if row != (True, "cli"):
        failures.append(f"cli-preserved: expected (True, 'cli'), got {row}")

    for db in (fresh_db, upgrade_db):
        await _reset_db(db)

    if failures:
        print("FAILURES:")
        for f in failures:
            print(" -", f)
        return 1
    print("OK: fresh=bootstrap/True, upgrade=upgrade/False, cli-preserved=True/cli")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
