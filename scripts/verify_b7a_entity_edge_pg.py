"""B7(a) 端到端验证（真实 PostgreSQL，临时库，跑完即删）。

验证三件事：
1. ``alembic upgrade head`` 能把边表建出来（迁移写错 ⇒ 生产启动就炸）；
2. ORM 写的边能读回来（ORM 与迁移的表结构一致）；
3. **擦除删事实时边一起消失**（不留悬空边 —— 这是「可核验、可删除」的底线）。

用真实 PG 跑是因为 SQLite 验不了：partial index、方言细节、asyncpg 的
``ON CONFLICT`` 行为都与 PG 不同，而这段逻辑的落点正是「迁移 + 真实数据库」。

脚本建临时库、跑完删掉 —— 不碰任何既有库。
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import create_async_engine  # noqa: E402
from sqlalchemy.pool import NullPool  # noqa: E402

PG_BASE = "postgresql+asyncpg://postgres:postgres@localhost:5433"
DB_NAME = "tb_b7a_edge_verify"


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


def _run_migrations(db: str) -> None:
    """用**唯一迁移入口**跑一遍（与 lifespan / k8s Job 同一条路径）。

    同步入口（``run_migrations_with_advisory_lock``）内部用 ``asyncio.run``，
    不能在已有事件循环里调用 —— 丢到 worker 线程里跑（同 B2 的验证脚本）。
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

    from thinkback.infra.database import migration as migration_module

    errors: list[BaseException] = []

    def _run() -> None:
        try:
            migration_module.run_migrations_with_advisory_lock()
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    thread = threading.Thread(target=_run, name="tb-b7a-migrate", daemon=True)
    thread.start()
    thread.join()
    if errors:
        raise errors[0]


async def _verify(db: str) -> None:
    from thinkback.memory.repositories import SqlAlchemyMemoryRepository

    engine = create_async_engine(f"{PG_BASE}/{db}", poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            # 1. 表建出来了。
            exists = await conn.execute(text("SELECT to_regclass('public.ins_memory_entity_edge')"))
            assert exists.scalar() is not None, "边表没建出来"

        repo = SqlAlchemyMemoryRepository(session_factory=_session_factory(engine))
        try:
            # 2. ORM 写的边能读回来（表结构与 ORM 一致）。
            repo.add_memory_index(
                backend_memory_id="b-1",
                user_id="u-1",
                source_refs=[],
                memory_text="居住城市：上海",
            )
            memory_id = next(entry.memory_id for entry in repo.list_memories("u-1", "thinkback"))
            repo.add_entity_edges(
                memory_id=memory_id,
                user_id="u-1",
                memory_scope_id="thinkback",
                entity_names=("居住城市",),
            )
            edges = repo.list_entity_edges(
                user_id="u-1", memory_scope_id="thinkback", entity_name="居住城市"
            )
            assert len(edges) == 1, f"边读不回来：{edges}"
            assert edges[0].memory_id == memory_id

            # 幂等：重写不产生重复边。
            repo.add_entity_edges(
                memory_id=memory_id,
                user_id="u-1",
                memory_scope_id="thinkback",
                entity_names=("居住城市",),
            )
            edges = repo.list_entity_edges(user_id="u-1", memory_scope_id="thinkback")
            assert len(edges) == 1, f"幂等失败，边重复了：{edges}"

            # 3. 擦除删事实 ⇒ 边一起消失（不留悬空边）。
            repo.delete_memory_rows([memory_id])
            edges = repo.list_entity_edges(user_id="u-1", memory_scope_id="thinkback")
            assert not edges, f"事实删了边还在（悬空边）：{edges}"

            async with engine.connect() as conn:
                count = await conn.execute(text("SELECT count(*) FROM ins_memory_entity_edge"))
                assert count.scalar() == 0, "边没被清干净"
            print("B7(a) 真实 PG 验证通过：迁移建表 / 读写 / 幂等 / 删事实连带删边")
        finally:
            repo.close()
    finally:
        await engine.dispose()


def _session_factory(engine):  # type: ignore[no-untyped-def]
    from sqlalchemy.ext.asyncio import async_sessionmaker

    return async_sessionmaker(engine, expire_on_commit=False)


async def _main() -> int:
    await _reset_db(DB_NAME)
    try:
        _run_migrations(DB_NAME)
        await _verify(DB_NAME)
        return 0
    finally:
        await _reset_db(DB_NAME)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main()))
