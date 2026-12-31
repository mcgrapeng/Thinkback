"""实体边 API 端点的契约（B7(a) / ADR-0042）。

判据：
1. 按实体名**精确**过滤（模糊匹配会给出错误的关系视图）；
2. **跨用户读要留痕** —— 免鉴权的数据面暴露，审计是它唯一的控制点；
3. 带 ``user_id`` 的查询不写审计（常规视图，与记忆列表端点同口径）；
4. 指向已删事实的边**不出现**（边是派生的，权威是事实）。
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from thinkback.api.admin import router as admin_router
from thinkback.api.dependencies import get_memory_service
from thinkback.memory.backends import FakeMemoryBackend
from thinkback.memory.repositories import InMemoryMemoryRepository
from thinkback.memory.service import MemoryService


def _client() -> tuple[TestClient, MemoryService]:
    service = MemoryService(
        repository=InMemoryMemoryRepository(),
        backend=FakeMemoryBackend(),
    )
    app = FastAPI()
    app.include_router(admin_router)
    app.dependency_overrides[get_memory_service] = lambda: service
    return TestClient(app), service


def _seed(service: MemoryService) -> None:
    repository = service.repository
    assert isinstance(repository, InMemoryMemoryRepository)
    repository.add_memory_index(
        backend_memory_id="b-1",
        user_id="user-1",
        source_refs=[],
        memory_text="居住城市：上海",
    )
    repository.add_memory_index(
        backend_memory_id="b-2",
        user_id="user-1",
        source_refs=[],
        memory_text="工艺节点：3nm",
    )
    repository.add_entity_edges(
        memory_id=next(
            entry.memory_id
            for entry in repository.list_memories("user-1", "thinkback")
            if entry.memory_text == "居住城市：上海"
        ),
        user_id="user-1",
        memory_scope_id="thinkback",
        entity_names=("居住城市",),
    )
    repository.add_entity_edges(
        memory_id=next(
            entry.memory_id
            for entry in repository.list_memories("user-1", "thinkback")
            if entry.memory_text == "工艺节点：3nm"
        ),
        user_id="user-1",
        memory_scope_id="thinkback",
        entity_names=("工艺节点",),
    )


def test_entity_edges_are_listed_per_entity() -> None:
    """按实体名精确过滤。"""
    client, service = _client()
    _seed(service)

    body = client.get("/admin/api/entity-edges", params={"entity_name": "居住城市"}).json()

    assert body["total"] == 1
    assert body["edges"][0]["entity_name"] == "居住城市"
    assert body["edges"][0]["memory_text"] == "居住城市：上海"


def test_the_entity_name_match_is_exact() -> None:
    """「工艺」不该命中「工艺节点」—— 模糊匹配给出错误的关系视图。"""
    client, service = _client()
    _seed(service)

    body = client.get("/admin/api/entity-edges", params={"entity_name": "工艺"}).json()

    assert body["total"] == 0


def test_the_cross_user_listing_is_audited() -> None:
    """跨用户读要留痕（免鉴权的数据面暴露，审计是唯一控制点）。"""
    client, service = _client()
    _seed(service)

    client.get("/admin/api/entity-edges")

    repository = service.repository
    assert isinstance(repository, InMemoryMemoryRepository)
    actions = [entry.action for entry in repository.admin_audit]
    assert "entity_edges" in actions


def test_the_single_user_query_is_not_audited() -> None:
    """带 user_id 的查询是常规视图，不写审计（与记忆列表端点同口径）。"""
    client, service = _client()
    _seed(service)

    client.get("/admin/api/entity-edges", params={"user_id": "user-1"})

    repository = service.repository
    assert isinstance(repository, InMemoryMemoryRepository)
    actions = [entry.action for entry in repository.admin_audit]
    assert "entity_edges" not in actions


def test_edges_of_deleted_facts_do_not_show_up() -> None:
    """指向已删事实的边不出现 —— 边是派生的，权威是事实。"""
    client, service = _client()
    _seed(service)
    repository = service.repository
    assert isinstance(repository, InMemoryMemoryRepository)
    repository.delete_memory_rows(
        [
            entry.memory_id
            for entry in repository.list_memories("user-1", "thinkback")
            if entry.memory_text == "居住城市：上海"
        ]
    )

    body = client.get("/admin/api/entity-edges").json()

    assert [edge["entity_name"] for edge in body["edges"]] == ["工艺节点"]
