# 向量库运维端口与独立核验器的后端分派（ADR-0019 §1 落地）

**Status:** accepted
**验收测试:** `tests/unit/test_vector_store_admin.py`; `tests/unit/test_verify_erase_cli.py`; `tests/unit/test_erase_scanner_contract.py`

本条落地执行规格 §2.1 的 A3 / A4 / A5：**只落端口边界，不换默认后端**。
默认仍是 Milvus，行为零变化。

## 背景

B3 之后两个引擎的**治理强度**对齐了，但**独立核验能力**还绑在 mem0 上：

| 耦合点 | 位置 | 后果 |
| --- | --- | --- |
| 核验器写死 Milvus SDK | `cli/verify_erase.py` 里 `from pymilvus import MilvusClient` | 换引擎/换后端后向量库那一项永远 `not_scannable` —— 而核验器**还活着**，它报的是「扫不了」 |
| 通用扫描器复刻 mem0 形状 | `memory/erase_scanner.py::mem0_session_scope` | mem0 的内部 scope 拼法住在**通用**模块里 |
| provider 硬编码 | `mem0_library.py` 的 `"provider": "milvus"` | 换后端要改多处，漏一处就指向不同的库 |

这三处共同打的是 Thinkback 唯一的差异化：**「治理可被第三方独立核验」**
（ADR-0036 记的叙事漏洞：记忆擦除可被独立核验，治理记录却可被改库重算）。
核验能力随引擎一起消失，这条差异化就没了。

## 决定

### 1. 落 `VectorStoreAdmin` 端口

`domain/vector_store_admin.py`：

```python
class VectorStoreAdmin(Protocol):
    provider: str
    capabilities: VectorStoreCapabilities

    def ensure_collection(self, *, dim: int, analyzer: str) -> None: ...
    def health(self) -> dict[str, str]: ...
    def begin_mirror(self, *, source: str, target: str) -> None: ...
    def finish_mirror(self, *, target: str) -> None: ...
    def present_ids(self, *, memory_ids: list[str]) -> set[str]: ...
```

**检索不走这里** —— 那是引擎的事（ADR-0016 的能力位就是这么分的）。
这个端口只管**运维动作**：建集合 / 集合体检 / 镜像窗口 / 就绪探针 /
按 ID 查存在性（核验器用最后这个）。

### 2. 「中文全文检索必须可用」是**能力声明**（A5）

`VectorStoreCapabilities` 有三项：`full_text_search` /
`chinese_full_text_search` / `hybrid_search`。

**为什么中文要单列**：ADR-0004 记的历史教训 —— mem0 的 BM25 在中文查询上
关键词分为零（硬编码 `to_tsvector('simple')`）。「有全文检索」与「中文能用
全文检索」是**两件事**，混成一项会让「部署了 pgvector 才发现中文召回退化成
纯语义」这类问题**在上线后**才发现。ADR-0019 §3 要求「部署期就能看出」，
能力声明就是那个部署期的抓手。

**声明跟着实际配置走**：Milvus 的实现按集合的分析器声明 ——
`chinese` / `standard` 才声明中文全文检索可用（`english` 不声明）。
**宁可少声明，不可多声明**（ADR-0016 的诚实降级纪律）。

**降级说明不重复报**：没有全文检索时，「中文全文检索不可用」是它的**推论**，
报两条会让运维以为要分别补两项。

### 3. 核验器按后端分派（A4）

`cli/verify_erase.py`：

- 新增 `build_vector_store_admin(provider=…, url=…, …)` —— 按后端构造端口；
  **未知后端返回 `None`**（调用方据此报 `not_scannable`，而不是悄悄用默认
  后端去扫一个不同的库 —— 那会得到「查了没有」这种**看起来像干净**的假象）。
- `_scan_vector_store` 改成只走端口，**不再 import pymilvus**。
  三种「扫不了」都报 `not_scannable`，绝不报 `not_found`：端口不存在、
  端口抛异常、依赖缺失。
- CLI 参数后端无关：`--vector-store-provider` / `--vector-store-url`
  （`--milvus-url` 保留为兼容名）。`build_verification_report` 保留
  `milvus_url=` 等旧参数作为**兼容入口**（旧调用方在用），但它们只用于
  **构造端口**，扫描本身一律走端口。

### 4. mem0 的 scope 拼法收成**一份定义**

新建 `memory/backends/mem0_scope.py`（**零依赖纯函数**），
`Mem0LibraryMemoryBackend._mem0_session_scope` 与
`memory/erase_scanner.py` 都从它取。

此前两处各写一份「复刻」。改一处忘一处 ⇒ 独立核验扫不到残留、而服务那边
真的删了（或反过来）—— 那种不一致会让**核验结论随实现漂移**，正是
ADR-0024 要防的事。

**为什么不放进 mem0 包**：独立核验器的设计前提是「不启动服务进程、不信任
服务生成的结论」。抽成零依赖纯函数，服务侧与核验器都从它取，谁都不拖谁。

### 5. provider 名从端口来

`build_mem0_library_config` 的 `vector_store_provider` 是**参数**
（默认 `"milvus"`，行为零变化），`registry.py` 从 `MilvusVectorStoreAdmin`
取 `provider` 传给它。

**硬编码散在两处时的后果**：改后端漏一处 ⇒ mem0 用默认后端、运维端口用
另一个后端 ⇒ 两边指向不同的库，而两边都「看起来正常」。

## 代价

- **多了一层间接**：核验器从「直接用 Milvus SDK」变成「构造端口 → 调端口」。
  代价是换后端时核验能力跟着走，收益是核验器不再随引擎一起失效。
- **端口实现目前只有 Milvus**：这是**刻意的**（A3 说「默认仍是 Milvus、
  行为零变化」）。加第二个后端时，端口的形状是否够用会被真实用例检验 ——
  在此之前不猜。
- **`ensure_collection` / 镜像那部分暂未接进服务启动路径**：端口先立起来，
  接进 `lifespan` 是独立的一步（避免一次改动同时动「边界」与「启动序列」）。
- **兼容参数留了两个入口**：`milvus_url=`（旧 API）与
  `vector_store_admin=`（新）。过渡期内两者并存 —— 旧调用方不改也能跑，
  新调用方走端口。

## 验收测试

- 端口形状：假实现满足 `VectorStoreAdmin`；能力声明的降级说明**不重复报**。
  → `tests/unit/test_vector_store_admin.py`
- Milvus 实现：分析器为 `chinese`/`standard` 时声明中文全文检索；
  为 `english` 时**不**声明（多声明 = ADR-0004 的教训重演）。
  → 同上
- 核验器分派：未知后端 ⇒ 无端口 ⇒ `not_scannable`；有残留 ⇒ `found`；
  干净 ⇒ `not_found`；端口抛异常 ⇒ `not_scannable`；扫描确实走端口。
  → 同上
- 核验器模块**不 import pymilvus**（依赖缺失时它仍能跑其它检查）。
  → 同上
- mem0 scope：**同一份定义**（扫描器与后端是同一个函数对象），转义口径不变。
  → 同上 + `tests/unit/test_erase_scanner_contract.py`
- mem0 provider 是参数、默认仍是 `milvus`（行为零变化）。
  → `tests/unit/test_vector_store_admin.py`
- 既有核验器 CLI 用例（`milvus_url=` 兼容入口）全绿。
  → `tests/unit/test_verify_erase_cli.py`

## 与其它 ADR 的关系

- **ADR-0019**（向量库分档与 `VectorStoreAdmin`）：本条把 §1 定的端口**落地**，
  并把 §3 的「部署期可见」要求落成能力声明。ADR-0019 的状态从
  `partially implemented` 往前进了一步（端口已立、默认后端未换）。
- **ADR-0024**（独立核验）：本条保住「换引擎后核验能力不消失」这一条。
- **ADR-0016**（引擎中立端口）：同一个思路 —— 能力边界抽成端口，声明如实。
- **ADR-0036**（审计哈希链）：治理可核验的差异化在审计侧；本条是擦除侧的
  对称动作（**核验器跟着后端走**）。
- **不改变**：默认后端仍是 Milvus；不迁 pgvector；不引入 ParadeDB
  （AGPL-3.0）；不改中文检索路径（沿用既有实测评估
  `docs/research/postgres-only-vector-evaluation.md` 的结论：现在不是切换时机）。
