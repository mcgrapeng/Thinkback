"""擦除档位判据（ADR-0001 / 0016 / 0020 / 0024 / 0026 的统一口径）。

档位不是引擎自报，也不由「清了多少行」间接推断——它由**真实扫描结论**
驱动。四档（加上处理停止档）在同一处推导，服务层与独立扫描器共用。

关键边界：
- ``backups`` 永远不能被删掉来假装 ``physical``：没有备份扫描器时它是
  ``not_scannable``，落档只能是 ``backup_expiry`` / ``processing_stopped``。
- 服务可控位置（向量库 / 引擎历史 / 本地索引 / 同作用域消息 / 兄弟事实）
  出现 ``found`` 或 ``not_scannable`` → ``logical``；引擎侧历史根本不支持
  清理 → ``unreachable``。
- ``processing_stopped`` 只在显式声明停止处理且服务可控位置全部干净、
  仅剩备份面时成立（ADR-0026）。
"""

from __future__ import annotations

from collections.abc import Iterable

from thinkback.domain.proof import ScanOutcome, ScanRecord

#: 服务能直接清理/复核的位置。备份/快照不在其中（服务管不到）。
CONTROLLABLE_LOCATIONS: frozenset[str] = frozenset(
    {
        "vector_store",
        "engine_history",
        "local_index",
        "engine_messages_other_sessions",
        "engine_sibling_facts",
    }
)

#: 服务不可控、只能等保留期到期的位置。
UNCONTROLLABLE_LOCATIONS: frozenset[str] = frozenset({"backups"})

#: 对外擦除档位。``processing_stopped`` 是 ADR-0026 的第五档。
ERASE_TIERS: frozenset[str] = frozenset(
    {"unreachable", "logical", "physical", "backup_expiry", "processing_stopped"}
)


def _outcome_of(scan: ScanRecord | dict[str, object]) -> tuple[str, ScanOutcome]:
    if isinstance(scan, ScanRecord):
        return scan.location, scan.outcome
    location = str(scan.get("location", ""))
    raw = scan.get("outcome", ScanOutcome.NOT_SCANNABLE.value)
    try:
        outcome = ScanOutcome(str(raw))
    except ValueError:
        outcome = ScanOutcome.NOT_SCANNABLE
    return location, outcome


def derive_erase_tier(
    *,
    scans: Iterable[ScanRecord | dict[str, object]],
    engine_purge_supported: bool,
    scoped_erase_supported: bool = True,
    processing_stopped: bool = False,
) -> tuple[str, list[str], bool]:
    """由扫描结论推导 ``(tier, residual_locations, verified)``。

    ``residual_locations`` 是「仍可能留有原文的位置」：任何不是
    ``not_found`` 的扫描都进入残留（``not_scannable`` 也进——「没看」不能
    当成「干净」）。引擎侧历史不支持清理时强制补上 ``engine_history``，
    避免把「能力缺失」误报成别的档位。
    """

    residual: list[str] = []
    outcome_by_location: dict[str, ScanOutcome] = {}
    for scan in scans:
        location, outcome = _outcome_of(scan)
        if location:
            outcome_by_location[location] = outcome
        if outcome is not ScanOutcome.NOT_FOUND and location and location not in residual:
            residual.append(location)

    # 没扫过的服务可控位置不是干净位置：缺项必须进入残留面（ADR-0020 /
    # ADR-0024 §3「not_scannable 不被省略」）。否则少扫一个位置会让档位
    # 误升到 physical —— 把「没看」当成「没有」。
    for location in sorted(CONTROLLABLE_LOCATIONS):
        if location not in outcome_by_location and location not in residual:
            residual.append(location)
    # 备份面同样不能靠「不报告」来假装 physical：省略 backups 条目等价于
    # 没扫备份，必须作为不可控残留保留下来（ADR-0001 / 0026）。
    if "backups" not in outcome_by_location and "backups" not in residual:
        residual.append("backups")

    if not scoped_erase_supported:
        if "vector_store" not in residual:
            residual.append("vector_store")
        tier = "unreachable"
    else:
        # 缺 HISTORY_PURGE 只封顶到 logical（ADR-0016）：记录已逻辑删除、
        # 不再可召回，但引擎侧历史是已知的残留面。只有连 SCOPED_ERASE
        # 都没有时才落到 unreachable。
        if not engine_purge_supported and "engine_history" not in residual:
            residual.append("engine_history")
        controllable_residual = [
            location for location in residual if location not in UNCONTROLLABLE_LOCATIONS
        ]
        if controllable_residual:
            tier = "logical"
        elif residual:
            # 只剩服务不可控的备份/快照面：有停止处理声明时用第五档，
            # 否则诚实地停在备份过期档，不假装 physical。
            tier = "processing_stopped" if processing_stopped else "backup_expiry"
        else:
            tier = "physical"

    # 「已复核确认不可召回」= **每一个**服务可控位置都真的扫过且没找到，
    # 且引擎侧清理能力存在。缺项的扫描位置不能被空真跳过：没扫过的位置
    # 不是干净位置。备份不可扫不妨碍这一栏成立（它管的是服务可控面），
    # 但备份仍会留在 residual_locations 里。
    controllable_clean = all(
        outcome_by_location.get(location) is ScanOutcome.NOT_FOUND
        for location in CONTROLLABLE_LOCATIONS
    )
    verified = bool(
        engine_purge_supported
        and scoped_erase_supported
        and controllable_clean
        and outcome_by_location.get("engine_history") is ScanOutcome.NOT_FOUND
    )
    return tier, residual, verified
