"""Milvus 的 ``VectorStoreAdmin`` 实现（B4，ADR-0019 §1 的落地）。

**默认后端，行为零变化**：这个类把已有的 Milvus 运维函数包成端口形状，
不改集合 schema、不改检索路径、不改镜像语义。它存在的意义是
**让「向量库」这件事有了一个可替换的边界**（核验器、镜像、就绪探针都走
端口），而不是让 Milvus 变成 Thinkback 的内部实现细节。

**能力声明**（ADR-0019 §2 / A5）：

- ``full_text_search=True``：Milvus 服务端有 BM25（``Function`` 方案）。
- ``chinese_full_text_search=True``：集合用 **ICU 分析器**（``chinese`` /
  ``standard``），中文能分词 —— 这是与 pgvector 的关键差别（后者 mem0 硬编码
  ``to_tsvector('simple')``，中文子串查询恒 0 命中）。
- ``hybrid_search=True``：语义 + BM25 双路可融合。

**声明是跟着实际配置走的**：集合的分析器不是 ``chinese``/``standard`` 时
（例如历史集合是 ``english``），中文全文检索**不声明** —— 宁可少声明，
不可多声明（ADR-0016 的诚实降级纪律）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from loguru import logger

from thinkback.domain.vector_store_admin import VectorStoreCapabilities
from thinkback.infra.milvus_collection import (
    DEFAULT_ANALYZER_TYPE,
    connect,
    copy_rows,
    ensure_collection,
)
from thinkback.infra.milvus_collection import (
    present_ids as milvus_present_ids,
)

#: 声明「中文全文检索可用」的分析器取值。
_CHINESE_CAPABLE_ANALYZERS = frozenset({"chinese", "standard"})


@dataclass
class MilvusVectorStoreAdmin:
    """Milvus → ``VectorStoreAdmin`` 端口。"""

    url: str
    database: str
    collection: str
    token: str = ""
    #: 镜像位（回滚窗口的次集合）；空 = 不启用镜像。
    mirror_collection: str = ""
    #: 集合当前的分析器（决定中文全文检索能不能声明）。
    analyzer: str = DEFAULT_ANALYZER_TYPE

    @property
    def provider(self) -> str:
        return "milvus"

    @property
    def capabilities(self) -> VectorStoreCapabilities:
        chinese = self.analyzer in _CHINESE_CAPABLE_ANALYZERS
        return VectorStoreCapabilities(
            full_text_search=True,
            chinese_full_text_search=chinese,
            hybrid_search=True,
        )

    def _client(self) -> Any:
        return connect(url=self.url, database=self.database, token=self.token or None)

    def ensure_collection(self, *, dim: int, analyzer: str) -> None:
        """确保集合存在且 schema 达标。

        分析器与既有集合不一致时**不改**（Milvus 不允许原地改分析器），
        由 ``ensure_collection`` 返回的 ``drifted`` 状态交给调用方告警 ——
        「静默改 schema」与「静默不建集合」都是不可接受的。
        """

        state = ensure_collection(
            milvus_url=self.url,
            milvus_database=self.database,
            collection_name=self.collection,
            dim=dim,
            analyzer_type=analyzer,
            milvus_token=self.token or None,
        )
        if state.state == "drifted":
            logger.bind(
                collection=self.collection,
                analyzer=state.analyzer,
                expected=analyzer,
                detail=state.detail,
            ).warning("vector store collection schema drifted; migration required")
        elif state.state == "failed":
            logger.bind(collection=self.collection, detail=state.detail).warning(
                "vector store collection ensure failed"
            )

    def health(self) -> dict[str, str]:
        """就绪探针：连不上时在返回值里说明（不抛异常）。"""

        try:
            client = self._client()
            client.list_collections()
        except Exception as exc:  # noqa: BLE001 - 探针不抛
            return {"status": "not_ready", "detail": f"{type(exc).__name__}: {exc}"}
        return {"status": "ready", "detail": "ok"}

    def begin_mirror(self, *, source: str, target: str) -> None:
        """开始镜像：把源集合的行复制进目标集合（双写窗口的起点）。"""

        client = self._client()
        copied, total = copy_rows(client=client, source=source, target=target)
        logger.bind(source=source, target=target, copied=copied, total=total).info(
            "vector store mirror copy finished"
        )

    def finish_mirror(self, *, target: str) -> None:
        """结束镜像：目标集合已承接写入，源集合保留作回滚。"""

        logger.bind(target=target, mirror_collection=self.mirror_collection).info(
            "vector store mirror finished; source collection kept for rollback"
        )

    def present_ids(self, *, memory_ids: list[str]) -> set[str]:
        """集合里还在的记忆 ID（核验器用它判断残留）。"""

        client = self._client()
        return milvus_present_ids(client=client, collection=self.collection, memory_ids=memory_ids)


__all__ = ["MilvusVectorStoreAdmin"]
