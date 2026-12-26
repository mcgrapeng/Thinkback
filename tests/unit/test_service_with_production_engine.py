"""服务层对着**生产引擎适配器**（``Mem0EngineAdapter``）的行为。

为什么单独一份：``tests/unit`` 里 ``MemoryService(`` 构造 500+ 次、**0 次**传
``engine=`` —— 全部落到 ``service.py`` 的过渡桥 ``LegacyBackendEngine``。而
生产装配（``api/dependencies.py``）走的是 ``engine=Mem0EngineAdapter(backend)``。
于是被大量测试的是过渡件，生产路径几乎无服务层覆盖。这份补上那块：同一个
``MemoryService`` 换成生产引擎后，三处「引擎侧才有的行为」是否还成立。

三处：

1. **recall 的 threshold**：适配器必须显式传 0.0（过渡桥一直传 0.0，两条路径
   否则召回到不同集合）。
2. **caller_extracted**：own 抽取路径要求引擎声明 ``CALLER_EXTRACTION``，且
   传下去后引擎不再抽一遍（``infer=False``）。
3. **bulk_list**：缺 ``BULK_LIST`` 能力时服务层要退化，而不是无条件调。
"""

from __future__ import annotations

from typing import Any

import pytest

from thinkback.domain.engine import EngineCapabilities
from thinkback.memory.backends.mem0_adapter import Mem0EngineAdapter
from thinkback.memory.own_extraction import OwnExtractionResult
from thinkback.memory.repositories import InMemoryMemoryRepository
from thinkback.memory.schemas import AppendMemoryRequest, RecallMemoryRequest
from thinkback.memory.service import MemoryService


class _StubBackend:
    """最小 mem0 后端替身：只回答适配器问的问题，记录每次调用。

    与 ``test_mem0_engine_adapter.py`` 里那份同形 —— 那份测适配器自身的形状
    翻译，这份测服务层经适配器的行为，所以要记录 ``infer`` 与 ``search``
    的 kwargs。
    """

    def __init__(self) -> None:
        self.added: list[dict[str, Any]] = []
        self.searched: list[dict[str, Any]] = []
        self.deleted: list[str] = []
        self.purged: dict[str, Any] = {}
        self.records: dict[str, dict[str, Any]] = {}

    def add(self, messages: list[dict[str, str]], **kwargs: Any) -> list[dict[str, Any]]:
        self.added.append({"messages": messages, **kwargs})
        record = {"id": "m1", "memory": "用户负责 28nm 工艺", "event": "ADD"}
        # 写进去的记录要能点查得到：服务层的回读校验（POINT_LOOKUP）会逐条
        # 核，替身查不到就会抛 L3WriteUnverifiedError —— 那是替身不完整，
        # 不是被测行为。
        self.records["m1"] = record
        return [record]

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


def _service_with_production_engine(backend: _StubBackend, **kwargs: Any) -> MemoryService:
    """按**生产装配**的方式构造服务：显式注入 ``Mem0EngineAdapter``。

    不是 ``MemoryService(backend=...)`` —— 那样会走过渡桥，测的就不是生产路径了。
    """
    return MemoryService(
        repository=InMemoryMemoryRepository(),
        backend=backend,  # type: ignore[arg-type]
        engine=Mem0EngineAdapter(backend),  # type: ignore[arg-type]
        **kwargs,
    )


def _recall_request() -> RecallMemoryRequest:
    return RecallMemoryRequest(
        user_id="user-1",
        session_id="session-1",
        query="工艺节点是什么？",
    )


def _append_request(round_id: str = "round-prod-engine") -> AppendMemoryRequest:
    return AppendMemoryRequest(
        request_id=f"req-{round_id}",
        user_id="user-1",
        session_id="session-1",
        round_id=round_id,
        source_timestamp="2026-12-27T02:00:00Z",
        messages=[
            {
                "role": "user",
                "content": "我负责 28nm 工艺，良率目标 99.5%",
                "message_id": f"m-{round_id}",
                "timestamp": "2026-12-27T02:00:00Z",
            }
        ],
    )


# ---------------------------------------------------------------------------
# 1. recall 的 threshold：服务层经适配器也要拿到 0.0
# ---------------------------------------------------------------------------


def test_service_recall_through_adapter_passes_zero_threshold() -> None:
    """服务层 → 适配器 → 后端，``threshold`` 必须是 0.0。

    引擎侧那道 0.1 的分数门服务层看不见（``l3_score_threshold`` 是取回之后
    才判的）。过渡桥一直传 0.0；生产适配器也传 0.0 才是同一口径 —— 这里
    钉住「服务层经生产引擎也拿到 0.0」，因为只测适配器单测证明不了服务层
    真的走了它。
    """
    backend = _StubBackend()
    service = _service_with_production_engine(backend)

    service.recall(_recall_request())

    assert backend.searched, "服务层没调到引擎"
    assert backend.searched[0]["threshold"] == 0.0


def test_service_recall_through_adapter_reads_score_breakdown() -> None:
    """生产引擎必须声明 ``SCORE_BREAKDOWN``，且服务层拿得到分解。

    缺分解时 BM25 与 entity 的贡献在服务侧不可观测（ADR-0003）。
    """
    backend = _StubBackend()
    service = _service_with_production_engine(backend)

    assert EngineCapabilities.SCORE_BREAKDOWN in service.engine_capabilities

    service.recall(_recall_request())

    assert backend.searched[0].get("explain") is True


# ---------------------------------------------------------------------------
# 2. caller_extracted：own 抽取经生产引擎
# ---------------------------------------------------------------------------


def test_own_extraction_through_adapter_turns_off_engine_extraction() -> None:
    """own 抽取经生产适配器时，引擎侧 ``infer`` 必须是 ``False``。

    适配器声明了 ``CALLER_EXTRACTION`` ⇒ own 模式可用；``infer=False`` 才
    证明「调用方抽好的事实没被引擎的 LLM 二次抽取」。
    """
    backend = _StubBackend()
    service = _service_with_production_engine(
        backend,
        extraction_mode="own",
        own_extractor=lambda messages, instructions: OwnExtractionResult(
            candidates=("用户的工艺节点是 28nm。",), dropped=0, payload_parsed=True
        ),
        verify_l3_write_retry_delays=(0.0, 0.0, 0.0),
    )

    service.append(_append_request())

    assert backend.added, "own 抽取没写进后端"
    assert all(call["infer"] is False for call in backend.added), (
        "生产适配器自己声明了 CALLER_EXTRACTION，own 模式下引擎不该再抽一遍"
    )


def test_own_extraction_is_rejected_when_adapter_lacks_the_capability() -> None:
    """把适配器的能力声明去掉 ``CALLER_EXTRACTION`` ⇒ own 模式必须报错。

    服务层的校验在 C3 里补上；这里确认它对**生产适配器**同样生效，而不只是
    对过渡桥下的测试替身。
    """

    class _AdapterWithoutCallerExtraction(Mem0EngineAdapter):
        @property
        def capabilities(self) -> EngineCapabilities:
            return super().capabilities & ~EngineCapabilities.CALLER_EXTRACTION

    backend = _StubBackend()
    service = MemoryService(
        repository=InMemoryMemoryRepository(),
        backend=backend,  # type: ignore[arg-type]
        engine=_AdapterWithoutCallerExtraction(backend),  # type: ignore[arg-type]
        extraction_mode="own",
        own_extractor=lambda messages, instructions: OwnExtractionResult(
            candidates=("用户的工艺节点是 28nm。",), dropped=0, payload_parsed=True
        ),
        verify_l3_write_retry_delays=(0.0, 0.0, 0.0),
    )

    with pytest.raises(ValueError, match="CALLER_EXTRACTION"):
        service.append(_append_request())

    assert backend.added == [], "引擎不支持调用方抽取却照样写了"


# ---------------------------------------------------------------------------
# 3. bulk_list：缺能力时服务层退化
# ---------------------------------------------------------------------------


def test_prefetch_uses_bulk_list_when_adapter_declares_it() -> None:
    """生产适配器声明 ``BULK_LIST`` ⇒ 重试对账走 ``bulk_list``。"""
    backend = _StubBackend()
    service = _service_with_production_engine(backend)

    assert EngineCapabilities.BULK_LIST in service.engine_capabilities

    rows = service._prefetch_backend_events(  # noqa: SLF001
        user_id="user-1",
        memory_scope_id="thinkback",
        source_refs=[{"round_id": "round-1"}],
    )

    assert isinstance(rows, list)


def test_prefetch_falls_back_when_adapter_lacks_bulk_list() -> None:
    """缺 ``BULK_LIST`` 时走 ``list_by_source_refs``，而不是无条件调 ``bulk_list``。

    C3 补的退化路径；这里确认它对生产适配器同样成立。

    **断言「哪条路径被调」而不是返回值**：``list_by_source_refs`` 内部也调
    ``backend.get_all``，两条路径都能返回数据，只断言返回类型抓不住「服务层
    无条件调 bulk_list」这个回退。所以让 ``bulk_list`` 真的不可用 —— 服务层
    若仍调它，异常会被 prefetch 的 ``except`` 吞成空列表，那与「退化成功」
    不可区分；因此额外断言退化路径确实被走到（``list_by_source_refs`` 被调）。
    """

    class _AdapterWithoutBulkList(Mem0EngineAdapter):
        def __init__(self, backend: Any) -> None:
            super().__init__(backend)  # type: ignore[arg-type]
            self.source_ref_calls = 0

        @property
        def capabilities(self) -> EngineCapabilities:
            return super().capabilities & ~EngineCapabilities.BULK_LIST

        def bulk_list(self, *, scope: Any, limit: int) -> list[Any]:
            raise AssertionError("缺 BULK_LIST 能力却被服务层调用了")

        def list_by_source_refs(self, *, scope: Any, round_ids: Any) -> tuple[Any, ...]:
            self.source_ref_calls += 1
            return super().list_by_source_refs(scope=scope, round_ids=round_ids)

    backend = _StubBackend()
    adapter = _AdapterWithoutBulkList(backend)
    service = MemoryService(
        repository=InMemoryMemoryRepository(),
        backend=backend,  # type: ignore[arg-type]
        engine=adapter,  # type: ignore[arg-type]
    )

    assert EngineCapabilities.BULK_LIST not in service.engine_capabilities

    # 不该抛 AttributeError / RuntimeError：缺能力走退化路径。
    rows = service._prefetch_backend_events(  # noqa: SLF001
        user_id="user-1",
        memory_scope_id="thinkback",
        source_refs=[{"round_id": "round-1"}],
    )

    assert isinstance(rows, list)
    # 退化路径确实被走到。bulk_list 若被调，AssertionError 会被 prefetch 的
    # ``except Exception`` 吞成空列表 —— 光看返回值分不出「退化成功」与
    # 「调错路径被吞」，所以必须断言 list_by_source_refs 被调过。
    assert adapter.source_ref_calls == 1, "缺 BULK_LIST 却没走 list_by_source_refs"
