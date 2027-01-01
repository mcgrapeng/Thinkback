"""信任分层（B7(b) / 执行规格 §4 b）。

**最小闭环**：信任等级既是**可写的降级状态**，也是**排序信号**。

| 信任等级 | 含义 | 参与二次抽取 | 参与槽位回填 | 召回排序 |
| --- | --- | --- | --- | --- |
| `trusted` | 可信来源（对话轮次、人工修正） | ✅ | ✅ | 优先 |
| `untrusted` | 不可信来源（外部导入） | ❌ | ❌ | 靠后 |
| `quarantined` | 已隔离（显式隔离或判定为投毒） | ❌ | ❌ | **不召回** |

**为什么导入的来源默认不可信**：导入的数据**没有经过本系统的准入校验**
（没有受众标签、没有归属校验），把它当可信会让未经治理的数据直接进入
二次抽取与槽位回填 —— 那正是「记忆被投毒」的路径。

**为什么排序要参与信任等级**：召回时用户看不到「这条来自导入」，但他看得见
答案。可信来源的答案排在前面，是**可见的诚实**。

**为什么隔离态不召回**：隔离是「暂不使用」而不是「低优先级」—— 混进召回
结果会让用户以为系统给了它答案。
"""

from __future__ import annotations

from thinkback.domain.enums import SourceType

#: 信任等级取值。
TRUST_TRUSTED = "trusted"
TRUST_UNTRUSTED = "untrusted"
TRUST_QUARANTINED = "quarantined"
#: 系统级（系统迁移产生的记录，如删除墓碑）—— 视为可信（rank 0），
#: 但单独一档是为了让运维能一眼看出「这条不是用户说的话」。
TRUST_SYSTEM = "system"

#: 默认可信的来源：它们都经过本系统的写入路径与准入校验。
TRUSTED_SOURCE_TYPES = frozenset(
    {
        SourceType.CHAT_ROUND.value,
        SourceType.SESSION_REBUILD.value,
        SourceType.MANUAL_FIX.value,
    }
)


def resolve_trust_level(
    *,
    source_type: str | None,
    declared_trust_level: str | None = None,
) -> str:
    """这条事实的信任等级。

    优先级：
    1. **调用方显式声明**最高 —— 治理台可以手工把一条导入的记忆标成可信
       （人看过并确认了）。
    2. 否则按**来源类型**判定：导入 = 不可信，其余 = 可信。

    显式声明里出现未知取值时**不猜**：按来源类型判（未知值当成没声明），
    而不是当成可信 —— 拼错的等级名不该悄悄放行一条导入数据。
    """
    declared = (declared_trust_level or "").strip().lower()
    if declared in {TRUST_TRUSTED, TRUST_UNTRUSTED, TRUST_QUARANTINED, TRUST_SYSTEM}:
        return declared
    source = (source_type or "").strip().lower()
    if source == SourceType.SYSTEM_MIGRATION.value:
        return TRUST_SYSTEM
    if source and source not in TRUSTED_SOURCE_TYPES:
        return TRUST_UNTRUSTED
    return TRUST_TRUSTED


def trust_rank(trust_level: str | None) -> int:
    """信任等级的排序权重（**越小越优先**）。

    **只有两档**（可信 0 / 不可信 1）：隔离态的记忆**不参与召回**（召回路径
    在排序之前过滤），所以排序键里没有「隔离」这一档。隔离的判据是
    :func:`is_quarantined`，与排序**分开**。
    """
    level = (trust_level or "").strip().lower()
    if level == TRUST_UNTRUSTED:
        return 1
    return 0


def is_quarantined(trust_level: str | None) -> bool:
    """这条事实是否处于隔离态（不参与二次抽取 / 回填 / 召回）。"""
    return (trust_level or "").strip().lower() == TRUST_QUARANTINED
