"""准入默认策略的持久化表（B2：新库默认开、存量库保持关）

Revision ID: 20261231_0037
Revises: 20261231_0036
Create Date: 2026-12-31

为什么要有这张表：

规格 §3 要求「新部署默认开准入、存量部署保持关，由运维显式切换」。
单靠环境变量默认值做不到：

- 默认写 ``True`` ⇒ 存量部署升级后（环境变量里没写
  ``MEMORY_ADMISSION_ENABLED``）会撞上「开准入必须有可信头」直接起不来，
  违背「存量行为不变」；
- 默认写 ``False`` ⇒ 新部署默认无准入，回到「定位说治理优先、默认却是关」。

因此把「未显式设环境变量时的默认开关」落进数据库：

- 全新库第一次执行迁移 ⇒ 本迁移写入 ``enabled=True, source='bootstrap'``；
- 存量库升级执行迁移 ⇒ ``thinkback.infra.database.migration`` 在跑 Alembic
  **之前**记录「升级前 ``alembic_version`` 非空」，迁移后在同一进程内把这行
  覆盖成 ``enabled=False, source='upgrade'``（``ON CONFLICT DO NOTHING`` 先行、
  随后由迁移入口按新/存量修正首值）。

**幂等与重启安全**：``INSERT ... ON CONFLICT DO NOTHING`` 只写第一行；服务
后续重启（``alembic_version`` 已是 ``20261231_0037``，不执行本迁移）不会重跑；
即便手动重跑也不会覆盖运维已经用 CLI 改过的值。
"""

from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa

from alembic import op

revision: str = "20261231_0037"
down_revision: str | None = "20261231_0036"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "ins_runtime_policy"


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table(_TABLE):
        op.create_table(
            _TABLE,
            sa.Column("policy_key", sa.String(length=64), primary_key=True),
            sa.Column("enabled", sa.Boolean(), nullable=False),
            sa.Column("source", sa.String(length=32), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )

    # 默认先按「新部署开」写首行。若这是一次存量升级，迁移入口会在本迁移
    # 返回后、同一 advisory lock 内把它改成 False（见 migration.py）。
    op.execute(
        sa.text(
            f"INSERT INTO {_TABLE} (policy_key, enabled, source, updated_at) "
            "VALUES ('admission', true, 'bootstrap', :now) "
            f"ON CONFLICT (policy_key) DO NOTHING"
        ).bindparams(now=datetime.now(UTC))
    )


def downgrade() -> None:
    bind = op.get_bind()
    if sa.inspect(bind).has_table(_TABLE):
        op.drop_table(_TABLE)
