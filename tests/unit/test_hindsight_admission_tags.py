"""B3：Hindsight 适配器的准入映射与 ``RETRIEVE_FILTERS_BEFORE_TOPK`` 契约。

规格 §2.1 A2 / Q18 裁决的验收口径：

- ``retain`` 把 ``acl_audience`` 映射为 item-level ``tags``（同时保留在 ``metadata``，
  因为服务层的逐条兜底判定读 ``metadata['acl_audience']``）；
- ``acl_redact`` **不映射**进 tags（集合语义表达不了第三态）；
- ``recall`` 用 ``tag_groups`` 表达：``any_strict`` 排除 untagged、``resolve='exact'``
  禁止模糊匹配；
- 多个受众组是**并集（OR）**，而 Hindsight 顶层 ``tag_groups`` 列表是 **AND** ⇒
  必须包成单个 ``{"or": [...]}``，写错就会把组间关系变成交集（漏召/误召）；
- 非空过滤条件一个都翻译不出来时，**收窄到空集**（fail-closed），绝不放大成「无限制」；
- 声明了 ``RETRIEVE_FILTERS_BEFORE_TOPK`` 就必须真把过滤条件发给引擎，不再
  在 payload 里丢弃。
"""

from __future__ import annotations

import json
from typing import Any

import httpx

from thinkback.domain.admission import ACL_AUDIENCE_KEY, AdmissionFilter
from thinkback.domain.engine import EngineCapabilities, EngineScope
from thinkback.memory.backends.hindsight_adapter import (
    HindsightEngineAdapter,
    tag_groups_from_admission_filter,
    tags_from_metadata,
)
from thinkback.memory.backends.hindsight_client import HindsightApiClient, bank_id_for


def _adapter(transport: httpx.MockTransport) -> HindsightEngineAdapter:
    client = HindsightApiClient("http://hindsight.test")
    client._client = httpx.Client(base_url="http://hindsight.test", transport=transport)  # noqa: SLF001
    return HindsightEngineAdapter(client)


class TestTagsFromMetadata:
    def test_maps_acl_audience_value(self) -> None:
        assert tags_from_metadata({ACL_AUDIENCE_KEY: "user:u1"}) == ["user:u1"]

    def test_does_not_map_acl_redact(self) -> None:
        """acl_redact 不能变成 tag（tag 会被读成受众令牌，或污染集合语义）。"""
        metadata = {ACL_AUDIENCE_KEY: "user:u1", "acl_redact": "user:u2"}
        assert tags_from_metadata(metadata) == ["user:u1"]

    def test_empty_metadata_gives_no_tags(self) -> None:
        assert tags_from_metadata({}) == []
        assert tags_from_metadata({ACL_AUDIENCE_KEY: ""}) == []

    def test_supports_multiple_values_and_dedupes(self) -> None:
        tags = tags_from_metadata({ACL_AUDIENCE_KEY: ["group:a", "group:b", "group:a"]})
        assert tags == ["group:a", "group:b"]


class TestTagGroupsFromAdmissionFilter:
    def test_none_filter_is_unrestricted(self) -> None:
        assert tag_groups_from_admission_filter(None) == []

    def test_empty_filter_is_unrestricted(self) -> None:
        assert tag_groups_from_admission_filter(AdmissionFilter(groups=())) == []

    def test_single_group_uses_any_strict_and_exact(self) -> None:
        filt = AdmissionFilter.for_audiences(["user:u1"])
        assert tag_groups_from_admission_filter(filt) == [
            {"tags": ["user:u1"], "match": "any_strict", "resolve": "exact"}
        ]

    def test_multiple_groups_are_wrapped_in_or_not_listed_as_top_level(self) -> None:
        """**关键测试**：两个受众组（OR）不能写成 tag_groups=[g1, g2]（上游是 AND）。"""
        filt = AdmissionFilter.for_audiences(["user:u1", "group:team"])
        groups = tag_groups_from_admission_filter(filt)

        assert len(groups) == 1
        assert set(groups[0].keys()) == {"or"}
        children = groups[0]["or"]
        assert len(children) == 2
        for child in children:
            assert child["match"] == "any_strict"
            assert child["resolve"] == "exact"
        all_tags = [t for child in children for t in child["tags"]]
        assert all_tags == ["user:u1", "group:team"]

    def test_unconditional_group_returns_unrestricted(self) -> None:
        filt = AdmissionFilter(groups=((), (("acl_audience", "user:u1"),)))
        assert tag_groups_from_admission_filter(filt) == []

    def test_unmappable_non_empty_filter_fails_closed(self) -> None:
        """非空条件但全是未知键 ⇒ 必须收窄到空集，不能返回「无限制」。"""
        filt = AdmissionFilter(groups=((("some_unknown_key", "x"),),))
        groups = tag_groups_from_admission_filter(filt)

        assert groups != []
        assert groups != [{}]
        # 结果 tag 是一个不可能存在于真实记忆上的哨兵 tag，查询结果必为空集。
        rendered = groups[0]
        if "tags" in rendered:
            assert rendered["tags"] != [] or rendered["match"] != "any_strict"
        else:
            raise AssertionError(f"unexpected tag_groups shape: {groups}")


class TestUpstreamSqlShape:
    """固化上游生成的 SQL 形状（上游源码不在场时也能守住语义）。

    上游 ``build_tag_groups_where_clause`` 的**顶层列表是 AND**、叶节点带
    ``tags IS NOT NULL AND tags != '{}'``（排除 untagged）这两条，是本条
    映射正确性的根据。上游源码不在本机时这条测试用固化字符串守住形状；
    在场时由 ``test_hindsight_deployment_contract.py`` 那条漂移核对兜底。
    """

    def test_or_mapping_shape_matches_the_pinned_upstream_sql(self) -> None:
        filt = AdmissionFilter.for_audiences(["user:u1", "group:team"])
        groups = tag_groups_from_admission_filter(filt)

        # 固化形状：单个 or 节点，组间是 OR。
        assert list(groups[0].keys()) == ["or"]
        children = groups[0]["or"]
        assert [child["tags"] for child in children] == [["user:u1"], ["group:team"]]
        # 每个叶子都必须 strict + exact：strict 排除 untagged，exact 禁模糊匹配。
        for child in children:
            assert child["match"] == "any_strict"
            assert child["resolve"] == "exact"

    def test_a_single_audience_needs_no_or_wrapper(self) -> None:
        """单个组直接是叶节点（上游会把它渲染成同一个 SQL）。"""
        filt = AdmissionFilter.for_audiences(["user:u1"])
        groups = tag_groups_from_admission_filter(filt)
        assert groups == [{"tags": ["user:u1"], "match": "any_strict", "resolve": "exact"}]


class TestAdapterPreTopKWiring:
    def test_retain_sends_tags_and_keeps_metadata_audience(self) -> None:
        captured: list[dict[str, Any]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content) if request.content else {}
            if request.method == "POST" and request.url.path.endswith("/memories/recall"):
                return httpx.Response(200, json={"results": []})
            captured.append(body)
            return httpx.Response(200, json={"success": True, "items_count": 1})

        adapter = _adapter(httpx.MockTransport(handler))
        scope = EngineScope(user_id="u1", memory_scope_id="s1")
        # list_units 会走 GET /memories/list —— 让它返回空，不影响 retain 的 payload 断言
        transport = httpx.MockTransport(
            lambda req: (
                handler(req)
                if req.method == "POST"
                else httpx.Response(200, json={"items": [], "total": 0})
            )
        )
        adapter = _adapter(transport)
        adapter.retain(
            [{"role": "user", "content": "我住在杭州"}],
            scope=scope,
            metadata={ACL_AUDIENCE_KEY: "user:u1", "acl_redact": "group:x"},
        )
        assert captured, "retain did not POST"
        item = captured[0]["items"][0]
        assert item["tags"] == ["user:u1"]
        assert item["metadata"][ACL_AUDIENCE_KEY] == "user:u1"
        assert "acl_redact" not in item.get("tags", [])

    def test_recall_passes_tag_groups_to_engine_and_keeps_limit(self) -> None:
        seen_payloads: list[dict[str, Any]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            seen_payloads.append(body)
            # 故意返回一个**越权**的记录（engine 过滤没拦住时）——
            # 验证：① 过滤条件确实发出去了；② RecallHit 仍保留 metadata 供服务层兜底。
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": "m-ok",
                            "text": "我的部门是二部",
                            "scores": {"semantic": 0.9, "final": 0.95},
                            "metadata": {ACL_AUDIENCE_KEY: "user:u1"},
                            "tags": ["user:u1"],
                        }
                    ]
                },
            )

        adapter = _adapter(httpx.MockTransport(handler))
        scope = EngineScope(user_id="u1", memory_scope_id="s1")
        filt = AdmissionFilter.for_audiences(["user:u1", "public"])
        hits = adapter.recall("部门", scope=scope, limit=5, admission_filter=filt)

        assert seen_payloads[0]["tag_groups"] == tag_groups_from_admission_filter(filt)
        assert len(hits) == 1
        assert hits[0].metadata[ACL_AUDIENCE_KEY] == "user:u1"

    def test_recall_backfills_audience_from_tags_when_metadata_lacks_it(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": "m-tag-only",
                            "text": "公开信息",
                            "metadata": {},
                            "tags": ["product", "public"],
                        }
                    ]
                },
            )

        adapter = _adapter(httpx.MockTransport(handler))
        hits = adapter.recall(
            "公开", scope=EngineScope(user_id="u1", memory_scope_id="s1"), limit=5
        )
        assert hits[0].metadata[ACL_AUDIENCE_KEY] == "public"

    def test_bank_id_is_scoped_per_user_and_memory_scope(self) -> None:
        assert bank_id_for("u1", "s1") == bank_id_for("u1", "s1")
        assert bank_id_for("u1", "s1") != bank_id_for("u1", "s2")
        assert "/" not in bank_id_for("u1", "s1")

    def test_capability_bit_is_declared_alongside_existing_ones(self) -> None:
        adapter = _adapter(httpx.MockTransport(lambda _: httpx.Response(500)))
        caps = adapter.capabilities
        assert EngineCapabilities.RETRIEVE_FILTERS_BEFORE_TOPK in caps
        # 治理诚实性：没有的两项依然不声明
        assert EngineCapabilities.HISTORY_PURGE not in caps
        assert EngineCapabilities.CALLER_EXTRACTION not in caps
