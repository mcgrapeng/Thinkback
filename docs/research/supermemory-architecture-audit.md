# supermemory 架构 / 治理 / 自托管 可行性审计

> 审计对象：`supermemoryai/supermemory`（= `Dhravya/supermemory` 同一仓库，git.new/memory 重定向至此）
> 审计日期：2026-12-15
> 源码位置：`/tmp/research/supermemory`（commit `573060d`，浅克隆）
> 辅助仓库：`supermemoryai/memorybench`（克隆至 `/tmp/research/mb`）
> 外部核查：`https://supermemory.ai/research`（HTML + `.md` twin）、`https://supermemory.ai/research/runs/*`、GitHub API

**审计纪律**：本文每条结论都标注 primary source（`文件:行号`）。凡是仓库内无法验证、只在官网/第三方页面看到的，明确标注来源域名；无法核实的写「未核」。**推断**与**事实**分开标注。

**总体判断（先给结论）**：supermemory 是一个**做得非常好的记忆引擎产品**，但它**不是 Thinkback 的竞争对手**，也不是 Thinkback 的候选引擎依赖。三个原因，按重要性排序：

1. **它的引擎是闭源的。** 仓库里没有任何一行记忆引擎/存储层源码——自托管交付物是 270–311 MB 的预编译二进制（`server-v0.0.9`），官方文档明说构建自「separate, non-public codebase」（`apps/docs/self-hosting/overview.mdx:20`）。Thinkback 的 ADR-0016「引擎可插拔 + 能力声明」要求引擎侧能声明并被审计能力；supermemory 连源码都不公开，无法作为可审计端口接入。
2. **它没有治理层。** 逐项核下来（见 §4），幂等键、bitemporal、策略版本、保留期 TTL、写入前内容安全闸、数据分类、操作审计账本**全部不存在**。它有的是引擎层的**时间旅行**（版本链 + 软删 + 过期），这是检索能力，不是治理能力。
3. **它的「#1 benchmark」宣称口径混乱且不可复现。** README 头条的「95% Recall@15 / 99.4% context reduction」在官网 research 页、memorybench 源码里都找不到对应产物；官方 research 页自己公布的 LongMemEval-S 是 **94.0% QA accuracy**，检索参数是 **30 条结果**、context **5,012 tokens**。而 mem0 的 92.5 / 94.4 是另一套口径。这直接动摇了「benchmark 第一」这个唯一可能威胁 Thinkback 定位的支点。

但**不要低估它**：它的记忆抽取质量（更新的 `updates`/`extends`/`derives` 关系链、`isLatest` 版本语义）、profile（static/dynamic 分桶）、工程纪律（CI、类型检查、测试、docs 25.7k 行 mdx）都是真本事。**如果** Thinkback 需要一个记忆抽取引擎，supermemory 是比 mem0 更好的候选——但只能作为**托管服务**（付费、不可审计）或**不可审计的黑盒二进制**接入。

---

## 1. 架构分层

### 1.1 顶层结构

```
supermemory/
├── apps/           5 个应用（docs / mcp / web / 两个 playground）
├── packages/       8 个包（全部是 SDK / 集成 / 可视化 / 文档测试）
├── skills/         Agent skill（Apache-2.0）
├── AGENTS.md       面向 AI 编码代理的仓库导览
├── LICENSE         MIT (c) 2025 supermemory
```

### 1.2 `packages/` 逐包代码量（`find packages -name "*.ts" | xargs wc -l` 逐包统计）

| 包 | TS 文件数 | TS LOC | 性质 |
|---|---|---|---|
| `packages/tools/` | 64 | **14,834** | `@supermemory/tools` — AI SDK / OpenAI / Mastra / VoltAgent / Claude-memory 的封装层 |
| `packages/memory-graph/` | 30 | **6,944** | `@supermemory/memory-graph` — React 知识图谱可视化组件 |
| `packages/docs-test/` | 9 | 1,160 | 跑文档里的代码样例 |
| `packages/agent-framework-python/` | 0 (py) | 13,998 (全仓 py) | Microsoft Agent Framework 集成 |
| `packages/openai-sdk-python/` | 0 (py) | — | `supermemory-openai-sdk` |
| `packages/pipecat-sdk-python/` | 0 (py) | — | Pipecat 集成 |
| `packages/livekit-sdk-python/` | 0 (py) | — | LiveKit Agents 集成 |
| `packages/cartesia-sdk-python/` | 0 (py) | — | Cartesia Line 集成 |
| **合计** | **103** | **22,938** | |

Python 包另计：`find packages -name "*.py" | xargs wc -l` → **13,998 行**。

### 1.3 `apps/` 逐应用代码量

| 应用 | TS/TSX 文件数 | LOC | 性质 |
|---|---|---|---|
| `apps/mcp/` | 111 | **11,729**（非测试 5,285） | MCP server（Cloudflare Workers, Hono）。**这是仓库里唯一有实质逻辑的服务端** |
| `apps/sdk-playground/` | 16 | 2,964 | 样例应用 |
| `apps/memory-graph-playground/` | 6 | 783 | 样例应用 |
| `apps/web/` | 6 | 172 | **只是一个跳转到 console 的 redirect shell**（`AGENTS.md:181`「Redirects to the console (needs no env)」） |
| `apps/docs/` | 0 (146 个 .mdx) | 25,743 (mdx) | 文档站 |
| **合计** | **139** | **15,648** | |

### 1.4 核心引擎在哪个包？——**不在任何一个包里**

**这是本次审计最重要的结构性发现。**

- 全仓库 `.ts` 总计 22,938 行（packages）+ 15,648 行（apps）。**没有任何一个包是记忆引擎。**
- 存储层源码**完全不存在**：
  ```
  $ find . -type f \( -name "*.sql" -o -name "schema.prisma" -o -name "drizzle*.ts" \) -not -path "*/node_modules/*"
  （无输出）
  $ grep -rniE "pgvector|postgres|qdrant|neo4j|redis|sqlite" apps/ packages/
  （仅命中 mock-data.ts 里的假数据字符串和文档里的对比叙述，无实现依赖）
  ```
- 官方文档描述的是「a graph database that we built internally」+「Temporal vector-graph engine」（`apps/docs/concepts/how-it-works.mdx:9-15`）——**自建，不开源**。
- `apps/docs/self-hosting/overview.mdx:20`：
  > "the downloadable self-hosted server binary is built from a separate, **non-public codebase**."

**结论**：这是 **「客户端 + 集成层 + 文档」开源，引擎闭源** 的结构（比 open-core 更封闭——连 self-host 的引擎都不在仓库里）。它**不是**「单一引擎」，也**不是**「引擎 + 基础设施 + 应用」三件套；它是「**SDK/集成 + 文档 + 一个可下载的黑盒**」。

**对 Thinkback 的直接影响**：ADR-0016 的引擎端口无法指向 supermemory 的自托管二进制（不可审计、能力不可声明、版本 0.0.9 与 v5 API 存在代际错配，见 `apps/docs/self-hosting/overview.mdx:57-61`）。

---

## 2. 记忆数据模型

### 2.1 核心类型

引擎在服务端，公开契约只能从 SDK 类型、API 文档、以及 `packages/memory-graph` 的 API 类型反推。权威定义在 `packages/memory-graph/src/api-types.ts`（因为它是唯一直接映射后端图 API 的开源包）。

```typescript
// packages/memory-graph/src/api-types.ts:54-75  GraphApiMemory
export interface GraphApiMemory {
  id: string
  memory: string
  content?: string | null
  isStatic: boolean
  spaceId: string
  isLatest: boolean
  isForgotten: boolean
  forgetAfter: string | null
  forgetReason: string | null
  version: number
  parentMemoryId: string | null
  rootMemoryId: string | null
  createdAt: string
  updatedAt: string
  relation?: MemoryRelation | null        // "updates" | "extends" | "derives"
  updatesMemoryId?: string | null
  nextVersionId?: string | null
  memoryRelations?: Record<string, MemoryRelation> | null
  spaceContainerTag?: string | null
}
```

### 2.2 字段逐项对照 Thinkback 需求

| Thinkback 关注点 | supermemory 有无 | 证据 |
|---|---|---|
| **source_refs**（来源溯源） | **部分** | 有 `include=documents` 返回「most recently updated source document」（`apps/docs/snippets/api-v5-content-management.mdx:35`）；但**只有最近一份**，不是多来源引用集。关系边上有 `sourceAddedAt` / `sourceRelevanceScore` / `sourceMetadata`（`api-types.ts:38-40`） |
| **策略版本** | **无** | 全仓库 `policyVersion` / `policy_version` / `extractionVersion` 零命中（§4.9） |
| **数据分类** | **无** | 无 `classification` / `dataClass` 字段；无 PII 分类体系（§4.10） |
| **状态机（ACTIVE/DELETED/SUPPRESSED）** | **部分** | 实际是三态但语义不同：`isForgotten`（软删）+ `isLatest`（版本链最新）+ `isInference`（待人工审阅的推断）。**没有 SUPPRESSED（抑制）概念**——即「不复活旧事实」的显式抑制态 |
| **墓碑 / deleted_at** | **部分** | `isForgotten: boolean` + `forgetReason: string`。**没有 `deleted_at` 时间戳**，只有布尔位 + 可选原因串 |
| **时间区间** | **无** | 无 `valid_at` / `invalid_at`。只有 `forgetAfter`（单点过期，非区间） |
| **bitemporal** | **无** | 全仓库 `bitemporal` / `valid_at` / `invalid_at` / `validAt` / `invalidAt` **零命中**（`grep -rniE "bitemporal\|valid_at\|invalid_at\|validAt\|invalidAt" .` 仅命中 `packages/tools/test/` 里无关的 "validation" 子串） |
| **版本链** | **有（强）** | `version` / `parentMemoryId` / `rootMemoryId` / `isLatest` / `updatesMemoryId` / `nextVersionId`。`GET /ns/{ns}/memories/{id}?include=related` 返回 parents/children/siblings（`api-v5-content-management.mdx:32-34`） |

### 2.3 记忆关系模型（supermemory 的真正亮点）

`packages/memory-graph/src/api-types.ts:1`：
```typescript
export type MemoryRelation = "updates" | "extends" | "derives"
```

- `updates` — 新事实取代旧事实；`isLatest` 保证检索取当前值，但历史保留（`apps/docs/concepts/graph-memory.mdx:69`「history can remain for audit」）
- `extends` — 补充细节，旧事实仍有效
- `derives` — 从模式推断出的、用户没直接说过的事实（`isInference: true`）

**这一点比 Thinkback 当前的数据模型更成熟**：Thinkback 有「抑制防旧事实复活」（ADR-0006），但 supermemory 的 `updates`+`isLatest`+`parentMemoryId` 链是**引擎原生**的、而非策略层的补丁。

**类型体系**（`apps/docs/concepts/graph-memory.mdx:128-134`）：

| Type | Example | Behavior |
|---|---|---|
| Facts | "Alex is a PM at Stripe" | Persists until updated |
| Preferences | "Alex prefers morning meetings" | Strengthens with repetition |
| Episodes | "Met Alex for coffee Tuesday" | Decays unless significant |

**三种类型是硬编码的语义分类**，由后端抽取模型决定，**不是配置驱动的注册表**——加新类型必须改后端模型，不改配置（§4.9）。

---

## 3. 自托管可行性（关键）

### 3.1 交付形态：预编译二进制 / Docker 镜像，不是源码

**GitHub Release 实际产物**（`gh api repos/supermemoryai/supermemory/releases/tags/server-v0.0.9`）：

```
compose.yaml                                    619 bytes      1908 downloads
install.sh                                    11155 bytes      4335 downloads
manifest.json                                   658 bytes      3327 downloads
supermemory-server-darwin-arm64          270,147,520 bytes      3178 downloads
supermemory-server-darwin-x64            285,373,616 bytes       113 downloads
supermemory-server-linux-arm64           281,869,510 bytes       276 downloads
supermemory-server-linux-x64             311,702,570 bytes      3828 downloads
```

- **无 Windows 资产**（v0.0.9）；release note 明说「Native Windows remains on 0.0.8 for now.」（v0.0.9 body）。v0.0.8 有 `supermemory-server-windows-x64.exe`。**Windows 自托管落后一个大版本**。
- Docker 镜像 `docker.io/supermemory/supermemory`（`apps/docs/self-hosting/docker.mdx:42`），仅 Linux amd64/arm64。
- **没有任何 source tarball / source build 目标**。`AGENTS.md:180-196` 列出的全部构建目标里没有 server。

### 3.2 `packages/` 里哪些是开源核心、哪些是闭源商业版专属？

**问题本身预设错了**——`packages/` 里**没有核心**。逐包定性：

| 包 | 开源？ | 是「核心」吗？ | 备注 |
|---|---|---|---|
| `packages/tools/` | MIT (`packages/tools/LICENSE`) | ❌ 集成封装 | 依赖闭源 API 的 HTTP 客户端 |
| `packages/memory-graph/` | MIT (根 LICENSE) | ❌ 前端可视化 | 只读图 API 客户端 + React 组件 |
| `packages/openai-sdk-python/` 等 5 个 py 包 | MIT / Apache-2.0 | ❌ 框架集成 | — |
| `packages/docs-test/` | private | ❌ 文档测试 | — |
| **记忆引擎 / 存储 / 抽取模型** | **不在仓库** | — | `apps/docs/self-hosting/overview.mdx:20` |

**所有 LICENSE 均为宽松许可，无 per-directory 例外、无 CLA、无 BSL/SSPL/Elastic 式条款**：

```
./LICENSE                                  MIT (c) 2025 supermemory
./packages/tools/LICENSE                    MIT (c) 2025 Supermemory Inc.
./packages/agent-framework-python/LICENSE   MIT (c) 2025 Supermemory
./packages/openai-sdk-python/LICENSE        MIT (c) 2025 Supermemory Inc.
./skills/supermemory/LICENSE                Apache-2.0
```

`ls CLA*` → 只有 `CLAUDE.md`（AI 助手说明文件），**无 CLA / DCO**。`CONTRIBUTING.md` 是标准 fork-and-PR 流程。**开源治理是健康的**——问题不在许可，在**开源范围**。

### 3.3 托管版有、自托管版没有的能力

官方自己列了（`apps/docs/self-hosting/configuration.mdx:134-140`）：

> **Platform-only features** — These exist in the codebase but are exclusive to the hosted platform — the self-hosted binary doesn't include them:
> - **Connectors** — Google Drive, Notion, Gmail, OneDrive background sync
> - **Supermemory MCP** — managed MCP server endpoints
> - **Optimized memory extraction** — the platform's extraction pipeline is tuned for higher quality at lower cost than bring-your-own-key
> - **Managed scale**

补充矩阵（`apps/docs/self-hosting/overview.mdx:65-78`）：

| | Self-hosted | Platform |
|---|---|---|
| Full Memory API / 混合检索 | ✅ | ✅ |
| Embeddings | 本地 `Xenova/bge-base-en-v1.5` (768d) | 托管 |
| 文件摄取（PDF/图片） | ✅ 但 PDF 需 `GEMINI_API_KEY`，图片需 Gemini/Vertex | ✅ |
| Connectors | — | ✅ |
| Supermemory MCP | — | ✅ |
| 记忆抽取 | 你自己的模型和 key | **proprietary 长程模型** |
| 认证 | **单 API key，单租户** | 组织 / 成员 / 角色 / scoped key |
| 可观测性 | 服务器日志 | 控制台分析面板 |

**关键取舍**：自托管版的抽取质量**必然低于**托管版（用你自己的模型跑同一条 pipeline）。`overview.mdx:33-36` 说得很直白：

> "In production, Supermemory runs its own proprietary models, purpose-tuned for long-horizon data understanding and memory extraction. Self-hosted, the same pipeline runs on whatever model you point it at."

**这意味着：自托管 supermemory 的记忆抽取质量 ≠ 它打榜的 94.0%。** benchmark 数字只在托管版 + proprietary 模型下成立。

### 3.4 外部依赖清单（自托管）

| 依赖 | 必需性 | 证据 |
|---|---|---|
| **Postgres / pgvector / Qdrant / Neo4j / Redis** | **不需要**（也不可替换） | 引擎是自研内嵌图数据库，存储为单个加密快照文件 `$SUPERMEMORY_DATA_DIR/data`（`configuration.mdx:75`）。**外部向量库无法接入** |
| **LLM endpoint** | **必需** | 至少配一个：`OPENAI_API_KEY` / `ANTHROPIC_API_KEY` / `GEMINI_API_KEY` / `GOOGLE_VERTEX_*` / `GROQ_API_KEY` / `WORKERS_AI_*`（`configuration.mdx:38-46`）。支持任意 OpenAI 兼容端点（Ollama / LM Studio / vLLM / llama.cpp） |
| **Embedding endpoint** | 可选（默认本地 ONNX） | 默认 `Xenova/bge-base-en-v1.5` 768d，本地计算无需 key（`configuration.mdx:87`） |
| **Firecrawl API key** | URL 摄取必需 | `FIRECRAWL_API_KEY`，否则网页文档失败（`configuration.mdx:60`） |
| **Gemini / Vertex key** | 图片/视频必需；PDF 必需 | `configuration.mdx:56-57` |
| **Docker** | 可选 | 也可裸二进制 |

### 3.5 能不能完全本地跑（不连 supermemory 云）？

**可以，但有三个诚实的 caveat：**

1. **必须完全离线跑 LLM**：把 `OPENAI_BASE_URL` 指向本地 Ollama/vLLM。文档给的具体例子（`configuration.mdx:74-82`）：
   ```bash
   OPENAI_BASE_URL=http://localhost:11434/v1
   OPENAI_API_KEY=ollama
   OPENAI_MODEL=gpt-oss:20b
   ```
2. **首次运行会下载 embedding 模型**（ONNX 本地模型），此后可离线。
3. **URL 摄取永远需要 Firecrawl**（云服务）——`overview.mdx:47`：「Webpage ingestion sends the URL to Firecrawl and needs `FIRECRAWL_API_KEY`; use local text inputs for offline operation.」
4. **遥测默认开启**，需 `SUPERMEMORY_DISABLE_TELEMETRY=1`（`configuration.mdx:129`）；另有 `SUPERMEMORY_NO_UPDATE_CHECK=1` 防升级检查。
5. **安装脚本把明文 key 写到 `~/.supermemory/env`**，首启后转存加密 `env.enc`，但「A failed migration or removal can leave the plaintext file in place」（`configuration.mdx:12-13`）——**明文密钥残留风险，官方自己承认**。

### 3.6 自托管的能力边界（对 Thinkback 尤其重要）

- **单租户、单 API key**：`local-vs-enterprise.mdx:31`「Local runs as a single-tenant server with one API key.」
- **文档量上限 10,000**：`overview.mdx:65`「free within its lite license limit of 10,000 stored documents」。
- **无 MCP、无 connectors、无多用户、无 scoped key、无 RBAC、无 per-namespace 受限成员**（后者在托管版还是 Scale/Enterprise 独占，见 `apps/docs/overview/billing.mdx:199`「Restricted members (per-tag access) | — | — | — | Yes | Yes」）。
- **单机单进程**，无水平扩展；ingestion 内存上限默认 1GB（`configuration.mdx:107`）。

**判断**：自托管 supermemory 是**单用户本地工具**，不是**可多租户的记忆基础设施**。Thinkback 面向的是「自托管的治理控制平面」——两者用户画像根本不同。

---

## 4. 治理能力逐项盘点

判定标准：**有** = 源码/文档可验证的完整机制；**部分** = 有相关原语但不构成治理语义；**无** = 找不到任何实现或声明。

### 4.1 幂等键 / 写入去重 —— **无**

- `grep -rn "idempot|Idempot|dedup|Dedup|eventId|event_id"` 全仓库：只命中 `packages/tools/src/tools-shared.test.ts` 的 `deduplicateMemoriesForMode`——那是**读取侧**把 profile 和 search 结果里重复的事实合并显示，**与写入幂等无关**。
- MCP 工具注解里 `ADDITIVE_MEMORY_TOOL_ANNOTATIONS.idempotentHint = false`（`apps/mcp/src/server/tools/annotations.ts:15-20`）——**官方自己标注 add 不是幂等操作**。
- 唯一的写入去重原语是**文档 `id`**：「Reusing the same `id` later appends to that document instead of creating a new one」（`apps/docs/recall/memory-operations.mdx:39`）。这是**文档级 upsert**，不是记忆级幂等键。
- **无 `event_id` 锚点**（对照 Thinkback ADR-0008）。

### 4.2 删除一条记忆 / 用户 —— **部分（有 API，无承诺）**

**记忆级删除（有）**：
- REST：`DELETE /ns/{namespace}/memories`，body `{"ids": [...]}`，1–500 个（`apps/docs/recall/memory-operations.mdx:46-60`）
- 语义删除：`DELETE /ns/{namespace}/memories/semantic`，body `{"query": ..., "dryRun": bool}`，**dryRun 强制**，单次最多 100 条（`api-v5-memory-forgetting.mdx:22-32`）
- SDK：`supermemory.memories.forget(ns, {ids})` / `.forgetMatching(ns, {query, dryRun})`
- MCP：`forget_memory` 工具（`apps/mcp/src/server/tools/forget-memory.ts`），带 `DESTRUCTIVE_MEMORY_TOOL_ANNOTATIONS`

**用户级删除（有）**：
- `DELETE /ns/{namespace}` → 同步删除该 namespace 及其独占内容，返回 `status: "deleted"` + `deletedDocumentsCount` + `deletedMemoriesCount`（`api-v5-namespaces.mdx:38-46`）
- `DELETE /ns/{namespace}?moveTo=target` → 迁移后删除，返回 `202` + `operationId`（异步）
- ⚠️ **陷阱**：`api-v5-overview.mdx:9` 明确警告「`DELETE /ns/{namespace}` **ignores a JSON body**, so a `moveTo` sent in the body **permanently deletes the namespace instead of moving it**」——**误用即永久删除**。
- ⚠️ **共享文档保留**：`overview/security.mdx:60-62`「deletes the namespace, its namespace-owned memory records, and documents exclusive to it; **documents shared with other namespaces are retained**」→ **跨 namespace 共享文档不会随用户删除而清除**。
- ⚠️ `sm_project_default` namespace 不可删除（`overview/security.mdx:62`）。

**四档擦除承诺（Thinkback ADR-0001）——无**：
- 全仓库无任何「擦除等级 / erasure tier / 四档承诺」概念。
- 官方措辞只到「audit-friendly deletion paths」（`apps/docs/overview/use-cases.mdx:40`）这种营销话术层面。

### 4.3 物理擦除 —— **无（记忆是软删且保留）**

**决定性证据**：

1. `apps/docs/recall/memory-operations.mdx:51`：
   > "**Soft-delete memories by ID.** Forgotten memories are excluded from search results but **preserved**."

2. `packages/tools/src/tools-descriptions.ts:11`（SDK 工具描述，即面向 LLM 的契约）：
   > "Permanently delete a stored source document from the configured namespace. Memories extracted from that source are **soft-forgotten** so they no longer appear in profile or search; **they are not hard-deleted**."

3. `apps/docs/recall/search.mdx:203`：
   > "`include.forgotten` lets forgotten and expired memories **appear in results**."

4. `api-v5-content-management.mdx:57`：
   > "Memory lists return only the latest version of each memory and **hide forgotten memories**... Sending `include: {"forgotten": true}` **admits forgotten or expired rows**... they come back with `isForgotten: true`."

5. `api-v5-content-management.mdx:32`：
   > "**a forgotten memory, or one past its `forget_after`, is still returned with `isForgotten: true`**."

**结论**：**被"忘记"的事实仍在后端存储里，且可以通过一个 include flag 重新召回。** 这不是擦除，这是**软删 + 可恢复**。对照 Thinkback ADR-0001 的四档承诺（尤其是"物理擦除"档），supermemory **只能承诺第一档**。

- **原始字节是否消失**：无法验证（引擎闭源、托管版存储不透明）。**未核**。
- **向量是否清除**：未核。但因为 `include.forgotten` 能召回，且引擎在图上做版本链（`parentMemoryId`/`rootMemoryId`），**软删记忆的向量大概率仍在索引中**。这是**推断**（依据：软删 + 可召回 + 版本链结构），不是已验证事实。

### 4.4 保留期 / TTL / 遗忘衰减 —— **部分**

**有**：
- **记忆级过期**：`forgetAfter: string | null`（`api-types.ts:100`）+ `forgetReason`（`api-types.ts:101`）。到期后默认从搜索/列表排除（`search.mdx:203`）。
- **引擎自动遗忘的三条规则**（`graph-memory.mdx:135-141`）：
  - 时间型（temporary facts drop after they expire）
  - 矛盾型（updates win）
  - 噪声过滤
- **三类记忆的衰减语义**（`graph-memory.mdx:128-134`）：Facts 持久、Preferences 随重复增强、Episodes 会 decay。
- **引擎层 memory decay**：`forgetAfter` 由抽取模型决定（`packages/memory-graph/src/mock-data.ts:374` 显示 `forgetReason` 取值 `"superseded"` / `"user-requested"`）。

**无**：
- **无租户级 / 命名空间级保留策略**（不能配置「本 namespace 的记忆 90 天后强制删除」）。
- **无 TTL API / 字段**（`forgetAfter` 是引擎产物，不是调用方声明的策略）。
- **无保留期三段（active→cooling→purged）**（对照 Thinkback ADR-0010）。
- 全仓库 `retention` / `TTL` 命中全部是 **MCP 内部的缓存 TTL**（`API_KEY_CACHE_TTL_MS`、`GRANT_CACHE_TTL_MS`、`UPLOAD_SESSION_TTL_MS`、`CREDIT_REFUSAL_TTL_MS`），与记忆保留期无关。

### 4.5 审计日志 —— **无操作审计账本**

**有**：
- **请求日志**（`GET /v3/analytics/logs`）：`{id, createdAt, type, statusCode, duration, input, output}`（`apps/docs/overview/analytics.mdx:196-262`）。这是**运维调试日志**，不是审计账本。
- **组织级用量分析**：`per-key attribution`、成员维度统计。

**明确不构成审计账本（官方自述）**：
- `analytics.mdx:219`：「The ordinary request tracker **skips HTTP `402`, `404`, and `500` responses, so this is not a complete audit trail**.」
- `analytics.mdx:221`：「The current `/logs` handler filters by organization and time only; **it does not apply `type`, `statusCode`, or `keyId` filters**.」
- `analytics.mdx:221`：「Response data is **compacted**: strings, arrays, fields, and nesting can be truncated.」

**关键：审计责任被明确推给调用方**：
- `apps/docs/recall/memory-operations.mdx:165`：「The payload does not say which mode was sent, so **keep your own record of `dryRun` next to audit logs**.」
- `apps/docs/snippets/api-v5-memory-forgetting.mdx:89`：「**Persist the request mode alongside audit logs** for semantic operations.」

**无**：
- **无操作人（actor）字段**——日志里只有 `type`/`statusCode`/`keyId`，没有「谁以什么角色执行了什么」。
- **无 append-only / 哈希链 / 事件账本**。
- **无项目级审计账本**（对照 Thinkback）。

### 4.6 隔离 / 多租户 —— **有，但分层且部分付费墙**

**隔离原语**：**namespace**（v3/v4 叫 container tag）。每个 URL 都带 namespace：`/ns/{namespace}/...`（`AGENTS.md:74`「every write and every search names exactly one namespace, in the URL path. Never in the body or a header」）。

**强制点**：
- 服务端硬边界，跨 namespace 请求返回 `404`（`api-v5-content-management.mdx:32`「A memory from another namespace returns `404`」）
- API key scope：单 namespace 或 namespace 列表，可设只读（`apps/docs/authentication.mdx:49-61`）
- 组织成员级 namespace 授权（read/write per namespace）
- 越权 namespace → `403 Forbidden`；只读 namespace 上写入 → `403`（`apps/docs/concepts/container-tags.mdx:184-187`）
- `apps/docs/concepts/multi-tenancy.mdx:44`：「enforced at the data layer rather than in your application code」

**鉴权**：`Authorization: Bearer sm_...`（`AGENTS.md:72`「the only supported header」）。API key 格式 `/^sm_\S{17,}$/`（`apps/mcp/src/server/auth/index.ts:57`）。MCP 侧支持 JWT/OAuth（`jose` JWKS，`auth/index.ts:1-30`）+ `TransientAuthError` 区分「上游不可达」vs「token 无效」（`auth/index.ts:67-70`，注释明确说不能把网络问题报成 invalid_token）——**这一处做得很好**。

**付费墙**（`apps/docs/overview/billing.mdx:199`）：

| Feature | Free | Pro | Max | Scale | Enterprise |
|---|---|---|---|---|---|
| Restricted members (per-tag access) | — | — | — | **Yes** | **Yes** |
| Team management | — | Yes | Yes | Yes | Yes |
| Self-hosted in your own cloud | — | — | — | **Yes** | **Yes** |
| Custom metering / SSO / air-gapped | — | — | — | — | **Yes** |

→ **「受限成员（按 namespace 授权）」在 Free/Pro/Max 全部不可用**。多租户 RBAC 是 $399/月起。

**自托管版**：单租户单 key（`local-vs-enterprise.mdx:31`）。

### 4.7 诚实失败 —— **部分（API 层诚实，语义层缺失）**

**做对的**：
- **批量部分失败显式化**：`{count, matches, errors}`。`memory-operations.mdx:95`：「HTTP success does not imply every requested ID changed. **Check `errors`.**」
- **文档删除部分失败**：`api-v5-content-management.mdx:73-75`——处理中的文档进 `errors`（"Document is still processing"）。
- **异步处理状态分离**：`system.status`（queued/extracting/chunking/embedding/indexing/done/failed）与 `system.dreamingStatus`（dreaming/done）**两个独立状态机**（`api-v5-content-management.mdx:18-24`）。文档 `status: done` 时记忆可能还没抽完——这个区分做得很细。
- **MCP 写阻断**：`apps/mcp/src/server/space.ts:83-87` `writeBlockedReason()` 给出可操作的原因文案。
- **MCP 不重试已提交的 mutation**：`apps/mcp/src/server/client/index.ts:317` 注释「Retrying a committed mutation can turn its success into a misleading not-found result.」——`forgetByIds` 用 `{ maxRetries: 0 }`。
- **不解析即失败**：MCP 的 `add_memory` 对未知 action 报错而非静默忽略（`apps/mcp/src/server/tools/add-memory.ts:43-51`）。

**缺失的**：
- **无 `degraded` 语义**：全仓库 `degraded` 零命中（只有 `apps/mcp/src/widget/hooks/useViewState.ts:7` 的 "ontoolinputpartial" 无关命中）。
- **无 `degradation_reasons`**（对照 Thinkback ADR-0001）。
- **无写入后回读校验**：文档给了 `dreamingStatus` 让调用方自己轮询，但**没有「写完立即回读验证记忆真的落库且可检索」的机制**——调用方要自己写轮询逻辑（`api-v5-document-ingestion.mdx:111` 明确要求「poll the returned document IDs until `system.status` is `done`」）。
- **无事实归属校验**：无「这条记忆由哪个 source document 支撑」的可验证承诺字段。
- **无「写入失败报成功」的防护**：`add_memory` 返回 `success: true` 时文档只是 `accepted`（`add-memory.ts:66-68` message 明确说 "Memories are extracted in the background"）。这不算谎报，但 `success: true` 的语义是「已受理」而非「已生效」——**调用方必须自己解析 `status`/`dreamingStatus`**。

### 4.8 幂等锚点 event_id（ADR-0008）—— **无**（同 4.1）

### 4.9 策略版本 / 抽取规则版本 —— **无**

- 全仓库 `policyVersion` / `policy_version` / `extractionVersion` / `rulesVersion` **零命中**。
- 记忆字段里唯一的「版本」是 `version: number`——那是**事实的版本**（fact revision），不是**产生它的策略的版本**。
- `isInference` + `forgetReason` 记录了「怎么来的」和「为什么忘」，但不记录「按哪版规则抽的」。
- **抽取规则本身是 proprietary 模型**（`overview.mdx:33-36`），版本不可查、不可固定。

### 4.10 类型系统：加记忆类型要改代码吗？—— **要（且不能只改代码）**

- 三种类型（Facts / Preferences / Episodes）是 `graph-memory.mdx:128-134` 表格里的**硬编码语义分类**，由后端抽取模型判定。
- 加新类型需要：改后端抽取模型 + 改后端存储的 `isStatic`/decay 语义。**不是配置驱动**。
- **对 Thinkback 的意义**：Thinkback 的记忆类型注册表（ADR-0012/0014）是**配置驱动**的治理资产——用于路由到不同引擎、按类型施加不同策略。supermemory 的类型是**引擎内部的抽取产物**，不是可用于策略分派的句柄。
- **其他可配置项**（`supportingContext` / `group` / `metadata` / `taskType` / `dreaming`）都是**输入侧提示与检索过滤**，不是策略。

### 4.11 数据分类与敏感信息过滤 —— **无**

- 全仓库 `redact|pii|sensitive|classification|classify|moderation|content safety|guardrail|write-gate` **零治理相关命中**（唯一命中是 S3 连接器的 `secretAccessKey` 凭据处理，与内容无关）。
- **无内容安全 write-gate**（对照 Thinkback 的 write-gate）。
- **无数据分类四档 + 服务端判定权**（对照 Thinkback ADR-0002）。
- **无「写入前拒绝」的能力**：API 只接受内容然后抽取，没有 pre-write 分类/拒绝路径。
- 相关的只有 `isInference` + 人工审核队列（`apps/docs/recall/memory-review.mdx`）：approve / decline / undo，`decline` 会置 `isForgotten`。这是**后置人工审核**，不是**前置策略闸门**。
- **合规声明是托管版的**：SOC 2 Type II / GDPR / HIPAA BAA（`overview/security.mdx:14-20`），HIPAA BAA 是 "Cloud-only unless you self-host under your own controls"。

### 4.12 汇总表

| 治理能力 | 判定 | 一句话证据 |
|---|---|---|
| 幂等键 / 写入去重 | **无** | 只有文档 `id` upsert；`idempotentHint=false` |
| 记忆级删除 API | **有** | `DELETE /ns/{ns}/memories`（软删） |
| 语义删除 + dryRun | **有** | `DELETE /ns/{ns}/memories/semantic`，dryRun 强制 |
| 用户级删除 API | **有** | `DELETE /ns/{ns}` → `deletedMemoriesCount` |
| 删除后向量/原文处理 | **无承诺** | 「not hard-deleted」；`include.forgotten` 可召回 |
| **四档擦除承诺（ADR-0001）** | **无** | 无此概念 |
| 物理擦除 | **无** | 软删 + preserved + 可召回 |
| 保留期 / TTL | **部分** | `forgetAfter`（引擎决定），无租户级策略 |
| 遗忘衰减 | **有（引擎层）** | Facts/Preferences/Episodes 三种衰减语义 |
| 操作审计账本 | **无** | 请求日志「not a complete audit trail」，审计责任外推给调用方 |
| 记操作人 | **无** | 日志无 actor 字段 |
| 隔离 / 多租户 | **有** | namespace 硬边界，跨 ns 404，越权 403 |
| 多租户 RBAC | **付费墙** | Restricted members 仅 Scale/Enterprise |
| API key / scoped key | **有** | 单 ns 或列表，可只读 |
| 诚实失败（部分失败显式） | **有** | `{count, matches, errors}` |
| 诚实失败（degraded 语义） | **无** | 无 `degraded` / `degradation_reasons` |
| 写入后回读校验 | **无** | 需调用方自行轮询 `dreamingStatus` |
| 事实归属校验 | **无** | 仅「最近一份 source document」 |
| 策略版本 / 抽取规则版本 | **无** | 无版本字段 |
| 类型系统可配置 | **无** | 三类硬编码于后端模型 |
| 数据分类 / 敏感信息过滤 | **无** | 无 pre-write 闸门 |
| 记忆类型注册表 | **无** | 类型是抽取产物，非治理句柄 |
| 引擎可插拔 + 能力声明 | **不适用** | 引擎闭源，无法声明能力 |

**治理能力总计：0 项"有"，9 项"部分"，10 项"无"。**

---

## 5. benchmark 主张的核实

### 5.1 README 的三个数字，在仓库和官网都找不到出处

README 头条（`README.md:33` 与 `:379`）：
> "**95% Recall@15 with a 99.4% context reduction**" /
> "On LongMemEval, supermemory reaches **95% Recall@15 while adding only ~720 tokens of context — a 99.4% context reduction** (99.6% at @10, 99.8% at @5). Recall by category: Knowledge Updates 99%, Assistant recall 100%, User recall 97%, Multi-session 93%, Temporal Reasoning 91%, Preference 90%."

**检索结果**：
- `grep -rn "Recall@15\|95%\|99.4" README.md apps/docs/` → **只命中 README.md:33 和 README.md:379 两处**，docs 目录零命中。
- `grep -rn "Recall@\|recall@\|@15" apps/docs/` → 零命中（唯一命中是 `apps/docs/migration/tools-v3-upgrade.mdx:12,15` 的 "3.0"/"2.x" 版本号，无关）。
- 官网 `https://supermemory.ai/research` 与 `https://supermemory.ai/research.md` → **无 "Recall@15"、无 "99.4"、无 "720"**（`grep -ciE` 检验）。
- `supermemoryai/memorybench` 仓库 → `grep -rn "720\|99.4\|context reduction"` → **无相关命中**。

**且仓库内同一节存在第三个数字**：`README.zh-CN.md:299` 写 LongMemEval = **「81.6%——第 1」**。英文 95% / 中文 81.6% / 官网 94.0% —— **三个互不相同的数字，都声称是同一个 benchmark 的第一**。

### 5.2 官方 research 页的真实数字（2026-11 run）

`https://supermemory.ai/research/runs/longmemeval/`：

| 项 | 值 |
|---|---|
| **Score** | **94.0%** |
| Judge | `gpt-4o-2024-08-06`，LongMemEval 作者原版 `evaluate_qa.py` |
| Answering model | Claude Sonnet 5.5 |
| Tokens sent to model | **5,012** |
| Median search latency | 488 ms (P95 669 ms) |
| History | 103,437 tokens / 48 sessions |
| **Search** | "One hybrid search per question, **30 results**. The query is the question, unchanged." |
| Reader | "Claude Sonnet 5.5, one call, from the search results only." |
| 存储 | "Every session, in order, through the public API." |

**`30 results`，不是 15。** README 的 "Recall@15" 与官方 run 的检索参数（30）不符。

LoCoMo（`https://supermemory.ai/research/runs/locomo/`）：
- Score **93.0%**，1,540 题（category 1–4），Claude Sonnet 5.5 answering，judge 同上，"One hybrid search per question, **30 results**"
- 对比 Mem0 v3 = 91.6%（**Mem0 自有 run，gpt-5 answering and judging**）

### 5.3 ⚠️ 口径不可比：supermemory 94.0% vs mem0 92.5/94.4

这是本次审计要求的关键判定，结论是：**分两层看，且两层都有问题。**

**第一层：supermemory 官方 research 页的 94.0% 与 mem0 的 92.5 大体可比，但有两个明示的不可比因素。**

- **可比部分**：都是 **QA accuracy / LLM-judge 正确率**，都在 LoCoMo category 1–4 / LongMemEval-S 的题集上。
- **不可比因素 1（supermemory 自己披露）**：
  > "**Readers, judges and context budgets vary.**"（research 页顶部）
  > "Grey points are other parties' own published figures, **not runs under our setup**."（每个对比表下方）
  → 对比表里的 Mem0 数字来自 **Mem0 2025 论文 Table 2，gpt-4o-mini answering**，而 supermemory 用 **Claude Sonnet 5.5 answering**。**回答模型不同 → 分数不可直接比。** supermarket 自己的表格里也承认这点（用灰色区分）。
  → 值得注意的是，research 页把 Mem0 换成了 **Mem0 v3 93.4%**（"its own run, gpt-5 answering and judging"，2026-04 的 Mem0 结果文件）——**这才是同口径的对照**，此时 supermemory 94.0% 领先 **0.6 个百分点**，不是"遥遥领先"。
- **不可比因素 2（prompt tuning on eval set）**：
  > "supermemory: Claude Sonnet 5.5 answering. **Prompts were tuned on 31 of these questions. Without them: 94.2%.**"（LongMemEval run 页）
  > "**Prompts were tuned on 152 of these questions. Without them: 92.6%.**"（LoCoMo run 页）
  → **在评测集上调过 prompt**。supermemory 诚实披露了这一点并给出了未调参的数字（94.2% / 92.6%），这是加分项。但 152 题的调参面在 1,540 题上占 ~10%，仍是评测污染风险。

**第二层：README 的 "95% Recall@15" 与 mem0 的 92.5 完全不可比。**
- 指标不同：Recall@15（检索层指标）vs 92.5（QA 正确率）。
- `Recall@k` 在 memorybench 里的实现是 `relevantRetrieved > 0 ? 1 : 0`（`memorybench/src/orchestrator/phases/retrieval-eval.ts:126`），**与 `hitAtK` 逐位相同**，且默认 `k = 10`（同文件 `:88` `k: number = 10`）。它**无法**产出「Recall@15 = 95%」这种数字。
- README 的分项数字（Knowledge Updates 99%、Assistant 100%、User 97%、Multi-session 93%、Temporal 91%、Preference 90%）与官方 run 页的分项（Single-session user 94.3%、Preference 100%、Assistant 98.2%、Multi-session 88.7%、Temporal 95.5%、Knowledge update 94.9%）**逐项都对不上**，且**顺序都不同**。→ README 那一段引用的是**另一轮、更早的、口径不同的 run**。

**结论**：
> 「#1 on every major AI memory benchmark」在 **LoCoMo 与 LongMemEval-S 上成立但需限定条件**（对手是各方的自报数字，reader/judge 不同；Mem0 v3 同口径下领先 0.6pp；评测集上调过 prompt）。
> **在 ConvoMem 上无法核实**（§5.5）。
> **README 的 "95% Recall@15 / 99.4%" 一组数字无法对应到任何可复现的产物，且与项目自己的其他数字矛盾。**

> **[复核补记 — 上级会话核实]**：初稿写作「在仓库、官网、memorybench 三处均无出处」，**前半句不准确** —— 这组数字**确实写在仓库里**：`README.md:33`（头条）与 `README.md:379`（正文段，含 99.6% @10 / 99.8% @5 与六个分项）。**准确表述是「有出处但不可复现」**：数字在 README 里，没有对应的 run 产物、没有评测代码、且与项目自己的其他数字互相矛盾。**且矛盾不止一处**：
> - **中英文 README 数字不同**：中文 `README.zh-CN.md:299` 的表格写 LongMemEval「**81.6%**——第 1」，英文 README 的同一张表（`:375`）只写「**#1**」不带数字，正文段落（`:379`）却写「95% Recall@15」。**81.6%（QA 口径）与 95%（Recall@15 检索口径）被并列在同一份 README 里，读者无法分辨自己看的是哪个。**
> - **分项对不上官方 run 页**（初稿已指出，此处保留）：README 的六个分项（Knowledge Updates 99% / Assistant 100% / User 97% / Multi-session 93% / Temporal 91% / Preference 90%）与官方 run 页分项（Single-session user 94.3% / Preference 100% / Assistant 98.2% / Multi-session 88.7% / Temporal 95.5% / Knowledge update 94.9%）**逐项不同且顺序不同**。
> - **memorybench 的 `recallAtK` 产不出这种数字**：实现是 `relevantRetrieved > 0 ? 1 : 0`（与 `hitAtK` 逐位相同，默认 k=10），无法表达「Recall@15 = 95%」。
> - 结论不变：**「#1」在 LoCoMo 与 LongMemEval-S 上成立但需限定条件；在 ConvoMem 上无法核实；README 的 95%/81.6% 这组数字不能作为选型依据。**

### 5.4 有没有第三方复现？

| benchmark | 复现情况 |
|---|---|
| **SWE-ContextBench** | ✅ **真第三方**。arXiv:2602.08316《SWE Context Bench: A Benchmark for Context Learning in Coding》，作者 Jiayuan Zhu 等 12 人（与 supermemory 无关），v3 2026-05-06。research 页标注 "Run by the paper's authors"——**由论文作者自己跑，supermemory 30.30% > No memory 26.26% > Mem0 24.24%**。这是唯一一个**独立第三方运行**的背书。 |
| **LongMemEval-S** | ❌ **自测**。supermemory 自己跑（"This run, November 2026"）。对比项 Honcho / Mem0 v3 是**各自自有 run**，Zep / Full context 是论文数字。 |
| **LoCoMo** | ❌ **自测**。同上。 |
| **BEAM / ATM-Bench / DolphinBench** | ❌ 自测（且 BEAM 有 supermemory 自己审计出 51 处缺陷后重算，见 research.md 第 7 条） |
| **ConvoMem** | ❌ **无任何公开 run**（见下） |

**memorybench 框架的开放性**：MIT 许可、342 stars（`gh api repos/supermemoryai/memorybench`），公开了 protocol pin（sha256 锁定的评测脚本、数据集版本）、`dev_unit_keys`（调参用的问题 id 明确列出）、`judge_runs`、以及 `deviations()` 数组。**这是本次审计中看到的最专业的评测工程实践**，包括把「我偏离了官方指标」写成机器可读的结构化字段。

但注意：memorybench 仓库**没有提交任何结果数据**（`find . -name "*.json" | grep -i result` → 无输出），所有数字只发布在官网。

### 5.5 ConvoMem：「#1」在公开页上无任何数据支撑

- `https://supermemory.ai/research`（及 `.md` twin）→ **"ConvoMem" 出现 0 次**。
- `https://supermemory.ai/research/runs/locomo/` → 0 次；`/runs/longmemeval/` → 0 次。
- 唯一出现处 `https://supermemory.ai/research/independent/`：只有一张三行小表：
  ```
  Benchmark   Rank
  LoCoMo      #1
  ConvoMem    #1
  SWE-ContextBench, February 2026  → (Read the paper ↗)
  ```
  **ConvoMem 连一个分数都没有，只有 "#1" 这个断言。**
- README.md:377 与 README.zh-CN.md:301 都写「ConvoMem — #1」。
- memorybench 里有 `src/benchmarks/convomem/` 适配器（`index.ts` + `types.ts`），但**没有 protocol.ts、没有 pins.toml、没有 configs/**——对比 longmemeval 和 locomo 都有完整的 `protocol.ts` + `PROTOCOL.md` + `pins.toml` + 7 个 configs。→ **ConvoMem 适配器是未完成的**。

**判定**：README 的「#1 on every major AI memory benchmark — LongMemEval, LoCoMo, and **ConvoMem**」中，ConvoMem 这一项**在公开渠道完全无数据**，**未核**。

---

## 6. 与 Thinkback 的关系

### 6.1 功能重叠

| 能力 | supermemory | Thinkback |
|---|---|---|
| 记忆抽取（facts / preferences / episodes） | ✅ 引擎级，proprietary 模型 | 走 ADR-0016 端口 |
| 矛盾解析（updates 关系） | ✅ `updates` + `isLatest` | ADR-0006 抑制防复活（策略层） |
| 知识图谱 / 关系链 | ✅ `extends` / `derives` | — |
| 版本链 | ✅ `version` / `parentMemoryId` / `rootMemoryId` | ADR-0009 策略版本（不同语义） |
| 用户 profile（static/dynamic） | ✅ ~50ms | — |
| 混合检索（RAG + memory） | ✅ | — |
| 软删 + 过期 | ✅ `isForgotten` / `forgetAfter` | ADR-0010 保留期三段（更严） |
| 语义删除 + dryRun 预览 | ✅ | — |
| namespace 隔离 | ✅ | ADR-0002 服务端判定权（更严） |
| scoped API key | ✅ | — |
| 人工审核队列（approve/decline/undo） | ✅ `isInference` | — |
| Connectors / 多模态抽取 | ✅ 托管版独占 | — |

### 6.2 Thinkback 多出来的（supermemory 完全缺失）

| Thinkback 资产 | supermemory 判定 |
|---|---|
| ADR-0001 四档擦除承诺 | **无**（且物理擦除不存在） |
| ADR-0002 数据分类四档 + 服务端判定权 | **无** |
| ADR-0006 抑制防旧事实复活 | **无显式抑制态**（有 `updates`+`isLatest`，但语义不同：引擎自动判定 vs 策略显式声明） |
| ADR-0008 事件契约幂等锚点 `event_id` | **无** |
| ADR-0009 策略版本随每条记忆留存 | **无** |
| ADR-0010 保留期三段 | **无**（仅单点 `forgetAfter`） |
| ADR-0012/0014 记忆类型注册表（配置驱动） | **无**（三类硬编码于后端模型） |
| ADR-0016 引擎可插拔 + 能力声明 | **不适用**（引擎闭源，无法声明能力） |
| 诚实失败契约（`degraded` + `degradation_reasons` + 写入后回读校验 + 事实归属校验） | **无** |
| 内容安全 write-gate | **无** |
| 项目级审计账本 | **无** |
| bitemporal（`valid_at` / `invalid_at`） | **无** |

### 6.3 supermemory 有治理层吗？——**没有，而且这不是能力差异，是层次差异**

**supermemory 的层次是「引擎 + 应用」**：
- 它做的是**记忆是怎么产生的、怎么组织的、怎么被检索的**（抽取、关系、版本、衰减、profile、混合检索）。
- 它**不做**「这条记忆能不能被写、谁能写、写了归谁管、什么时候必须消失、消失到什么程度、这次写失败了没有」。

**Thinkback 的层次是「治理控制平面」**：
- 它做的是**记忆应该被怎么管**（写入准入、分类判定、保留策略、擦除承诺、审计、失败诚实性、引擎可替换）。

**两者是上下层，不是同层。** 但有一个重要限定：

> **supermemory 不能直接作为 ADR-0016 的引擎端口接入。** 原因不是「它没有治理」（那是设计定位），而是：
> 1. **自托管引擎闭源**（`overview.mdx:20`），无法审计、无法声明能力、无法在治理失败时降级到别的引擎。
> 2. **它自带一层治理**（namespace 隔离、scoped key、soft-delete、审计队列），虽然弱，但**存在**。这意味着 Thinkback 若在其上叠治理，会出现**双层策略冲突**（例如 Thinkback 说「物理擦除」，supermemory 说「preserved + 可 include.forgotten 召回」——**上层承诺无法在下层兑现**）。
> 3. **写路径不可插桩**。Thinkback 的「写入后回读校验」「事实归属校验」需要在写路径上有钩子；supermemory 的写是异步 pipeline（`status → dreamingStatus`），后端闭源，无法插入校验点。
> 4. **记忆级删除不可回滚**：软删 + 可召回，意味着上层的「已擦除」承诺在 supermemory 侧无法成立。

**若要用 supermemory 的记忆抽取能力，唯一现实的接法是：**
- 走**托管 API**（付费、可审计其 HTTP 契约，但无法审计其内部行为；且只能拿到 `memory` 文本 + `isStatic`/`isLatest`/`isForgotten`/`forgetAfter` 等字段，**拿不到** `version`/`parentMemoryId`/`rootMemoryId` 之外的治理所需元数据，也不能设置任何策略字段）；
- 或者走**自托管二进制**（本地、可控性高，但**引擎不可审计**，且抽取质量低于托管版，benchmark 数字不成立）；
- 两种接法下，**Thinkback 的四档擦除承诺都不能延伸到 supermemory 侧**——只能声明「由 supermemory 托管的记忆，其存储与擦除由 supermemory 决定，Thinkback 不做保证」。

**竞争关系判定**：
- **不是同一层的竞争。** supermemory 抢的是「AI 记忆基础设施」的心智与默认位置（32k stars、插件矩阵、MCP、console），Thinkback 抢的是「合规/治理/可审计」的心智。
- **真正的风险不在功能重叠，在定位外溢**：如果采购方认为「supermemory 已经是 memory engine 且 SOC2 + GDPR + 自托管二进制都有了」，那治理需求会被认为「已被覆盖」。**supermemory 的 Security 页面确实在主打这个**（`overview/security.mdx` 整页 + 「audit-friendly deletion paths」+ `use-cases.mdx:40`）。
- **Thinkback 的反制点应该是**：把「擦除承诺的可验证性」做成**可被检验的产品特性**——四档承诺 + 物理擦除证明 + 写入后回读校验 + 审计账本——并**明确说明为何 `isForgotten + preserved` 不是擦除**。supermemory 的软删可召回特性，恰好是 Thinkback 最容易证明差异的地方。

---

## 7. 反面证据：README / 营销宣称 vs 源码实际

### 反差 1 —— 「open source」与「self-host」

| 宣称 | 实际 |
|---|---|
| README.md:14 链接「Self-host」；README.md:346「State-of-the-art memory, **on your machine**. One binary. **Zero config.**」；repo 描述 "can be run fully locally" | `overview.mdx:20`：**「the downloadable self-hosted server binary is built from a separate, non-public codebase」**；`:65`：**「The server binary is not open source」**。仓库内 0 行引擎/存储源码，无 SQL/schema、无向量库依赖。GitHub Release 只有 270–311 MB 预编译二进制 + Docker 镜像，**无 source tarball、无 build target**。 |
| **实际含义** | 「开源」指的是 **SDK + 集成 + MCP server + 文档**（22.9k 行 TS + 14k 行 Python + 25.7k 行 mdx），**不是记忆引擎**。这个仓库**无法用于审计 supermemory 的记忆行为**，也无法 fork 改造。 |

### 反差 2 —— 「#1 on every major AI memory benchmark」

| 宣称 | 实际 |
|---|---|
| README.md:32「**#1 on every major AI memory benchmark** — LongMemEval, LoCoMo, and ConvoMem」；README.md:33「**95% Recall@15 with a 99.4% context reduction**」 | ① 官网 research 页**无 ConvoMem 任何数据**（`grep -c ConvoMem` = 0；仅 `/research/independent/` 有一行 "#1" 断言，无分数）。② 官网官方 run 是 **94.0% accuracy / 30 results / 5,012 tokens**，与 README 的 "95% Recall@15 / 720 tokens" **既不同指标也不同数值**。③ README.zh-CN.md:299 同一节写 **81.6%**。④ "Recall@15" 在仓库、官网、memorybench **三处零命中**。⑤ memorybench 的 `recallAtK` 实现是 `relevantRetrieved > 0 ? 1 : 0`（= hitAtK，k 默认 10），**产不出这个数**。⑥ 对比表里的 mem0 数字来自 **Mem0 2025 论文、gpt-4o-mini answering**，supermemory 自己用 **Claude Sonnet 5.5 answering**——research 页明写 "Readers, judges and context budgets vary"、灰色柱是 "not runs under our setup"。⑦ 长文还披露 **在评测集上调过 prompt**（LongMemEval 31 题、LoCoMo 152 题）。 |
| **实际含义** | 「#1」**部分成立但需三重大限定**（对手是各方自报数 / reader-judge 不同 / 评测集调参）。README 头条那组数字**不可复现、不可追溯**。**ConvoMem 一项完全无据。** |

### 反差 3 —— 「忘记」≠「擦除」

| 宣称 | 实际 |
|---|---|
| README.md:330 的 API 表把删除列为 `client.memories.forget(namespace, { ids })` → `DELETE /ns/{namespace}/memories`，语义词是 "Forget"；`apps/docs/overview/use-cases.mdx:40` 宣称 "**audit-friendly deletion paths**"；`overview/security.mdx` 整页讲 GDPR "support for access and **erasure** workflows" | ① `memory-operations.mdx:51`：**「Soft-delete memories by ID. Forgotten memories are excluded from search results but preserved.」** ② SDK 工具描述（`tools-descriptions.ts:11`）：**「Memories extracted from that source are soft-forgotten... they are not hard-deleted.」** ③ `search.mdx:203`：`include.forgotten` 让已忘记的记忆**重新出现在结果里**。④ `api-v5-content-management.mdx:32,57`：已忘记的 memory 仍可被 `GET /memories/{id}` 取回，`include:{"forgotten":true}` 可让列表返回它们。⑤ **跨 namespace 共享文档在用户删除时保留**（`security.mdx:60-62`）。⑥ 全仓库**无四档擦除承诺、无物理擦除、无 purge API**。 |
| **实际含义** | 「erase」在 supermemory 语义里 = **从检索结果中隐藏**，且**可被一个 flag 召回**。GDPR 语境下这是**访问权撤销**，不是**数据擦除**。Thinkback 若主张「可验证的四档擦除」，这里是**最容易做出硬差异**的地方。 |

### 反差 4 —— 「同一 API，本地即企业版」

| 宣称 | 实际 |
|---|---|
| README.md:370「**Same API as the platform** — prototype locally, ship on the hosted platform by changing `baseUrl`」；`overview.mdx:70`「The self-hosted server speaks the same API as the hosted platform」 | API **形状**相同，**能力**不同：① 抽取模型不同（proprietary vs 你的模型）——`overview.mdx:33-36`；② **Connectors / MCP / 管理规模** 三项平台独占（`configuration.mdx:134-140`）；③ **认证模型不同**：本地 = 单租户单 key（`local-vs-enterprise.mdx:31`），平台 = 组织 + 成员 + 角色 + scoped key；④ **10,000 文档上限**（`overview.mdx:65`）；⑤ **无 per-namespace 受限成员**（该能力在托管版还得 Scale 起）；⑥ **v0.0.8 及更早版本绑定所有网卡且隐式本地认证**，官方文档警告「**Do not expose them; upgrade**」（`configuration.mdx:22`）——**一个真实的自托管安全陷阱**。 |
| **实际含义** | "Same API" 指的是**路由与请求体形状**。**数据驻留、能力集、认证模型、抽取质量全都不同**。 |

### 反差 5 —— 「完全离线」

| 宣称 | 实际 |
|---|---|
| `overview.mdx:39` 标题「**Runs fully offline**」；README.md:344「**run fully offline with Ollama**」 | ① **URL 摄取永远需要 Firecrawl（云）**——`overview.mdx:47`：「Webpage ingestion sends the URL to Firecrawl and needs `FIRECRAWL_API_KEY`; use local text inputs for offline operation.」② **PDF 提取需要 `GEMINI_API_KEY`**，图片/视频需要 Gemini 或 Vertex——`configuration.mdx:56-57`。③ 首次运行需下载 embedding 模型。④ **遥测默认开启**（需 `SUPERMEMORY_DISABLE_TELEMETRY=1`）。⑤ 安装器把明文 key 写 `~/.supermemory/env`，官方承认「A failed migration or removal can **leave the plaintext file in place**」（`configuration.mdx:12-13`）。 |
| **实际含义** | 「离线」= **文本记忆路径可离线**。PDF/图片/URL 三条常用路径**必须有云端第三方**。这不是欺骗，但也不是「fully offline product」。 |

### 反差 6 —— 「治理能力」的营销措辞

| 宣称 | 实际 |
|---|---|
| `use-cases.mdx:40`：「Contracts and policy corpora with **strict isolation and audit-friendly deletion paths**」；`analytics.mdx` 提供 `/logs` 端点；`memory-operations.mdx:165` 提到 "audit logs" | ① 官方自己说请求日志「**is not a complete audit trail**」（`analytics.mdx:219`）、**跳过 402/404/500**、响应数据被截断、**不支持按 type/statusCode/keyId 过滤**。② "audit logs" 一律指**调用方自己维护的**日志——`memory-operations.mdx:165`「**keep your own record** of `dryRun` next to audit logs」、`api-v5-memory-forgetting.mdx:89`「**Persist the request mode alongside audit logs**」。③ 无 actor/操作人字段、无 append-only、无哈希链。 |
| **实际含义** | supermemory **把审计责任外推给了调用方**。它提供的是「便于你自己建审计的删除流程」，不是「提供审计」。Thinkback 的项目级审计账本是**净增量**。 |

---

## 8. 未核事项

1. **托管版物理擦除的真实行为**：supermemory 删完后，原始字节 / 对象存储 / 向量索引是否真的消失？引擎闭源、存储不透明，**未核**。已核的只有公开契约层面：软删 + preserved + `include.forgotten` 可召回。
2. **自托管二进制的内部实现**：270–311 MB 单文件内嵌了什么引擎（是否 SQLite + 自研向量索引？）、加密快照格式、是否有可审计接口——**未核**（无源码、无符号、审计仅限二进制字符串）。
3. **ConvoMem 的实际分数与对手**：**未核**（公开渠道零数据）。
4. **「95% Recall@15 / 99.4% context reduction」的历史出处**：可能来自一个更早的内部 run（README.zh-CN.md:299 的 81.6% 提示存在多轮口径）。**未核**（仓库无 git 历史——浅克隆，commit 仅 1 条）。
5. **第三方对 supermemory 记忆质量的独立评测**：除 SWE-ContextBench 外**未核**。memorybench 的结果是自跑。
6. **托管版「Legal → DPA」与 SOC 2 报告的实际可得性**：文档说 Scale/Enterprise 可申请（`security.mdx:22`），**未核**。
7. **supermemory 的实际财务可持续性**：商业闭源引擎 + 付费 API，**未核**。星数（32,214）与 100+ contributors 是活跃信号，但「核心不开放」长期看是风险。

---

## 9. 对 Thinkback 的可执行结论

### 9.1 定位判定

**supermemory 不是 Thinkback 的同层竞争者。** 它是**引擎 + 应用层**的产品；Thinkback 是**治理控制平面**。功能重叠集中在「记忆怎么存取」，而 Thinkback 的核心资产（擦除承诺、分类判定、幂等锚点、策略版本、保留期、审计账本、诚实失败契约、引擎可插拔）在 supermemory 里**一项都不存在**。

### 9.2 对 ADR-0016 的影响

**不要把 supermemory 列为 ADR-0016 的引擎端口候选。** 理由按优先级：
1. 引擎闭源 → 无法实现「能力声明」与「治理失败时降级」。
2. 它自带弱治理层 → 上层承诺（尤其物理擦除）**无法在下层兑现**。这是**架构性冲突**，不是能力不足。
3. 写路径不可插桩 → 无法实现「写入后回读校验」和「事实归属校验」。

**可行的替代路径**（若 Thinkback 需要一个强抽取引擎）：
- 优先看**引擎源码可得**的项目（mem0 / Hindsight / Zep Graphiti —— 按 Thinkback 既有 landscape 文档的结论，mem0 在「引擎侧无租户概念」，这恰好使 Thinkback 的治理层可以干净地叠加）。
- supermemory 只在「**接受托管、接受不可审计、接受软删不可擦除**」的前提下作为**可选 provider 插件**存在，且**必须在产品文档里显式声明该 provider 不满足 Thinkback 的擦除承诺**。

### 9.3 竞争话术（可直接用的事实）

对采购方/评审最有说服力的不是「supermemory 没有治理」，而是**这三个可当场验证的技术事实**：
1. `include.forgotten` 一个 flag 就能让被"忘记"的事实**重新出现在搜索结果里**（`search.mdx:203`）——所以它的 "erase" 是**可撤销的**。
2. 官方 SDK 工具描述自己写着记忆「**are not hard-deleted**」（`tools-descriptions.ts:11`）。
3. 官方文档写着审计日志「**is not a complete audit trail**」，并把审计记录的责任推给调用方（`analytics.mdx:219`、`memory-operations.mdx:165`）。

这三条都能在 5 分钟内被第三方复核，且**直接命中 Thinkback ADR-0001 的四档承诺**与「项目级审计账本」。

### 9.4 需要修正的既有认知（针对 Thinkback 内部文档）

- 若 Thinkback 内部文档（如 `docs/research/2026-11-01-memory-oss-landscape.md`）把 supermemory 归入「开源可自托管」象限，需要修正为「**SDK 层开源 / 引擎层闭源 / 自托管为预编译二进制**」。该 landscape 文档当前**完全没有提到 supermemory**（`grep -n supermemory` 零命中），本次审计应作为补充。
- mem0 的 92.5 / 94.4（landscape 文档 L690）与 supermemory 的 94.0 **不是同一口径**：前者是 mem0 自报 QA 分数，后者是 supermemory 自报 QA 分数但**对手数字来自 mem0 2025 论文且 answering 模型不同**。跨项目的「第一」比较需要统一到 memorybench 的 protocol 层（双方在同一 runner、同一 judge、同一 reader 下跑）。

---

## 附录 A：本次运行的命令清单（可复现）

```bash
# 结构与代码量
find packages -name "*.ts" -not -path "*/node_modules/*" | xargs wc -l        # 22,938
find packages -name "*.py" | xargs wc -l                                      # 13,998
for d in packages/*/ apps/*/; do find "$d" -name "*.ts" ... | xargs wc -l; done
find . -type f \( -name "*.sql" -o -name "schema.prisma" -o -name "drizzle*.ts" \)   # 无输出
grep -rniE "pgvector|postgres|qdrant|neo4j|redis|sqlite" apps/ packages/        # 无实现依赖

# 许可与治理
gh api repos/supermemoryai/supermemory/license --jq '.license.spdx_id, .path'   # MIT, LICENSE
find . -iname "LICENSE*" -not -path "*/node_modules/*"                          # 5 个，全 MIT/Apache-2.0
ls CLA*                                                                          # 只有 CLAUDE.md，无 CLA

# 活动
gh api repos/supermemoryai/supermemory --jq '"stars=\(.stargazers_count) ..."'   # 32214, MIT, pushed 2026-12-15
gh api "repos/.../releases/tags/server-v0.0.9" --jq '.assets[] | ...'            # 9 个资产，无 source
gh api "repos/.../commits?per_page=15" --jq '.[] | "\(.commit.author.date[0:10]) ..."'

# 治理项缺失验证
grep -rniE "bitemporal|valid_at|invalid_at|validAt|invalidAt" .                 # 零命中
grep -rniE "policyVersion|extractionVersion|rulesVersion" .                      # 零命中
grep -rniE "redact|pii|classification|moderation|guardrail|write-gate" .         # 零治理命中
grep -rniE "degraded|degradation_reasons" .                                     # 零命中
grep -rn "idempot\|eventId\|event_id" .                                         # 仅读取侧 dedup

# benchmark
curl -sL https://supermemory.ai/research.md        # 94.0% / 93.0% / 无 ConvoMem
curl -sL https://supermemory.ai/research/runs/longmemeval/   # 30 results, 5,012 tok, 94.0%
curl -sL https://supermemory.ai/research/runs/locomo/         # 30 results, 93.0%, 152 题调参
grep -rn "Recall@15\|99.4\|720" README.md apps/docs/    # 只命中 README.md:33,379
grep -rn "720\|99.4\|context reduction" /tmp/research/mb/ # 零命中
sed -n '120,130p' /tmp/research/mb/src/orchestrator/phases/retrieval-eval.ts   # recallAtK = hitAtK
```

## 附录 B：关键引用速查

| 事实 | 位置 |
|---|---|
| 自托管引擎来自非公开代码库 | `apps/docs/self-hosting/overview.mdx:20` |
| 「server binary is not open source」 | `apps/docs/self-hosting/overview.mdx:65` |
| 平台独占能力清单 | `apps/docs/self-hosting/configuration.mdx:134-140` |
| 自托管单租户单 key | `apps/docs/self-hosting/local-vs-enterprise.mdx:31` |
| 自托管 10,000 文档上限 | `apps/docs/self-hosting/overview.mdx:65` |
| v0.0.8 及更早绑定所有网卡（勿暴露） | `apps/docs/self-hosting/configuration.mdx:22` |
| 记忆软删且保留 | `apps/docs/recall/memory-operations.mdx:51` |
| 记忆「not hard-deleted」 | `packages/tools/src/tools-descriptions.ts:11` |
| 已忘记记忆可被召回 | `apps/docs/recall/search.mdx:203`、`api-v5-content-management.mdx:32,57` |
| 跨 ns 共享文档在用户删除时保留 | `apps/docs/overview/security.mdx:60-62` |
| `DELETE /ns/{ns}` 忽略 body（误用即永久删除） | `apps/docs/snippets/api-v5-overview.mdx:9` |
| 审计日志「not a complete audit trail」 | `apps/docs/overview/analytics.mdx:219` |
| 审计责任外推给调用方 | `apps/docs/recall/memory-operations.mdx:165`、`api-v5-memory-forgetting.mdx:89` |
| 记忆字段完整定义 | `packages/memory-graph/src/api-types.ts:92-114` |
| 三种记忆类型（硬编码） | `apps/docs/concepts/graph-memory.mdx:128-134` |
| namespace 强制 404 / 403 | `apps/docs/concepts/container-tags.mdx:184-187`、`api-v5-content-management.mdx:32` |
| Restricted members 仅 Scale/Enterprise | `apps/docs/overview/billing.mdx:199` |
| `system.status` vs `system.dreamingStatus` | `apps/docs/snippets/api-v5-content-management.mdx:19-25` |
| README 头条 benchmark 数字 | `README.md:33`、`README.md:379` |
| 中文版第三个数字 81.6% | `README.zh-CN.md:299` |
| 官方 run：30 results / 5,012 tok / 94.0% | `https://supermemory.ai/research/runs/longmemeval/` |
| 官方 run：LoCoMo 93.0%，152 题调参 | `https://supermemory.ai/research/runs/locomo/` |
| ConvoMem 仅 "#1" 断言无分数 | `https://supermemory.ai/research/independent/` |
| memorybench `recallAtK` = `hitAtK` | `memorybench/src/orchestrator/phases/retrieval-eval.ts:126` |
| LoCoMo 协议为 mem0 的 J 分，非官方 F1 | `memorybench/src/benchmarks/locomo/protocol.ts:5-13, 300-312` |
| SWE-ContextBench 第三方论文 | arXiv:2602.08316（作者 12 人，与 supermemory 无关） |
