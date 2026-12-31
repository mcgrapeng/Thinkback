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

- 全新库第一次执行本迁移 ⇒ 写入 ``enabled=True, source='bootstrap'``；
- 存量库升级执行本迁移 ⇒ 写入 ``enabled=False, source='upgrade'``。

**怎么判「存量」**：看业务表在不在（``ins_memory``）。这个判据与
``alembic_version`` 的时序无关 —— alembic 是**逐个迁移推进** ``alembic_version``
的，等到本迁移执行时，它早已被前面的迁移写成旧 head 了，那时
「全新库跑完整条链」与「存量库只差最后一步」看起来一模一样（这正是
ADR-0033 §2 当年写下「判定不了存量 vs 新部署」的原因）。

而业务表不一样：``ins_memory`` 一旦建好就一直在。全新库里它不存在
（第一条建表迁移还没跑），存量库里它存在。**在任意时刻都成立的判据**，
不需要在 Alembic 之外加任何前置检查。

**幂等与重启安全**：``INSERT ... ON CONFLICT DO NOTHING`` 只写第一行；服务
后续重启（``alembic_version`` 已是 ``20261231_0037``，不执行本迁移）不会重跑；
即便手动重跑也不会覆盖运维已经用 CLI 改过的值（``source='cli'``）。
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

#: 判「存量库」的业务表：它在第一条建表迁移里创建，于是一直存在。
_EXISTING_MARKER_TABLE = "ins_memory"


def _has_existing_data(bind: object) -> bool:
    """业务表里有没有真实数据（= 这个库有没有历史）。"""

    inspector = sa.inspect(bind)
    for table in ("ins_memory", "ins_admin_audit", "ins_current_summary"):
        if not inspector.has_table(table):
            continue
        row = bind.execute(sa.text(f"SELECT 1 FROM {table} LIMIT 1")).first()  # type: ignore[attr-defined]
        if row is not None:
            return True
    return False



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

    # 判「存量 vs 新库」：**业务表里有没有真实数据**。
    #
    # 为什么不用 alembic_version：alembic 是**逐个迁移推进**它的，本迁移执行时
    # 它早已被前面的迁移写成旧 head 了 ——「全新库跑完整条链」与「存量库只差
    # 最后一步」在那一刻完全一样（这正是 ADR-0033 §2 当年写下「判定不了存量
    # vs 新部署」的原因）。判据必须落在**链外**才能拿到。
    #
    # 为什么不用「业务表在不在」：全新库跑到本迁移时 ins_memory 已经建好了，
    # 两种情况都是「在」。
    #
    # 「有没有数据」则**在任意时刻都成立**，且语义更准：**这个库有没有历史**。
    # 两种情况的正确处置：
    #   · 有数据 ⇒ 存量 ⇒ 保持准入**关闭**。若误判成新库而翻开准入，那些
    #     没带受众标签的存量记忆会全部不可见（fail-closed）——
    #     用户看到的是「记忆全丢了」。这是本条最危险的失败模式。
    #   · 无数据 ⇒ 新库 ⇒ 开启准入。此时库里没有任何记忆会被挡住，
    #     所以「要求配可信头否则起不来」不造成任何数据损失。
    # **没有一种情况会造成数据丢失** —— 这是选这个判据的理由。
    existing = _has_existing_data(bind)
    enabled = "false" if existing else "true"
    source = "upgrade" if existing else "bootstrap"
    op.execute(
        sa.text(
            f"INSERT INTO {_TABLE} (policy_key, enabled, source, updated_at) "
            f"VALUES ('admission', {enabled}, :source, :now) "
            f"ON CONFLICT (policy_key) DO NOTHING"
        ).bindparams(source=source, now=datetime.now(UTC))
    )


def downgrade() -> None:
    bind = op.get_bind()
    if sa.inspect(bind).has_table(_TABLE):
        op.drop_table(_TABLE)
