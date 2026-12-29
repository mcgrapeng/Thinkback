"""旧数据补可见性标签（ADR-0033 §3）

Revision ID: 20261228_0033
Revises: 20261217_0018
Create Date: 2026-12-28

为什么加：

准入层（ADR-0022）的默认口径是「**没有受众令牌 ⇒ 挡住**」（fail-closed）。
所以 ``MEMORY_ADMISSION_ENABLED=true`` 之后，**升级前写入的、没带
``access_grant`` 的记忆全部不可见** —— 用户看到的是「记忆全丢了」。

本迁移给存量数据补上受众令牌。补的默认值是 ``user:<memory_owner>``
（private，��它只对属主可见）。

为什么是属主可见而不是「谁都看不到」：

- 「谁都看不到」= 空串。那不是保守，是**数据丢失** —— 连属主自己也看不到
  自己的记忆，且没有任何机制会把它修回来（标签不会自己长出来）。
- 「属主可见」= ``user:<owner>``。这是**不损失任何东西的最保守选择**：
  属主能看到自己写的东西（与开准入前的行为一致），别人看不到。
- ADR-0017 的 L2 摘要迁移取空串，是因为摘要是**聚合产物**，它的可见性
  应当是各轮受众的交集，而存量摘要没有各轮受众信息 ⇒ 交集无从计算 ⇒
  空串是那个场景下的正确保守值。这里的 L1 轮次与 L3 记忆**不是聚合产物**
  （它们各有明确的属主），所以属主可见是对的。

回填的表：

- ``ins_memory``（L3 本地索引）：标签在 ``metadata`` JSON 里的
  ``acl_audience`` 键。**没有独立的列** —— 记忆的可见性标签一直存在 JSON 里。
- ``ins_summary_round_journal``（L1 轮次）：标签在 ``request_metadata``
  JSON 里的 ``acl_audience`` 键。同样是 JSON，不是列。
- ``ins_current_summary``（L2 摘要）：**有** ``acl_audience`` 列
  （ADR-0017 加的），直接回填。

两处 JSON 列在真实 schema 里都是 ``NOT NULL``（实测），所以「metadata 为
NULL」那一档是**防御性**的 —— 回填不该依赖这一点（将来若有旧库是
nullable，这条仍能正确处理）。

**引擎侧（L3 向量库 / Milvus）不在本迁移里**：那不在同一个数据库，
且**当前端口做不到**（``MemoryEngine`` 的 ``update()`` 只改正文、不改
metadata，上游两个引擎都没有「只改 metadata」的入口）。详见
ADR-0033 §3.1；数据库侧之外的回填是 `scripts/backfill_access_grant.py`
（当前会明确拒绝执行并报出待补条数）。

**幂等**：只回填「没有标签」的行（``acl_audience`` 为空 / 键不存在）。
已带标签的行不动 —— 迁移重跑不会覆盖运维手工修过的标签。

**不覆盖已打标签的行是重要的**：升级前就有 ``access_grant`` 的记忆
（ADR-0022 落地后写入的），它们的标签是**调用方的真实意图**，
回填成 private 会把它们从 public 降级 —— 那是权限收紧，不是迁移。

注意：``user:`` 前缀与 ``domain/admission.py`` 的 ``audience_token``
口径一致（``AudienceKind.USER`` → ``user:<identifier>``），
两边用同一个函数生成令牌，不会出现「写进去的标签读不出来」。
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261228_0033"
down_revision: str | None = "20261217_0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


#: JSON 里存受众令牌的键（与 ``domain/admission.py`` 的 ``ACL_AUDIENCE_KEY`` 一致）。
_AUDIENCE_KEY = "acl_audience"


def _backfill_json_metadata(
    table: str,
    *,
    owner_column: str,
    metadata_column: str,
) -> None:
    """给「JSON 元数据里没有受众标签」的行补上 ``user:<owner>``。

    用 SQL 的 ``||`` 拼 JSON 是脆弱的（JSON 里的引号与转义），所以走
    PostgreSQL 的 ``jsonb``：``metadata`` 列是 JSON（不是 JSONB），先转成
    ``jsonb`` 改，再转回 ``json`` 写回 —— 转换由 PostgreSQL 做，转义正确。

    ``COALESCE`` 的两处：owner 为空时用空串（不生成 ``user:`` 这种
    半截令牌 —— 那个令牌谁都匹配不上，等于「不可见」，是安全的一侧）；
    metadata 为 NULL 时用 ``{}``（防御性：那两列在真实 schema 里是
    ``NOT NULL``，但回填不该依赖这一点 —— 将来若有旧库是 nullable，
    这条仍能正确处理）。
    """
    op.execute(
        sa.text(
            f"""
            UPDATE {table}
               SET {metadata_column} = (
                       COALESCE({metadata_column}, '{{}}'::json)::jsonb
                       || jsonb_build_object(
                              '{_AUDIENCE_KEY}',
                              'user:' || COALESCE({owner_column}, '')
                          )
                   )::json
             WHERE COALESCE({metadata_column} ->> '{_AUDIENCE_KEY}', '') = ''
            """
        )
    )


def upgrade() -> None:
    """给存量数据补受众标签（只补没有标签的）。"""
    # L3 本地索引：属主是 user_id，标签在 metadata JSON 里。
    _backfill_json_metadata(
        "ins_memory",
        owner_column="user_id",
        metadata_column="metadata",
    )
    # L1 轮次：属主是 user_id，标签在 request_metadata JSON 里。
    _backfill_json_metadata(
        "ins_summary_round_journal",
        owner_column="user_id",
        metadata_column="request_metadata",
    )
    # L2 摘要：标签是独立的列（ADR-0017 加的）。
    op.execute(
        sa.text(
            """
            UPDATE ins_current_summary
               SET acl_audience = 'user:' || COALESCE(user_id, '')
             WHERE COALESCE(acl_audience, '') = ''
            """
        )
    )


def downgrade() -> None:
    """回填不可逆。

    **为什么不做反向操作**：反向操作要判断「这条标签是迁移补的还是调用方
    写的」—— 而两者在库里长得一模一样（都是 ``user:<owner>``）。要区分
    就得加一列标记，那又是新的 schema。

    所以 downgrade 只回退**结构**（本迁移没加列，所以没有结构可退），
    数据层的标签保持原样 —— 把它们清空会让升级前写入的记忆重新变成
    「谁都看不到」，那是数据损失，不是回滚。
    """
    return None
