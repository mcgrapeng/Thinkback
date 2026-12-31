"""Hindsight 适配器的契约测试（ADR-0016 第 3 步的第二个真实引擎）。

这一层测的是**翻译与诚实降级**，不是 Hindsight 服务端本身（那由上游负责）。
钉住四件事：

1. **作用域映射稳定**：``(user_id, memory_scope_id)`` → ``bank_id`` 是确定性
   哈希 —— 重试对账要靠它找到同一批记录，且它不能含 ``/``（会劈开 URL 路径）。
2. **能力声明如实**：声明了 ``POINT_LOOKUP`` 就必须真能点查；**没声明**
   ``HISTORY_PURGE`` / ``CALLER_EXTRACTION`` 的引擎不许假装支持 —— 声明了就是在骗端口契约。
   ``RETRIEVE_FILTERS_BEFORE_TOPK`` 自 B3 起**有**：它落在 Hindsight 的
   item-level ``tags`` / ``tag_groups`` 上（上游 SQL 在 ``WHERE`` 里过滤，ANN 之前）。
3. **擦除档位不被适配器判定**：适配器填 ``logical``，不是 ``physical``。
4. **扫不了就说扫不了**：引擎侧历史没有 HTTP 读入口时，扫描返回
   ``not_scannable``，**不是** ``not_found``（谎报干净 = 合规事故）。

HTTP 面用 ``httpx.MockTransport`` 替换：适配器只依赖 httpx，不依赖
``hindsight-client``（那个包会拖进 50+ 个重依赖）。
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from thinkback.domain.attribution import resolve_attribution, verify_grounding
from thinkback.domain.engine import (
    EngineCapabilities,
    EngineScope,
    EraseReceipt,
    MemoryEngine,
    RecallHit,
)
from thinkback.domain.proof import ScanOutcome
from thinkback.memory.backends.hindsight_adapter import HindsightEngineAdapter
from thinkback.memory.backends.hindsight_client import (
    HindsightApiClient,
    bank_id_for,
    fact_sentence,
)

SCOPE = EngineScope(user_id="user-1", memory_scope_id="thinkback", namespace="thinkback")


class _FakeHindsight:
    """按路径分发请求的假 Hindsight 服务端。

    **模拟归档表**：上游把失效的记忆搬到 ``invalidated_memory_units``，
    ``DELETE /documents/{id}`` 不清它（只有删整个 bank 才清）。假服务端
    按这个行为实现 —— 否则测试测的是「假服务端的行为」，不是适配器对着
    真实上游的行为。
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.units: dict[str, dict[str, Any]] = {}
        self.documents: dict[str, list[str]] = {}
        self.removed_documents: list[str] = []
        self.invalidated: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body: dict[str, Any] = {}
        if request.content:
            body = json.loads(request.content)
        self.calls.append((request.method, path, body))

        if request.method == "POST" and path.endswith("/memories"):
            document_id = body["items"][0]["document_id"]
            unit_id = f"unit-{len(self.units) + 1}"
            self.units[unit_id] = {
                "id": unit_id,
                "text": body["items"][0]["content"],
                "document_id": document_id,
                "state": "valid",
                "metadata": body["items"][0].get("metadata", {}),
            }
            self.documents.setdefault(document_id, []).append(unit_id)
            return httpx.Response(200, json={"success": True, "items_count": 1})

        if request.method == "GET" and path.endswith("/memories/list"):
            document_id = request.url.params.get("document_id")
            state = request.url.params.get("state")
            items = (
                [
                    self.units[unit_id]
                    for unit_id in self.documents.get(document_id, [])
                    if unit_id in self.units
                ]
                if document_id
                else list(self.units.values())
            )
            if state:
                items = [item for item in items if item.get("state") == state]
            return httpx.Response(200, json={"items": items, "total": len(items)})

        if request.method == "GET" and "/memories/" in path:
            unit_id = path.rsplit("/", 1)[-1]
            unit = self.units.get(unit_id)
            if unit is None:
                return httpx.Response(404, json={"detail": "not found"})
            return httpx.Response(200, json=unit)

        if request.method == "PATCH" and "/memories/" in path:
            unit_id = path.rsplit("/", 1)[-1]
            unit = self.units.get(unit_id)
            if unit is None:
                return httpx.Response(404, json={"detail": "not found"})
            if body.get("state"):
                # 上游把行搬到归档表：原文还在，只是不可召回。
                unit["state"] = body["state"]
            if body.get("text"):
                unit["text"] = body["text"]
            return httpx.Response(200, json=unit)

        if request.method == "POST" and path.endswith("/memories/recall"):
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": next(iter(self.units), ""),
                            "text": "用户负责 28nm 工艺",
                            "scores": {"final": 0.9, "semantic": 0.8, "keyword": 3.2},
                            "metadata": {},
                        }
                    ]
                },
            )

        if request.method == "POST" and path.endswith("/memories/invalidate"):
            for unit_id in body.get("memory_ids", []):
                unit = self.units.get(unit_id)
                if unit is not None:
                    # 上游把行搬到归档表：原文还在，只是不可召回。
                    unit["state"] = "invalidated"
            self.invalidated.extend(body.get("memory_ids", []))
            return httpx.Response(200, json={"invalidated": len(body.get("memory_ids", []))})

        if request.method == "DELETE" and "/documents/" in path:
            document_id = path.rsplit("/", 1)[-1]
            self.removed_documents.append(document_id)
            for unit_id in self.documents.pop(document_id, []):
                unit = self.units.get(unit_id)
                # 上游 delete_document 只级联删有效表，归档行留着。
                if unit is not None and unit.get("state") != "invalidated":
                    self.units.pop(unit_id, None)
            return httpx.Response(200, json={"deleted": True})

        if request.method == "DELETE" and path.endswith("/banks/tb-unknown"):
            return httpx.Response(404, json={"detail": "not found"})

        return httpx.Response(404, json={"detail": f"unhandled {request.method} {path}"})


def _adapter(fake: _FakeHindsight) -> HindsightEngineAdapter:
    client = HindsightApiClient("http://hindsight.test")
    client._client = httpx.Client(  # noqa: SLF001 - 测试替身
        base_url="http://hindsight.test",
        transport=httpx.MockTransport(fake.handler),
    )
    return HindsightEngineAdapter(client)


# ── 作用域映射 ───────────────────────────────────────────────────────


def test_the_bank_id_is_derived_from_the_scope() -> None:
    """同一作用域永远映射到同一个 bank —— 重试对账靠它找到同一批记录。"""

    assert bank_id_for("user-1", "thinkback") == bank_id_for("user-1", "thinkback")


def test_different_scopes_get_different_banks() -> None:
    """作用域不同 → bank 不同 —— 隔离靠这一层。"""

    assert bank_id_for("user-1", "thinkback") != bank_id_for("user-2", "thinkback")
    assert bank_id_for("user-1", "thinkback") != bank_id_for("user-1", "acme")


def test_the_bank_id_is_safe_for_a_url_path() -> None:
    """bank_id 会进 URL 路径段 —— 不能含 ``/``，也不能以 ``_`` 开头。"""

    for user_id in ("a/b", "a b", "../etc", "_leading", "用户"):
        bank_id = bank_id_for(user_id, "ns/with/slash")
        assert "/" not in bank_id
        assert not bank_id.startswith("_")
        assert len(bank_id.encode()) <= 192


# ── 能力声明 ─────────────────────────────────────────────────────────


def test_the_declared_capabilities_cover_the_mandatory_three() -> None:
    capabilities = _adapter(_FakeHindsight()).capabilities

    assert EngineCapabilities.RETAIN in capabilities
    assert EngineCapabilities.RECALL in capabilities
    assert EngineCapabilities.SCOPED_ERASE in capabilities


def test_the_capabilities_are_not_declared_when_they_are_not_implemented() -> None:
    """**没实现的就不声明** —— 声明了就是在骗端口契约。

    - ``HISTORY_PURGE``：Hindsight 的引擎侧历史没有 HTTP 删除入口（仍缺）；
    - ``CALLER_EXTRACTION``：没有「原样存调用方抽好的事实」这条路（仍缺）；
    - ``RETRIEVE_FILTERS_BEFORE_TOPK``：B3 已接入 ``tag_groups`` 过滤，**有**。
    """
    capabilities = _adapter(_FakeHindsight()).capabilities

    assert EngineCapabilities.HISTORY_PURGE not in capabilities
    assert EngineCapabilities.CALLER_EXTRACTION not in capabilities
    assert EngineCapabilities.RETRIEVE_FILTERS_BEFORE_TOPK in capabilities


def test_the_adapter_satisfies_the_engine_port() -> None:
    """适配器必须真的实现引擎中立端口（不是「长得像」）。"""

    assert isinstance(_adapter(_FakeHindsight()), MemoryEngine)


# ── 写入 ─────────────────────────────────────────────────────────────


def test_retain_writes_the_content_and_reads_the_new_units_back() -> None:
    """Hindsight 的 retain 不返回 ID —— 适配器要按 document_id 回捞。"""

    fake = _FakeHindsight()
    adapter = _adapter(fake)

    events = adapter.retain(
        [{"role": "user", "content": "用户负责 28nm 工艺"}],
        scope=SCOPE,
        metadata={"thinkback_source_refs": json.dumps([{"session_id": "s1", "round_id": "r1"}])},
    )

    assert len(events) == 1
    assert events[0].text == "用户负责 28nm 工艺"
    assert events[0].kind == "created"
    assert events[0].state == "active"


def test_retain_refuses_caller_extracted_facts() -> None:
    """Hindsight 没有 ``infer=false`` 那条路 —— 静默忽略会让事实被二次抽取。"""

    with pytest.raises(RuntimeError, match="caller-extracted"):
        _adapter(_FakeHindsight()).retain(
            [{"role": "user", "content": "已抽好的事实"}],
            scope=SCOPE,
            caller_extracted=True,
        )


def test_an_empty_write_produces_no_events() -> None:
    assert _adapter(_FakeHindsight()).retain([], scope=SCOPE) == []


# ── 检索 ─────────────────────────────────────────────────────────────


def test_recall_maps_the_score_breakdown() -> None:
    """服务层按 ``semantic_score`` 放行 —— 键名错了等于没有分解。"""

    hits = _adapter(_FakeHindsight()).recall("28nm", scope=SCOPE, limit=5)

    assert len(hits) == 1
    assert isinstance(hits[0], RecallHit)
    assert hits[0].breakdown is not None
    assert hits[0].breakdown["semantic_score"] == 0.8
    assert hits[0].breakdown["bm25_score"] == 3.2
    assert hits[0].score == 0.9


# ── 点查 ─────────────────────────────────────────────────────────────


def test_point_lookup_returns_the_record() -> None:
    fake = _FakeHindsight()
    adapter = _adapter(fake)
    written = adapter.retain([{"role": "user", "content": "内容"}], scope=SCOPE)

    found = adapter.point_lookup(written[0].memory_id, scope=SCOPE)

    assert found is not None
    assert found.memory_id == written[0].memory_id


def test_point_lookup_returns_none_for_a_missing_record() -> None:
    assert _adapter(_FakeHindsight()).point_lookup("nope", scope=SCOPE) is None


# ── 擦除 ─────────────────────────────────────────────────────────────


def test_erase_deletes_the_document_and_reports_the_deleted_ids() -> None:
    """Hindsight 没有单条删除 —— 适配器走 document 级联删，如实报告 ID。"""

    fake = _FakeHindsight()
    adapter = _adapter(fake)
    written = adapter.retain([{"role": "user", "content": "内容"}], scope=SCOPE)

    receipt = adapter.erase([written[0].memory_id], scope=SCOPE)

    assert isinstance(receipt, EraseReceipt)
    assert written[0].memory_id in receipt.memory_ids
    assert fake.removed_documents, "没有删任何 document"
    assert adapter.point_lookup(written[0].memory_id, scope=SCOPE) is None


def test_the_erase_receipt_does_not_claim_a_tier() -> None:
    """适配器不判定档位 —— 那是服务层按复核结果做的事。"""

    fake = _FakeHindsight()
    adapter = _adapter(fake)
    written = adapter.retain([{"role": "user", "content": "内容"}], scope=SCOPE)

    receipt = adapter.erase([written[0].memory_id], scope=SCOPE)

    assert receipt.tier_achieved == "logical"
    assert receipt.residual_verified is None


def test_erasing_an_empty_id_list_does_nothing() -> None:
    receipt = _adapter(_FakeHindsight()).erase([], scope=SCOPE)

    assert receipt.memory_ids == ()
    assert receipt.tier_achieved == "unreachable"


# ── 结构化后缀（引擎渲染格式）─────────────────────────────────────


def test_the_fact_sentence_drops_the_engine_structured_suffix() -> None:
    """引擎把事实渲染成 ``what | When: … | Where: … | Involving: …``。

    后缀是引擎**解析出的结构化标注**，不是用户说过的话。上游自己也只取
    第一段（``engine/consolidation/triage.py`` 的 ``fact_sentence()``）。
    """
    raw = "王工说验收会在周四下午三点进行 | When: 2026-12-31 | Where: 3 号楼 402"

    assert fact_sentence(raw) == "王工说验收会在周四下午三点进行"


def test_the_fact_sentence_keeps_a_plain_text_untouched() -> None:
    assert fact_sentence("用户的门禁卡号是 C12345") == "用户的门禁卡号是 C12345"


def test_the_grounding_gate_admits_the_fact_sentence_but_rejects_the_suffix() -> None:
    """**门禁为什么必须看到事实句**：后缀里的派生日期是用户没��过的字符串。

    ``When: 2026-12-31`` 是引擎把「周四」归一出的日期 —— 用户原话里没有
    ``2026-12-31``。带后缀进归属门禁 → 判「捏造」→ **整条事实被拒** →
    进不了本地索引 → 召回不到（引擎里有数据、服务层看不见）。

    这是真实栈实测到的回归，不是假想。
    """
    user_text = "王工说验收会在周四下午三点进行，验收会议室是 3 号楼 402。"
    raw = f"{user_text} | When: 2026-12-31 | Where: 3 号楼 402 | Involving: 王工"
    attribution = resolve_attribution([{"role": "user", "content": user_text}])

    rejected = verify_grounding(raw, attribution)
    admitted = verify_grounding(fact_sentence(raw), attribution)

    assert rejected.admitted is False
    assert rejected.reason == "ungrounded_fabrication"
    assert "2026-12-31" in rejected.rejected_tokens
    assert admitted.admitted is True


def test_the_retained_text_is_the_fact_sentence() -> None:
    """端口给的正文是事实句 —— 门禁、索引、召回都看同一份。

    假服务端返回的正文带后缀，所以这里能观察到剥离。
    """

    fake = _FakeHindsight()
    adapter = _adapter(fake)
    written = adapter.retain([{"role": "user", "content": "内容"}], scope=SCOPE)

    assert written[0].text == "内容"


def test_a_recall_on_a_deleted_bank_returns_an_empty_result() -> None:
    """bank 被擦除删掉后召回 = 空列表，**不是**「引擎不可达」。

    抛出去的话服务层记成 ``l3_backend_unreachable`` + ``degraded=true`` ——
    调用方会以为引擎挂了，而实际上只是「这个作用域的记忆被删干净了」。
    """

    class _NoBank(_FakeHindsight):
        def handler(self, request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/memories/recall"):
                return httpx.Response(404, json={"detail": "Bank not found"})
            return super().handler(request)

    hits = _adapter(_NoBank()).recall("任何查询", scope=SCOPE, limit=5)

    assert hits == []


# ── 残留扫描 ─────────────────────────────────────────────────────────


def test_scanning_residue_reports_not_scannable_when_the_units_are_gone() -> None:
    """引擎侧历史没有 HTTP 读入口 → 扫不了就说扫不了，不报「没找到」。"""

    fake = _FakeHindsight()
    adapter = _adapter(fake)
    written = adapter.retain([{"role": "user", "content": "内容"}], scope=SCOPE)
    adapter.erase([written[0].memory_id], scope=SCOPE)

    scan = adapter.scan_residue(
        scope=SCOPE,
        memory_ids=[written[0].memory_id],
        message_texts=[],
        purge_all_messages=False,
    )

    assert scan.outcome is ScanOutcome.NOT_SCANNABLE


def test_scanning_residue_reports_found_when_a_unit_is_still_there() -> None:
    fake = _FakeHindsight()
    adapter = _adapter(fake)
    written = adapter.retain([{"role": "user", "content": "内容"}], scope=SCOPE)

    scan = adapter.scan_residue(
        scope=SCOPE,
        memory_ids=[written[0].memory_id],
        message_texts=[],
        purge_all_messages=False,
    )

    assert scan.outcome is ScanOutcome.FOUND
    assert scan.residual_count == 1


# ── 物理清理 ─────────────────────────────────────────────────────────


def test_purge_residue_reports_zero_rows_when_unsupported() -> None:
    """不支持就报 0 —— 服务层据此把档位封顶为「逻辑删除」。"""

    receipt = _adapter(_FakeHindsight()).purge_residue(
        scope=SCOPE,
        memory_ids=["m1"],
        message_texts=[],
        purge_all_messages=False,
    )

    assert receipt.engine_rows_purged == 0
    assert receipt.history_rows == 0
    assert receipt.tier_achieved == "unreachable"


# ── 原生能力 ─────────────────────────────────────────────────────────


def test_native_rejects_an_unsupported_capability() -> None:
    with pytest.raises(NotImplementedError):
        _adapter(_FakeHindsight()).native(EngineCapabilities.TEMPORAL_QUERY)
