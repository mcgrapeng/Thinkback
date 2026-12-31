"""实体-事实边的服务层接线（B7(a) / ADR-0042）。

判据：
1. 写入路径给事实挂上属性边（``属性名：值`` 格式 ⇒ 有边）；
2. 自由句不挂边；
3. **边写失败不阻断事实写入** —— 边是派生数据，事实才是权威。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from thinkback.domain.enums import MessageRole
from thinkback.domain.memory_types import MemoryTypeRegistry, MemoryTypeSpec
from thinkback.memory.backends import FakeMemoryBackend
from thinkback.memory.repositories import InMemoryMemoryRepository
from thinkback.memory.schemas import AppendMemoryRequest, MemoryMessage
from thinkback.memory.service import MemoryService


def _request(content: str, *, round_id: str = "round-edge") -> AppendMemoryRequest:
    return AppendMemoryRequest(
        request_id=f"req-{round_id}",
        user_id="user-1",
        session_id="session-1",
        round_id=round_id,
        source_timestamp=datetime(2026, 12, 8, 10, 0, tzinfo=UTC),
        messages=[
            MemoryMessage(
                message_id=f"m-{round_id}",
                role=MessageRole.USER,
                content=content,
                timestamp=datetime(2026, 12, 8, 10, 0, tzinfo=UTC),
            )
        ],
    )


def _registry() -> MemoryTypeRegistry:
    """带 per-type 抽取指令的注册表。

    **必须有指令**：属性名的可信度来自指令（指令规定事实写成
    ``<属性名>:<值>``）。没有指令的类型，事实文本形状不受约束 ——
    那种情况下抽属性名是猜，不是判定。
    """
    return MemoryTypeRegistry(
        namespace="thinkback",
        version="1",
        types={
            "profile": MemoryTypeSpec(
                name="profile",
                extractor="mem0",
                source_roles=("user",),
                conflict="overwrite",
                retention="forever",
                classification="personal",
                extraction_prompt="prompts/thinkback/profile.v1.md",
                extraction_prompt_text="按 <属性名>:<值> 产出。",
            )
        },
    )


def test_an_attribute_fact_gets_an_entity_edge() -> None:
    """``属性名：值`` 格式的事实 ⇒ 挂一条属性边。"""
    repository = InMemoryMemoryRepository()
    service = MemoryService(
        repository=repository,
        backend=FakeMemoryBackend(),
        registry_provider=lambda _ns: _registry(),
        verify_l3_write_retry_delays=(0.0, 0.0, 0.0),
    )

    service.append(_request("居住城市：上海"))

    edges = repository.list_entity_edges(user_id="user-1", memory_scope_id="thinkback")
    assert [edge.entity_name for edge in edges] == ["居住城市"]


def test_a_free_sentence_gets_no_entity_edge() -> None:
    """自由句不挂边 —— 硬凑实体名会得到垃圾关系。"""
    repository = InMemoryMemoryRepository()
    service = MemoryService(
        repository=repository,
        backend=FakeMemoryBackend(),
        registry_provider=lambda _ns: _registry(),
        verify_l3_write_retry_delays=(0.0, 0.0, 0.0),
    )

    service.append(_request("用户负责 28nm 工艺量产导入"))

    assert repository.list_entity_edges(user_id="user-1", memory_scope_id="thinkback") == []


def test_the_edge_failure_does_not_block_the_fact() -> None:
    """**边写失败不阻断事实写入**（派生数据失败 ≠ 丢事实）。

    这条是 ADR-0042 的核心口径：边可重建，事实不可。让一次可重建的派生
    错误变成丢事实，是把权威与派生搞反了。
    """
    repository = InMemoryMemoryRepository()
    service = MemoryService(
        repository=repository,
        backend=FakeMemoryBackend(),
        registry_provider=lambda _ns: _registry(),
        verify_l3_write_retry_delays=(0.0, 0.0, 0.0),
    )

    def _boom(**_kwargs: Any) -> list[Any]:
        raise RuntimeError("edge store down")

    repository.add_entity_edges = _boom  # type: ignore[method-assign]

    service.append(_request("居住城市：上海"))

    # 事实照样落库了。
    assert repository.list_memories("user-1", "thinkback")
