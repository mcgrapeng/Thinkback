"""治理审计账本加哈希链（ADR-0036）

Revision ID: 20261231_0036
Revises: 20261228_0033
Create Date: 2026-12-31

为什么加：

Thinkback 卖「可核验」，但这件事今天只做了一半：

- **记忆擦除**可核验 —— 逐位置散列 + 离线独立核验器
  （``thinkback-verify-erase``）。
- **治理记录本身**不可核验 —— 审计表是「应用级追加，无哈希链、无签名」
  （README 自述）。也就是说**改库之后可以把审计记录重算成看起来没被动过
  的样子**，而核验者没有任何办法发现。

一个能核验擦除、却不能核验「谁在什么时候删了什么」的系统，在治理叙事上
是**自相矛盾**的：擦除证明说的是「这条记忆已经不在了」，但如果审计记录
本身可以被无声改写，那「谁下的删除指令」同样可以无声改写。

改动：

- ``ins_admin_audit.prev_hash``：上一条的 ``entry_hash``（首条为空串）。
- ``ins_admin_audit.entry_hash``：本条内容的散列。

**链头另外锚定在库外**（HMAC 签名写 JSONL 文件）—— 链本身只防「局部改」，
改一条就得把后面全部重算；锚才挡住「整链重算」。两者缺一不可。

已有行怎么办：

已有行的 ``entry_hash`` 为空串，**不参与链**。原因：它们的散列无从计算
（写入时的规范形式已经不可复现 —— 明细里的浮点表示、键序都可能与当时
不同）。**给历史行伪造一个散列比不给更糟**：伪造的散列会让校验器报告
「链身自洽」，而实际上那段历史根本没有被保护。

链的**起点**因此是第一条**有散列**的记录，而不是表里的第一行。这不影响
校验 —— ``verify_chain`` 按「链序」检查，不按「表序」。

索引：``entry_hash`` 建索引 —— 核验器要按链序遍历，不能依赖
``created_at`` 排序（同一毫秒写入的多条记录时间戳可能相同，排序不稳定）。
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261231_0036"
down_revision: str | None = "20261228_0033"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "ins_admin_audit",
        sa.Column(
            "prev_hash",
            sa.String(length=64),
            nullable=False,
            server_default="",
        ),
    )
    op.add_column(
        "ins_admin_audit",
        sa.Column(
            "entry_hash",
            sa.String(length=64),
            nullable=False,
            server_default="",
        ),
    )
    op.create_index("ix_ins_admin_audit_entry_hash", "ins_admin_audit", ["entry_hash"])


def downgrade() -> None:
    op.drop_index("ix_ins_admin_audit_entry_hash", table_name="ins_admin_audit")
    op.drop_column("ins_admin_audit", "entry_hash")
    op.drop_column("ins_admin_audit", "prev_hash")
