"""信任分层的召回侧契约（B7(b) / 执行规格 §4 b）。

三组判据：

1. **隔离态不进召回** —— 隔离是「暂不使用」，混进召回结果会让用户以为
   系统给了它答案；
2. **不可信仍可召回，但排在可信之后** —— 不可信 ≠ 隔离；
3. **召回项带上信任标注** —— 调用方能知道这条来自不可信来源。
"""

from __future__ import annotations

from datetime import UTC, datetime

from thinkback.memory.backends import FakeMemoryBackend
from thinkback.memory.repositories import InMemoryMemoryRepository
from thinkback.memory.schemas import (
    AppendMemoryRequest,
    MemoryMessage,
    MessageRole,
    RecallMemoryRequest,
)
from thinkback.memory.service import MemoryService


def _service() -> tuple[MemoryService, FakeMemoryBackend]:
    repository = InMemoryMemoryRepository()
    fake = FakeMemoryBackend()
    service = MemoryService(
        repository=repository,
        backend=fake,
        l3_write_mode="sync",
    )
    return service, fake


def _write(service: MemoryService, *, round_id: str, content: str) -> None:
    service.append(
        AppendMemoryRequest(
            request_id=f"req-{round_id}",
            user_id="user-1",
            session_id="session-1",
            round_id=round_id,
            messages=[
                MemoryMessage(
                    message_id=f"{round_id}-u",
                    role=MessageRole.USER,
                    content=content,
                    timestamp=datetime(2026, 5, 4, 10, 0, tzinfo=UTC),
                )
            ],
            source_timestamp=datetime(2026, 5, 4, 10, 0, tzinfo=UTC),
        )
    )


def _recall(service: MemoryService, *, query: str = "青鸟计划"):  # type: ignore[no-untyped-def]
    return service.recall(
        RecallMemoryRequest(
            user_id="user-1",
            session_id="session-1",
            query=query,
        )
    )


def _mark_quarantined(service: MemoryService, *, text: str) -> None:
    """把一条已落库的记忆标成隔离态（治理台的操作）。"""
    repository = service.repository
    assert isinstance(repository, InMemoryMemoryRepository)
    for entry in repository.list_memories("user-1", "thinkback"):
        if entry.memory_text == text:
            entry.metadata["trust_level"] = "quarantined"
            entry.metadata["quarantined"] = True
            return
    raise AssertionError(f"没找到这条记忆：{text}")


def test_a_quarantined_memory_is_not_recalled() -> None:
    """隔离态不进召回。"""
    service, _ = _service()
    _write(service, round_id="r1", content="青鸟计划在 3 号线")
    _mark_quarantined(service, text="青鸟计划在 3 号线")

    result = _recall(service)

    assert not [item for item in result.items if item.layer == "L3"]


def test_an_untrusted_memory_is_still_recalled() -> None:
    """**不可信仍可召回** —— 不可信 ≠ 隔离。

    不可信只是「排在后面」（排序键），不是「不用」—— 完全屏蔽导入来源
    会让「迁移进来的用户偏好」永远召不回来。
    """
    service, _ = _service()
    _write(service, round_id="r1", content="青鸟计划在 3 号线")
    repository = service.repository
    assert isinstance(repository, InMemoryMemoryRepository)
    for entry in repository.list_memories("user-1", "thinkback"):
        entry.metadata["trust_level"] = "untrusted"

    result = _recall(service)

    l3_items = [item for item in result.items if item.layer == "L3"]
    assert len(l3_items) == 1


def test_the_recall_item_carries_the_trust_annotation() -> None:
    """召回项带上信任标注 —— 调用方能知道这条来自不可信来源。"""
    service, _ = _service()
    _write(service, round_id="r1", content="青鸟计划在 3 号线")
    repository = service.repository
    assert isinstance(repository, InMemoryMemoryRepository)
    for entry in repository.list_memories("user-1", "thinkback"):
        entry.metadata["trust_level"] = "untrusted"

    result = _recall(service)

    l3_items = [item for item in result.items if item.layer == "L3"]
    assert l3_items[0].metadata.get("trust_level") == "untrusted"
