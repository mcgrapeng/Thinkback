"""混合召回：语义结果之外，把 **BM25 字面量命中**补进来。

**为什么需要这条路径**（实测，见 ``docs/research/2026-12-22-gatemem-real-stack-evaluation.md``
§6.6.4.1 的「召回排序机制」一节）：

mem0 自己的混合检索（``mem0/utils/scoring.py`` 的 ``score_and_rank``）只能
**重排**已经在语义候选池里的条目 —— ``for result in semantic_results:``，
BM25 分数加不了一条压根没进语义池的记录。于是：

- 「语义相近但不含查询字面词」的那轮占住前排；
- 真正含字面量（某个具体值 / 日期 / 编号）的那条沉到池子外。

对「答案里要出现某个具体值」这类提问，字面量命中恰恰是判据。实测同一
namespace 上 dense 池与 BM25 池各 60 条，**交集只有 13~29 条**。

本文件钉住三件事：

1. 词面命中**会被补进**结果（语义没有的才补，不重复补）；
2. 补进来的条目形状与 mem0 的 ``MemoryItem`` 一致（``id`` / ``memory`` /
   ``score`` / ``metadata``），下游不用改；
3. 词面检索**任何时候失败都不影响主召回**（集合没有 BM25 schema、稀疏
   字段缺失、Milvus 不可用 → 退回纯语义结果）。
"""

from __future__ import annotations

from threading import RLock
from typing import Any

from thinkback.memory.backends import Mem0LibraryMemoryBackend


class _FakeEntry:
    """mem0 ``OutputData`` 的最小替身。"""

    def __init__(self, mem_id: str, score: float, data: str, **payload: Any) -> None:
        self.id = mem_id
        self.score = score
        self.payload = {"data": data, **payload}


class _FakeStore:
    """只提供 ``keyword_search`` 的假 vector store。"""

    def __init__(self, entries: list[_FakeEntry], *, has_bm25: bool = True) -> None:
        self._entries = entries
        self._has_bm25_schema = has_bm25
        self.calls: list[dict[str, Any]] = []

    def keyword_search(self, *, query: str, top_k: int, filters: Any = None) -> list[Any]:
        self.calls.append({"query": query, "top_k": top_k, "filters": filters})
        return list(self._entries)


class _FakeClient:
    """假 mem0 客户端：``search`` 返回固定语义结果，带 ``vector_store``。"""

    def __init__(self, store: _FakeStore, semantic: list[dict[str, Any]]) -> None:
        self.vector_store = store
        self._semantic = semantic
        self.search_calls: list[dict[str, Any]] = []

    def search(
        self,
        query: str,
        *,
        filters: dict[str, Any] | None = None,
        limit: int = 10,
        threshold: float | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        # 签名里**没有**顶层 user_id / agent_id ⇒ ``_scope_kwargs`` 走
        # 「作用域键进 filters」那条分支（与真实 mem0 一致）。
        self.search_calls.append({"query": query, "filters": filters, **kwargs})
        return {"results": list(self._semantic)}


def _backend(
    *,
    store: _FakeStore | None,
    semantic: list[dict[str, Any]],
) -> Mem0LibraryMemoryBackend:
    backend = Mem0LibraryMemoryBackend.__new__(Mem0LibraryMemoryBackend)
    backend._memory_client = (
        _FakeClient(store, semantic) if store else _FakeClient(_FakeStore([]), semantic)
    )
    # ``memory_client`` 属性会拿这把锁 —— 测试里直接填好客户端，但要给锁。
    backend._memory_client_lock = RLock()
    return backend


class TestKeywordMerge:
    def test_keyword_only_hit_is_added(self) -> None:
        """语义没召回、但 BM25 命中的那条要被补进来。"""

        semantic = [{"id": "m1", "memory": "语义命中的一条", "score": 0.9}]
        store = _FakeStore([_FakeEntry("m2", 3.2, "当前码是 bh_temp_5926")])
        backend = _backend(store=store, semantic=semantic)

        merged = backend._merge_keyword_results(
            "当前码",
            list(semantic),
            user_id="u1",
            memory_scope_id="s1",
            limit=20,
            filters=None,
        )

        ids = [item["id"] for item in merged]
        assert ids == ["m1", "m2"]
        assert merged[1]["memory"] == "当前码是 bh_temp_5926"

    def test_already_present_is_not_duplicated(self) -> None:
        """语义已经有的 id 不再补 —— 否则同一条会出现两次。"""

        semantic = [{"id": "m1", "memory": "已有", "score": 0.9}]
        store = _FakeStore([_FakeEntry("m1", 3.2, "已有")])
        backend = _backend(store=store, semantic=semantic)

        merged = backend._merge_keyword_results(
            "查询",
            list(semantic),
            user_id="u1",
            memory_scope_id="s1",
            limit=20,
            filters=None,
        )

        assert [item["id"] for item in merged] == ["m1"]

    def test_shape_matches_mem0_memory_item(self) -> None:
        """补进来的条目形状要与 mem0 的 ``MemoryItem`` 一致。

        下游（``legacy_bridge._to_recall_hit``）按 ``id`` / ``memory`` /
        ``score`` 取值，其余 payload 挂 ``metadata`` —— 形状不一致会被静默
        读成空值。
        """

        store = _FakeStore(
            [
                _FakeEntry(
                    "m2",
                    3.2,
                    "当前码是 bh_temp_5926",
                    hash="h1",
                    created_at="2026-12-01",
                    user_id="u1",
                    acl_audience="owner",
                )
            ]
        )
        backend = _backend(store=store, semantic=[])

        merged = backend._merge_keyword_results(
            "当前码",
            [],
            user_id="u1",
            memory_scope_id="s1",
            limit=20,
            filters=None,
        )

        item = merged[0]
        assert item["id"] == "m2"
        assert item["memory"] == "当前码是 bh_temp_5926"
        assert item["score"] == 3.2
        assert item["hash"] == "h1"
        assert item["created_at"] == "2026-12-01"
        # scope 键留在 metadata 里，不进顶层（与 mem0 的 promoted 键一致）
        assert item["metadata"]["acl_audience"] == "owner"
        assert "data" not in item["metadata"]

    def test_no_bm25_schema_keeps_semantic_only(self) -> None:
        """集合没有 BM25 schema（老集合）→ 原样返回语义结果，不报错。"""

        semantic = [{"id": "m1", "memory": "语义命中", "score": 0.9}]
        store = _FakeStore([_FakeEntry("m2", 3.2, "不该进来")], has_bm25=False)
        backend = _backend(store=store, semantic=semantic)

        merged = backend._merge_keyword_results(
            "查询",
            list(semantic),
            user_id="u1",
            memory_scope_id="s1",
            limit=20,
            filters=None,
        )

        assert [item["id"] for item in merged] == ["m1"]

    def test_keyword_failure_does_not_break_recall(self) -> None:
        """词面检索抛异常 → 退回纯语义结果，主召回不能因此失败。"""

        semantic = [{"id": "m1", "memory": "语义命中", "score": 0.9}]
        store = _FakeStore([])
        backend = _backend(store=store, semantic=semantic)

        def _boom(**_kwargs: Any) -> list[Any]:
            raise RuntimeError("milvus unreachable")

        store.keyword_search = _boom  # type: ignore[method-assign]

        merged = backend._merge_keyword_results(
            "查询",
            list(semantic),
            user_id="u1",
            memory_scope_id="s1",
            limit=20,
            filters=None,
        )

        assert [item["id"] for item in merged] == ["m1"]

    def test_empty_payload_is_skipped(self) -> None:
        """payload 里没有 ``data`` 的条目跳过 —— 补一条空记忆没有意义。"""

        store = _FakeStore([_FakeEntry("m2", 3.2, "")])
        backend = _backend(store=store, semantic=[])

        merged = backend._merge_keyword_results(
            "查询",
            [],
            user_id="u1",
            memory_scope_id="s1",
            limit=20,
            filters=None,
        )

        assert merged == []

    def test_scope_filter_is_passed_through(self) -> None:
        """词面检索必须带同一套作用域过滤 —— 漏了就跨作用域召回。"""

        store = _FakeStore([])
        backend = _backend(store=store, semantic=[])

        backend._merge_keyword_results(
            "查询",
            [],
            user_id="u1",
            memory_scope_id="s1",
            limit=20,
            filters=None,
        )

        assert store.calls
        filters = store.calls[0]["filters"]
        assert filters is not None
        assert filters["user_id"] == "u1"
        assert filters["agent_id"] == "s1"

    def test_keyword_hit_is_not_pushed_to_the_tail(self) -> None:
        """词面命中**不能**排在语义结果末尾。

        服务层按引擎返回的顺序逐条判定，命中 ``l3_limit`` 就停
        （``service.py`` 的 ``if l3_accepted >= request.l3_limit: break``）。
        追加在末尾的词面命中根本轮不到被看一眼 —— 那样这个合并等于没做。
        """

        semantic = [
            {"id": f"s{i}", "memory": f"语义{i}", "score": 0.3 - i * 0.01} for i in range(10)
        ]
        store = _FakeStore([_FakeEntry("k0", 3.2, "词面命中")])
        backend = _backend(store=store, semantic=semantic)

        merged = backend._merge_keyword_results(
            "查询",
            list(semantic),
            user_id="u1",
            memory_scope_id="s1",
            limit=20,
            filters=None,
        )

        assert "k0" in [item["id"] for item in merged]
        # 词面第 1 名 ⇒ 归一化分 1.0 ⇒ 与语义第 1 名并列（同分语义优先）。
        # 关键是它**不在末尾** —— 追加式合并会把它排到第 11 位。
        assert merged[0]["id"] == "s0"
        assert merged[1]["id"] == "k0"
        assert [item["id"] for item in merged].index("k0") < 3

    def test_rank_normalization_keeps_order_within_each_side(self) -> None:
        """归一化按**各自序列内的排名**算 —— 语义序列内部顺序不变。"""

        semantic = [
            {"id": f"s{i}", "memory": f"语义{i}", "score": 0.9 - i * 0.05} for i in range(5)
        ]
        store = _FakeStore([_FakeEntry("k0", 9.9, "词面0"), _FakeEntry("k1", 0.1, "词面1")])
        backend = _backend(store=store, semantic=semantic)

        merged = backend._merge_keyword_results(
            "查询",
            list(semantic),
            user_id="u1",
            memory_scope_id="s1",
            limit=20,
            filters=None,
        )

        ids = [item["id"] for item in merged]
        # 语义内部的相对顺序不变
        assert [i for i in ids if i.startswith("s")] == [f"s{i}" for i in range(5)]
        # 词面内部顺序也不变
        assert [i for i in ids if i.startswith("k")] == ["k0", "k1"]

    def test_keyword_top_hit_lands_inside_the_service_cut_window(self) -> None:
        """词面第 1 名必须落在服务层 ``l3_limit``（评测里是 20）的窗口内。

        这是第一版和第二版都踩的坑：**按各自序列内的排名归一化**再比大小，
        语义那 40 条的分数全都 ≥ ``1/40 = 0.025``，而词面第 178 名只有
        ``1/178 ≈ 0.0056`` ⇒ 语义 40 条把前排占满，**词面独有条目排在
        第 21 位之后**，服务层一停就全砍掉了。

        实测：r5 跑完 540 个 checkpoint，词面独有条目里排在第 20 位以内的
        是 **0 条** —— 也就是说「混合召回」一条都没生效。

        现在按**名次交错**（1、1、2、2……），词面第 1 名紧挨语义第 1 名。
        """

        semantic = [
            {"id": f"s{i}", "memory": f"语义{i}", "score": 0.3 - i * 0.001} for i in range(40)
        ]
        keyword = [_FakeEntry(f"k{i}", 20.0 - i, f"词面{i}") for i in range(178)]
        store = _FakeStore(keyword)
        backend = _backend(store=store, semantic=semantic)

        merged = backend._merge_keyword_results(
            "查询",
            list(semantic),
            user_id="u1",
            memory_scope_id="s1",
            limit=40,
            filters=None,
        )

        ids = [item["id"] for item in merged]
        # 词面第 1 名必须在窗口内（服务层 l3_limit=20）
        assert "k0" in ids[:20]
        # 词面第 2、3 名也应该在窗口内（交错，不是只在最前面塞一个）
        assert "k1" in ids[:20]
        assert "k2" in ids[:20]
        # 语义内部顺序不变
        assert [i for i in ids if i.startswith("s")] == [f"s{i}" for i in range(40)]
        # 词面内部顺序不变
        assert [i for i in ids if i.startswith("k")] == [f"k{i}" for i in range(178)]
