# 向量库可插拔：Thinkback 不绑定 Milvus

**Status:** partially implemented
**验收测试:** `tests/unit/test_engine_capabilities.py`; `tests/unit/test_language_capability_matrix.py`; `tests/unit/test_milvus_collection.py`
**缺口:** 引擎中立端口与能力声明已落地；mem0 向量库配置仍固定 Milvus，Qdrant/pgvector/Weaviate 适配与跨后端评测未落地。

Thinkback 不强制依赖 Milvus。向量存储是可插拔的后端，至少支持 **Milvus / Qdrant / pgvector / Weaviate** 这四个主流高质量实现，并保留「自己声明不支持某个向量库」的能力。

## 背景

现状是 Milvus 单绑定，且**绑定点比表面看起来深**：

| 层 | 耦合 | 位置 |
| --- | --- | --- |
| 引擎配置 | `vector_store.provider` 硬编码 `"milvus"` | `memory/backends/mem0_library.py:112` |
| 集合 schema | 字段名与 mem0 2.2.1 对齐（`id` / `vector` / `metadata` / `text` / `sparse`） | `infra/milvus_collection.py:158` `build_schema` |
| **BM25** | 用 Milvus 的 **BM25 Function**（`text` → `sparse` 稀疏向量） | 同上 `:181-188` |
| **分词器** | `analyzer_params={"type": analyzer_type}`，默认 `"chinese"` | 同上 `:172` |
| 镜像集合 | `MilvusMirror` 双写双读（迁移窗口） | `infra/milvus_collection.py:139` |
| 就绪探针 | `readiness.py` 直接调 Milvus 客户端 | `infra/readiness.py` |
| 运维脚本 | `infra/milvus.py` 启动期建库 | `infra/milvus.py` |

**好消息**：`domain/` 层对 Milvus **零依赖**（`grep -rn milvus src/thinkback/domain/` 无命中）——分层是对的，耦合全在 `infra/` 与 `memory/backends/`。

**关键约束（实测）**：mem0 的 BM25 只在 **Milvus / Qdrant / Weaviate** 三个后端实现（`mem0/vector_stores/{milvus,qdrant,weaviate}.py` 命中 `bm25|sparse`；pgvector / elasticsearch / chroma 为 0）。且实现方式不同：

- **Milvus**：服务端 BM25 Function（schema 内建稀疏向量 + analyzer）
- **Qdrant**：客户端 fastembed 稀疏编码器（`SparseTextEmbedding(model_name="Qdrant/bm25")`，本地算）
- **Weaviate**：仅 1 处命中（支持最弱）

这意味着**换向量库不只是换驱动，而是换 BM25 的实现位置**——直接影响 ADR-0018 的分词器绑定。

## 决定

### 1. 抽象落在「向量存储」层，不落在「引擎」层

**关键判断**：向量库不是 Thinkback 的直接依赖，而是**引擎的依赖**。Thinkback 通过引擎（mem0 / Hindsight / …）间接使用向量库。

因此抽象层次是：

```
Thinkback
  └── MemoryEngine（ADR-0016 的端口）
        └── 向量存储（引擎内部的实现细节）
```

**不在 Thinkback 里做向量库适配器**——那会与引擎的能力声明打架（ADR-0016 已有 `SCORE_BREAKDOWN` 这类能力位，说明「检索是引擎的事」）。

**例外**：`infra/` 里的**运维动作**（建集合 / 建库 / 镜像迁移 / 就绪探针）直接碰向量库，这些必须抽出来。抽象为 `VectorStoreAdmin` 端口：

```python
class VectorStoreAdmin(Protocol):
    """向量库的运维动作（建集合、镜像迁移、就绪探针）。

    检索本身**不走这里** —— 那是引擎的事（ADR-0016）。
    """

    def ensure_collection(self, *, dim: int, analyzer: str) -> None: ...
    def health(self) -> dict[str, str]: ...
    def begin_mirror(self, *, source: str, target: str) -> None: ...
    def finish_mirror(self, *, target: str) -> None: ...
```

### 2. 支持的向量库与分档

| 向量库 | 检索 | BM25 | 分词器 | 分档 |
| --- | --- | --- | --- | --- |
| **Milvus** | ✅ | ✅ 服务端 Function | ✅ ICU（chinese/japanese/standard） | **默认** |
| **Qdrant** | ✅ | ✅ 客户端 fastembed | ✅ fastembed 分词 | **一等支持** |
| **pgvector** | ✅ | ❌（mem0 未实现） | ❌ | **部分支持**：纯向量检索，BM25 降级为语义单路 |
| **Weaviate** | ✅ | ⚠️ 支持最弱 | ⚠️ | **部分支持** |

**分档的含义**：不是「都能用」，而是**能力声明如实**。这直接接上 ADR-0016 的能力位——引擎的 `SCORE_BREAKDOWN` 能力要区分「有 BM25 分解」与「只有语义分」。ADR-0003 定了「引擎分数只在同一次查询内可比」，在只有语义分时更成立。

### 3. BM25 缺失时的降级是「声明」，不是「静默」

选 pgvector 时 BM25 不存在。此时：

- 引擎的 `SCORE_BREAKDOWN` 能力**不含** bm25 分量；
- RecallHit 的 `breakdown` 只含语义分；
- **部署期**（不是运行时）必须能看出「这个后端没有 BM25」——检索质量的差异必须在配置阶段可见，否则会变成「上线后才发现中文召回退化成纯语义」（这正是 ADR-0004 记的历史教训：mem0 的 BM25 只对英文命中，中文查询关键词分为零）。

**这一条是硬要求**：配置 pgvector 时启动期打日志 + 健康检查详情里标注「无 BM25 分路」。

### 4. 集合 schema 归 Thinkback 所有，但只声明「必需字段」

ADR-0007 定了「Thinkback owns collection schema」。这条**保留**，但 schema 的表达方式改为**按后端能力裁剪**：

| 字段 | Milvus | Qdrant | pgvector |
| --- | --- | --- | --- |
| `id` | ✅ 主键 | ✅ | ✅ |
| `vector` | ✅ 稠密 | ✅ | ✅ |
| `metadata` | ✅ JSON | ✅ payload | ✅ jsonb |
| `text` | ✅（BM25 输入） | ✅（稀疏编码输入） | ⚠️ 存了但无 BM25 |
| `sparse` | ✅（Function 生成） | ✅（客户端生成） | ❌ |

**`text` 字段始终存**（即使 pgvector 不用 BM25）——因为它还服务于**可读性**（排查时能直接看到原文）与**未来的混合检索**。

### 5. 镜像迁移机制泛化，不绑 Milvus

`MilvusMirror` 的语义（双写双读、命中不足回落旧集合、回滚只需改配置）是**通用的迁移窗口机制**，不是 Milvus 特有的。抽象为 `VectorStoreAdmin.begin_mirror/finish_mirror`（见 §1），每个后端自己实现。

**镜像集合的名字**从 `memory_milvus_mirror_collection` 泛化为 `memory_vector_mirror_collection`，旧名保留为别名（`_ALIASES` 机制，见 `tests/unit/test_env_centralization_contract.py`）。

### 6. 换向量库是一次迁移，不是改配置

集合 schema 与 BM25 实现位置都变了，**换后端必须重建集合并回填**。迁移窗口机制（双写双读）覆盖这件事。

**不做数据搬迁工具**——理由：mem0 的 `get_all` 可以枚举现有记忆，配合回填脚本能覆盖；但工具本身是「一次性迁移」，不是产品能力，写成脚本而不是产品功能（脚本进 `tests/script/` 或 `script/`）。

## 代价

- **配置面变大**：`memory_vector_store_provider` + 各后端自己的配置（host/port/token/…）。当前 `Settings` 里的 `memory_milvus_*` 系列要泛化。**这是真实的运维成本**——「一个后端一套参数」没法完全消除，只能用「公共项 + 后端专属项」的结构（公共项：provider / collection / dim / analyzer；专属项：按 provider 分组的 dict）。
- **BM25 质量随后端变化**：Milvus 服务端 ICU 分词 vs Qdrant 客户端 fastembed 分词，**分词质量不同 → 召回质量不同**。同一份语料换后端可能召回不同结果。**必须补一条跨后端的召回一致性评测**（同一语料、同一 embedding、同一 top-k，比对命中集合的 Jaccard）——否则「换后端」变成「悄悄换了检索行为」。
- **pgvector 用户的召回会退化**：无 BM25 → 中文垂类召回退回纯语义（ADR-0004 的历史教训）。**这是分档的代价，必须在文档与配置注释里写明**，不能靠用户自己发现。
- **就绪探针要按后端分派**：`infra/readiness.py` 现在直接调 Milvus，要改成走 `VectorStoreAdmin.health()`。
- **`infra/milvus.py` 与 `infra/milvus_collection.py`（525 行）要拆分**：通用部分（`eval_settings` / `scope_ids` / `present_ids`）与 Milvus 专属部分（`build_schema` / `ensure_collection` / `MilvusMirror`）。

## 验证

- **契约测试**：每个支持的后端跑同一组用例（建集合 → 写 → 检索 → 点查 → 删 → 复核），断言行为一致。
- **跨后端召回一致性**：同一语料在 Milvus / Qdrant 上跑，比对 top-k 命中集合的 Jaccard，下限由评测确定（BM25 分词差异导致的差异应当有明确上限，不是 0）。
- **BM25 缺失的声明可见**：选 pgvector 时启动日志与健康检查详情必须出现「无 BM25 分路」。
- **迁移窗口**：双写期间新旧集合都能召回；回滚只需改配置且不丢数据。
