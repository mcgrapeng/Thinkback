"""擦除档位的唯一推导口径：``domain/erase.derive_erase_tier``。

档位是**对外承诺**（「这条记忆擦到了哪一档」），推导错一档就是对外说了
假话：把「没扫过」当成「干净」会让档位从 logical 误升到 physical，
把「能力缺失」当成别的档位会让调用方误以为引擎侧历史已经清掉。

本文件钉住几条最容易被改坏的边界：

- **缺项不是干净**：没扫过的服务可控位置必须进残留面 —— 少扫一个位置
  不能让档位升到 physical。
- **备份面不能省略**：不报告 ``backups`` 等价于没扫备份，必须留在残留面。
- **能力缺失不冒充别的档位**：引擎侧不支持清理 → 强制补 ``engine_history``
  残留；连 scoped erase 都没有 → 落 ``unreachable``。
- **第五档需要显式声明**：只剩备份面时，有停止处理声明才是
  ``processing_stopped``，否则诚实停在 ``backup_expiry``。
- **verified 要求每个可控位置都被真的扫过**：没扫过的位置不算干净。
"""

from __future__ import annotations

from typing import Any

from thinkback.domain.erase import (
    CONTROLLABLE_LOCATIONS,
    derive_erase_tier,
)
from thinkback.domain.proof import ScanOutcome, ScanRecord


def _clean_scans(*, locations: tuple[str, ...] | None = None) -> list[ScanRecord]:
    """给定的位置全部返回「未找到」；``locations`` 省略时给全部可控位置。

    **不含** ``backups`` —— 备份面要单独扫过且干净，才够得上 ``physical``。
    """

    targets = locations if locations is not None else tuple(sorted(CONTROLLABLE_LOCATIONS))
    return [ScanRecord(location=loc, outcome=ScanOutcome.NOT_FOUND) for loc in targets]


def _clean_backup_scan() -> ScanRecord:
    """备份面也扫过且干净。"""

    return ScanRecord(location="backups", outcome=ScanOutcome.NOT_FOUND)


def _dict_scan(location: str, outcome: str) -> dict[str, Any]:
    return {"location": location, "outcome": outcome}


# ── 干净面 ─────────────────────────────────────────────────────────


def test_a_clean_backup_face_and_clean_controllable_face_gives_physical() -> None:
    """每个可控位置都扫过且没找到，**备份面也扫过且干净** → physical。

    备份面必须**显式扫过**才够得上 physical：没有备份扫描器时它是
    ``not_scannable``，档位只能是 backup_expiry / processing_stopped
    （ADR-0001 / 0026）。省略备份条目 ≠ 备份干净。
    """

    tier, residual, verified = derive_erase_tier(
        scans=[*_clean_scans(), _clean_backup_scan()],
        engine_purge_supported=True,
    )

    assert tier == "physical"
    assert residual == []
    assert verified is True


def test_a_dict_scan_is_accepted_like_a_scan_record() -> None:
    """两种形态给同一结论 —— 传 dict 不能得出别的档位。"""

    scans = [_dict_scan(loc, "not_found") for loc in sorted(CONTROLLABLE_LOCATIONS)]
    tier, _residual, verified = derive_erase_tier(
        scans=[*scans, _clean_backup_scan()],
        engine_purge_supported=True,
    )

    assert tier == "physical"
    assert verified is True


# ── 缺项不是干净 ───────────────────────────────────────────────────


def test_a_missing_controllable_location_prevents_physical() -> None:
    """少扫一个位置 → 不能判 physical（把「没看」当成「没有」）。"""

    locations = tuple(loc for loc in sorted(CONTROLLABLE_LOCATIONS) if loc != "local_index")
    tier, residual, verified = derive_erase_tier(
        scans=_clean_scans(locations=locations),
        engine_purge_supported=True,
    )

    assert tier == "logical"
    assert "local_index" in residual
    assert verified is False


def test_a_missing_location_is_reported_even_when_nothing_else_is_wrong() -> None:
    """缺项必须出现在残留面里 —— 否则调用方看不到「还有一处没查」。

    扫过且干净的位置**不**进残留面（它确实干净）；没扫过的位置全都要进。
    """

    scanned = ("vector_store",)
    _tier, residual, _verified = derive_erase_tier(
        scans=_clean_scans(locations=scanned),
        engine_purge_supported=True,
    )

    for location in CONTROLLABLE_LOCATIONS:
        if location in scanned:
            assert location not in residual
        else:
            assert location in residual
    assert "backups" in residual


def test_no_scans_at_all_never_reaches_physical() -> None:
    tier, _residual, verified = derive_erase_tier(
        scans=[],
        engine_purge_supported=True,
    )

    assert tier == "logical"
    assert verified is False


# ── 备份面 ─────────────────────────────────────────────────────────


def test_the_backup_face_is_always_in_the_residual_list() -> None:
    """省略 backups 条目等价于没扫备份 —— 必须作为不可控残留保留。"""

    _tier, residual, _verified = derive_erase_tier(
        scans=_clean_scans(),
        engine_purge_supported=True,
    )

    assert "backups" in residual


def test_a_clean_backup_face_still_leaves_only_the_backup_residual() -> None:
    """备份也扫过且干净时，残留面只剩别的没扫过的位置。"""

    scans = [*_clean_scans(), ScanRecord(location="backups", outcome=ScanOutcome.NOT_FOUND)]
    tier, residual, verified = derive_erase_tier(
        scans=scans,
        engine_purge_supported=True,
    )

    assert tier == "physical"
    assert "backups" not in residual
    assert verified is True


# ── 能力缺失 ───────────────────────────────────────────────────────


def test_without_engine_purge_support_the_tier_is_capped_at_logical() -> None:
    """缺 HISTORY_PURGE → 逻辑删除档（ADR-0016），不是 physical。"""

    scans = _clean_scans()
    tier, residual, verified = derive_erase_tier(
        scans=scans,
        engine_purge_supported=False,
    )

    assert tier == "logical"
    assert "engine_history" in residual
    assert verified is False


def test_without_scoped_erase_support_the_tier_is_unreachable() -> None:
    """连 scoped erase 都没有 → unreachable（连逻辑删除都做不到）。"""

    tier, residual, verified = derive_erase_tier(
        scans=_clean_scans(),
        engine_purge_supported=True,
        scoped_erase_supported=False,
    )

    assert tier == "unreachable"
    assert "vector_store" in residual
    assert verified is False


# ── 第五档：停止处理 ───────────────────────────────────────────────


def test_only_the_backup_face_remaining_gives_backup_expiry() -> None:
    """可控面全干净、只剩备份 → 没有停止处理声明时停在 backup_expiry。"""

    scans = _clean_scans()
    tier, _residual, _verified = derive_erase_tier(
        scans=scans,
        engine_purge_supported=True,
    )

    assert tier == "backup_expiry"


def test_a_processing_stopped_declaration_upgrades_to_the_fifth_tier() -> None:
    """显式声明停止处理 → processing_stopped（ADR-0026 的第五档）。"""

    scans = _clean_scans()
    tier, _residual, _verified = derive_erase_tier(
        scans=scans,
        engine_purge_supported=True,
        processing_stopped=True,
    )

    assert tier == "processing_stopped"


def test_a_processing_stopped_declaration_does_not_promote_a_dirty_face() -> None:
    """可控面还有残留时，声明停止处理也升不到第五档。"""

    tier, _residual, _verified = derive_erase_tier(
        scans=_clean_scans(
            locations=tuple(loc for loc in sorted(CONTROLLABLE_LOCATIONS) if loc != "local_index")
        ),
        engine_purge_supported=True,
        processing_stopped=True,
    )

    assert tier == "logical"


# ── 残留与复核 ─────────────────────────────────────────────────────


def test_a_found_residual_keeps_the_tier_at_logical() -> None:
    """扫到了残留 → 至少是 logical，绝不是 physical。"""

    scans = [
        *_clean_scans(),
        _clean_backup_scan(),
        ScanRecord(location="vector_store", outcome=ScanOutcome.FOUND, residual_count=1),
    ]
    tier, residual, verified = derive_erase_tier(
        scans=scans,
        engine_purge_supported=True,
    )

    assert tier == "logical"
    assert "vector_store" in residual
    assert verified is False


def test_a_not_scannable_face_keeps_the_tier_at_logical() -> None:
    """扫不了也是残留 —— 「没看」不能当成「干净」。"""

    scans = [*_clean_scans(), _clean_backup_scan()]
    scans[0] = ScanRecord(location=scans[0].location, outcome=ScanOutcome.NOT_SCANNABLE)
    tier, _residual, verified = derive_erase_tier(
        scans=scans,
        engine_purge_supported=True,
    )

    assert tier == "logical"
    assert verified is False


def test_an_unrecognized_outcome_is_treated_as_not_scannable() -> None:
    """未知状态词不能被当成「没找到」—— 判失败，不是放行。"""

    scans = [
        *_clean_scans(
            locations=tuple(loc for loc in sorted(CONTROLLABLE_LOCATIONS) if loc != "local_index")
        ),
        _dict_scan("local_index", "totally-unknown"),
    ]
    tier, residual, verified = derive_erase_tier(
        scans=scans,
        engine_purge_supported=True,
    )

    assert tier == "logical"
    assert "local_index" in residual
    assert verified is False


def test_a_residual_location_is_listed_only_once() -> None:
    """重复扫描同一位置不能把残留面写重。"""

    scans = [
        *_clean_scans(),
        _clean_backup_scan(),
        ScanRecord(location="vector_store", outcome=ScanOutcome.FOUND, residual_count=1),
        ScanRecord(location="vector_store", outcome=ScanOutcome.FOUND, residual_count=2),
    ]
    _tier, residual, _verified = derive_erase_tier(
        scans=scans,
        engine_purge_supported=True,
    )

    assert residual.count("vector_store") == 1
