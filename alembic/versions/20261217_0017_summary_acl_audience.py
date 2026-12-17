"""L2 摘要带受众标签（ADR-0022）

Revision ID: 20261217_0017
Revises: 20261028_0016
Create Date: 2026-12-17

为什么加：

摘要是**聚合产物** —— 它由多轮对话合成而成。ADR-0022 §4 明确要求
「聚合产物同样过准入，不能因『是聚合出来的』而绕过」。理由很直白：
一轮 private 的对话被合进摘要后，摘要里就包含了那一轮的原文；若摘要
本身没有可见性标签，它就会按「无标签 ⇒ public」或「无标签 ⇒ 不过滤」
流给不该看到的人。

竞品对照里 OpenViking 就踩了这个坑（``semantic_processor.py:322-328``）：
目录的 ``.overview.md`` 聚合子节点摘要时 ``ctx`` 是 ``bypass_acl=True``，
检索时 ACL 只按目录 URI 判权 —— 受限子目录的内容通过父目录摘要进了上下文。

改动：

- ``ins_current_summary.acl_audience``：摘要的受众令牌。
  值取所聚合各轮受众的**交集**（最严的那个）；多轮受众互不相容时取空串
  （= 谁都看不到，fail-closed）。

已有行取空串：升级前的摘要是聚合产物但没有受众信息。空串意味着
「谁都看不到」—— 保守。真实调用方的摘要在下次刷新时会按各轮重算，
届时自动修正。宁可在刷新前少给，也不能先把内容给出去。
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261217_0017"
down_revision: str | None = "20261028_0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "ins_current_summary",
        sa.Column(
            "acl_audience",
            sa.String(length=128),
            nullable=False,
            server_default="",
        ),
    )


def downgrade() -> None:
    op.drop_column("ins_current_summary", "acl_audience")
