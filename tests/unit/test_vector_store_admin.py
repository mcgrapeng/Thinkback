"""B4：向量库运维端口与独立核验器的后端分派（ADR-0019 §1 落地）。

规格 §2.1 A3/A4/A5 的验收口径：

- **A3**：``VectorStoreAdmin`` 端口存在；``mem0_library`` 里写死的
  ``"provider": "milvus"`` 收进端口后面（默认仍是 Milvus、行为零变化）。
- **A4**：独立核验器**按后端分派**，不再写死 ``from pymilvus import
  MilvusClient``；``erase_scanner`` 里复刻的 mem0 scope 拼法移回 mem0 侧
  （**同一份定义**，不是两份）。
- **A5**：「中文全文检索必须可用」是**后端能力声明**，不是隐含假设。

这几条都是「看起来像重构、实际是能力边界」的改动 —— 所以测试要盯住
**行为**：换后端时核验能力跟着走、未知后端明确报「扫不了」、缺中文全文
检索的能力声明会显式报出来。
"""

from __future__ import annotations

import pytest

from thinkback.cli import verify_erase
from thinkback.domain.proof import ScanOutcome
from thinkback.domain.vector_store_admin import (
    VectorStoreAdmin,
    VectorStoreCapabilities,
)
from thinkback.memory.backends.mem0_scope import mem0_session_scope


class _FakeAdmin:
    """按 ``VectorStoreAdmin`` 端口形状的假实现。"""

    def __init__(self, present: set[str] | None = None, *, fail: bool = False) -> None:
        self._present = present or set()
        self._fail = fail
        self.seen_ids: list[str] = []

    @property
    def provider(self) -> str:
        return "fake"

    @property
    def capabilities(self) -> VectorStoreCapabilities:
        return VectorStoreCapabilities(
            full_text_search=True, chinese_full_text_search=True, hybrid_search=True
        )

    def ensure_collection(self, *, dim: int, analyzer: str) -> None:
        return None

    def health(self) -> dict[str, str]:
        return {"status": "ready", "detail": "ok"}

    def begin_mirror(self, *, source: str, target: str) -> None:
        return None

    def finish_mirror(self, *, target: str) -> None:
        return None

    def present_ids(self, *, memory_ids: list[str]) -> set[str]:
        if self._fail:
            raise RuntimeError("vector store unreachable")
        self.seen_ids = list(memory_ids)
        return {m for m in memory_ids if m in self._present}


class TestVectorStoreAdminPort:
    def test_the_fake_implementation_satisfies_the_port(self) -> None:
        assert isinstance(_FakeAdmin(), VectorStoreAdmin)

    def test_capability_degradation_reasons_name_the_missing_pieces(self) -> None:
        reasons = VectorStoreCapabilities().degradation_reasons()
        assert "vector_store_no_full_text_search" in reasons
        assert "vector_store_no_hybrid_search" in reasons
        # 没有全文检索时，中文那项是它的推论 —— 不重复报。
        assert "vector_store_no_chinese_full_text_search" not in reasons

    def test_a_backend_with_full_text_but_no_chinese_says_only_the_chinese_one(self) -> None:
        caps = VectorStoreCapabilities(
            full_text_search=True, chinese_full_text_search=False, hybrid_search=True
        )
        reasons = caps.degradation_reasons()
        assert reasons == ["vector_store_no_chinese_full_text_search"]

    def test_milvus_declares_chinese_full_text_when_the_analyzer_supports_it(self) -> None:
        from thinkback.infra.milvus_admin import MilvusVectorStoreAdmin

        admin = MilvusVectorStoreAdmin(
            url="http://milvus.test", database="default", collection="c", analyzer="chinese"
        )
        caps = admin.capabilities
        assert caps.full_text_search is True
        assert caps.chinese_full_text_search is True
        assert caps.hybrid_search is True
        assert caps.degradation_reasons() == []

    def test_milvus_does_not_claim_chinese_full_text_for_an_english_analyzer(self) -> None:
        """**能力声明跟着实际配置走**：分析器不是中文/standard 时不声明。

        多声明一项 = 「以为有中文全文检索」= ADR-0004 的历史教训重演。
        """

        from thinkback.infra.milvus_admin import MilvusVectorStoreAdmin

        admin = MilvusVectorStoreAdmin(
            url="http://milvus.test", database="default", collection="c", analyzer="english"
        )
        assert admin.capabilities.chinese_full_text_search is False
        assert "vector_store_no_chinese_full_text_search" in (
            admin.capabilities.degradation_reasons()
        )

    def test_the_milvus_admin_reports_the_provider_name(self) -> None:
        from thinkback.infra.milvus_admin import MilvusVectorStoreAdmin

        admin = MilvusVectorStoreAdmin(url="http://milvus.test", database="default", collection="c")
        assert admin.provider == "milvus"


class TestVerifierBackendDispatch:
    def test_an_unknown_backend_returns_no_admin(self) -> None:
        """未知后端 ⇒ 不构造端口（而不是悄悄用默认后端扫另一个库）。"""

        admin = verify_erase.build_vector_store_admin(provider="qdrant", url="http://qdrant.test")
        assert admin is None

    def test_no_address_means_no_admin(self) -> None:
        assert verify_erase.build_vector_store_admin(provider="milvus", url="") is None

    def test_milvus_backend_builds_the_milvus_admin(self) -> None:
        from thinkback.infra.milvus_admin import MilvusVectorStoreAdmin

        admin = verify_erase.build_vector_store_admin(
            provider="milvus",
            url="http://milvus.test",
            token="tok",
            database="db",
            collection="coll",
        )
        assert isinstance(admin, MilvusVectorStoreAdmin)
        assert admin.collection == "coll"
        assert admin.database == "db"

    def test_the_empty_provider_defaults_to_milvus(self) -> None:
        from thinkback.infra.milvus_admin import MilvusVectorStoreAdmin

        admin = verify_erase.build_vector_store_admin(provider="", url="http://milvus.test")
        assert isinstance(admin, MilvusVectorStoreAdmin)


class TestVectorStoreScanOutcomes:
    def _proof(self) -> dict[str, object]:
        return {
            "user_id": "u1",
            "namespace": "ns",
            "memory_ids": ["m1", "m2"],
            "engine_id": "mem0",
            "scans": [],
        }

    def test_no_admin_means_not_scannable_not_not_found(self) -> None:
        """**扫不了 ≠ 干净**：没有端口时报「扫不了」，绝报「查了没有」。"""

        report = verify_erase.build_verification_report(
            self._proof(),
            repository=None,
            history_db=None,
            vector_store_admin=None,
            vector_store_provider="qdrant",
        )
        vector = next(s for s in report["scans"] if s["location"] == "vector_store")
        assert vector["outcome"] == ScanOutcome.NOT_SCANNABLE.value
        assert report["verified"] is False

    def test_residual_rows_are_reported_as_found(self) -> None:
        report = verify_erase.build_verification_report(
            self._proof(),
            repository=None,
            history_db=None,
            vector_store_admin=_FakeAdmin(present={"m2"}),
            vector_store_provider="fake",
        )
        vector = next(s for s in report["scans"] if s["location"] == "vector_store")
        assert vector["outcome"] == ScanOutcome.FOUND.value
        assert vector["residual_count"] == 1

    def test_a_clean_scan_is_not_found(self) -> None:
        report = verify_erase.build_verification_report(
            self._proof(),
            repository=None,
            history_db=None,
            vector_store_admin=_FakeAdmin(present=set()),
            vector_store_provider="fake",
        )
        vector = next(s for s in report["scans"] if s["location"] == "vector_store")
        assert vector["outcome"] == ScanOutcome.NOT_FOUND.value

    def test_an_unreachable_backend_is_not_scannable(self) -> None:
        """端口抛异常 ⇒ 扫不了（不是「查了没有」）。"""

        report = verify_erase.build_verification_report(
            self._proof(),
            repository=None,
            history_db=None,
            vector_store_admin=_FakeAdmin(fail=True),
            vector_store_provider="fake",
        )
        vector = next(s for s in report["scans"] if s["location"] == "vector_store")
        assert vector["outcome"] == ScanOutcome.NOT_SCANNABLE.value

    def test_the_scan_goes_through_the_port_not_a_direct_client(self) -> None:
        """扫描必须走端口 —— 端口才知道「怎么查这个后端」。"""

        admin = _FakeAdmin(present=set())
        verify_erase.build_verification_report(
            self._proof(),
            repository=None,
            history_db=None,
            vector_store_admin=admin,
            vector_store_provider="fake",
        )
        assert admin.seen_ids == ["m1", "m2"]

    def test_the_verifier_does_not_import_pymilvus_at_module_level(self) -> None:
        """核验器模块本身**不 import pymilvus** —— 依赖缺失时它仍能跑其它检查。

        用 AST 找真实的 import 语句，**不按字符串搜** —— 字符串搜会把
        docstring 里「不再写死 ``from pymilvus import …``」这句**解释**本身
        判成违规（本条初稿就栽在这上面）。
        """

        import ast
from pathlib import Path

        assert verify_erase.__file__
        tree = ast.parse(Path(verify_erase.__file__).read_text(encoding="utf-8"))
        offenders: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("pymilvus"):
                offenders.append(f"from {node.module} import ...")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("pymilvus"):
                        offenders.append(f"import {alias.name}")
        assert not offenders, f"核验器里不应出现 pymilvus 的 import：{offenders}"


class TestMem0ScopeSingleDefinition:
    def test_the_scanner_and_the_backend_use_the_same_function(self) -> None:
        """**同一份定义**，不是两份「复刻」。"""

        from thinkback.memory.backends.mem0_library import Mem0LibraryMemoryBackend
        from thinkback.memory.erase_scanner import mem0_session_scope as scanner_scope

        assert scanner_scope is mem0_session_scope
        assert Mem0LibraryMemoryBackend._mem0_session_scope("u-1", "ns") == mem0_session_scope(
            "u-1", "ns"
        )

    def test_the_scope_key_escapes_special_characters(self) -> None:
        assert mem0_session_scope("a&b=c%d", "ns") == "agent_id=ns&user_id=a%26b%3Dc%25d"


class TestMem0ProviderIsNotHardcoded:
    def test_the_provider_comes_from_the_caller_not_a_literal(self) -> None:
        """``build_mem0_library_config`` 的 provider 是参数（默认 milvus）。"""

        from thinkback.memory.backends.mem0_library import build_mem0_library_config

        config = build_mem0_library_config(
            llm_api_key="k",
            llm_base_url="",
            embedding_api_key="k",
            embedding_base_url="",
            milvus_url="http://milvus.test",
            milvus_token="",
            milvus_database="default",
            collection_name="c",
            llm_model="m",
            embedding_model="e",
            history_db_path="/tmp/history.db",
            embedding_model_dims=1024,
            vector_store_provider="milvus",
        )
        assert config["vector_store"]["provider"] == "milvus"

    def test_the_default_provider_is_still_milvus(self) -> None:
        """默认行为零变化 —— 默认后端仍是 Milvus。"""

        from thinkback.memory.backends.mem0_library import build_mem0_library_config

        config = build_mem0_library_config(
            llm_api_key="k",
            llm_base_url="",
            embedding_api_key="k",
            embedding_base_url="",
            milvus_url="http://milvus.test",
            milvus_token="",
            milvus_database="default",
            collection_name="c",
            llm_model="m",
            embedding_model="e",
            history_db_path="/tmp/history.db",
            embedding_model_dims=1024,
        )
        assert config["vector_store"]["provider"] == "milvus"


@pytest.mark.parametrize("provider", ["", "milvus", "MILVUS"])
def test_the_milvus_backend_is_reachable_under_any_spelling(provider: str) -> None:
    admin = verify_erase.build_vector_store_admin(provider=provider, url="http://milvus.test")
    assert admin is not None
