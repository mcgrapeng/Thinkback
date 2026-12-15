# MemOS Fork 审计：是否值得基于它二次开发

Date: 2026-12-14. 审计对象：**MemOS**（`MemTensor/MemOS`，commit `3a16e5fe`，`Release v2.0.36`，2026-11-09）。
审计问题：分享对话建议「Fork MemOS → 保留基础设施 → 只把记忆引擎换成 Hindsight」。本文件用一手源码检验这条路线的收益与代价。

**审计 checkout**：`/tmp/memos-audit/repo`（`gh repo clone MemTensor/MemOS repo -- --depth 1`）。

## 证据纪律

- **[SRC]** = 读到的源码事实（`文件:行号` + 片段）。
- **[DOC]** = README / 文档声明（未在代码中核实，或与代码不一致）。
- **[INF]** = 本审计的推断（不是源码或文档说的）。

核实不了的写「**未核**」。MemOS 仍在快速演进，引用时需复核行号。

---

## 0. 结论

**不建议 Fork MemOS。** 裁决是「**借鉴设计、不 Fork**」，且借鉴范围限于**一个概念**（记忆容器），不值得为它引入整套代码库。

三条决定性理由，按分量排序：

1. **它的记忆引擎不比 mem0 强**——MemOS 自报 LoCoMo **88.83** / LongMemEval **89.20**，mem0 自报 **92.5** / 94.4。「Fork 它再换掉引擎」等于「先继承一个更弱的引擎，再重写它」，不如直接重写 Thinkback 自己的 `MemoryBackend` 端口（见 `engine-port-redesign.md`）。
2. **删除失败静默**——`tree.py:410` 把 `delete_node` 的异常吞成 `logger.warning`，`MOS.delete()` 返回 `None` 无回执。这直接击穿 Thinkback 的四档擦除承诺，而擦除完整性是 Thinkback 的核心差异化。
3. **它没有 Thinkback 已经有的东西**——无幂等锚点、无策略版本、无类型注册表、无审计账本、无降级契约。Fork 是**净损失**这些能力。

它确实有两处比 Thinkback 强：**MemScheduler 的调度**（Redis Streams + consumer group + 优先级）和 **MemCube 的容器抽象**。但前者 Thinkback 可以直接用 Redis Streams 自己实现（不需要 MemOS 的代码），后者只是一个数据模型概念。

---

## 1. 技术栈真相

分享对话称 MemOS 是「Python 技术栈」，**不准确** **[SRC]**。

| 维度 | 事实 |
|---|---|
| 仓库主语言 | **TypeScript**（GitHub API 语言分布：TypeScript 9.7MB / Python 5.7MB） |
| 本地文件计数 | `ts` 769 / `py` 646 / `tsx` 84 **[SRC]**（`git ls-files`） |
| 记忆服务主体 | **Python**（`src/memos/`，646 个 .py） |
| `packages/` 是什么 | `adapter-base` / `memos-core` / `memos-schema` —— **TypeScript 适配层与 schema**，不是记忆服务 |

**[INF]** 对话的错误前提不影响结论，但说明它没读代码。真正的影响是：Fork MemOS 会让 Thinkback 同时背上 Python 记忆服务 + TypeScript 适配层 + `packages/memos-schema` 的 schema 定义三套东西，而 Thinkback 现有 API 契约（23 个端点 + gRPC + MCP）已经定型。

---

## 2. MemCube：唯一值得借鉴的概念，但实现很薄

### 2.1 它解决什么问题

**[SRC]** `src/memos/mem_cube/base.py:13-30`：

```text
class BaseMemCube(ABC):
    @abstractmethod
    def __init__(self, config: BaseMemCubeConfig):
        self.text_mem: BaseTextMemory
        self.act_mem: BaseActMemory
        self.para_mem: BaseParaMemory
        self.pref_mem: BaseTextMemory

    @abstractmethod
    def load(self, dir: str) -> None: ...
    @abstractmethod
    def dump(self, dir: str) -> None: ...
```

**关键事实：MemCube 不是数据模型，是一个「五种记忆对象的持有者」。** 四个槽位（text / act / para / pref）**在构造期硬编码**——加第六种记忆类型要改 `BaseMemCube.__init__`。

**[SRC]** `src/memos/mem_cube/general.py` 的 `load`/`dump` 是**目录级序列化**（`download_repo(cube_id, base_url)`，`general.py:166-183`），不是数据库模型。

### 2.2 与 Thinkback 现状对照

| 维度 | MemOS MemCube | Thinkback |
|---|---|---|
| 抽象 | 4 个硬编码槽位（text/act/para/pref） | `MemoryTypeRegistry` + `profiles/`，**加类型靠配置不改代码**（ADR-0012/0014） |
| 隔离维度 | `mem_cube_id` + `user_name` | `namespace` + `memory_scope_id` + `user_id` |
| 隔离强度 | `user_name` 节点级 filter（见 §4） | 同样 filter 级（`CONTEXT.md` 明确「namespace 不提供安全隔离」） |
| 持久化 | 目录 dump/load + 图/向量库 | PostgreSQL（索引/任务/L1/L2）+ Milvus（L3） |
| 类型策略 | 无（槽位固定，无 per-type TTL/抽取/访问） | **有**：per-type 准入、保留、TTL、抽取指令、冲突策略 |

**[INF]** Thinkback 在「类型系统」这一层**已经比 MemOS 强**。MemCube 的唯一增量是「记忆可以属于 Agent / 项目 / 组织，不只属于用户」这个**概念**——Thinkback 的 `namespace` 已经承载了这个语义（业务分组标签），只是没有把「归属主体类型」显式建模。

**借鉴建议**：如果要补 Thinkback 的容器缺口，加一个 `owner_type`（user/agent/project/org）+ `owner_id` 字段就够，**不需要 MemOS 的任何代码**。

---

## 3. MemScheduler：确实比 Thinkback 强，但不该靠 Fork 获得

### 3.1 它的实现

**[SRC]** `src/memos/mem_scheduler/` 结构：`base_scheduler.py` / `general_scheduler.py` / `optimized_scheduler.py`（390 行）/ `task_schedule_modules/`（含 `dispatcher.py`、`redis_queue.py`）/ `analyzer/` / `monitors/` / `orm_modules/`。

**[SRC]** `task_schedule_modules/dispatcher.py:440-498` 支持**任务优先级**：

```text
priority: TaskPriorityLevel | None = None,
...
# If priority is LEVEL_1, force synchronous execution regardless of thread pool availability
```

**[SRC]** `task_schedule_modules/redis_queue.py:691-887` 是**Redis Streams consumer group**，含 `xautoclaim`（认领僵死消息）与 consumer group 缺失时的重建重试。

### 3.2 与 Thinkback 现状对照

| 能力 | MemOS | Thinkback |
|---|---|---|
| 队列 | Redis Streams + consumer group | 进程内线程池（`memory/l3.py`，235 行） |
| 优先级 | 有（`TaskPriorityLevel`，LEVEL_1 强制同步） | 无 |
| 失败重试 | 有（`xautoclaim` 认领僵死） | 有（任务表 + 重试计数） |
| 死信队列 | **未核**（未找到 dlq/dead_letter 实现） | 有（`TB-1005` 死信/幂等键冲突） |
| 幂等 | **未核**（调度层未见幂等键） | **有**（`event_id` 全局唯一即幂等锚点，ADR-0008） |
| 跨副本 | Redis 天然跨副本 | **单副本是发布边界**（`infra/replica_guard.py` 五项前置） |
| 持久化 | Redis + `orm_modules/` | PostgreSQL 任务表 |

**[SRC]** Thinkback 自己的 `infra/replica_guard.py` docstring 已经列清了多副本的五项前置，其中「后台任务由进程内 executor 执行：副本挂掉后任务要等重启才被回收」正是 MemOS 用 Redis Streams 解决的那一项。

**[INF]** 这是 MemOS 对 Thinkback **最有价值的借鉴点**，但获取方式应该是「Thinkback 引入 Redis Streams 作为 L3 任务队列」，而不是 Fork MemOS。理由：
- Thinkback 已经有任务状态机（`memory/task_state.py`，39 行）+ PG 任务表 + 幂等锚点，缺的是**跨副本的队列**；
- MemOS 的调度代码与它的 `MemCube` / `MemReader` / 数据模型耦合，搬过来要拆；
- Thinkback 已有单副本的任务执行模型（`memory/l3.py` 的进程内线程池 + `infra/replica_guard.py` 的五项前置），缺的是**跨副本的队列**；

---

## 4. 隔离强度：与 Hindsight / mem0 同构

**[SRC]** 隔离是 `user_name` 节点级 filter，不是数据库级强制：

`src/memos/graph_dbs/neo4j.py:116-124`：
```text
Each tenant or logical scope uses a separate Neo4j database.
`db_name` is the specific tenant database.
...
All tenants share a single Neo4j database.
`user_name` is required to isolate each tenant's data at the node level.
```

`src/memos/graph_dbs/neo4j.py:412-429` `delete_node`：
```text
query = "MATCH (n:Memory {id: $id})"
if not self.config.use_multi_db and (self.config.user_name or user_name):
    query += " WHERE n.user_name = $user_name"
query += " DETACH DELETE n"
```

**[SRC]** MemOS 支持 5 种图数据库后端：`neo4j.py` / `neo4j_community.py` / `polardb.py` / `postgres.py` + `base.py`。这是它比 Thinkback 强的地方（Thinkback 只用 Milvus + PG），但对「治理控制平面」定位没有帮助。

**[SRC]** 有 cube 访问校验：`mem_os/core.py:1036-1062` `delete` 里调 `self._validate_cube_access(target_user_id, mem_cube_id)`。**这是应用层校验，不是存储层强制**——与 Hindsight、mem0 的处境相同。

**[SRC]** MCP 支持：`src/memos/api/mcp_serve.py:125-129` `MOSMCPServer`（基于 `fastmcp`）。

**[SRC]** API 只有两个 router：`admin_router.py` / `server_router.py`。

---

## 5. 记忆引擎质量：不如 mem0（决定性）

### 5.1 MemOS 自报数字低于 mem0

**[DOC]** MemOS `README.md:82-83`：

| Benchmark | MemOS 自报 | mem0 自报 |
|---|---|---|
| LoCoMo | **88.83** | **92.5** |
| LongMemEval | **89.20** | **94.4** |

（mem0 数字来自 `docs/research/2026-11-01-memory-oss-landscape.md` §1，来源 mem0 官方文档。）

**[DOC]** MemOS README:64：「MemOS also achieves **88.83 on LoCoMo** and **89.20 on LongMemEval**, and leads in **OmniMemEval**」；README:85：「Evaluated via OmniMemEval — https://github.com/MemTensor/OmniMemEval」。

**[INF]** 两者口径未必可比（数据集版本、评分方式、基座模型都可能不同），但至少**没有证据表明 MemOS 的引擎强于 mem0**，而「Fork MemOS 以获得更好的引擎」这个前提本身不成立——分享对话建议的路线是「换掉它的引擎」，也就是说**它的引擎本来就是要被丢掉的**。

### 5.2 它的记忆实现形态

**[SRC]** `src/memos/memories/` 下三类：
- `textual/` —— `general.py`（Qdrant + Ollama embedder）、`tree.py`（**Neo4j 图**）、`preference.py`、`naive.py`、`simple_tree.py`、`tree_text_memory/`（含 `organize/` 重组 + `retrieve/` 检索，17 个文件含 BM25、reranker、reasoner、internet retriever）
- `activation/` —— KV cache（`kv.py`、`vllmkv.py`）
- `parametric/` —— 参数记忆

**[SRC]** `textual/general.py:27-36` 构造期硬绑定三个外部依赖：
```text
self.extractor_llm = LLMFactory.from_config(config.extractor_llm)
self.vector_db: QdrantVecDB = VecDBFactory.from_config(config.vector_db)
self.embedder: OllamaEmbedder | ArkEmbedder = EmbedderFactory.from_config(config.embedder)
```

**[SRC]** `textual/tree.py:56` 硬绑定图数据库：
```text
self.graph_store: Neo4jGraphDB = GraphStoreFactory.from_config(config.graph_db)
```

**[INF]** 这意味着 Fork 后要走「保留基础设施、换掉引擎」的路线，必须同时替换 `textual/` 整棵树 + 适配 `BaseTextMemory` 接口，而 `MemCube.__init__` 的四个槽位、`MemReader` 的抽取链路、`mem_scheduler` 的任务类型都建立在这些实现之上。**换引擎的代价不是「加个 Adapter」，是拆掉 MemOS 的记忆层。**

### 5.3 抽取链路

**[SRC]** `textual/general.py:45-64` `extract`：一次 LLM 调用 + JSON 解析，`@retry(stop=stop_after_attempt(3), retry=retry_if_exception_type(json.JSONDecodeError))`——**只重试 JSON 解析失败**，其他异常直接上抛。

**[SRC]** `mem_reader/` 有 `simple_struct.py` / `multi_modal_struct.py`（多模态：图片/文档解析各需独立 LLM，见 `multi_modal_struct.py:683` 的 `version_llm`）。

---

## 6. 删除 / 擦除：Thinkback 的护城河在这里是硬缺口

### 6.1 删除失败静默（致命）

**[SRC]** `src/memos/memories/textual/tree.py:402-412`：

```text
def delete(self, memory_ids: str | list[str], user_name: str | None = None) -> None:
    """Hard delete: permanently remove nodes and their edges from the graph."""
    ...
    for mid in memory_ids:
        try:
            self.graph_store.delete_node(mid, user_name=user_name)
        except Exception as e:
            logger.warning(f"TreeTextMemory.delete_hard: failed to delete {mid}: {e}")
```

**每条 ID 独立 try/except，失败只 warning，函数正常返回。** 调用方无法知道哪些删成功了。

**[SRC]** 同样的模式在 `delete_by_memory_ids`（`tree.py:415-421`，`except Exception` + `logger.error` 后正常返回）。

**[SRC]** 上层 `MOS.delete`（`mem_os/core.py:1036-1062`）返回 `None`，无回执、无幂等、无删除后验证：
```text
self.mem_cubes[mem_cube_id].text_mem.delete(memory_id)
logger.info(f"MemCube {mem_cube_id} deleted memory {memory_id}")
```

**[INF]** 这与 Thinkback ADR-0001 的擦除承诺直接冲突：
- Thinkback 的四档声明（不可召回 / 逻辑删除 / 物理擦除 / 备份过期）要求**能证明**擦除完成；
- Thinkback 擦除路径有复核（`_present_backend_ids`，口径是「查不到就按还在」——谎报已擦除是合规事故）；
- MemOS 这条路径是「失败了也报成功」，即**谎报已擦除**。

### 6.2 物理删除本身是干净的

**[SRC]** `graph_dbs/neo4j.py:412-429`：`DETACH DELETE n` 是真物理删除（节点 + 所有边）。`tree.py:402` docstring 也写「Hard delete: permanently remove nodes and their edges from the graph」。

**[SRC]** `delete_by_filter`（`tree.py:432+`）支持按 `writable_cube_ids` / `file_ids` / `filter` 删，比 mem0 的 `delete_all`（限 3 个 identity key）灵活。

**[INF]** 也就是说 MemOS 的问题不是「删不干净」，而是「删失败不告诉你」。这恰好是 Thinkback ADR-0015 治的同一类病（mem0 issue #7997：向量库 insert 失败被 catch 后 return，`add()` 仍返回 ADD）。**换到 MemOS 等于把治好的病再染回来。**

### 6.3 审计与幂等：几乎没有

**[SRC]** 全仓库 grep `idempot|audit`（`src/memos/memories/`、`src/memos/mem_os/`、`src/memos/api/`）只命中两处：
- `memories/textual/item.py:21`：注释里提到「audited, traced, rolled back, or de-duplicated later」——**是愿望，不是实现**；
- `api/routers/admin_router.py:163`：「The key will be deactivated but not deleted (for audit purposes)」——只针对 API key。

**[INF]** 没有策略版本、没有写入回执、没有项目级事件日志、没有幂等锚点。Thinkback 的 `ADR-0009`（每条记忆记录策略版本）、`ADR-0008`（event_id 幂等）、写入回执分层状态报告，在 MemOS 里都没有对应物。

---

## 7. 许可与成熟度

| 项 | 事实 |
|---|---|
| LICENSE | **Apache-2.0** **[SRC]**（读文件本身：`LICENSE` 首行为 `Apache License Version 2.0`） |
| per-directory 例外 | **无**（`git ls-files` 未发现 `ee/`、`enterprise/`、`commercial/` 目录） |
| CLA | **未核**（`.claude/agents/*.md` 是 agent 定义，不是 CLA） |
| 版本 | v2.0.36，2026-11-09 **[SRC]** |
| open issues | 112（2026-12-14，GitHub API） |
| stars | 12,635（对照：mem0 70,468 / Hindsight 72,872 / graphiti 33,537 / cognee 33,995 / letta 25,735） |
| 活跃度 | pushed 2026-12-14（当日）**[SRC]** |

**[INF]** 许可干净（Apache-2.0 无例外），项目活跃。**许可不是 Fork 的障碍**——障碍是收益不足。

---

## 8. 三条路线的裁决

### (a) Fork MemOS —— 否决

**收益**：MemCube 容器概念 + MemScheduler 调度（Redis Streams + 优先级）。

**代价**：
- 继承一个**更弱**的引擎（LoCoMo 88.83 vs mem0 92.5），再花力气换掉它；
- 继承**删除失败静默**（`tree.py:410`），击穿 Thinkback 四档擦除承诺；
- 丢失 Thinkback 已有的：幂等锚点、策略版本、类型注册表、审计账本、degraded 契约、写入回读校验、归属校验；
- 背上 Python + TypeScript 双栈与 `packages/memos-schema` 的 schema 约束；
- 换引擎要拆掉 `textual/` 整棵树（不是加 Adapter）。

### (b) 借鉴设计、不 Fork —— **采纳**

按价值排序，Thinkback 该借鉴的：

1. **MemScheduler 的调度形态**（Redis Streams + consumer group + 优先级 + `xautoclaim`）——直接用 Redis 实现，不搬 MemOS 代码。解决 `replica_guard.py` 里「后台任务由进程内 executor 执行」这一项前置。
2. **记忆容器的归属主体类型**（记忆可属于 user/agent/project/org，不只 user）——在 Thinkback 现有 `namespace` 旁边加 `owner_type` + `owner_id`。这是 `CONTEXT.md` 里 namespace「只防误用」的真实缺口。
3. **图数据库作为可选召回路径**（MemOS 支持 5 种图后端；Hindsight 有 graph arm）——但这是**引擎能力**，不是治理层该做的，见 `hindsight-engine-audit.md` §9.2。

不该借鉴的：`BaseMemCube` 的四槽位硬编码（Thinkback 的类型注册表更强）、`textual/tree.py` 的图记忆实现（引擎层）、MemReader 的抽取链路（Thinkback 已有自建抽取逃生舱，ADR-0015）。

### (c) 完全不碰 —— 部分采纳

MemOS 的**记忆引擎**完全不该碰（比 mem0 弱，且擦除语义有硬伤）。它的**调度与容器概念**值得借鉴，但借鉴方式是「读它的设计，在 Thinkback 里自己实现」。

---

## 9. 什么证据会推翻本结论

- MemOS 在可比口径下（同一 LoCoMo 版本、同一评分方式、同一基座模型）LoCoMo / LongMemEval 显著超过 mem0 —— 但即使如此，「换掉引擎」的路线也不变，只是少了「它的引擎更弱」这一条理由。
- `tree.py:410` 的静默失败在某个更新版本已修，且 `MOS.delete` 返回带验证的回执 —— 会让 MemOS 成为擦除语义上合格的候选，但**仍不构成 Fork 理由**（Thinkback 自己的端口重写成本更低，见 `engine-port-redesign.md`）。
- MemOS 的 `mem_scheduler` 死信队列 / 幂等实现已存在且质量高（本次**未核**）—— 只会加强「借鉴调度」这一条，不改变 Fork 裁决。

---

## 10. 未核清单

1. **`mem_scheduler` 的死信队列**——grep `dead_letter|dlq` 未命中，但可能用了别的命名。**未核**。
2. **调度层的幂等键**——grep `idempot` 未命中。**未核**。
3. **CLA**——未找到 CLA 文件，但可能在 `.github/` 或 CONTRIBUTING 的条款里。**未核**。
4. **`mem_os/core.py` 的 `search` 全文**（546 行起）——含 `search_textual_memory` / `search_preference_memory` 的并发编排，本次未通读。
5. **`tree_text_memory/retrieve/` 的 17 个文件**——含 BM25 / reranker / reasoner / internet retriever（tavily、bocha、xinyu），检索质量未评估。
6. **`mem_feedback/`**——分享对话提到的纠错接口，未读。
7. **`dream/`**——目录存在（"dreaming" 记忆整合），未读。
8. **`plugins/` hook 机制**——`trigger_single_hook` 在无插件时 `raise RuntimeError`（已见片段），hook 契约的完整性未核。
9. **open issues 里的严重项**——本次未逐条看 112 个 issue。
10. **`packages/memos-schema`**——TypeScript schema 与 Python 模型的同步机制未核。

---

## 11. Sources

### Kept（一手源码，`/tmp/memos-audit/repo` @ `3a16e5fe`）

- `LICENSE` — Apache-2.0，无 per-directory 例外
- `README.md:60-100` — 自报 benchmark（LoCoMo 88.83 / LongMemEval 89.20）
- `src/memos/mem_cube/base.py:13-30` — MemCube 四槽位硬编码
- `src/memos/mem_cube/general.py:159-183` — cube 的目录级 load/dump
- `src/memos/mem_os/core.py:684-720` — `MOS.add` 签名（messages / memory_content / doc_path 三选一）
- `src/memos/mem_os/core.py:1036-1062` — `MOS.delete` 返回 None、无回执、有 `_validate_cube_access`
- `src/memos/memories/textual/tree.py:402-445` — hard delete 但异常吞成 warning
- `src/memos/memories/textual/general.py:27-64` — 硬绑定 Qdrant + Ollama embedder；`extract` 只重试 JSON 解析失败
- `src/memos/memories/textual/tree.py:56` — 硬绑定 Neo4j
- `src/memos/graph_dbs/neo4j.py:116-124, 412-429` — `user_name` 节点级隔离 + `DETACH DELETE`
- `src/memos/mem_scheduler/task_schedule_modules/dispatcher.py:440-498` — 任务优先级
- `src/memos/mem_scheduler/task_schedule_modules/redis_queue.py:691-887` — Redis Streams consumer group + `xautoclaim`
- `src/memos/api/mcp_serve.py:125-129` — MCP server
- `src/memos/memories/textual/item.py:21` — 「audited, traced, rolled back」只是注释

### 对照（Thinkback 侧）

- `src/thinkback/domain/ports.py:399+` — `MemoryBackend` Protocol
- `src/thinkback/memory/l3.py`（235 行）— L3 后台执行器
- `src/thinkback/memory/task_state.py`（39 行）— 任务状态机
- `src/thinkback/infra/replica_guard.py`（97 行）— 多副本五项前置
- `src/thinkback/domain/memory_types.py`（469 行）— 类型注册表
- `docs/adr/0001-erase-four-tier-and-engine-purge.md` — 四档擦除承诺
- `docs/adr/0008-one-event-per-append.md` — event_id 幂等锚点
- `docs/adr/0009-policy-version-on-every-memory.md` — 策略版本
- `docs/adr/0015-engine-silent-failure-and-attribution.md` — 静默失败与归属校验
- `docs/research/2026-11-01-memory-oss-landscape.md` — mem0 自报 benchmark 数字
