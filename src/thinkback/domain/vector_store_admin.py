"""向量库的**运维动作**端口（B4，ADR-0019 §1 的落地）。

**这个端口管什么、不管什么**

管：建集合 / 集合一致性检查 / 镜像迁移的起止 / 就绪探针 / 按 ID 查存在性
（核验器要用）。

不管：**检索**。检索是引擎的事（ADR-0016 的能力位就是这么分的 ——
``SCORE_BREAKDOWN`` 之类都归引擎）。Thinkback 不在向量库上做检索适配器，
那会与引擎的能力声明打架。

**为什么现在做这个端口**（B4 的动机）

B3 之后两个引擎的治理强度对齐了，但**独立核验能力**还绑在 mem0 上：

- ``cli/verify_erase.py`` 直接 ``from pymilvus import MilvusClient`` ——
  换引擎后向量库那一项永远 ``not_scannable``，而核验器**还活着**。
- ``memory/erase_scanner.py`` 复刻了 mem0 的 ``session_scope`` 拼法 ——
  那是 mem0 的内部形状，住在通用扫描器里。

「治理可被第三方独立核验」是 Thinkback 唯一的差异化（ADR-0036 记录的叙事
漏洞：记忆擦除可被独立核验，**治理记录却可被改库重算**）。核验能力随引擎
一起消失，打的正是这一条。

**为什么不换默认后端**：本条只落**端口边界**。默认仍是 Milvus、行为零变化。
换后端是 ADR-0019 §6 的「一次迁移」，不是改配置（既有实测评估
``docs/research/postgres-only-vector-evaluation.md`` 的结论：现在不是切换时机）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable


@dataclass(frozen=True)
class VectorStoreCapabilities:
    """向量库后端的**能力声明**（ADR-0019 §2 的「能力声明如实」）。

    每一项都是**可核验的事实**，不是配置意图：

    - ``full_text_search``：**服务端**全文检索（BM25 / 关键词路）可用。
    - ``chinese_full_text_search``：上面那件事**对中文也可用**。
    - ``hybrid_search``：语义 + 全文两路可融合。

    **为什么「中文全文检索」要单列**：ADR-0004 记的历史教训 ——
    mem0 的 BM25 在中文查询上关键词分为零（它硬编码 ``to_tsvector('simple')``）。
    「有全文检索」与「中文能用全文检索」是两件事，把它们混成一项会让
    「部署了 pgvector 才发现中文召回退化成纯语义」这类问题在上线后才发现。

    按 ADR-0019 §3：选 pgvector 时 BM25 不存在 ⇒ ``full_text_search=False``
    ⇒ **启动期打日志 + 健康检查详情标注「无 BM25 分路」**。
    """

    full_text_search: bool = False
    chinese_full_text_search: bool = False
    hybrid_search: bool = False

    def degradation_reasons(self) -> list[str]:
        """缺能力时的降级说明（写进日志与健康检查详情）。

        **不重复报**：没有全文检索时，「中文全文检索不可用」是它的**推论**
        而不是第二件缺的东西 —— 报两条会让运维以为要分别补两项。
        """

        reasons: list[str] = []
        if not self.full_text_search:
            reasons.append("vector_store_no_full_text_search")
        elif not self.chinese_full_text_search:
            reasons.append("vector_store_no_chinese_full_text_search")
        if not self.hybrid_search:
            reasons.append("vector_store_no_hybrid_search")
        return reasons


@runtime_checkable
class VectorStoreAdmin(Protocol):
    """向量库的运维动作。

    检索**不走这里** —— 那是引擎的事（ADR-0016）。
    """

    @property
    def provider(self) -> str:
        """后端标识（``"milvus"`` / …），用于日志与报告。"""

        raise NotImplementedError

    @property
    def capabilities(self) -> VectorStoreCapabilities:
        """能力声明（ADR-0019 §2）。"""

        raise NotImplementedError

    def ensure_collection(self, *, dim: int, analyzer: str) -> None:
        """确保目标集合存在且 schema 达标（ADR-0007：集合 schema 归 Thinkback 所有）。"""

        raise NotImplementedError

    def health(self) -> dict[str, str]:
        """就绪探针（不抛异常；不可达时在返回值里说明）。"""

        raise NotImplementedError

    def begin_mirror(self, *, source: str, target: str) -> None:
        """开始镜像写入（双写窗口的起点）。"""

        raise NotImplementedError

    def finish_mirror(self, *, target: str) -> None:
        """结束镜像写入（双写窗口的终点）。"""

        raise NotImplementedError

    def present_ids(self, *, memory_ids: list[str]) -> set[str]:
        """按 ID 查存在性 —— **独立核验器**用它判断「向量库里还有没有残留」。

        返回**实际存在**的 ID 集合（不存在的不返回）。不可达时抛异常：
        「查不了」与「查了没有」必须能区分（ADR-0024）。
        """

        raise NotImplementedError


def missing_capability_reasons(capabilities: VectorStoreCapabilities) -> list[str]:
    """能力缺口的降级说明（与 ``VectorStoreCapabilities.degradation_reasons`` 同义）。"""

    return capabilities.degradation_reasons()


__all__ = [
    "VectorStoreAdmin",
    "VectorStoreCapabilities",
    "missing_capability_reasons",
]
