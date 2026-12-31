"""实体-事实边的仓储行为（B7(a) / ADR-0042）。

两个仓储实现跑**同一组断言** —— 口径必须一致（in-memory 与 SQL 版
行为不同的地方就是 bug）。

判据：
1. 落边后能按实体名查回来；
2. **幂等**：重放写入不产生重复边；
3. **作用域隔离**：不同作用域的同名实体是不同实体；
4. **事实删除 ⇒ 边一起消失**（不留悬空边）。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from thinkback.infra.database.base import Base
from thinkback.memory.repositories import InMemoryMemoryRepository, SqlAlchemyMemoryRepository


@pytest.fixture(params=["in_memory", "sqlalchemy"])
def repository(request: pytest.FixtureRequest, tmp_path: Path):  # type: ignore[no-untyped-def]
    if request.param == "in_memory":
        yield InMemoryMemoryRepository()
        return

    db_path = tmp_path / "entity_edge.db"

    async def _create() -> None:
        engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}", poolclass=NullPool)
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        await engine.dispose()

    import asyncio

    asyncio.run(_create())
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}", poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    repo = SqlAlchemyMemoryRepository(session_factory=factory)
    yield repo
    repo.close()


def test_edges_can_be_read_back_by_entity_name(repository) -> None:  # type: ignore[no-untyped-def]
    """落边 ⇒ 按实体名查得到。"""
    repository.add_entity_edges(
        memory_id="m-1",
        user_id="u-1",
        memory_scope_id="thinkback",
        entity_names=("工艺节点",),
    )

    found = repository.list_entity_edges(
        user_id="u-1", memory_scope_id="thinkback", entity_name="工艺节点"
    )

    assert [edge.memory_id for edge in found] == ["m-1"]
    assert found[0].entity_kind == "attribute"


def test_writing_the_same_edge_twice_keeps_one_edge(repository) -> None:  # type: ignore[no-untyped-def]
    """**幂等**：重放写入不产生重复边。"""
    for _ in range(3):
        repository.add_entity_edges(
            memory_id="m-1",
            user_id="u-1",
            memory_scope_id="thinkback",
            entity_names=("工艺节点",),
        )

    found = repository.list_entity_edges(user_id="u-1", memory_scope_id="thinkback")

    assert len(found) == 1


def test_the_same_entity_name_in_another_scope_is_a_different_entity(
    repository,  # type: ignore[no-untyped-def]
) -> None:
    """跨作用域不连边 —— 同名实体在两个作用域里是两回事。"""
    repository.add_entity_edges(
        memory_id="m-1",
        user_id="u-1",
        memory_scope_id="scope-a",
        entity_names=("工艺节点",),
    )
    repository.add_entity_edges(
        memory_id="m-2",
        user_id="u-1",
        memory_scope_id="scope-b",
        entity_names=("工艺节点",),
    )

    scope_a = repository.list_entity_edges(user_id="u-1", memory_scope_id="scope-a")
    scope_b = repository.list_entity_edges(user_id="u-1", memory_scope_id="scope-b")

    assert [edge.memory_id for edge in scope_a] == ["m-1"]
    assert [edge.memory_id for edge in scope_b] == ["m-2"]


def test_another_user_does_not_see_these_edges(repository) -> None:  # type: ignore[no-untyped-def]
    """跨用户不连边。"""
    repository.add_entity_edges(
        memory_id="m-1",
        user_id="u-1",
        memory_scope_id="thinkback",
        entity_names=("工艺节点",),
    )

    assert repository.list_entity_edges(user_id="u-2", memory_scope_id="thinkback") == []


def test_deleting_the_fact_removes_its_edges(repository) -> None:  # type: ignore[no-untyped-def]
    """事实被删 ⇒ 边一起消失（不留悬空边）。

    边是派生数据，但它**必须**跟着删除走 —— 图上留着指向已删事实的边，
    用户会以为「这条事实还在，只是没显示出来」。
    """
    repository.add_entity_edges(
        memory_id="m-1",
        user_id="u-1",
        memory_scope_id="thinkback",
        entity_names=("工艺节点",),
    )

    repository.delete_memory_rows(["m-1"])

    assert repository.list_entity_edges(user_id="u-1", memory_scope_id="thinkback") == []


def test_deleting_edges_does_not_delete_the_fact(repository) -> None:  # type: ignore[no-untyped-def]
    """单独删边**不**删事实 —— 边是派生的，事实是权威。"""
    repository.add_entity_edges(
        memory_id="m-1",
        user_id="u-1",
        memory_scope_id="thinkback",
        entity_names=("工艺节点",),
    )

    deleted = repository.delete_entity_edges_for_memories(["m-1"])

    assert deleted == 1
    assert repository.list_entity_edges(user_id="u-1", memory_scope_id="thinkback") == []
