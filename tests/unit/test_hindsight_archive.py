"""Hindsight 归档表（``invalidated_memory_units``）的行为。

上游把失效的记忆**搬到归档表**：原文还在，只是不可召回。三个后果必须钉住：

1. 归档行是**残留原文** —— 擦除复核必须看得见它，不能说「干净」；
2. ``point_lookup`` 与 ``bulk_list`` 必须给**同一结论** —— 否则擦除复核
   成了抽签（一条说还在、一条说没了）；
3. 上游的 ``delete_document`` 只级联删有效表，**不清归档表** —— 回执里
   不能把归档行报成「已删」。
"""

from __future__ import annotations

import httpx
import pytest

from tests.unit.test_hindsight_adapter import _adapter, _FakeHindsight
from thinkback.domain.engine import EngineScope
from thinkback.domain.proof import ScanOutcome
from thinkback.memory.backends.hindsight_client import bank_id_for

SCOPE = EngineScope(user_id="user-1", memory_scope_id="thinkback", namespace="thinkback")


# ── 归档表（invalidated_memory_units）─────────────────────────────────


def test_bulk_list_includes_the_archived_rows() -> None:
    """归档行是残留原文 —— 漏掉它，擦除复核会与点查给出相反结论。"""

    fake = _FakeHindsight()
    adapter = _adapter(fake)
    written = adapter.retain([{"role": "user", "content": "内容"}], scope=SCOPE)
    fake.units[written[0].memory_id]["state"] = "invalidated"

    listed = adapter.bulk_list(scope=SCOPE, limit=100)

    assert [item.memory_id for item in listed] == [written[0].memory_id]
    assert listed[0].state == "invalidated"


def test_point_lookup_and_bulk_list_agree_on_an_archived_row() -> None:
    """两条路径必须给同一结论 —— 否则擦除复核就成了抽签。"""

    fake = _FakeHindsight()
    adapter = _adapter(fake)
    written = adapter.retain([{"role": "user", "content": "内容"}], scope=SCOPE)
    fake.units[written[0].memory_id]["state"] = "invalidated"

    found = adapter.point_lookup(written[0].memory_id, scope=SCOPE)
    listed = adapter.bulk_list(scope=SCOPE, limit=100)

    assert found is not None
    assert found.state == "invalidated"
    assert [item.state for item in listed] == ["invalidated"]


def test_the_residue_scan_reports_an_archived_row_as_found() -> None:
    """归档行还在库里 → 复核必须说「找到残留」，不能���干净」。"""

    fake = _FakeHindsight()
    adapter = _adapter(fake)
    written = adapter.retain([{"role": "user", "content": "内容"}], scope=SCOPE)
    fake.units[written[0].memory_id]["state"] = "invalidated"

    scan = adapter.scan_residue(
        scope=SCOPE,
        memory_ids=[written[0].memory_id],
        message_texts=[],
        purge_all_messages=False,
    )

    assert scan.outcome is ScanOutcome.FOUND
    assert scan.residual_count == 1


def test_erasing_an_already_archived_row_does_not_claim_it_was_deleted() -> None:
    """归档行没有删除入口 —— 回执**不能**把它报成「已删」。

    归档行的原文还在库里（只是不可召回）。上游的 ``delete_document`` 只
    级联删有效表、**不清归档表**，所以删完 document 之后这条归档行仍在。
    回执里不能有它 —— 报出去就是谎报已擦除。残留由服务层的扫描路径发现，
    档位因此封顶 ``logical``。
    """

    fake = _FakeHindsight()
    adapter = _adapter(fake)
    written = adapter.retain([{"role": "user", "content": "内容"}], scope=SCOPE)
    memory_id = written[0].memory_id
    fake.units[memory_id]["state"] = "invalidated"

    receipt = adapter.erase([memory_id], scope=SCOPE)

    # 归档行没被删 → 不能报成已删。
    assert memory_id not in receipt.memory_ids
    # 原文确实还在库里（这是档位封顶 logical 的原因）。
    assert memory_id in fake.units
    # 复核路径必须能看见它 —— 否则擦除会谎报完成。
    scan = adapter.scan_residue(
        scope=SCOPE,
        memory_ids=[memory_id],
        message_texts=[],
        purge_all_messages=False,
    )
    assert scan.outcome is ScanOutcome.FOUND


def test_deleting_a_document_leaves_the_archived_rows_in_place() -> None:
    """上游 delete_document 不清归档表 —— 回执不能把它报成「已删」。"""

    fake = _FakeHindsight()
    adapter = _adapter(fake)
    written = adapter.retain([{"role": "user", "content": "内容"}], scope=SCOPE)
    memory_id = written[0].memory_id
    fake.units[memory_id]["state"] = "invalidated"
    document_id = fake.units[memory_id]["document_id"]

    bank_id = bank_id_for(SCOPE.user_id, SCOPE.memory_scope_id)
    deleted = adapter._delete_document(bank_id, document_id)  # noqa: SLF001

    assert deleted == [], "归档行没被删，不能报成已删"
    assert memory_id in fake.units


def test_invalidate_failure_is_not_swallowed() -> None:
    """404（路由不存在）必须抛出去 —— 吞掉它等于把「没删掉」记成「删掉了」。"""

    class _NoCurateRoute(_FakeHindsight):
        def handler(self, request: httpx.Request) -> httpx.Response:
            if request.method == "PATCH" and "/memories/" in request.url.path:
                return httpx.Response(404, json={"detail": "Not Found"})
            return super().handler(request)

    adapter = _adapter(_NoCurateRoute())

    with pytest.raises(RuntimeError, match="404"):
        adapter._invalidate("tb-x", ["m1"])  # noqa: SLF001
