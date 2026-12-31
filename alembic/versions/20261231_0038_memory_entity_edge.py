"""实体-事实边表（B7(a) / ADR-0042）

Revision ID: 20261231_0038
Revises: 20261231_0037
Create Date: 2026-12-31

为什么要有这张表：

规格 §4 a 要求「把 mem0 的 entity linking 升格为 Thinkback 自己的实体-事实边，
落在 PG」。现状是**实体关系隐式寄存在文本里**：

- 冲突键（``_conflict_key``）从 ``属性名：值`` 的文本里解析属性名 ——
  算不出就只报 warning，类型声明的 ``overwrite`` 成了空配置；
- 图谱页只能从 ``memory_text`` + metadata **推导** user / slot / source
  三类节点，推不出「这条事实的属性是什么」。

把关系落成显式的边，这两处才**看得见、查得到、可重建**。

**为什么是派生数据**：边从 ``memory_text`` + ``memory_type`` 推导，可重建。
所以它不参与删除的权威判据（权威仍是 ``ins_memory``），但它必须跟着删除
一起消失 —— 否则图上会留下指向已删事实的悬空边。

**为什么带 user_id / memory_scope_id**：与事实同口径。不同作用域的同名实体
是不同实体 —— 跨作用域连边会把两个租户的事实混成一条关系。

**幂等**：唯一约束 ``(memory_id, entity_name, entity_kind)`` 让重放写入不产生
重复边。
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261231_0038"
down_revision: str | None = "20261231_0037"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "ins_memory_entity_edge"


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("edge_id", sa.String(length=64), nullable=False),
        sa.Column("memory_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=128), nullable=False),
        sa.Column("memory_scope_id", sa.String(length=128), nullable=False),
        sa.Column("entity_name", sa.String(length=128), nullable=False),
        sa.Column("entity_kind", sa.String(length=32), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("edge_id"),
        sa.UniqueConstraint(
            "memory_id",
            "entity_name",
            "entity_kind",
            name="uq_ins_memory_entity_edge_target",
        ),
    )
    op.create_index("ix_ins_memory_entity_edge_memory_id", _TABLE, ["memory_id"])
    op.create_index("ix_ins_memory_entity_edge_user_id", _TABLE, ["user_id"])
    op.create_index("ix_ins_memory_entity_edge_memory_scope_id", _TABLE, ["memory_scope_id"])
    op.create_index("ix_ins_memory_entity_edge_entity_name", _TABLE, ["entity_name"])
    op.create_index(
        "ix_ins_memory_entity_edge_entity_scope",
        _TABLE,
        ["user_id", "memory_scope_id", "entity_name"],
    )


def downgrade() -> None:
    op.drop_index("ix_ins_memory_entity_edge_entity_scope", table_name=_TABLE)
    op.drop_index("ix_ins_memory_entity_edge_entity_name", table_name=_TABLE)
    op.drop_index("ix_ins_memory_entity_edge_memory_scope_id", table_name=_TABLE)
    op.drop_index("ix_ins_memory_entity_edge_user_id", table_name=_TABLE)
    op.drop_index("ix_ins_memory_entity_edge_memory_id", table_name=_TABLE)
    op.drop_table(_TABLE)
