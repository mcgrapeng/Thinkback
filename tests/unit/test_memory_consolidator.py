"""L3 后台巩固器与服务层观察写入（执行规格 §4 c）。

判据：
1. 观察作为**普通 L3 记忆**写入（能召回、能删除）；
2. **构成关系落库**（观察由哪些原子事实组成 —— 可溯源）；
3. **观察本身不再参与下一轮巩固**（否则观察叠观察）；
4. 关掉开关 ⇒ 不构造巩固器（不产生后台 LLM 调用）。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any

from thinkback.memory.backends import FakeMemoryBackend
from thinkback.memory.consolidator import ENTITY_KIND_OBSERVATION_OF, MemoryConsolidator
from thinkback.memory.repositories import InMemoryMemoryRepository
from thinkback.memory.service import MemoryService


def _seed_memories(repository: InMemoryMemoryRepository, texts: list[str]) -> list[str]:
    ids: list[str] = []
    for i, text in enumerate(texts):
        entry = repository.add_memory_index(
            backend_memory_id=f"b-{i}",
            user_id="u-1",
            memory_scope_id="thinkback",
            source_refs=[{"session_id": "s1", "round_id": f"r{i}"}],
            memory_text=text,
            memory_type="profile",
        )
        ids.append(entry.memory_id)
    return ids


def _conflict_key(text: str, _type: str, _scope: str) -> str | None:
    return text.split("：", 1)[0] if "：" in text else None


def _consolidator(
    repository: InMemoryMemoryRepository,
    complete: Any,
    write_observation: Any,
) -> MemoryConsolidator:
    executor = ThreadPoolExecutor(max_workers=1)
    return MemoryConsolidator(
        repository=repository,
        executor=executor,
        complete=complete,
        write_observation=write_observation,
        conflict_key_of=_conflict_key,
        min_facts=3,
        max_facts=8,
        sweep_interval_seconds=0.0,
    )


def test_consolidation_writes_an_observation_from_matching_facts() -> None:
    """同键事实达到阈值 ⇒ 写出一条观察。"""
    repository = InMemoryMemoryRepository()
    _seed_memories(repository, ["居住城市：上海", "居住城市：浦东", "居住城市：陆家嘴"])

    written: list[dict[str, Any]] = []
    consolidator = _consolidator(
        repository,
        lambda _s, _u: "用户长期居住在上海",
        lambda **kwargs: written.append(kwargs),
    )

    count = consolidator.consolidate_now("u-1", "thinkback")

    assert count == 1
    assert written[0]["observation"] == "用户长期居住在上海"
    assert len(written[0]["source_memory_ids"]) == 3


def test_observations_do_not_feed_the_next_round() -> None:
    """**观察不再参与下一轮巩固** —— 否则观察叠观察，只剩一层空壳。

    判据：已经写过观察的记忆（作为 ``observation_of`` 的 ``memory_id``）
    不再进入候选。
    """
    repository = InMemoryMemoryRepository()
    _seed_memories(repository, ["居住城市：上海", "居住城市：浦东", "居住城市：陆家嘴"])
    written: list[dict[str, Any]] = []
    consolidator = MemoryConsolidator(
        repository=repository,
        executor=ThreadPoolExecutor(max_workers=1),
        complete=lambda _s, _u: "用户常住上海",
        write_observation=lambda **kwargs: (
            written.append(kwargs),
            _attach_observation(repository, kwargs),
        )[0],
        conflict_key_of=_conflict_key,
        min_facts=3,
        sweep_interval_seconds=0.0,
    )

    # 第一轮：从 3 条原子事实写出 1 条观察。
    assert consolidator.consolidate_now("u-1", "thinkback") == 1
    # 第二轮：补一条同键原子事实。新一轮必须只含原子事实，**不含**已生成的观察。
    repository.add_memory_index(
        backend_memory_id="b-extra",
        user_id="u-1",
        memory_scope_id="thinkback",
        source_refs=[],
        memory_text="居住城市：闵行",
        memory_type="profile",
    )
    consolidator.consolidate_now("u-1", "thinkback")

    second = written[-1]
    observation_id = _observation_memory_id(repository)
    assert observation_id not in second["source_memory_ids"]


def _attach_observation(repository: InMemoryMemoryRepository, kwargs: dict[str, Any]) -> None:
    """模拟服务层的观察写入：写一条记忆 + 落构成关系。"""
    entry = repository.add_memory_index(
        backend_memory_id=f"obs-{len(repository.memories)}",
        user_id=kwargs["user_id"],
        memory_scope_id=kwargs["memory_scope_id"],
        source_refs=[],
        memory_text=kwargs["observation"],
        memory_type=kwargs["memory_type"],
    )
    repository.add_entity_edges(
        memory_id=entry.memory_id,
        user_id=kwargs["user_id"],
        memory_scope_id=kwargs["memory_scope_id"],
        entity_names=list(kwargs["source_memory_ids"]),
        entity_kind=ENTITY_KIND_OBSERVATION_OF,
    )


def _observation_memory_id(repository: InMemoryMemoryRepository) -> str:
    for bucket in repository.entity_edges.values():
        if any(edge.entity_kind == ENTITY_KIND_OBSERVATION_OF for edge in bucket):
            return next(iter(bucket)).memory_id
    return ""


def test_the_consolidator_can_be_switched_off_by_config() -> None:
    """配置关掉 ⇒ 工厂返回 None（不构造 LLM 客户端）。"""
    from thinkback.api import dependencies
    from thinkback.infra.config import Settings

    settings = Settings(environment="development", memory_consolidation_enabled=False)
    service = MemoryService(
        repository=InMemoryMemoryRepository(), backend=FakeMemoryBackend()
    )

    assert dependencies.build_consolidator(settings, service, service.repository) is None


def test_the_consolidator_is_built_when_enabled() -> None:
    """配置开启 ⇒ 构造巩固器。"""
    from thinkback.api import dependencies
    from thinkback.infra.config import Settings

    settings = Settings(environment="development", memory_consolidation_enabled=True)
    service = MemoryService(
        repository=InMemoryMemoryRepository(), backend=FakeMemoryBackend()
    )

    consolidator = dependencies.build_consolidator(settings, service, service.repository)

    assert consolidator is not None


def test_consolidation_failure_does_not_break_the_background_job() -> None:
    """巩固器在后台跑时抛错 ⇒ 不往上抛（主链路不受影响）。"""
    repository = InMemoryMemoryRepository()
    _seed_memories(repository, ["居住城市：上海", "居住城市：浦东", "居住城市：陆家嘴"])

    def _boom(**_kwargs: Any) -> None:
        raise RuntimeError("store down")

    consolidator = _consolidator(repository, lambda _s, _u: "观察", _boom)

    # 直接调用后台包装：它吞掉异常、只记日志。
    consolidator._run_consolidation("u-1", "thinkback")

    assert consolidator.consolidating() is False


def test_write_consolidated_observation_stores_the_fact_and_its_provenance() -> None:
    """服务层写观察：落一条 L3 记忆 + 构成关系（可溯源）。"""
    from thinkback.domain.enums import SourceType

    service = MemoryService(
        repository=InMemoryMemoryRepository(),
        backend=FakeMemoryBackend(),
    )
    repository = service.repository
    assert isinstance(repository, InMemoryMemoryRepository)
    source_ids = _seed_memories(repository, ["居住城市：上海", "居住城市：浦东", "居住城市：陆家嘴"])

    service._write_consolidated_observation(
        user_id="u-1",
        memory_scope_id="thinkback",
        observation="用户长期居住在上海",
        source_memory_ids=tuple(source_ids),
        memory_type="profile",
    )

    # 1. 观察作为普通 L3 记忆存在。
    texts = {entry.memory_text for entry in repository.list_memories("u-1", "thinkback")}
    assert "用户长期居住在上海" in texts

    # 2. 构成关系落库（观察 → 三个原子事实 ID）。
    edges = [
        edge
        for edge in repository.list_entity_edges(user_id="u-1", memory_scope_id="thinkback")
        if edge.entity_kind == ENTITY_KIND_OBSERVATION_OF
    ]
    assert len(edges) == len(source_ids)
    assert {edge.entity_name for edge in edges} == set(source_ids)


def test_the_composition_links_use_the_memory_ids_as_entity_names() -> None:
    """构成关系的 ``entity_name`` 存的是**事实 ID**（不是给人看的属性名）。

    为什么：构成关系要回答「这条观察由**哪几条具体事实**组成」——
    用属性名会让「居住城市」这个标签指向所有叫这个名字的事实，而不是
    真正参与生成的那三条。
    """
    service = MemoryService(
        repository=InMemoryMemoryRepository(),
        backend=FakeMemoryBackend(),
    )
    repository = service.repository
    assert isinstance(repository, InMemoryMemoryRepository)
    ids = _seed_memories(repository, ["居住城市：上海", "居住城市：浦东", "居住城市：陆家嘴"])

    service._write_consolidated_observation(
        user_id="u-1",
        memory_scope_id="thinkback",
        observation="观察",
        source_memory_ids=tuple(ids),
        memory_type="profile",
    )

    edges = [
        edge
        for edge in repository.list_entity_edges(user_id="u-1", memory_scope_id="thinkback")
        if edge.entity_kind == ENTITY_KIND_OBSERVATION_OF
    ]
    assert {edge.entity_name for edge in edges} <= set(ids)
