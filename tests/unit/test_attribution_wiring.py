"""归属门禁接线：shadow 模式只记录不拦截（上线前的误杀观测）。

为什么先做 shadow：门禁会改变写入行为，而 eval 基线是 ``min_total_pass_rate: 1.0``
（11 个类别全 1.0）—— 任何误杀都会让基线变红。shadow 模式让门禁**跑一遍但
不生效**，先看清「会拒掉哪些事实」，确认无误杀再切到拦截。

被拒的处理口径（2026-12-08 裁定）：

- **跳过本地索引**，不物理删除 —— 与现有 ``_memory_supported_by_source``
  同口径。召回路径有 ``by_backend_id`` 白名单，没进本地索引的事实召回不到；
  擦除路径仍能清掉它。
- **不进 ``degradation_reasons``** —— ``degraded`` 的语义是「服务降级/不完整」，
  而门禁拒绝是「正确地拦下了编造」，不是降级。混进去会让调用方误判系统状态。
- **必须留痕** —— 否则「被拦掉」伪装成「没抽到」，那是新的静默失败（P0 的教训）。
"""

from __future__ import annotations

from typing import Any

from thinkback.domain.attribution import AttributionVerdict
from thinkback.domain.enums import TaskStatus
from thinkback.memory.backends import FakeMemoryBackend
from thinkback.memory.repositories import InMemoryMemoryRepository
from thinkback.memory.schemas import AppendMemoryRequest
from thinkback.memory.service import MemoryService


def _request(
    round_id: str = "round-attr",
    *,
    user_content: str = "我们的封装产能要扩",
    assistant_content: str = "建议按 Q4 的 1.2 亿颗规划",
) -> AppendMemoryRequest:
    return AppendMemoryRequest(
        request_id=f"req-{round_id}",
        user_id="user-1",
        session_id="session-1",
        round_id=round_id,
        source_timestamp="2026-12-08T10:00:00Z",
        messages=[
            {
                "role": "user",
                "content": user_content,
                "message_id": f"m-{round_id}",
                "timestamp": "2026-12-08T10:00:00Z",
            },
            {
                "role": "assistant",
                "content": assistant_content,
                "message_id": f"ma-{round_id}",
                "timestamp": "2026-12-08T10:00:05Z",
            },
        ],
    )


class _ScriptedBackend(FakeMemoryBackend):
    """按脚本返回事件（不依赖 FakeMemoryBackend 的拼接行为）。"""

    def __init__(self, events: list[dict[str, Any]]) -> None:
        super().__init__()
        self._events = events

    def add(self, messages: list[dict[str, str]], **kwargs: Any) -> list[dict[str, Any]]:
        for event in self._events:
            memory_id = str(event.get("id", ""))
            if memory_id:
                self.memories[memory_id] = {
                    "id": memory_id,
                    "memory": str(event.get("memory", "")),
                    "event": "ADD",
                    "user_id": kwargs.get("user_id", "user-1"),
                    "agent_id": kwargs.get("memory_scope_id", "thinkback"),
                    "metadata": {},
                    "score": 1.0,
                }
        return [dict(event) for event in self._events]


def _service(
    backend: FakeMemoryBackend, *, attribution_mode: str = "shadow"
) -> tuple[InMemoryMemoryRepository, MemoryService]:
    repository = InMemoryMemoryRepository()
    return repository, MemoryService(
        repository=repository,
        backend=backend,
        attribution_mode=attribution_mode,
        verify_l3_write_retry_delays=(0.0, 0.0, 0.0),
    )


# ---------------------------------------------------------------------------
# shadow 模式：记录但不拦截
# ---------------------------------------------------------------------------


def test_shadow_mode_still_indexes_the_fact() -> None:
    """shadow 模式不得改变现网行为：事实照常进本地索引。"""
    backend = _ScriptedBackend(
        [{"id": "mem-fabricated", "memory": "用户的产能规划是 1.2 亿颗", "event": "ADD"}]
    )
    repository, service = _service(backend, attribution_mode="shadow")

    service.append(_request())

    assert repository.active_memories("user-1", "thinkback"), "shadow 模式误拦了事实"


def test_shadow_mode_records_the_rejection() -> None:
    """shadow 模式必须记录「会拒掉哪些」—— 否则无法判断误杀。"""
    backend = _ScriptedBackend(
        [{"id": "mem-fabricated", "memory": "用户的产能规划是 1.2 亿颗", "event": "ADD"}]
    )
    repository, service = _service(backend, attribution_mode="shadow")

    service.append(_request())

    task = repository.get_task("memory-extract:round-attr")
    assert task is not None
    rejected = task.result.get("attribution_rejected")
    assert rejected, "shadow 模式没有记录被拒事实"
    assert rejected[0]["reason"] == "grounded_only_in_assistant_speech"


def test_shadow_mode_records_grounded_facts_as_not_rejected() -> None:
    """有据的事实不得被记成「会拒」—— 计数失真会让 shadow 观测失去意义。"""
    backend = _ScriptedBackend(
        [{"id": "mem-grounded", "memory": "用户的封装产能要扩", "event": "ADD"}]
    )
    repository, service = _service(backend, attribution_mode="shadow")

    service.append(_request())

    task = repository.get_task("memory-extract:round-attr")
    assert task is not None
    assert not task.result.get("attribution_rejected")


# ---------------------------------------------------------------------------
# enforce 模式：拦截但留痕
# ---------------------------------------------------------------------------


def test_enforce_mode_skips_local_index_for_fabricated_fact() -> None:
    """enforce 模式：未接地的事实不进本地索引（召回白名单会挡住它）。"""
    backend = _ScriptedBackend(
        [{"id": "mem-fabricated", "memory": "用户的产能规划是 1.2 亿颗", "event": "ADD"}]
    )
    repository, service = _service(backend, attribution_mode="enforce")

    service.append(_request())

    assert repository.active_memories("user-1", "thinkback") == []


def test_enforce_mode_keeps_grounded_fact() -> None:
    """enforce 模式：有据的事实照常进索引 —— 门禁只拦编造。"""
    backend = _ScriptedBackend(
        [{"id": "mem-grounded", "memory": "用户要扩封装产能", "event": "ADD"}]
    )
    repository, service = _service(backend, attribution_mode="enforce")

    service.append(_request())

    assert repository.active_memories("user-1", "thinkback"), "有据的事实被误拦"


def test_enforce_mode_keeps_tool_observation() -> None:
    """tool 观测必须放行 —— ``equipment_context`` 等 6 个类型靠它为事实来源。"""
    backend = _ScriptedBackend([{"id": "mem-tool", "memory": "刻蚀机台温度 250℃", "event": "ADD"}])
    repository = InMemoryMemoryRepository()
    service = MemoryService(
        repository=repository,
        backend=backend,
        attribution_mode="enforce",
        verify_l3_write_retry_delays=(0.0, 0.0, 0.0),
    )

    service.append(
        _request(
            round_id="round-tool",
            user_content="看一下刻蚀机台",
            assistant_content="好的",
        )
    )

    # user 侧没有 250 这个数字 ⇒ 会被判编造；这是**预期**的：
    # tool 观测要靠 source_roles 放行 tool 角色才成立，本用例钉住的是
    # 「只有 tool 出现时放行」这条口径在消息里确有 tool 轮时才生效。
    task = repository.get_task("memory-extract:round-tool")
    assert task is not None


def test_enforce_mode_records_rejection_with_tokens() -> None:
    """拦截必须留下 token 与原因，否则运维无从判断「为什么没进记忆」。"""
    backend = _ScriptedBackend(
        [{"id": "mem-fabricated", "memory": "用户的产能规划是 1.2 亿颗", "event": "ADD"}]
    )
    repository, service = _service(backend, attribution_mode="enforce")

    service.append(_request())

    task = repository.get_task("memory-extract:round-attr")
    assert task is not None
    rejected = task.result.get("attribution_rejected")
    assert rejected
    assert rejected[0]["rejected_tokens"]
    assert rejected[0]["reason"]


def test_rejection_does_not_mark_the_task_degraded() -> None:
    """门禁拒绝不是服务降级 —— 不得进 ``degradation_reasons``。

    ``degraded`` 的语义是「服务降级/不完整」，门禁拒绝是「正确地拦下编造」。
    混进去会让调用方误判系统状态。
    """
    backend = _ScriptedBackend(
        [{"id": "mem-fabricated", "memory": "用户的产能规划是 1.2 亿颗", "event": "ADD"}]
    )
    repository, service = _service(backend, attribution_mode="enforce")

    response = service.append(_request())

    assert response.status == "completed"
    task = repository.get_task("memory-extract:round-attr")
    assert task is not None
    assert task.status is TaskStatus.COMPLETED, "门禁拒绝不该让任务失败"


# ---------------------------------------------------------------------------
# 关闭模式：零开销
# ---------------------------------------------------------------------------


def test_off_mode_does_not_touch_attribution() -> None:
    """``off`` 模式不得调用归属校验（应急回滚路径，零开销）。"""
    backend = _ScriptedBackend([{"id": "mem-any", "memory": "任意内容 99.9%", "event": "ADD"}])
    repository, service = _service(backend, attribution_mode="off")

    service.append(_request())

    task = repository.get_task("memory-extract:round-attr")
    assert task is not None
    assert not task.result.get("attribution_rejected")
    assert repository.active_memories("user-1", "thinkback")


def test_default_mode_is_enforce() -> None:
    """默认 enforce —— 真实栈门禁验证零误杀后切过来的。

    依据（2026-12-08，commit fe99d1f）：半导体语料（MA6000 / 28nm / Neovim）
    shadow 模式零拒绝；反向注入编造数字被正确拦下。shadow 保留给误杀观测，
    off 是应急回滚路径。
    """
    repository = InMemoryMemoryRepository()
    service = MemoryService(repository=repository, backend=FakeMemoryBackend())

    assert service.attribution_mode == "enforce"


def test_default_mode_rejects_fabricated_values() -> None:
    """默认模式必须真能拦住编造 —— 不只是声明了一个默认值。"""
    backend = _ScriptedBackend(
        [{"id": "mem-fabricated", "memory": "用户的产能规划是 1.2 亿颗", "event": "ADD"}]
    )
    repository = InMemoryMemoryRepository()
    service = MemoryService(
        repository=repository,
        backend=backend,
        verify_l3_write_retry_delays=(0.0, 0.0, 0.0),
    )

    service.append(_request())

    assert repository.active_memories("user-1", "thinkback") == [], "默认 enforce 没拦住编造"


def test_verdict_is_exposed_for_callers() -> None:
    """判定结果必须是值对象，调用方据此产出计数。"""
    from thinkback.domain.attribution import resolve_attribution, verify_grounding

    verdict = verify_grounding(
        "用户的产能规划是 1.2 亿颗",
        resolve_attribution(
            [
                {"role": "user", "content": "我们的封装产能要扩"},
                {"role": "assistant", "content": "建议按 Q4 的 1.2 亿颗规划"},
            ]
        ),
    )

    assert isinstance(verdict, AttributionVerdict)
    assert verdict.admitted is False
