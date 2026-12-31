"""候选池内重排在召回路径上的端到端契约（B5 第 1 步）。

纯函数的行为在 ``tests/unit/test_rerank.py``；这里钉的是**接线**：

- 开关关闭 ⇒ 召回顺序与引擎给出的一致（**零行为变更**）；
- 开关打开 ⇒ 引擎给了重排分时顺序按重排分调整；
- 引擎没给重排分 ⇒ 顺序不变（服务层不自己编相关性判断）。

「重排后排序质量不得低于当前排序」这条门槛在这里落到**可观察的顺序**上：
关闭时逐项相同（唯一能保证不更差的形态）。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from thinkback.domain.engine import (
    EngineCapabilities,
    EngineScope,
    RecallHit,
    WriteEvent,
)
from thinkback.memory.repositories import InMemoryMemoryRepository
from thinkback.memory.schemas import RecallMemoryRequest
from thinkback.memory.service import MemoryService


class _RerankEngine:
    """按固定顺序返回候选；带或不带重排分由构造参数决定。"""

    def __init__(self, *, with_rerank_scores: bool) -> None:
        self._with_rerank_scores = with_rerank_scores

    @property
    def engine_id(self) -> str:
        return "rerank-test"

    @property
    def capabilities(self) -> EngineCapabilities:
        return EngineCapabilities.RETAIN | EngineCapabilities.RECALL

    def retain(self, *_a: Any, **_k: Any) -> list[WriteEvent]:
        return []

    def recall(
        self,
        _query: str,
        *,
        scope: EngineScope,
        limit: int,
        admission_filter: Any = None,
    ) -> list[RecallHit]:
        _ = (scope, admission_filter)
        # 引擎给的顺序：低分在前（模拟「引擎按语义分排，rerank 说另一个更相关」）。
        specs: list[tuple[str, float, float]] = [
            ("m-low", 0.90, 0.10),
            ("m-mid", 0.50, 0.50),
            ("m-high", 0.10, 0.90),
        ]
        hits: list[RecallHit] = []
        for memory_id, semantic, rerank in specs[:limit]:
            breakdown: dict[str, float] = {"semantic_score": semantic}
            if self._with_rerank_scores:
                breakdown["reranker_score"] = rerank
            hits.append(
                RecallHit(
                    memory_id=memory_id,
                    text=f"fact {memory_id}",
                    score=semantic,
                    breakdown=breakdown,
                )
            )
        return hits

    def update(self, *_a: Any, **_k: Any) -> None:
        return None

    def point_lookup(self, *_a: Any, **_k: Any) -> WriteEvent | None:
        return None

    def bulk_list(self, *_a: Any, **_k: Any) -> list[WriteEvent]:
        return []

    def list_by_source_refs(self, *_a: Any, **_k: Any) -> tuple[WriteEvent, ...]:
        return ()


def _service(
    *, rerank_enabled: bool, with_rerank_scores: bool
) -> tuple[MemoryService, InMemoryMemoryRepository]:
    repository = InMemoryMemoryRepository()
    engine = _RerankEngine(with_rerank_scores=with_rerank_scores)
    service = MemoryService(
        repository=repository,
        backend=object(),  # type: ignore[arg-type] - 引擎走 engine= 注入
        engine=engine,  # type: ignore[arg-type]
        l3_write_mode="sync",
        rerank_enabled=rerank_enabled,
    )
    return service, repository


def _seed(repository: InMemoryMemoryRepository, memory_ids: Sequence[str]) -> None:
    """把候选写进本地索引（召回时要能在索引里找到它们）。"""

    for memory_id in memory_ids:
        repository.add_memory_index(
            backend_memory_id=memory_id,
            user_id="user-1",
            memory_scope_id="thinkback",
            source_refs=[],
            memory_text=f"fact {memory_id}",
            memory_type="profile",
        )


def _recall(service: MemoryService) -> list[str]:
    result = service.recall(
        RecallMemoryRequest(
            user_id="user-1",
            session_id="session-1",
            query="查一下",
            l3_limit=3,
            l3_score_threshold=0.0,
        )
    )
    # ``source`` 是引擎 id（ADR-0016 之后不再硬编码 "mem0"），
    # ``memory_id`` 是本地索引生成的 UUID —— 都不是稳定的断言锚点。
    # 记忆正文里带着候选标识（"fact m-low"），用它断言**顺序**。
    return [item.content.removeprefix("fact ") for item in result.items if item.layer == "L3"]


class TestRerankWiring:
    def test_disabled_keeps_the_engine_order(self) -> None:
        service, repository = _service(rerank_enabled=False, with_rerank_scores=True)
        _seed(repository, ["m-low", "m-mid", "m-high"])
        assert _recall(service) == ["m-low", "m-mid", "m-high"]

    def test_enabled_reorders_by_the_engine_rerank_score(self) -> None:
        service, repository = _service(rerank_enabled=True, with_rerank_scores=True)
        _seed(repository, ["m-low", "m-mid", "m-high"])
        assert _recall(service) == ["m-high", "m-mid", "m-low"]

    def test_enabled_without_engine_rerank_scores_keeps_the_engine_order(self) -> None:
        """引擎没给重排分 ⇒ 不重排（服务层不自己编相关性判断）。"""

        service, repository = _service(rerank_enabled=True, with_rerank_scores=False)
        _seed(repository, ["m-low", "m-mid", "m-high"])
        assert _recall(service) == ["m-low", "m-mid", "m-high"]


def test_the_service_defaults_to_rerank_disabled() -> None:
    """默认关 —— 重排是行为变更，不能默认生效。"""

    service = MemoryService(
        repository=InMemoryMemoryRepository(),
        backend=object(),  # type: ignore[arg-type]
        l3_write_mode="sync",
    )
    assert service.rerank_enabled is False
