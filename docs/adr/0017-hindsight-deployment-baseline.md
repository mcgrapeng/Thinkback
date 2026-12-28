# Hindsight 接入的部署基线

**Status:** implemented
**验收测试:** `tests/unit/test_hindsight_deployment_contract.py`; `tests/unit/test_env_centralization_contract.py`
**说明:** 部署契约与 ConfigMap 已落地；Hindsight 引擎适配器本体见 `src/thinkback/memory/backends/hindsight_adapter.py`（+ `hindsight_client.py` + `hindsight_erase.py`，`MEMORY_ENGINE=hindsight`），验收测试 `tests/unit/test_hindsight_adapter.py`、`test_hindsight_archive.py`、`test_hindsight_readiness.py`。

Thinkback 以 Hindsight 作为 L3 引擎时，服务端必须按本基线配置。基线里的每一条都对应 Hindsight 的一个**默认配置缺口**：不配就会继承它。这些不是建议，是**接入 Hindsight 的准入条件**——任一条不满足，Thinkback 不能对外声明其治理契约。

## 为什么需要基线

`docs/research/hindsight-engine-audit.md` 的结论：Hindsight 在检索融合、证据链、矛盾处理、中文保留上明显强于 mem0，值得作为引擎接入。但它的**默认配置**与 Thinkback 的治理契约有五处冲突：

1. 默认把记忆原文写进 `llm_requests` 表（LLM trace），而**单条记忆删除路径不清理它**；
2. 默认部署**无鉴权**——`DefaultTenantExtension.authenticate` 直接返回配置的 schema，不做任何认证；
3. batch API 路径的 chunk 级抽取失败**默认不报错**（`DEFAULT_FAIL_ON_EXTRACTION_ERRORS = False`），操作仍标 completed；
4. `audit_log` 表默认保留期 **-1 = 永久**，且写入 retain 的原文（`request JSONB`），比 `llm_requests` 更危险；
5. 服务默认监听 **0.0.0.0**（`DEFAULT_HOST = "0.0.0.0"`），不配 `HINDSIGHT_API_HOST` 就是全网卡暴露。

这五条都有配置解。**Thinkback 在这件事上的价值不是「不用 Hindsight」，而是把这些约束变成可审计、可验证、不可静默失效的部署契约。**

Thinkback 侧的 Hindsight 客户端配置（`MEMORY_ENGINE=hindsight` 时生效）用
**`MEMORY_HINDSIGHT_*`** 前缀（`MEMORY_HINDSIGHT_URL` / `MEMORY_HINDSIGHT_API_KEY` /
`MEMORY_HINDSIGHT_TIMEOUT_SECONDS` / `MEMORY_HINDSIGHT_PROXY`），与服务端基线
`HINDSIGHT_API_*` 刻意分开：两者混在同一命名空间里时，「变量名必须与上游逐字一致」
的契约测试会分不清哪个是客户端变量、哪个是上游服务端变量。

### 服务端版本：适配器不设版本前置条件

适配器的单条失效兜底走 **`PATCH /v1/default/banks/{bank_id}/memories/{memory_id}`**
带 `state="invalidated"`（上游 v1.3.2 与 v1.4.x 都有这条路由，语义是
「改写或改状态」，`UpdateMemoryRequest` 的 `state` / `reason` 两个字段就是
为此）。所以 Thinkback 侧**没有**「必须 v1.4.x」这类版本前置条件 ——
用 v1.3.2 部署的服务端同样满足接入条件。

但「变量名清单」与「版本」是两件事，别混：

- 下文「变量名对照上游」一节钉的环境变量清单是 **v1.3.2** 的清单
  （`docs/research/upstream/hindsight-v1.3.2-env-vars.txt`）。上游**新增**
  变量时这份清单不会自动更新 —— 清单保证的是「当下写下的变量名上游都认」，
  不保证「上游新增的变量也被我们用上」。需要用到新变量时，人工更新清单。
- 路由是否齐备由 readiness 探针确认：读服务端的 `/openapi.json` 路径表，
  确认 `PATCH /v1/default/banks/{bank_id}/memories/{memory_id}` 存在；缺失即
  报 `not_ready` —— 路由对不上在启动期可见，不等到第一次单条擦除才 404。

## 基线

### 一、原文不得留在引擎侧

| 项 | 值 | 依据 |
| --- | --- | --- |
| `HINDSIGHT_API_LLM_TRACE_ENABLED` | `false`（**首选**） | `llm_trace.py:808-818` `is_enabled()` 直接返回 False |
| `HINDSIGHT_API_LLM_TRACE_EXCLUDE_SCOPES` | `retain_extract_facts,reflect*,memory_think,final_rewrite,consolidation_dedup,decision_recall_rerank,decision_recall_dedup,decision_consolidation_triage,mental_model_delta_ops,mental_model_retraction_ops` | `llm_trace.py:814` `_scope_matches` 支持 `*` 前缀通配，且 exclude 优先于 allowlist |

两者取其一。首选 `EXCLUDE_SCOPES` 而非全关——它只去掉确认含原文的 scope，保留 embeddings / rerank 的可观测性。

排除列表里**确认含原文**的 scope（逐个核过）：

| scope | 含原文 | 依据 |
| --- | --- | --- |
| `retain_extract_facts` | 是 | `retain/fact_extraction.py:2511` —— 抽取 input 就是事件原文 |
| `consolidation_dedup` | 是 | `consolidator.py:374-377` —— `_DEDUP_PROMPT.format(new=anchor_text, existing=best_text)` |
| `reflect` / `reflect_structured` / `reflect_tool_call` | 是 | reflect 读记忆文本推理 |
| `memory_think` | 是 | 同上 |
| `final_rewrite` | 是 | 改写记忆文本 |
| `decision_recall_rerank` | 是 | `engine/search/decision_reranker.py:139` → `decision_rerank_interface.py:261` `RerankQuestion(memory=self.capped(doc, ...))`——**逐条**把候选记忆原文塞进 question |
| `decision_recall_dedup` | 是 | `decision_reranker.py:125` → `decision_rerank_interface.py:212` `instructions: {task, memory_a, memory_b}`——**两条**记忆原文 |
| `decision_consolidation_triage` | 是 | `consolidator.py:161` —— consolidation 语境下的分诊，传入候选文本 |
| `mental_model_delta_ops` / `mental_model_retraction_ops` | 是 | `memory_engine.py:19702` / `:19839` —— mental model 的增删改写入 |

**不得**排除 `verification`（它只发 `"Say 'ok'"` 做 provider 连通性探测，不含原文），也不必排除 `embedding_*`（单独归类，接入时实测确认）。

**关于 `decision_*`**：这三个 scope 名字里**不含通配可覆盖的公共前缀**——实际名字是 `decision_recall_rerank` / `decision_recall_dedup` / `decision_consolidation_triage`，写 `decision*` 匹配不到任何��个。必须**逐个列出全名**，否则按前缀通配写清单会以为覆盖了、实际一个都没排掉。这三个 scope 恰好都在**召回路径**上，命中的正是「用户正在回忆的内容」——按 ADR-0003 的口径，召回链路的可观测性优先级低于「原文不留引擎侧」这条硬约束。

接入时的 trace 表审计仍要做，但它是**验证**而不是**决策**：写入几条含敏感词的语料后 `SELECT scope, length(input) FROM llm_requests`，确认上表里的 scope 一个都没落库、且 `embedding_*` 的实际 payload 不含原文。

### 二、删除必须可复核

| 项 | 值 | 依据 |
| --- | --- | --- |
| `HINDSIGHT_API_LLM_TRACE_DELETE_WITH_DOCUMENT` | `true` | `memory_engine.py:11980` |

**注意这条不解决单条删除**：该 flag 只在 `delete_document` 生效，`delete_memory_unit`（`memory_engine.py:12356-12519`）全文无 `llm_requests` 引用。单条删除的残留靠第一条（trace 不记录）来消除，不是靠这条。

且它有 0.5 秒竞态——源码注释自己承认：「a worker's in-flight calls can still land late, and the retention sweep removes those」。所以它是**减少残留**，不是**保证清干净**。

### 三、抽取失败必须显性

| 项 | 值 | 依据 |
| --- | --- | --- |
| `HINDSIGHT_API_FAIL_ON_EXTRACTION_ERRORS` | `true` | `memory_engine.py:6085` |

**这条不够**。它只把操作标 `failed`，**不等于** Thinkback 的 `degradation_reasons`。Thinkback 侧必须额外检查 `async_operations.result_metadata.extraction_errors_count > 0` 并翻译成 `degraded=true` + 明确的 reason——否则「操作失败」和「降级但成功」在 Thinkback 的契约里是两种不同的东西。

### 四、审计日志不得默认永久留存原文

`llm_requests` 不是唯一会把原文写进数据库的表。`audit_log` 也是，而且**默认更危险**：

| 项 | 值 | 依据 |
| --- | --- | --- |
| `HINDSIGHT_API_AUDIT_LOG_ENABLED` | `false` | `config.py:2514` `DEFAULT_AUDIT_LOG_ENABLED = False` |
| `HINDSIGHT_API_AUDIT_LOG_RETENTION_DAYS` | `1`（**不得留默认的 `-1`**） | `config.py:2516` `DEFAULT_AUDIT_LOG_RETENTION_DAYS = -1  # -1 = keep forever` |

**为什么这条必须写进基线**：

1. **默认保留期是永久**。`-1` = keep forever，而 `audit_log` 表有 `request JSONB` / `response JSONB` 两列（`alembic/versions/c2d3e4f5g6h7_add_audit_log_table.py:43-44`）。一旦有人为了「留审计」把它打开，**记忆原文就永久留在引擎侧**——比 `llm_requests`（默认 1 天）严重得多。`llm_requests` 那套「trace 保留期必须保持小值」的要求，在这里同样成立，且默认值更危险。
2. **开关是分层的，部署层关了不一定关**。`should_log` 的判定顺序是 **env → tenant → bank**（`engine/audit.py:192-214`）：即使部署设了 `AUDIT_LOG_ENABLED=false`，某个 bank 仍可单独打开。部署层配置**不是**充分保证，契约测试要能证明接入路径上不会打开它。
3. **写入的内容确实含原文**。`batch_retain` 任务的 `task_dict` 直接作为 `request` 落库（`memory_engine.py:5381-5384`），而 `task_dict` 含 `contents`（`memory_engine.py:5305`）——即 retain 的原始内容。

**代价**：关闭 audit_log 意味着「谁在什么时候读了哪个 bank」这类操作留痕也没了。Thinkback 侧已有自己的审计账本（`ins_admin_audit` 表），引擎侧的 audit_log 属于重复能力——**关闭它不丢 Thinkback 的审计能力**。

### 五、必须鉴权

| 项 | 值 | 依据 |
| --- | --- | --- |
| `HINDSIGHT_API_TENANT_EXTENSION` | 指向内置 `ApiKeyTenantExtension` 或自实现 `TenantExtension` | `extensions/builtin/tenant.py` |

`DefaultTenantExtension` 的 docstring 写明：「No authentication required (passes all requests)」——**默认部署下任何能连到端口的调用方都能读写任何 bank**。这不是「宽松」，是「没有隔离」。

内置 `ApiKeyTenantExtension` 是单 key + 单 schema。多租户（每租户一个 PG schema）需要自己实现 `TenantExtension`。

**这条不只是「配一个扩展」**：Hindsight 的服务默认监听 `0.0.0.0`（`config.py:1924` `DEFAULT_HOST = "0.0.0.0"`），不配 `HINDSIGHT_API_HOST` 就是**全网卡监听**。Thinkback 自己的 `k8s/networkpolicy.yaml` 只管 Thinkback 的 8000/50051，**不覆盖 Hindsight 的端口**。所以基线里要额外要求：

| 项 | 值 | 依据 |
| --- | --- | --- |
| `HINDSIGHT_API_HOST` | `127.0.0.1`（本机调试）/ 集群内网地址（生产） | `config.py:833` `ENV_HOST = "HINDSIGHT_API_HOST"` |
| `HINDSIGHT_API_PORT` | 显式指定 | `config.py:834` `ENV_PORT = "HINDSIGHT_API_PORT"` |

**端口变量名必须核过上游**：`HINDSIGHT_API_API_PORT` 这个名字在上游**不存在**（`config.py` 里只有 `ENV_PORT = "HINDSIGHT_API_PORT"`）。写错名字的后果与 Thinkback 侧 `MEMORY_BACKEND_MAX_CONCURRENT_CALLS` 完全同构——**静默失效**，服务静默起在默认 8888，而配置看起来生效了。Hindsight 这边的默认值同样是全网卡，错误变量名会直接放大成暴露面问题。

## 契约测试

以上配置必须由 Thinkback 侧的契约测试钉住，**不是文档约定**：

| 测试 | 断言 |
| --- | --- |
| 配置缺失即启动失败 | 缺 `LLM_TRACE_ENABLED=false` 且缺 `LLM_TRACE_EXCLUDE_SCOPES` 覆盖全部含原文 scope → 启动失败 |
| 抽取失败可见 | 注入 chunk 级抽取失败 → `degraded=true` 且 `degradation_reasons` 含抽取错误 |
| 擦除档位正确 | 删除单条记忆后复核 → 档位为「物理擦除」而非「逻辑删除」 |
| trace 无原文 | 写入含敏感词的语料 → `llm_requests` 表中无该原文 |
| audit_log 无原文 | 写入含敏感词的语料 → `audit_log` 表的 `request` / `response` 无该原文 |
| scope 清单完整 | 排除清单逐个核对上游全部 `scope=` 调用点，含原文的 scope 一个不漏 |
| 端口变量名有效 | 部署配置里的每个 Hindsight 变量名在上游 `config.py` 有对应的 `ENV_*` 定义 |

后三条是**防止基线本身腐化**的：scope 清单靠人肉枚举（Hindsight 升级会新增 scope），端口变量名靠人肉记忆（写错就静默失效）。两者一旦漂移，基线会「看起来还在，实际已经失效」。

## 代价

- **丢失部分可观测性**：排除 scope 后，那几类 LLM 调用的 token / 延迟 / 失败率不可见。这是「不留原文」的直接代价，不可两全。
- **额外一次 trace 表审计**：接入时需人工确认 `embedding_*` 的实际 payload（`decision_*` 已在基线里逐个排除）。
- **0.5 秒竞态无法消除**：`DELETE_WITH_DOCUMENT` 的固有竞态靠 `llm_trace_retention_days` 兜底。**因此 `llm_trace_retention_days` 必须保持小值**（默认 1 天），不能为了「留审计」而调大——调大就等于延长原文存活期。
- **audit_log 关闭的代价**：引擎侧的操作留痕没了。Thinkback 侧有自己的审计账本，重复能力可以舍弃。
- **多一套配置要运维**：Hindsight 的配置项与 Thinkback 的配置项是两套，部署基线要由 Thinkback 侧统一管理（写进 k8s configmap 或部署脚本），不能散落在两处。
