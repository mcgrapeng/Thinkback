"""测试用纯内存 L3 后端。

对齐 ``Mem0LibraryMemoryBackend._call`` 的异常包装语义，
保证服务层锁外回调在测试环境行为一致。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from thinkback.domain.engine import EngineCapabilities


def _matches_filters(memory: Mapping[str, Any], filters: Mapping[str, Any] | None) -> bool:
    """顶层标量等值匹配（mem0 ``_create_filter`` 的语义）。

    条件与 metadata 比较 —— 向量库过滤条件表达的就是「这条记录的
    metadata 字段等于某个值」。值是 ``"*"`` 时该条件跳过（mem0 的
    wildcard 语义）。
    """
    if not filters:
        return True
    metadata = memory.get("metadata")
    if not isinstance(metadata, Mapping):
        return False
    for key, value in filters.items():
        if value == "*":
            continue
        if metadata.get(key) != value:
            return False
    return True


@dataclass
class FakeMemoryBackend:
    memories: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: 每次 search 的调用记录（含 filters）。用于断言「过滤条件进了检索
    #: 查询」—— 那是 ADR-0022 §2 的硬约束：过滤必须发生在 ANN 之前。
    searched: list[dict[str, Any]] = field(default_factory=list)

    @property
    def engine_id(self) -> str:
        """这个替身模拟的是 mem0 适配器。

        不是装饰：召回项的 ``source`` 字段填的是**引擎 id**（ADR-0016 之后
        不再硬编码 ``"mem0"``），所以替身必须报出真实的引擎名，测试断言的
        才是「召回项标注了它来自哪个引擎」。
        """
        return "mem0"

    def _call(self, operation: str, *args: Any, **kwargs: Any) -> Any:
        """N-6: 与 ``Mem0LibraryMemoryBackend._call`` 对齐的轻量包装。

        ``_BackendUpdate`` / ``_BackendDeleteSync`` 走 ``backend._call(...)``
        路径，测试用 ``FakeMemoryBackend`` 也必须暴露同名入口，否则会触发
        AttributeError。这里直接把调用转发到 ``self.<operation>``，并保留
        mem0 异常 → RuntimeError 包装语义。
        """
        method = getattr(self, operation, None)
        if method is None:
            raise AttributeError(f"FakeMemoryBackend has no operation {operation!r}")
        try:
            return method(*args, **kwargs)
        except Exception as exc:
            raise RuntimeError(f"fake backend {operation} failed: {exc}") from exc

    @property
    def engine_capabilities(self) -> EngineCapabilities:
        """fake 后端的能力声明（ADR-0016）。

        与真实 mem0 后端**不刻意对齐**：fake 没有引擎侧历史表，
        ``purge_history`` 返回 ``supported=False``，所以它**不**声明
        ``HISTORY_PURGE``。声明如实，服务层的擦除档位才会正确地封顶为
        「逻辑删除」—— 这正是能力声明要解决的问题：fake 假装支持历史清理
        就会让擦除审计写出假的「已清干净」。
        """
        return (
            EngineCapabilities.RETAIN
            | EngineCapabilities.RECALL
            | EngineCapabilities.POINT_LOOKUP
            | EngineCapabilities.BULK_LIST
            | EngineCapabilities.SCOPED_ERASE
            | EngineCapabilities.CALLER_EXTRACTION
            | EngineCapabilities.SOURCE_REF_LOOKUP
            | EngineCapabilities.RETRIEVE_FILTERS_BEFORE_TOPK
        )

    def add(
        self,
        messages: list[dict[str, str]],
        *,
        user_id: str,
        memory_scope_id: str,
        metadata: dict[str, Any] | None = None,
        infer: bool = True,
        expiration_date: str | None = None,
        prompt: str | None = None,
    ) -> list[dict[str, Any]]:
        _ = infer  # fake backend 不做 LLM 抽取，参数仅用于协议兼容
        _ = expiration_date  # fake backend 不实现过期，参数仅用于协议兼容
        _ = prompt  # fake backend 不做抽取，指令仅用于协议兼容
        text = " ".join(
            message["content"].strip() for message in messages if message.get("content", "").strip()
        )
        if not text:
            return []
        memory_id = f"fake-{uuid4()}"
        memory = {
            "id": memory_id,
            "memory": text,
            "event": "ADD",
            "user_id": user_id,
            "agent_id": memory_scope_id,
            "metadata": metadata or {},
            "score": 1.0,
        }
        self.memories[memory_id] = memory
        return [{"id": memory_id, "memory": text, "event": "ADD"}]

    def search(
        self,
        query: str,
        *,
        user_id: str,
        memory_scope_id: str,
        limit: int,
        threshold: float | None = None,
        explain: bool = False,
        filters: Mapping[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        _ = threshold
        _ = explain  # fake backend 不给分数分解，仅用于协议兼容
        self.searched.append({"query": query, "filters": filters, "limit": limit})
        query_terms = {part for part in query.lower().split() if part}
        query_chunks = {query[index : index + 2] for index in range(max(0, len(query) - 1))}
        results: list[dict[str, Any]] = []
        for memory in self.memories.values():
            if memory["user_id"] != user_id or memory["agent_id"] != memory_scope_id:
                continue
            # 准入条件（ADR-0022）：**先过滤再取 top-k**。
            # 顺序不能反 —— 先按 top-k 截断再过滤，名额会被越权记录占掉。
            if not _matches_filters(memory, filters):
                continue
            content = memory["memory"].lower()
            if (
                query_terms
                and not any(term in content for term in query_terms)
                and query not in memory["memory"]
                and not any(chunk and chunk in memory["memory"] for chunk in query_chunks)
            ):
                continue
            results.append(memory)
        return results[:limit]

    def update(self, memory_id: str, data: str) -> None:
        """更新一条 fake 记忆的内容。缺失 ID 抛异常，与生产后端一致。

        生产后端对不存在的 ID 重试几次后抛 RuntimeError。fake 原来静默
        no-op，等于骗测试：一条针对「更新不存在的记忆」的用例在 fake 上
        通过，到生产就炸。宁可让 fake 更严格。
        """

        if memory_id not in self.memories:
            raise RuntimeError(f"fake memory {memory_id} not found")
        self.memories[memory_id]["memory"] = data

    def delete(self, memory_id: str) -> None:
        """删除单条 fake 记忆。幂等：缺失 ID 不抛异常。"""

        self.memories.pop(memory_id, None)

    def delete_many(self, memory_ids: list[str]) -> int:
        """批量删除 fake 记忆；返回实际尝试删除的条数（不含空 ID）。

        与生产后端与协议口径一致：``delete`` 是幂等的，「尝试删除」不等于
        「确实删掉了」。
        """

        attempted = 0
        for memory_id in memory_ids:
            if not memory_id:
                continue
            self.delete(memory_id)
            attempted += 1
        return attempted

    def get_all(
        self, *, user_id: str, memory_scope_id: str, limit: int = 200
    ) -> list[dict[str, Any]]:
        return [
            dict(memory)
            for memory in self.memories.values()
            if memory["user_id"] == user_id and memory["agent_id"] == memory_scope_id
        ][:limit]

    def get(self, memory_id: str) -> dict[str, Any] | None:
        """按 ID 取一条 fake 记忆；不存在返回 None。"""
        memory = self.memories.get(memory_id)
        return dict(memory) if memory is not None else None

    def delete_all(self, *, user_id: str, memory_scope_id: str) -> list[str]:
        """删除指定 user+scope 范围内所有 fake 记忆，返回被删除的记忆 ID。"""

        matching = [
            memory_id
            for memory_id, memory in self.memories.items()
            if memory["user_id"] == user_id and memory["agent_id"] == memory_scope_id
        ]
        for memory_id in matching:
            self.memories.pop(memory_id, None)
        return list(matching)

    def purge_history(
        self,
        *,
        user_id: str,
        memory_ids: list[str],
        namespace: str,
        message_texts: list[str],
        purge_all_messages: bool,
    ) -> dict[str, int]:
        """fake 后端没有引擎侧历史表，返回零计数并声明不支持。"""

        _ = (user_id, memory_ids, namespace, message_texts, purge_all_messages)
        return {"history": 0, "messages": 0, "supported": False}
