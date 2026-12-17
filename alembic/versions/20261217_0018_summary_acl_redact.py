"""L2 摘要带「明细受限」标记（ADR-0023 answer_redacted）

Revision ID: 20261217_0018
Revises: 20261217_0017
Create Date: 2026-12-17

为什么加：

``acl_audience`` 解决了「谁能看到摘要」，但没有解决「谁能看到**明细**」。
一条记忆可以被标成 ``acl_redact``（可见但明细受限 ⇒ 动作建议
``answer_redacted``）。摘要由多轮原文合成 —— 只要含一轮受限内容，
摘要就不能当正常作答，否则调用方会把明细原样说出去。

聚合口径与 ``acl_audience`` 不同：受众取**交集**（最严），
redact 取**或**（任何一轮受限 ⇒ 整份受限）。

已有行取 ``false``：升级前的摘要没有这个信息，但它们的 ``acl_audience``
是空串（谁都看不到），所以不会因为默认值被放出去。
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261217_0018"
down_revision: str | None = "20261217_0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "ins_current_summary",
        sa.Column(
            "acl_redact",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )


def downgrade() -> None:
    op.drop_column("ins_current_summary", "acl_redact")
