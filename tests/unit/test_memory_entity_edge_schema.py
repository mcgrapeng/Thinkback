"""实体-事实边表结构的契约（B7(a) / ADR-0042）。

为什么这条要单独测：

1. **唯一约束承载幂等** —— 约束建错，重放写入会产生重复边，而重复边会让
   图谱页的关系数虚高（用户会以为「这条事实讲了两个属性」）；
2. **作用域索引是主查询路径** —— 按实体查事实（图谱页的实体搜索）走它；
3. **边表与 ORM 必须一致** —— Alembic 迁移与 ORM 定义是两份代码，它们不一致
   时，测试用 SQLite 建的表（ORM）与生产建的表（迁移）结构不同 ——
   于是「测试全绿、生产炸了」。

所以这里测的是 **ORM 定义的表结构**（运行时真正用的那份）。迁移文件本身的
正确性由真实 PG 上的 ``alembic upgrade head`` 验证。
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.pool import StaticPool

from thinkback.infra.database.base import Base
from thinkback.infra.database.models import MemoryEntityEdgeRecord

TABLE = MemoryEntityEdgeRecord.__tablename__


def _inspector() -> sa.Inspector:
    """建一遍表再检查它。

    SQLite 的内存库（``sqlite://``）在**所有连接**上共享同一个库，但连接
    关闭后库就没了 —— 所以 engine 必须一路持有到检查完成（这里用
    ``StaticPool`` 让所有会话复用同一条连接，engine 也被返回方持有）。
    """
    engine = sa.create_engine("sqlite://", poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sa.inspect(engine)


def test_the_edge_table_exists_with_the_expected_columns() -> None:
    """表与列齐全 —— 少一列就是「插的时候才发现没有」。"""
    columns = {col["name"] for col in _inspector().get_columns(TABLE)}

    assert {
        "edge_id",
        "memory_id",
        "user_id",
        "memory_scope_id",
        "entity_name",
        "entity_kind",
        "created_at",
    } <= columns


def test_the_same_target_cannot_have_two_edges() -> None:
    """唯一约束在：同一 (事实, 实体, 种类) 只能有一条边。

    约束承载幂等 —— 缺了它，重放写入会产生重复边。
    """
    unique = {
        tuple(sorted(col["column_names"])) for col in _inspector().get_unique_constraints(TABLE)
    }

    assert ("entity_kind", "entity_name", "memory_id") in unique


def test_the_entity_scope_index_exists() -> None:
    """按实体查事实的索引在（这是主查询路径）。"""
    index_names = {idx["name"] for idx in _inspector().get_indexes(TABLE)}

    assert "ix_ins_memory_entity_edge_entity_scope" in index_names


def test_the_memory_id_is_indexed_for_the_delete_path() -> None:
    """按事实删边（擦除路径）走 memory_id 索引。"""
    index_names = {idx["name"] for idx in _inspector().get_indexes(TABLE)}

    assert "ix_ins_memory_entity_edge_memory_id" in index_names
