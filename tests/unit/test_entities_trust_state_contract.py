"""「停止处理」与「隔离」判定的唯一口径：``domain/entities`` 的两个谓词。

这两个谓词是 ADR-0026（停止处理）与信任治理的**共用判据**：召回、列表、
衰减作业、擦除路径都问它们（storage 层 + service 层 + decay 层共 10+ 个调用点）。
口径不一致的代价是「已停止处理 / 已隔离的记忆又回到了处理链路」。

它们是纯函数 + 判定分支，改坏时必须红：

- ``processing_stopped`` 与 ``processing_stopped_at`` 任一为真即停止处理
  —— 只认其中一个字段，另一种写入方式就静默失效；
- ``trust_level`` 的大小写与空格必须被规整 —— 否则 ``Quarantined`` 不被隔离；
- metadata 不是 dict 时按「未标记」处理 —— 不是所有调用方都传 metadata。
"""

from __future__ import annotations

from typing import Any

from thinkback.domain.entities import (
    memory_is_processing_stopped,
    memory_is_quarantined,
)


def _entry(metadata: Any) -> Any:
    """最小可用的记忆行：只要有 metadata 属性即可。"""

    class Row:
        pass

    row = Row()
    row.metadata = metadata
    return row


# ── processing_stopped ──────────────────────────────────────────────


def test_a_memory_without_metadata_is_not_processing_stopped() -> None:
    assert memory_is_processing_stopped(_entry(None)) is False


def test_a_memory_with_a_non_dict_metadata_is_not_processing_stopped() -> None:
    """metadata 不是 dict（老数据、序列化差异）时按「未标记」处理。"""

    assert memory_is_processing_stopped(_entry("processing_stopped")) is False
    assert memory_is_processing_stopped(_entry(["processing_stopped"])) is False


def test_an_empty_metadata_is_not_processing_stopped() -> None:
    assert memory_is_processing_stopped(_entry({})) is False


def test_the_processing_stopped_flag_alone_stops_processing() -> None:
    assert memory_is_processing_stopped(_entry({"processing_stopped": True})) is True


def test_the_processing_stopped_timestamp_alone_stops_processing() -> None:
    """两种写入方式都要认 —— 只认一个字段，另一种写入就静默失效。"""

    assert memory_is_processing_stopped(_entry({"processing_stopped_at": "2026-01-01"})) is True


def test_a_falsy_processing_stopped_flag_does_not_stop_processing() -> None:
    assert memory_is_processing_stopped(_entry({"processing_stopped": False})) is False


def test_an_empty_processing_stopped_timestamp_does_not_stop_processing() -> None:
    assert memory_is_processing_stopped(_entry({"processing_stopped_at": ""})) is False


def test_other_metadata_keys_do_not_stop_processing() -> None:
    assert (
        memory_is_processing_stopped(_entry({"quarantined": True, "trust_level": "low"})) is False
    )


# ── quarantined ─────────────────────────────────────────────────────


def test_a_memory_without_metadata_is_not_quarantined() -> None:
    assert memory_is_quarantined(_entry(None)) is False


def test_a_memory_with_a_non_dict_metadata_is_not_quarantined() -> None:
    assert memory_is_quarantined(_entry("quarantined")) is False


def test_an_empty_metadata_is_not_quarantined() -> None:
    assert memory_is_quarantined(_entry({})) is False


def test_a_quarantined_trust_level_quarantines_the_memory() -> None:
    assert memory_is_quarantined(_entry({"trust_level": "quarantined"})) is True


def test_a_poisoned_trust_level_quarantines_the_memory() -> None:
    """投毒与隔离同义 —— 都是「不得进入召回或派生链路」。"""

    assert memory_is_quarantined(_entry({"trust_level": "poisoned"})) is True


def test_the_trust_level_is_normalized_before_comparison() -> None:
    """大小写与空格必须被规整 —— 否则 ``Quarantined`` 不会被隔离。"""

    assert memory_is_quarantined(_entry({"trust_level": "QUARANTINED"})) is True
    assert memory_is_quarantined(_entry({"trust_level": "  Poisoned  "})) is True
    assert memory_is_quarantined(_entry({"trust_level": "Quarantined"})) is True


def test_the_quarantine_flag_alone_quarantines_the_memory() -> None:
    assert memory_is_quarantined(_entry({"quarantined": True})) is True


def test_a_falsy_quarantine_flag_does_not_quarantine_the_memory() -> None:
    assert memory_is_quarantined(_entry({"quarantined": False})) is False


def test_a_normal_trust_level_does_not_quarantine_the_memory() -> None:
    assert memory_is_quarantined(_entry({"trust_level": "trusted"})) is False
    assert memory_is_quarantined(_entry({"trust_level": "review"})) is False


def test_an_empty_trust_level_does_not_quarantine_the_memory() -> None:
    assert memory_is_quarantined(_entry({"trust_level": ""})) is False


def test_other_metadata_keys_do_not_quarantine_the_memory() -> None:
    assert (
        memory_is_quarantined(_entry({"processing_stopped": True, "trust_level": "high"})) is False
    )
