# Hindsight 接入的部署基线

Thinkback 以 Hindsight 作为 L3 引擎时，服务端必须按本基线配置。基线里的每一条都对应 Hindsight 的一个**默认配置缺口**：不配就会继承它。这些不是建议，是**接入 Hindsight 的准入条件**——任一条不满足，Thinkback 不能对外声明其治理契约。

## 为什么需要基线

`docs/research/hindsight-engine-audit.md` 的结论：Hindsight 在检索融合、证据链、矛盾处理、中文保留上明显强于 mem0，值得作为引擎接入。但它的**默认配置**与 Thinkback 的治理契约有三处冲突：

1. 默认把记忆原文写进 `llm_requests` 表（LLM trace），而**单条记忆删除路径不清理它**；
2. 默认部署**无鉴权**——`DefaultTenantExtension.authenticate` 直接返回配置的 schema，不做任何认证；
3. batch API 路径的 chunk 级抽取失败**默认不报错**（`DEFAULT_FAIL_ON_EXTRACTION_ERRORS = False`），操作仍标 completed。

这三条都有配置解。**Thinkback 在这件事上的价值不是「不用 Hindsight」，而是把这些约束变成可审计、可验证、不可静默失效的部署契约。**

## 基线

### 一、原文不得留在引擎侧

| 项 | 值 | 依据 |
| --- | --- | --- |
| `HINDSIGHT_API_LLM_TRACE_ENABLED` | `false`（**首选**） | `llm_trace.py:808-818` `is_enabled()` 直接返回 False |
| `HINDSIGHT_API_LLM_TRACE_EXCLUDE_SCOPES` | `retain_extract_facts,reflect*,memory_think,final_rewrite,consolidation_dedup` | `llm_trace.py:814` `_scope_matches` 支持 `*` 前缀通配，且 exclude 优先于 allowlist |

两者取其一。首选 `EXCLUDE_SCOPES` 而非全关——它只去掉确认含原文的 scope，保留 embeddings / rerank / decision 的可观测性。

排除列表里**确认含原文**的 scope（逐个核过）：

| scope | 含原文 | 依据 |
| --- | --- | --- |
| `retain_extract_facts` | 是 | `fact_extraction.py:2511` —— 抽取 input 就是事件原文 |
| `consolidation_dedup` | 是 | `consolidator.py:374-377` —— `_DEDUP_PROMPT.format(new=anchor_text, existing=best_text)` |
| `reflect` / `reflect_structured` / `reflect_tool_call` | 是 | reflect 读记忆文本推理 |
| `memory_think` | 是 | 同上 |
| `final_rewrite` | 是 | 改写记忆文本 |

**不得**排除 `verification`（它只发 `"Say 'ok'"` 做 provider 连通性探测，不含原文），也不必排除 `embedding_*`（单独归类，接入时实测确认）。

`decision_*` 与 `mental_model_*` 会传入候选记忆文本，保守做法是一起排除，代价是丢失重排与 mental model 的可观测性。**接入时先跑一次 trace 表审计**（写入几条记忆后 `SELECT scope, length(input) FROM llm_requests`）再定最终列表。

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

### 四、必须鉴权

| 项 | 值 | 依据 |
| --- | --- | --- |
| `HINDSIGHT_API_TENANT_EXTENSION` | 指向内置 `ApiKeyTenantExtension` 或自实现 `TenantExtension` | `extensions/builtin/tenant.py` |

`DefaultTenantExtension` 的 docstring 写明：「No authentication required (passes all requests)」——**默认部署下任何能连到端口的调用方都能读写任何 bank**。这不是「宽松」，是「没有隔离」。

内置 `ApiKeyTenantExtension` 是单 key + 单 schema。多租户（每租户一个 PG schema）需要自己实现 `TenantExtension`。

## 契约测试

以上配置必须由 Thinkback 侧的契约测试钉住，**不是文档约定**：

| 测试 | 断言 |
| --- | --- |
| 配置缺失即启动失败 | 缺 `LLM_TRACE_ENABLED=false` 且缺 `LLM_TRACE_EXCLUDE_SCOPES` 覆盖全部含原文 scope → 启动失败 |
| 抽取失败可见 | 注入 chunk 级抽取失败 → `degraded=true` 且 `degradation_reasons` 含抽取错误 |
| 擦除档位正确 | 删除单条记忆后复核 → 档位为「物理擦除」而非「逻辑删除」 |
| trace 无原文 | 写入含敏感词的语料 → `llm_requests` 表中无该原文 |

第四条是唯一能证明「原文没留在引擎侧」的测试，其余都是配置断言。

## 代价

- **丢失部分可观测性**：排除 scope 后，那几类 LLM 调用的 token / 延迟 / 失败率不可见。这是「不留原文」的直接代价，不可两全。
- **额外一次 trace 表审计**：接入时需人工确认 `embedding_*` / `decision_*` 的实际 payload。
- **0.5 秒竞态无法消除**：`DELETE_WITH_DOCUMENT` 的固有竞态靠 `llm_trace_retention_days` 兜底。**因此 `llm_trace_retention_days` 必须保持小值**（默认 1 天），不能为了「留审计」而调大——调大就等于延长原文存活期。
- **多一套配置要运维**：Hindsight 的配置项与 Thinkback 的配置项是两套，部署基线要由 Thinkback 侧统一管理（写进 k8s configmap 或部署脚本），不能散落在两处。
