"""信任分层的判据（B7(b) / 执行规格 §4 b）。

判据：
1. **导入来源默认不可信** —— 导入数据没经过本系统的准入校验；
2. **调用方显式声明优先** —— 治理台可以手工把一条导入记忆标成可信；
3. **未知等级名不猜** —— 拼错的等级名不该悄悄放行一条导入数据；
4. **排序分组**：可信 0 / 不可信 1 / 隔离 2。
"""

from __future__ import annotations

from thinkback.domain.trust import (
    TRUST_QUARANTINED,
    TRUST_SYSTEM,
    TRUST_TRUSTED,
    TRUST_UNTRUSTED,
    is_quarantined,
    resolve_trust_level,
    trust_rank,
)


def test_imported_data_is_untrusted_by_default() -> None:
    """导入来源默认不可信。"""
    assert resolve_trust_level(source_type="import") == TRUST_UNTRUSTED


def test_chat_round_is_trusted() -> None:
    """对话轮次是可信来源。"""
    assert resolve_trust_level(source_type="chat_round") == TRUST_TRUSTED


def test_manual_fix_and_rebuild_are_trusted() -> None:
    """人工修正与重建同样可信。"""
    assert resolve_trust_level(source_type="manual_fix") == TRUST_TRUSTED
    assert resolve_trust_level(source_type="session_rebuild") == TRUST_TRUSTED


def test_system_migration_is_trusted_but_its_own_level() -> None:
    """系统迁移是可信的，但单独一档（运维能看出「这条不是用户说的话」）。"""
    level = resolve_trust_level(source_type="system_migration")

    assert level == TRUST_SYSTEM
    assert trust_rank(level) == 0


def test_an_explicit_declaration_wins_over_the_source_type() -> None:
    """显式声明优先 —— 治理台可以手工把一条导入记忆标成可信（人看过）。"""
    assert (
        resolve_trust_level(source_type="import", declared_trust_level="trusted") == TRUST_TRUSTED
    )


def test_an_explicit_quarantine_wins_too() -> None:
    """显式隔离优先于任何来源。"""
    assert (
        resolve_trust_level(source_type="chat_round", declared_trust_level="quarantined")
        == TRUST_QUARANTINED
    )


def test_an_unknown_level_name_does_not_grant_trust() -> None:
    """拼错的等级名**不猜** —— 按来源类型判，不当成可信。

    否则「untrsted」（拼错）会被当成「没声明」⇒ 导入数据被放行。
    """
    assert resolve_trust_level(source_type="import", declared_trust_level="untrsted") == (
        TRUST_UNTRUSTED
    )


def test_a_missing_source_type_is_trusted() -> None:
    """没记来源（历史数据）按可信 —— 缺失不该造成行为突变。"""
    assert resolve_trust_level(source_type=None) == TRUST_TRUSTED


def test_the_trust_rank_orders_trusted_first() -> None:
    """排序分组只有两档：可信 0 / 不可信 1。

    **没有「隔离」这一档** —— 隔离态的记忆不参与召回（召回路径在排序之前
    过滤），排序键里给它一档是不可达的死代码。
    """
    assert trust_rank(TRUST_TRUSTED) == 0
    assert trust_rank(TRUST_SYSTEM) == 0
    assert trust_rank(TRUST_UNTRUSTED) == 1
    assert trust_rank(TRUST_QUARANTINED) == 0


def test_a_missing_trust_level_is_trusted() -> None:
    """缺等级 = 可信（存量数据不该在切默认后整体靠后）。"""
    assert trust_rank(None) == 0
    assert trust_rank("") == 0


def test_only_the_quarantined_level_is_quarantined() -> None:
    """只有隔离态是隔离态 —— 不可信 ≠ 隔离（不可信仍可召回，只是靠后）。"""
    assert is_quarantined(TRUST_QUARANTINED) is True
    assert is_quarantined(TRUST_UNTRUSTED) is False
    assert is_quarantined(TRUST_TRUSTED) is False
