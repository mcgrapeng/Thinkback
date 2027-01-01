"""L3 后台巩固器（执行规格 §4 c）。

「多条原子事实 → 一条更高层观察」这一层。对齐 Hindsight 的
``engine/consolidation/``、MemOS 的 dreaming、Letta 的 sleep-time。

**它是后台的、可选的**：巩固要 LLM 调用 + 全量比较。放在写入路径里同步做，
会把写入延迟绑在 LLM 延迟上 —— 那是把可选的整理变成必需的写入。

**触发判据是确定性的**：同一 ``(memory_type, conflict_key)`` 的 ACTIVE 事实
达到阈值（默认 3 条）。不是「LLM 觉得这些像」—— 判据确定 ⇒ 同一份数据
每次触发同样的巩固。

**观察是普通 L3 记忆**：能召回、能删除、能溯源。它只多了一条**构成关系**
（它由哪些原子事实组成）—— 关系落在 ``ins_memory_entity_edge``
（``entity_kind="observation_of"``，B7(a) 的表）。

**构成关系必须跟着原子事实消失**：删掉一条原子事实后，那条观察的依据就少
了一条 —— 观察本身仍在（它可能还成立），但**关系**要跟着删，否则图上会留下
指向已删事实的边。
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from typing import Any

from loguru import logger

from thinkback.domain.consolidation import (
    DEFAULT_MAX_FACTS,
    DEFAULT_MIN_FACTS,
    consolidate_group,
    group_consolidation_candidates,
)
from thinkback.domain.enums import MemoryStatus

#: 构成关系的实体种类（观察由哪些原子事实组成）。
ENTITY_KIND_OBSERVATION_OF = "observation_of"


class MemoryConsolidator:
    """L3 巩固器（每个 ``MemoryService`` 持有零或一个实例）。"""

    def __init__(
        self,
        *,
        repository: Any,
        executor: ThreadPoolExecutor,
        complete: Any,
        write_observation: Any,
        conflict_key_of: Any,
        min_facts: int = DEFAULT_MIN_FACTS,
        max_facts: int = DEFAULT_MAX_FACTS,
        sweep_interval_seconds: float = 3600.0,
        clock: Any = None,
    ) -> None:
        if min_facts < 2:
            raise ValueError("min_facts must be >= 2")
        if max_facts < min_facts:
            raise ValueError("max_facts must be >= min_facts")
        if sweep_interval_seconds < 0:
            raise ValueError("sweep_interval_seconds must be >= 0")
        self._repository = repository
        self._executor = executor
        self._complete = complete
        # 写入观察的回调：``(user_id, scope, text, source_memory_ids) -> None``。
        # 由服务层提供 —— 它需要走完整的写入路径（抽取指令、归属校验、
        # 审计），巩固器不该自己写引擎。
        self._write_observation = write_observation
        # 冲突键回调：``(memory_text, memory_type, memory_scope_id) -> str | None``。
        # 服务层提供（它知道类型注册表）—— 同一键的事实讲的是**同一件事**，
        # 合并它们才说得通；没有键的事实不合并（硬合并会产生胡话）。
        self._conflict_key_of = conflict_key_of
        self.min_facts = min_facts
        self.max_facts = max_facts
        self.sweep_interval_seconds = sweep_interval_seconds
        self._clock = clock or time.monotonic
        self._state_lock = Lock()
        self._last_sweep_monotonic: float = float("-inf")
        self._consolidating = False

    # ── 对外接口 ────────────────────────────────────────────────────

    def maybe_submit(self, user_id: str, memory_scope_id: str) -> None:
        """append 后调用：距上次巩固超过间隔时提交一次后台巩固。"""

        with self._state_lock:
            if self._consolidating:
                return
            if self._clock() - self._last_sweep_monotonic < self.sweep_interval_seconds:
                return
            self._consolidating = True

        try:
            self._executor.submit(self._run_consolidation, user_id, memory_scope_id)
        except Exception:
            with self._state_lock:
                self._consolidating = False
            logger.warning("memory consolidation submit failed")

    def consolidate_now(self, user_id: str, memory_scope_id: str) -> int:
        """立刻巩固一次，返回写出的观察条数。"""
        try:
            return self._consolidate(user_id, memory_scope_id)
        finally:
            with self._state_lock:
                self._last_sweep_monotonic = self._clock()
                self._consolidating = False

    def consolidating(self) -> bool:
        with self._state_lock:
            return self._consolidating

    # ── 内部 ────────────────────────────────────────────────────────

    def _run_consolidation(self, user_id: str, memory_scope_id: str) -> None:
        try:
            self.consolidate_now(user_id, memory_scope_id)
        except Exception as exc:  # noqa: BLE001 - 巩固失败不影响主链路
            logger.bind(
                user_id=user_id,
                memory_scope_id=memory_scope_id,
                error_type=type(exc).__name__,
            ).warning("memory consolidation failed")

    def _consolidate(self, user_id: str, memory_scope_id: str) -> int:
        entries = self._repository.list_memories(user_id, memory_scope_id)
        # 已生成过观察的记忆（作为观察的 ``memory_id`` 出现在 ``observation_of``
        # 关系里）**不再参与巩固** —— 否则观察会叠观察，最后只剩一层空壳。
        observation_memory_ids = {
            edge.memory_id
            for edge in self._repository.list_entity_edges(
                user_id=user_id, memory_scope_id=memory_scope_id
            )
            if edge.entity_kind == ENTITY_KIND_OBSERVATION_OF
        }
        candidates: list[tuple[str, str, str, str]] = []
        for entry in entries:
            if entry.memory_status != MemoryStatus.ACTIVE:
                continue
            if entry.memory_id in observation_memory_ids:
                continue
            conflict_key = self._conflict_key_of(
                entry.memory_text, entry.memory_type or "", memory_scope_id
            )
            if not conflict_key:
                continue
            candidates.append(
                (
                    entry.memory_id,
                    str(entry.memory_type or ""),
                    conflict_key,
                    entry.memory_text,
                )
            )
        groups = group_consolidation_candidates(
            candidates,
            min_facts=self.min_facts,
            max_facts=self.max_facts,
        )
        written = 0
        for group in groups:
            observation = consolidate_group(group, complete=self._complete)
            if not observation:
                continue
            self._write_observation(
                user_id=user_id,
                memory_scope_id=memory_scope_id,
                observation=observation,
                source_memory_ids=group.memory_ids,
                memory_type=group.memory_type,
            )
            written += 1
        if written:
            logger.bind(
                user_id=user_id,
                memory_scope_id=memory_scope_id,
                observation_count=written,
            ).info("memory consolidation completed")
        return written
