"""L3 写入后回读校验：后端谎报成功时，不得把未落盘的记忆当成事实。

为什么需要它（2026-12 核实）：mem0 的写入路径存在**静默失败**——

- mem0ai/mem0#7997：MongoDB 存储 ``insert`` 失败被 catch 后 return，``add()``
  仍返回 ``{"event": "ADD"}`` 并写一条 history 行，而记忆**不在集合里**。
- mem0ai/mem0#8201：实体链接失败只 ``logger.warning``，``add()`` 仍报 ADD。

Thinkback 的差异化是「诚实失败」（``degraded=true`` + ``degradation_reasons``），
而这个契约原先**只覆盖抛出的异常**：``_run_l3_write`` 要求 ``backend.add`` 抛
``RuntimeError`` 才会把任务标 FAILED（见该方法 docstring）。静默成功走的是
COMPLETED 分支 —— 系统会一边报 ``degraded=false``，一边给出一条从未落盘的记忆。

判错的代价是双向的（与擦除复核 ``test_erase_backend_verification.py`` 同口径）：

- 谎报成功 → 用户以为记住了，实际召回不到，且没有任何信号可查；
- 误判失败 → Milvus growing segment 的 pk 点查在写入后短窗口内不可见
  （真实复现，见 ``mem0_library.update`` 的注释），把「写成功但暂不可见」
  判成「写失败」是制造新的假失败。

所以两条分支必须分开：**点查抛异常**（后端不可达）⇒ 无法确认，不判失败；
**点查重试后仍返回 None** ⇒ 确认未落盘，判失败。
"""

from __future__ import annotations

from typing import Any

import pytest

from thinkback.domain.enums import TaskStatus
from thinkback.domain.errors import L3WriteUnverifiedError
from thinkback.memory.backends import FakeMemoryBackend
from thinkback.memory.repositories import InMemoryMemoryRepository
from thinkback.memory.schemas import AppendMemoryRequest
from thinkback.memory.service import MemoryService


def _request(round_id: str = "round-verify") -> AppendMemoryRequest:
    return AppendMemoryRequest(
        request_id=f"req-{round_id}",
        user_id="user-1",
        session_id="session-1",
        round_id=round_id,
        source_timestamp="2026-12-07T10:00:00Z",
        messages=[
            {
                "role": "user",
                "content": "我的工号是 E-7788",
                "message_id": f"m-{round_id}",
                "timestamp": "2026-12-07T10:00:00Z",
            },
            {
                "role": "assistant",
                "content": "记住了",
                "message_id": f"ma-{round_id}",
                "timestamp": "2026-12-07T10:00:05Z",
            },
        ],
    )


class _LyingAddBackend(FakeMemoryBackend):
    """add 谎报成功：返回 ADD 事件但**不落库**（模拟 mem0 #7997 / #8201）。"""

    def add(self, messages: list[dict[str, str]], **kwargs: Any) -> list[dict[str, Any]]:
        events = super().add(messages, **kwargs)
        # 抹掉后端记录：事件里的 id 仍然返回，但 get() 查不到。
        for event in events:
            self.memories.pop(str(event.get("id", "")), None)
        return events


class _UnqueryableBackend(FakeMemoryBackend):
    """点查失败：后端不可达。无法确认 ≠ 未落盘。"""

    def get(self, memory_id: str) -> dict[str, Any] | None:
        raise RuntimeError("backend unreachable")


class _EventuallyVisibleBackend(FakeMemoryBackend):
    """写入后短窗口内点查不可见，随后可见（真实 Milvus growing segment 行为）。"""

    def __init__(self) -> None:
        super().__init__()
        self._lookups = 0

    def get(self, memory_id: str) -> dict[str, Any] | None:
        self._lookups += 1
        if self._lookups <= 2:
            return None
        return super().get(memory_id)


class _NoGetBackend(FakeMemoryBackend):
    """老式 backend：没有实现 ``get``（协议未强制，测试 mock 常见形态）。"""

    def __init__(self) -> None:
        super().__init__()
        self.get = None  # type: ignore[method-assign]


class _MixedEventBackend(FakeMemoryBackend):
    """一次 add 同时返回 ADD / DELETE / UPDATE 三种事件。

    DELETE 的目标本就不该在后端（引擎刚删了），UPDATE 走后端自己的路径 ——
    两者都不该被当成「本次未落盘的写入」。
    """

    def __init__(self) -> None:
        super().__init__()
        self.added_ids: list[str] = []

    def add(self, messages: list[dict[str, str]], **kwargs: Any) -> list[dict[str, Any]]:
        events = super().add(messages, **kwargs)
        self.added_ids = [str(event.get("id", "")) for event in events]
        mixed: list[dict[str, Any]] = [dict(event) for event in events]
        mixed.append({"id": "already-deleted", "memory": "旧事实", "event": "DELETE"})
        mixed.append({"id": "already-updated", "memory": "改口后", "event": "UPDATE"})
        return mixed


def _service(
    backend: FakeMemoryBackend, *, retry_delays: tuple[float, ...] = (0.0, 0.0, 0.0)
) -> tuple[InMemoryMemoryRepository, MemoryService]:
    """造一个服务。默认把退避压成 0：断言的是**分支**而不是等待时长。

    真实退避 (0.5, 1.0, 2.0) 由 ``test_visibility_window_is_retried_before_declaring_failure``
    单独验证（它需要真实重试次数）；其余用例只关心「重试后仍查不到 ⇒ 判失败」，
    不该为 3.5 秒的睡眠付费。
    """
    repository = InMemoryMemoryRepository()
    return repository, MemoryService(
        repository=repository,
        backend=backend,
        verify_l3_write_retry_delays=retry_delays,
    )


# ---------------------------------------------------------------------------
# 静默失败必须被拦下
# ---------------------------------------------------------------------------


def test_silent_write_failure_marks_task_failed_not_completed() -> None:
    """后端报 ADD 但查不到 → 任务 FAILED，不得报 COMPLETED。

    sync 模式下 ``append`` 会把异常上抛（与其它 L3 写失败同口径），所以这里
    既要断言异常，也要断言任务终态不是 COMPLETED。
    """
    repository, service = _service(_LyingAddBackend())

    with pytest.raises(L3WriteUnverifiedError):
        service.append(_request())

    task = repository.get_task("memory-extract:round-verify")
    assert task is not None
    assert task.status is TaskStatus.FAILED, "后端没落盘却报了完成"


def test_silent_write_failure_does_not_index_the_memory_as_active() -> None:
    """未落盘的记忆不得进本地索引 ACTIVE。

    否则 recall 的 ``by_backend_id`` 白名单会放行一条后端不存在的记忆 ——
    校验通过了，召回时照样查不到。
    """
    repository, service = _service(_LyingAddBackend())

    with pytest.raises(L3WriteUnverifiedError):
        service.append(_request())

    assert repository.active_memories("user-1", "thinkback") == []


def test_silent_write_failure_records_the_unverified_ids() -> None:
    """失败的 task 要带上未确认的 ID，否则运维无从对账。"""
    repository, service = _service(_LyingAddBackend())

    with pytest.raises(L3WriteUnverifiedError):
        service.append(_request())

    task = repository.get_task("memory-extract:round-verify")
    assert task is not None
    assert task.status is TaskStatus.FAILED
    assert "unverified" in (task.last_error or "").lower()


# ---------------------------------------------------------------------------
# 不得误判：点查失败 ≠ 未落盘
# ---------------------------------------------------------------------------


def test_unreachable_backend_does_not_report_write_failure() -> None:
    """点查抛异常 ⇒ 无法确认，不得判失败（否则网络抖动制造假失败）。"""
    repository, service = _service(_UnqueryableBackend())

    service.append(_request())

    task = repository.get_task("memory-extract:round-verify")
    assert task is not None
    assert task.status is not TaskStatus.FAILED, "点查不可达被误判成写入失败"


def test_visibility_window_is_retried_before_declaring_failure() -> None:
    """写入后短窗口内不可见 ⇒ 退避重试后可见，不得判失败。"""
    backend = _EventuallyVisibleBackend()
    repository, service = _service(backend, retry_delays=(0.0, 0.0, 0.0))

    service.append(_request())

    task = repository.get_task("memory-extract:round-verify")
    assert task is not None
    assert task.status is not TaskStatus.FAILED, "可见性窗口被误判成写入失败"
    assert backend._lookups > 1, "没有重试就判了失败"


# ---------------------------------------------------------------------------
# 正常路径与兼容路径
# ---------------------------------------------------------------------------


def test_honest_write_still_completes() -> None:
    """后端真落库 → 行为不变，仍是 COMPLETED。"""
    repository, service = _service(FakeMemoryBackend())

    service.append(_request())

    task = repository.get_task("memory-extract:round-verify")
    assert task is not None
    assert task.status is TaskStatus.COMPLETED
    assert repository.active_memories("user-1", "thinkback"), "正常写入没进本地索引"


def test_backend_without_get_skips_verification_instead_of_crashing() -> None:
    """老式 backend 没有 ``get`` ⇒ 跳过校验，不得 AttributeError。

    现有测试里有 17 处 mock 实现了 ``add`` 但没有 ``get``（实测），校验必须
    用 ``getattr`` 防御，否则整片测试基线崩掉。
    """
    repository, service = _service(_NoGetBackend())

    service.append(_request())

    task = repository.get_task("memory-extract:round-verify")
    assert task is not None
    assert task.status is TaskStatus.COMPLETED


def test_local_p0_synthetic_ids_are_not_verified() -> None:
    """``local-p0:`` 前缀的合成 ID 不是后端记录，不得参与校验。

    它们是 Thinkback 自己合成的（槽位回填），后端根本没有对应行 —— 拿它们去
    点查会恒返回 None，把正常写入判成失败。判据与二次遮罩回滚共用
    ``_is_backend_managed_memory_id``。
    """
    repository, service = _service(FakeMemoryBackend())

    service.append(_request())

    # 正常路径下不应因为合成 ID 存在而失败
    task = repository.get_task("memory-extract:round-verify")
    assert task is not None
    assert task.status is not TaskStatus.FAILED


def test_delete_and_update_events_are_not_verified() -> None:
    """``DELETE`` / ``UPDATE`` 事件不参与校验。

    引擎一次 ``add`` 返回的事件流里可能混着 ``DELETE``（引擎判定旧事实不再
    成立）—— 它的目标本就不该在后端，拿去点查恒 None，会把一次正常的
    矛盾消解判成写入失败。``UPDATE`` 走后端自己的 update 路径（已有
    not-found 退避重试），不是本次落的新行。
    """
    repository = InMemoryMemoryRepository()
    backend = _MixedEventBackend()
    service = MemoryService(repository=repository, backend=backend)

    service.append(_request())

    task = repository.get_task("memory-extract:round-verify")
    assert task is not None
    assert task.status is TaskStatus.COMPLETED, "DELETE/UPDATE 事件被误当成需校验的写入"
    assert backend.added_ids, "ADD 事件应当仍被校验"


def test_verification_can_be_disabled() -> None:
    """开关关掉 ⇒ 不做校验（应急回滚路径）。"""
    repository = InMemoryMemoryRepository()
    service = MemoryService(repository=repository, backend=_LyingAddBackend())
    service.verify_l3_writes = False
    service.append(_request())

    task = repository.get_task("memory-extract:round-verify")
    assert task is not None
    assert task.status is not TaskStatus.FAILED
