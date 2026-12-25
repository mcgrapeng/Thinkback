"""mem0 适配器的契约测试（ADR-0016 第 1 步）。

这一层的价值在**翻译**：mem0 的字典返回与引擎中立类型之间不能有偏差。
偏差的类型化检查抓不住 —— 它只会让服务层在后面某个时刻读到错的值。

所以这里钉的是三件事：

1. **形状翻译正确**：mem0 的 ``{"id","memory","event"}`` 变成
   ``WriteEvent`` 的哪个字段，事件词汇怎么映射。
2. **能力声明如实**：声明了 ``HISTORY_PURGE`` 就必须真能清；没声明的
   能力调用时必须抛 ``NotImplementedError`` 而不是静默返回。
3. **擦除档位不被适配器判定**：适配器填 ``logical``，不是 ``physical`` ——
   治理层的判断不能被下层抢走。
"""

from __future__ import annotations

from typing import Any

import pytest

from thinkback.domain.admission import AdmissionFilter
from thinkback.domain.engine import (
    EngineCapabilities,
    EngineScope,
    EraseReceipt,
    MemoryEngine,
    RecallHit,
    WriteEvent,
)
from thinkback.memory.backends.mem0_adapter import Mem0EngineAdapter


class _StubBackend:
    """最小 mem0 后端替身：只回答适配器问的问题。"""

    def __init__(self) -> None:
        self.added: list[dict[str, Any]] = []
        self.searched: list[dict[str, Any]] = []
        self.deleted: list[str] = []
        self.purged: dict[str, Any] = {}
        self.records: dict[str, dict[str, Any]] = {}

    def add(self, messages: list[dict[str, str]], **kwargs: Any) -> list[dict[str, Any]]:
        self.added.append({"messages": messages, **kwargs})
        return [
            {"id": "m1", "memory": "用户负责 28nm 工艺", "event": "ADD"},
            {"id": "m2", "memory": "旧的产能目标", "event": "UPDATE"},
            {"id": "m3", "memory": "被消解的旧事实", "event": "DELETE"},
        ]

    def search(self, query: str, **kwargs: Any) -> list[dict[str, Any]]:
        self.searched.append({"query": query, **kwargs})
        return [
            {
                "id": "m1",
                "memory": "用户负责 28nm 工艺",
                "score": 0.83,
                "score_details": {
                    "semantic_score": 0.7,
                    "bm25_score": 0.2,
                    "entity_boost": 0.05,
                    "raw_score": 0.95,
                },
            }
        ]

    def get(self, memory_id: str) -> dict[str, Any] | None:
        return self.records.get(memory_id)

    def get_all(self, **kwargs: Any) -> list[dict[str, Any]]:
        return [{"id": "m1", "memory": "用户负责 28nm 工艺"}]

    def delete_many(self, memory_ids: list[str]) -> int:
        self.deleted.extend(memory_ids)
        return len(memory_ids)

    def purge_history(self, **kwargs: Any) -> dict[str, int]:
        self.purged = kwargs
        return {"history": 2, "messages": 3, "supported": True}


@pytest.fixture
def adapter() -> Mem0EngineAdapter:
    return Mem0EngineAdapter(_StubBackend())  # type: ignore[arg-type]


@pytest.fixture
def scope() -> EngineScope:
    return EngineScope(user_id="user-1", memory_scope_id="thinkback", namespace="ns")


# -- 形状翻译 ---------------------------------------------------------------


def test_retain_translates_mem0_events_into_neutral_kinds(
    adapter: Mem0EngineAdapter, scope: EngineScope
) -> None:
    """mem0 的 ADD/UPDATE/DELETE 翻成中立词汇。

    mem0 的事件词汇是引擎内部的：一次 ``add`` 可能混返 DELETE（矛盾消解
    时删掉的旧事实）。对外只需要「这次写入做了什么」。
    """
    events = adapter.retain([{"role": "user", "content": "x"}], scope=scope)

    assert [event.kind for event in events] == ["created", "updated", "removed"]
    assert [event.memory_id for event in events] == ["m1", "m2", "m3"]
    assert events[0].text == "用户负责 28nm 工艺"
    assert all(event.state == "active" for event in events)


def test_retain_forwards_scope_and_instructions(
    adapter: Mem0EngineAdapter, scope: EngineScope
) -> None:
    """scope 与抽取指令必须传到后端（ADR-0014 的拼接结果）。"""
    adapter.retain([{"role": "user", "content": "x"}], scope=scope, instructions="全局约束")

    backend = adapter._backend  # noqa: SLF001 - 契约测试要看转发
    call = backend.added[0]  # type: ignore[attr-defined]
    assert call["user_id"] == "user-1"
    assert call["memory_scope_id"] == "thinkback"
    assert call["prompt"] == "全局约束"
    assert call["infer"] is True


def test_recall_extracts_score_and_breakdown(
    adapter: Mem0EngineAdapter, scope: EngineScope
) -> None:
    """分数与分解要被翻译出来 —— ADR-0003 依赖这个可观测性。"""
    hits = adapter.recall("工艺", scope=scope, limit=5)

    assert len(hits) == 1
    hit = hits[0]
    assert hit.memory_id == "m1"
    assert hit.score == pytest.approx(0.83)
    assert hit.breakdown is not None
    assert hit.breakdown["semantic_score"] == pytest.approx(0.7)
    assert hit.breakdown["bm25_score"] == pytest.approx(0.2)


def test_recall_always_asks_for_explain(adapter: Mem0EngineAdapter, scope: EngineScope) -> None:
    """必须传 ``explain=True``，否则 BM25 与 entity 的贡献不可观测。"""
    adapter.recall("工艺", scope=scope, limit=5)

    backend = adapter._backend  # noqa: SLF001
    assert backend.searched[0]["explain"] is True  # type: ignore[attr-defined]


def test_recall_without_score_details_leaves_breakdown_none(
    adapter: Mem0EngineAdapter, scope: EngineScope
) -> None:
    """没有分解时是 ``None``，不是空字典。

    空字典会掩盖「引擎没给分解」这件事 —— 两者在可观测性上完全不同。
    """
    backend = adapter._backend  # noqa: SLF001

    def _plain_search(query: str, **kwargs: Any) -> list[dict[str, Any]]:
        return [{"id": "m1", "memory": "文本"}]

    backend.search = _plain_search  # type: ignore[method-assign]
    hits = adapter.recall("工艺", scope=scope, limit=5)

    assert hits[0].breakdown is None
    assert hits[0].score is None


def test_point_lookup_returns_none_when_missing(
    adapter: Mem0EngineAdapter, scope: EngineScope
) -> None:
    """点查不到返回 ``None`` —— 擦除复核靠它证明「已删」。"""
    assert adapter.point_lookup("missing", scope=scope) is None


def test_point_lookup_returns_the_record_when_present(
    adapter: Mem0EngineAdapter, scope: EngineScope
) -> None:
    backend = adapter._backend  # noqa: SLF001
    backend.records["m1"] = {"id": "m1", "memory": "用户负责 28nm 工艺"}  # type: ignore[attr-defined]

    found = adapter.point_lookup("m1", scope=scope)

    assert found is not None
    assert found.memory_id == "m1"
    assert found.text == "用户负责 28nm 工艺"


# -- 能力声明 ---------------------------------------------------------------


def test_capabilities_declare_the_ones_mem0_really_has(adapter: Mem0EngineAdapter) -> None:
    """声明必须与实现一致。

    多声明一个，服务层就会依赖一个不存在的能力（引擎说支持，实际调不通
    或者返回空）；少声明一个，服务层会白白降级。
    """
    caps = adapter.capabilities

    assert EngineCapabilities.RETAIN in caps
    assert EngineCapabilities.RECALL in caps
    assert EngineCapabilities.SCOPED_ERASE in caps
    assert EngineCapabilities.POINT_LOOKUP in caps
    assert EngineCapabilities.BULK_LIST in caps
    assert EngineCapabilities.HISTORY_PURGE in caps
    assert EngineCapabilities.CALLER_EXTRACTION in caps
    assert EngineCapabilities.SCORE_BREAKDOWN in caps


def test_capabilities_do_not_claim_what_mem0_lacks(adapter: Mem0EngineAdapter) -> None:
    """mem0 没有反思与时间关系查询，不能声明。"""
    caps = adapter.capabilities

    assert EngineCapabilities.NATIVE_REFLECT not in caps
    assert EngineCapabilities.TEMPORAL_QUERY not in caps


def test_missing_reports_what_a_capability_set_lacks(adapter: Mem0EngineAdapter) -> None:
    """``missing`` 用于启动期校验：强制能力缺了就 fail-visible。"""
    from thinkback.domain.engine import REQUIRED_CAPABILITIES

    assert adapter.capabilities.missing(REQUIRED_CAPABILITIES) == EngineCapabilities(0)


def test_native_capability_raises_instead_of_silently_returning(adapter: Mem0EngineAdapter) -> None:
    """没有的能力必须抛错，不能静默返回 None。

    静默返回会让调用方以为「引擎不支持所以没有结果」，而实际是「调错了」。
    """
    with pytest.raises(NotImplementedError):
        adapter.native(EngineCapabilities.NATIVE_REFLECT, query="x")


# -- 擦除 -------------------------------------------------------------------


def test_erase_does_not_claim_physical_tier(adapter: Mem0EngineAdapter, scope: EngineScope) -> None:
    """适配器**不判定**擦除档位。

    档位是治理层的判断（能力 + 复核结果）。适配器填 ``physical`` 就等于
    替治理层做决定 —— 而它并不知道调用方复核过没有。
    """
    receipt = adapter.erase(["m1", "m2"], scope=scope)

    assert receipt.tier_achieved == "logical"
    assert receipt.memory_ids == ("m1", "m2")
    assert receipt.residual_verified is None


def test_erase_with_no_ids_is_a_no_op(adapter: Mem0EngineAdapter, scope: EngineScope) -> None:
    """空 ID 列表不删任何东西，也不假装删过。"""
    receipt = adapter.erase([], scope=scope)

    assert receipt.memory_ids == ()
    assert receipt.tier_achieved == "unreachable"
    assert adapter._backend.deleted == []  # noqa: SLF001


def test_purge_residue_reports_the_rows_it_purged(
    adapter: Mem0EngineAdapter, scope: EngineScope
) -> None:
    """清理的行数是 history + messages 之和。"""
    receipt = adapter.purge_residue(
        scope=scope,
        memory_ids=["m1"],
        message_texts=["用户说了一句话"],
        purge_all_messages=False,
    )

    assert receipt.engine_rows_purged == 5
    assert receipt.tier_achieved == "logical"


# -- 端口一致性 -------------------------------------------------------------


def test_adapter_satisfies_the_engine_protocol(adapter: Mem0EngineAdapter) -> None:
    """适配器必须满足 ``MemoryEngine`` 端口。

    ``runtime_checkable`` 的 Protocol 只检查方法存在，不检查签名 ——
    签名由 mypy 把关。这里防的是「方法漏实现」。
    """
    assert isinstance(adapter, MemoryEngine)
    assert adapter.engine_id == "mem0"


def test_engine_scope_carries_the_three_isolation_dimensions() -> None:
    """scope 是引擎侧的隔离范围：三段都要在。"""
    scope = EngineScope(user_id="u", memory_scope_id="s", namespace="ns")

    assert scope.user_id == "u"
    assert scope.memory_scope_id == "s"
    assert scope.namespace == "ns"


def test_erase_receipt_defaults_to_logical_tier() -> None:
    """回执的默认档位是 ``logical``，不是 ``physical``。

    默认值是「保守」而不是「乐观」：漏判时只会少报一档，不会多报一档。
    多报「物理擦除」是合规事故（谎报已擦除）。
    """
    receipt = EraseReceipt(
        scope="MEMORY", memory_ids=(), engine_rows_purged=0, residual_verified=None
    )

    assert receipt.tier_achieved == "logical"


def test_write_event_and_recall_hit_are_immutable() -> None:
    """NamedTuple 不可变：适配器产出的结果不会被下游改写。"""
    event = WriteEvent(memory_id="m1", text="文本")
    hit = RecallHit(memory_id="m1", text="文本")

    with pytest.raises(AttributeError):
        event.memory_id = "m2"  # type: ignore[misc]
    with pytest.raises(AttributeError):
        hit.memory_id = "m2"  # type: ignore[misc]


# -- 与真实 mem0 形状的契合度 ------------------------------------------------


def test_adapter_translates_the_real_backend_shape_end_to_end() -> None:
    """套在真后端上跑一遍：写入 → 检索 → 点查 → 擦除。

    前面的用例用 stub 验证**翻译规则**，这一条验证**与真实 mem0 返回形状
    的契合度** —— stub 是照着适配器写的，天然自洽；真后端不是。
    """
    from thinkback.memory.backends import FakeMemoryBackend

    backend = FakeMemoryBackend()
    adapter = Mem0EngineAdapter(backend)  # type: ignore[arg-type]
    scope = EngineScope(user_id="user-1", memory_scope_id="thinkback")

    events = adapter.retain(
        [{"role": "user", "content": "我负责 28nm 逻辑工艺的整合"}], scope=scope
    )
    assert len(events) == 1
    assert events[0].kind == "created"
    assert events[0].text == "我负责 28nm 逻辑工艺的整合"

    hits = adapter.recall("28nm", scope=scope, limit=5)
    assert len(hits) == 1
    assert hits[0].memory_id == events[0].memory_id
    assert hits[0].text == events[0].text

    found = adapter.point_lookup(events[0].memory_id, scope=scope)
    assert found is not None
    assert found.memory_id == events[0].memory_id

    receipt = adapter.erase([events[0].memory_id], scope=scope)
    assert receipt.memory_ids == (events[0].memory_id,)
    assert adapter.point_lookup(events[0].memory_id, scope=scope) is None


def test_adapter_reads_the_score_the_real_backend_returns() -> None:
    """真后端返回 ``score``（fake 给 1.0），适配器要把它读出来。"""
    from thinkback.memory.backends import FakeMemoryBackend

    backend = FakeMemoryBackend()
    adapter = Mem0EngineAdapter(backend)  # type: ignore[arg-type]
    scope = EngineScope(user_id="user-1", memory_scope_id="thinkback")

    adapter.retain([{"role": "user", "content": "一条记忆"}], scope=scope)
    hits = adapter.recall("一条记忆", scope=scope, limit=5)

    assert hits[0].score == pytest.approx(1.0)


def test_recall_forwards_admission_filters_to_the_engine(
    adapter: Mem0EngineAdapter, scope: EngineScope
) -> None:
    """准入条件必须**传给引擎**，而不是在服务层取回后裁剪。

    取回后裁剪会把 top-k 名额浪费在越权记录上 —— 裁剪后 limit 不够
    （ADR-0022 §2）。所以过滤条件要一路传到 mem0 的 ``filters``。

    mem0 的 Milvus 后端只认**顶层标量等值**（``_create_filter`` 明确拒绝
    ``$or`` 与 ``in``），所以「标量组的并集」落成**每个组一次查询**。
    """
    adapter.recall(
        "工艺",
        scope=scope,
        limit=5,
        admission_filter=AdmissionFilter.for_audiences(["user:alice", "group:team-a"]),
    )

    backend = adapter._backend  # noqa: SLF001
    searched = backend.searched  # type: ignore[attr-defined]
    assert len(searched) == 2
    assert searched[0]["filters"] == {"acl_audience": "user:alice"}
    assert searched[1]["filters"] == {"acl_audience": "group:team-a"}


def test_recall_without_filters_passes_none(adapter: Mem0EngineAdapter, scope: EngineScope) -> None:
    """没有准入条件时**不传** ``filters``。

    空字典会被 mem0 当成「有 filters」走 ``_create_filter``，产出空表达式
    —— 与「不过滤」的语义可能不同。
    """
    adapter.recall("工艺", scope=scope, limit=5)

    backend = adapter._backend  # noqa: SLF001
    assert backend.searched[0].get("filters") is None  # type: ignore[attr-defined]


def test_recall_passes_zero_threshold_so_the_engine_adds_no_score_gate(
    adapter: Mem0EngineAdapter, scope: EngineScope
) -> None:
    """必须显式传 ``threshold=0.0``，不能靠省略。

    不传时 mem0 会用它自己的默认值：``Memory.search`` 签名是
    ``threshold: float = 0.1``，且 ``_search_vector_store`` 把 ``None``
    也回退成 0.1 —— 于是引擎侧多出一道服务层看不见的分数门。服务层的
    ``l3_score_threshold``（默认 0.5）是取回之后才判的，管不到这道 0.1。
    """
    adapter.recall("工艺", scope=scope, limit=5)

    backend = adapter._backend  # noqa: SLF001
    assert backend.searched[0]["threshold"] == 0.0  # type: ignore[attr-defined]


def test_recall_passes_zero_threshold_on_every_admission_group(
    adapter: Mem0EngineAdapter, scope: EngineScope
) -> None:
    """准入拆成多组查询时，**每一组**都要带 ``threshold=0.0``。

    只在无 filter 的分支上传 0.0 会让带准入的召回退回去吃 mem0 的 0.1
    默认值 —— 而准入路径才是生产的常态（ADR-0022）。
    """
    adapter.recall(
        "工艺",
        scope=scope,
        limit=5,
        admission_filter=AdmissionFilter.for_audiences(["user:alice", "group:team-a"]),
    )

    backend = adapter._backend  # noqa: SLF001
    searched = backend.searched  # type: ignore[attr-defined]
    assert len(searched) == 2
    assert [call["threshold"] for call in searched] == [0.0, 0.0]
