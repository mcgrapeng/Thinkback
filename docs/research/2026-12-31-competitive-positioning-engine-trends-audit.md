# Thinkback 竞品 · 定位合理性 · 引擎依赖与可插拔性 · 核心流程与 2026 趋势深度调研

> 只读调研报告 · 2026-12-31
> 仓库：`/Users/zhangpeng/workspace/liaohe/Thinkback`（分支 `chore/font-and-visual-baselines`，HEAD `c9d016c`，本地领先 origin 6 个提交）
> 调研范围：本地文档/ADR/源码逐项核实 + GitHub 一手实测（`gh api` / `gh search repos` / 上游源码拉取）
> 外部事实纪律：所有 star 数、push 时间、license、路由与源码行为均为 2026-12-31 实测值，附命令与 URL；不可核实项标 `[INF]`。
> 边界：本报告不修改仓库任何文件；未运行 `uv run`、未跑测试/评测套件。

---

## 0. 一页结论

| 问题 | 裁决 |
| --- | --- |
| **a) 有没有同定位产品？** | **没有完全同定位的**。GitHub 上「引擎可插拔 + 服务层强治理」这一组合**是真空**：Thinkback 是唯一同时具备 *能力声明式引擎端口 + 检索前准入 + 四态动作语义 + 逐位置擦除证明 + 独立核验器 + 治理台* 的开源项目。但**空白是真的、护城河很浅** —— 治理台/SSO/租户隔离三项对手（TencentDB Memory Hub、OpenViking、Supermemory Enterprise）都在做，且它们有商业团队。 |
| **b) 定位合理吗？** | **合理但有致命弱点**。「治理优先 + 引擎可插拔 + 不卷能力榜」在 2026-12 的生态里是**正确的反共识选择**（同期 mem0 官方榜单 MGS 18.0 vs Long-Context 49.0，ADR-0025/0034 的裁决成立）。致命弱点有三个：①**能力上限被引擎锁死**（L3 抽取质量 = mem0 的抽取质量，Thinkback 只是外壳）；②**hindsight 适配器三项关键能力全缺**，换引擎后治理强度实际腰斩；③**治理台自认「治理功能不卖」（ADR-0025 §4）**，把唯一的差异化做成了不收钱的特性。 |
| **c) 可插拔有多真？** | **端口是真的，能力不是**。`MemoryEngine` 端口（`src/thinkback/domain/engine.py:363-541`）是货真价实的引擎中立契约，13 个能力位、启动期强制校验、诚实降级。但**两个随包适配器能力严重不对等**：mem0 声明 **11** 项，hindsight 只声明 **9** 项且**恰好缺三项治理关键能力**（`HISTORY_PURGE` / `CALLER_EXTRACTION` / `RETRIEVE_FILTERS_BEFORE_TOPK`）。**可插拔性真实度评分：6.5/10**（端口设计 9/10，实际治理等价性 3/10）。 |
| **d) 核心流程符合趋势吗？** | **治理维度领先，记忆形态维度落后**。领先项：溯源链、四态语义、类型 profile、provenance、可见降级、证据化擦除。落后项：**知识图谱/实体关系边（缺失）**、**episode/semantic/procedural 三分（缺失）**、**后台巩固 consolidation（缺失）**、**agentic 主动读写记忆工具（缺失）**、**memory poisoning 防护（只有词表 write-gate，没有信任分层传播）**、**多模态记忆（缺失）**。 |

---

## 1. 本地事实基线（先读代码，不只信 README）

### 1.1 定位原文

`README.md:31-40`：

> **A pluggable memory service for enterprise AI assistants.** Thinkback turns assistant events into recallable, governable memory across three layers — raw rounds (L1), session context (L2), durable facts (L3) — exposed over HTTP, gRPC and MCP. The L3 memory engine is pluggable: a capability-declaring engine port plus an engine registry, selected with `MEMORY_ENGINE` (default `mem0`, with `hindsight` also shipped). Governance stays in the service layer and does not move when the engine does…

`CONTEXT.md` 的边界段明确：**引擎负责「事实抽取与语义检索」，不负责「写入的完成语义、删除与保留、身份与策略、上下文装配」**。

`docs/adr/0034-benchmark-stance-governance-only.md`：**取路径 B —— 不竞争代理记忆能力基准，只在治理维度评测**；对外文档不得出现可被读成「能力领先」的表述，且有契约测试 `tests/unit/test_benchmark_stance_contract.py` 守门。

### 1.2 三层与治理面的实际实现位置

| 能力 | 实现位置 | 证据 |
| --- | --- | --- |
| L1 原文 journal | `ins_summary_round_journal`（PG） | `docs/ARCHITECTURE.md` §5 |
| L2 会话上下文视图 | `ins_current_summary`，4 段结构化画像（主题/进行中事项/行为偏好/近期状态） | `src/thinkback/domain/summarization.py:51-57`、`src/thinkback/memory/l2_refresh.py:368-402` |
| L2 摘要生成 | **Thinkback 自己调 LLM**（`OpenAICompatibleLLMClient`，同步） | `src/thinkback/infra/llm.py:17-80`、`src/thinkback/memory/l2_refresh.py:349-365` |
| L3 抽取 | **默认 mem0 内建抽取**（`infer=True`） | `src/thinkback/memory/backends/mem0_adapter.py:121-153`（`infer=not caller_extracted`） |
| L3 自建抽取逃生舱 | Thinkback 自己调 LLM + `parse_extraction_output` | `src/thinkback/memory/own_extraction.py:85-141`、`src/thinkback/memory/service.py:6410-6469` |
| 准入（检索前） | `domain/admission.py`（`AdmissionFilter` / `AdmissionContext`） | `src/thinkback/domain/admission.py:304-352`、`:535-623` |
| 四态动作语义 | `SuggestedAction` = answer / answer_redacted / refuse / no_memory | `src/thinkback/domain/admission.py:41-61` |
| 擦除档位 | 5 档，由**扫描结论**推导，不采信引擎自报 | `src/thinkback/domain/erase.py:54-125` |
| 擦除证明 | 逐位置盐化 SHA-256 + 三态扫描结论 | `src/thinkback/domain/proof.py:110-245`、`src/thinkback/memory/erase_scanner.py` |
| 独立核验器 | `thinkback-verify-erase` CLI，不启动服务、不信服务结论 | `src/thinkback/cli/verify_erase.py:1-30`、`:303-409` |
| 类型 profile | `profiles/thinkback.json`（7 类型）+ `domain/memory_types.py` | `profiles/thinkback.json:1-63` |
| 引擎注册表 | `MEMORY_ENGINE` → `EngineFactory` | `src/thinkback/memory/backends/registry.py:60-195` |
| 治理台 | React 19，8 页 | `web/src/pages/{overview,memories,tasks,govern,audit,config,integration,graph}.tsx` |

### 1.3 治理默认全关（重要事实）

`src/thinkback/infra/config.py`：

```
memory_retention_enabled: bool = False     # :139
memory_admission_enabled: bool = False     # :186
memory_decay_enabled: bool = False         # :223
memory_engine: str = "mem0"                # :81
```

README 自己在 §01 末尾承认：「`retention`、`decay` 和 `admission` **all ship off**」。**这意味着「治理优先」这个定位在默认部署下是不生效的** —— 装好即用的一套配置里，准入层、保留期、遗忘都不跑，只有溯源、类型、降级、审计在跑。这是本次调研发现的最重要的**定位-实现落差**。

---

## 2. 外部 GitHub 实测：同类产品全景（2026-12-31）

### 2.1 四层分类与实测元数据

命令口径：`gh api repos/<owner>/<repo> --jq '{full_name, stargazers_count, pushed_at, license: .license.spdx_id, archived, fork}'`

#### 第 1 层：记忆引擎 / 库（Thinkback 直接可替换的对象）

| 仓库 | URL | ★ | 最后 push | License | 备注 |
| --- | --- | ---: | --- | --- | --- |
| mem0ai/mem0 | https://github.com/mem0ai/mem0 | 71,174 | 2026-12-30 | Apache-2.0 | OSS `pyproject.toml` 仍是 `version = "2.2.1"`；v3 算法（2026-04）走 Platform |
| hindsightai/hindsight | https://github.com/hindsightai/hindsight | 77,221 | 2026-12-30 | MIT | 原 `vectorize-io/hindsight` 已重定向到 `hindsightai/hindsight`；v1.4.1 (2026-12-22) |
| getzep/graphiti | https://github.com/getzep/graphiti | 34,058 | 2026-12-30 | Apache-2.0 | v1.0.1 (2026-12-17) 稳定 API；MCP 2.0.0 (2026-12-27) |
| topoteretes/cognee | https://github.com/topoteretes/cognee | 34,312 | 2026-12-30 | Apache-2.0 | 图谱 + 权限 + provenance ledger |
| MemTensor/MemOS | https://github.com/MemTensor/MemOS | 12,733 | 2026-12-30 | Apache-2.0 | 多模态 + 多 Cube |
| supermemoryai/supermemory | https://github.com/supermemoryai/supermemory | 32,380 | 2026-12-30 | MIT | TS 栈，server 源码**不在公开仓库** |
| plastic-labs/honcho | https://github.com/plastic-labs/honcho | 8,646 | 2026-12-30 | AGPL-3.0 | peer-centric 推理式记忆 |
| langchain-ai/langmem | https://github.com/langchain-ai/langmem | 1,836 | 2026-12-14 | MIT | LangGraph 原语；hot-path 工具 + background manager |
| memodb-io/memobase | https://github.com/memodb-io/memobase | 2,992 | **2026-01-11** | Apache-2.0 | 11 个月无提交，**仅借鉴** |
| EverMind-AI/EverOS | https://github.com/EverMind-AI/EverOS | 14,238 | 2026-12-30 | Apache-2.0 | 原 `EverMind-AI/EverMemOS` 重定向至此；Markdown-first 本地记忆 |
| NevaMind-AI/memU | https://github.com/NevaMind-AI/memU | 14,699 | 2026-12-30 | NOASSERTION | 个人记忆，跨 agent |
| letta-ai/letta-code | https://github.com/letta-ai/letta-code | 4,107 | 2026-12-30 | Apache-2.0 | Letta V1 主仓已归档到 `archive` 分支，现役代码在此 |
| Microsoft/agent-framework | https://github.com/microsoft/agent-framework | 556 | 2026-12-30 | MIT | 2025-04 创建；非记忆产品，是编排框架 |
| Gentleman-Programming/engram | https://github.com/Gentleman-Programming/engram | 8,757 | 2026-12-29 | MIT | Go + SQLite FTS5 编码 agent 记忆 |
| rohitg00/agentmemory | https://github.com/rohitg00/agentmemory | 31,201 | 2026-12-30 | Apache-2.0 | 2026-02 创建，增长极快 |
| MemoriLabs/Memori | https://github.com/MemoriLabs/Memori | 19,334 | **2026-10-03** | NOASSERTION | 3 个月无提交，**仅借鉴** |

#### 第 2 层：托管记忆 API 服务

| 项目 | 归属 | 治理形态（2026-12 实测） |
| --- | --- | --- |
| mem0 Cloud Platform | mem0ai | 官方 README 明确：「Benchmark 分数反映 Mem0 的**托管平台**，含**开源 SDK 没有的专有优化**」；`Advanced Features` 表里 Library=— / Self-Hosted=Teasers / Cloud=All included |
| Hindsight Cloud | hindsight.ai | 按操作计价（Retain/Recall/Reflect/存储/Reranked），**无治理 SKU** |
| Supermemory Enterprise | supermemory.ai | `apps/docs/self-hosting/local-vs-enterprise.mdx`：**本地版服务端源码不在公开仓库**，只有单 API key；Enterprise 才有组织级认证、角色、分级 API key、控制台 |
| Hindsight / Memori / Honcho 托管 | — | 均为企业版私有化能力 |

#### 第 3 层：带治理 / 控制台的记忆平台

| 仓库 | ★ | 最后 push | License | 治理能力（实测） |
| --- | ---: | --- | --- | --- |
| volcengine/OpenViking | 44,304 | 2026-12-30 | **AGPL-3.0** | account/user/peer 三层隔离；`api_key` / `trusted` 双认证模式；资源级 ACL（read/write/manage 位掩码、继承、restricted 边界）；**但 ACL 默认关闭**（`acl.enabled=false`）；`semantic_processor.py` 聚合 `.overview.md` 时仍 `bypass_acl=True` |
| TencentCloud/TencentDB-Agent-Memory | 31,753 | 2026-12-30 | MIT | Memory Hub + Memory Panel（管理台）；L0–L3 分层；`private`/`team`/`restricted` 三档可见性 + User/Role/Agent ACL；`MemoryPanel/src/panel/auth/provider-registry.ts` 支持 `header-injected` 与 `redirect-oauth2` 两种 SSO 形态；团队角色（System Admin / Team Admin / Member） |
| mem0ai/mem0（`server/`） | — | — | Apache-2.0 | 自托管服务端**已有** dashboard + JWT + `X-API-Key` + RBAC（`server/auth.py`）+ 追加式 `request_logs` 表；**但没有逐条记忆级 ACL**（记忆按 user_id/agent_id/run_id 过滤） |
| cognee | 34,312 | 2026-12-30 | Apache-2.0 | `ENABLE_BACKEND_ACCESS_CONTROL=false` 默认单用户；生产用 Postgres 图存储是 **demo feature**，生产版是**授权产品** |
| evermem / claude-mem | 124,628 | 2026-12-30 | Apache-2.0 | `docs/ip-boundary.md` 明确把 **Admin dashboard / SSO-SAML-SCIM / Enterprise RBAC / Enterprise audit log UI / DLP-policy engine** 列为「Reserved commercial/private areas」——**治理是企业版 SKU** |

#### 第 4 层：纯上下文工程 / RAG / 基准

| 仓库 | ★ | 最后 push | 说明 |
| --- | ---: | --- | --- |
| modelcontextprotocol/servers | 93,311 | 2026-12-26 | 官方参考 server，含 `src/memory`（知识图谱 JSONL），`@modelcontextprotocol/server-memory` v2.2.4；**无治理、无检索、无 ACL** |
| rzhub/GateMem | 133 | 2026-12-28 | 治理维度基准，单维护者；Thinkback 的锚点之一 |
| HUST-AI-HYZ/MemoryAgentBench | 502 | 2026-12-22 | ICLR 2026；能力基准 |
| openclaw/openclaw | 397,112 | 2026-12-30 | agent harness，非记忆服务 |
| DeusData/codebase-memory-mcp | 50,494 | 2026-12-27 | 代码图谱，非对话记忆 |

### 2.2 关键外部事实（本次新核验，与仓库内旧结论有出入的地方）

**① Hindsight 的 tag 过滤是「SQL 内的 pre-top-k」，且支持复合布尔组 —— 这与 Thinkback 适配器的说法不一致。**

- 上游 `engine/search/tags.py`（v1.4.1）实现 `TagsMatch` 五模式：`any`/`all`（含 untagged）、`any_strict`/`all_strict`/`exact`（排除 untagged），并有 `build_tags_where_clause` / `tag_groups`（`{and:[…]}/{or:[…]}/{not:…}`）。
- 上游 `engine/sql/postgresql.py:444-580` 的检索 SQL 把 `tags_clause` / `groups_clause` **直接放进 WHERE 子句**（语义臂与 BM25 臂都有），也就是 **过滤发生在 ANN / BM25 取样之前**。
- 上游 `engine/search/retrieval.py:135-232` 把 `tags` / `tags_match` / `tag_groups` 一路透传到检索层。
- **但**：`tags_match="any"`（默认）**包含 untagged 行** —— 对 Thinkback 的 fail-closed 语义是危险的（无标签记忆会被视为可见）。
- **且** Thinkback 的 hindsight 适配器**根本没有把 ACL 标签映射成 tags**：`src/thinkback/memory/backends/hindsight_adapter.py` 中 `tags` 只出现在注释里（`:49`、`:233`），`retain` 的 payload 只有 `content` / `document_id` / `metadata`（`:181-197`），metadata 只保留**字符串值**（`:182`），而 Thinkback 的准入键 `acl_audience` 虽然是字符串，但它落在 `metadata` 里而 Hindsight 只认 `tags`。
- ⇒ **结论**：Thinkback 声明 hindsight 缺 `RETRIEVE_FILTERS_BEFORE_TOPK` 是**基于「适配器没实现映射」的诚实陈述，不是「上游做不到」**。这是一次**可低成本修复的能力升级**：把 `acl_audience` 映射成 item-level `tags`（上游 v1.4.1 的 `RetainRequest.items[].tags` 存在），并用 `tags_match="any_strict"`（排除 untagged），即可把 hindsight 从「取回后裁剪」升级到「ANN 前过滤」。**这会直接改变治理强度对比（mem0 vs hindsight 的最重要差异项）。**

**② mem0 OSS 的向量库过滤确实只有顶层标量等值 —— Thinkback 的说法成立。**

`mem0/vector_stores/milvus.py`（v2.2.1）`_create_filter:149-174`：只接受 `str/int/float/bool`，拼成 `(metadata["k"] == "v")`；`$or` / `in` 直接 `ValueError`。这解释了 ADR-0029 偏离二「每组一次查询」的现实成因。

**③ mem0 的 `score_details` 键名与 Thinkback 服务层读法一致。**

`mem0/utils/scoring.py:126-135`（v2.2.1）：`score_details = {semantic_score, bm25_score, entity_boost, raw_score, max_possible_score, final_score, threshold}`。Thinkback `_l3_item_relevant` 读 `breakdown["semantic_score"]`（`src/thinkback/memory/service.py:6186-6194`）—— 对得上。

**④ 但 mem0 的阈值门在融合之前。** `scoring.py:110-112`：`if semantic_score < threshold: continue` —— **语义分不过阈就直接丢，BM25/entity 救不回来**。Thinkback 传 `threshold=0.0` 绕开这道门（`mem0_adapter.py:191-207`），符合 ADR-0004 意图；但同时意味着 **mem0 侧的分数分解阈值语义与 Thinkback 服务的 `l3_score_threshold=0.5` 是两套**（`src/thinkback/memory/schemas.py:368-371`），这是「引擎分数只在同一次查询内可比」（ADR-0003）的必然结果，也意味着**跨引擎的召回质量不可比**。

**⑤ ⚠️ 关键更正：Thinkback 绑定的 mem0 2.2.1 **已经是 ADD-only**，而仓库内多处文档仍按「旧版 ADD/UPDATE/DELETE」描述它。**

- Thinkback **精确锁定** `mem0ai==2.2.1`（`pyproject.toml:20`），tag `v2.2.1` 提交于 2026-09-25（`94c3fe9f`）。
- **v2.2.1 的 `mem0/memory/main.py` 抽取路径**：`_add_to_vector_store:944` 用 `system_prompt = ADDITIVE_EXTRACTION_PROMPT`（单次 LLM 调用、只 ADD），**不是** `DEFAULT_UPDATE_MEMORY_PROMPT`。
- **代码搜索证实**：`DEFAULT_UPDATE_MEMORY_PROMPT` 在整个 `mem0ai/mem0` 仓库只出现 **2 处**（`mem0/configs/prompts.py` 定义 + `tests/configs/test_prompts.py` 断言），**没有任何生产代码使用它**。⇒ **v2.2.1 已不会返回 UPDATE / DELETE 事件**。
- **v2.2.1 的 `add()` 返回值恒为 ADD**：`main.py:1209-1212` `returned_memories = [{"id":…, "memory":…, "event": "ADD"} for r in persisted_records]`。
- **⇒ 仓库内两处描述已过期**：
  - `src/thinkback/memory/service.py:6893-6896` 的注释「mem0 让 LLM 对每条事实给出 ADD/UPDATE/DELETE/NONE（mem0/configs/prompts.py:176），DELETE 事件带的是被删记忆的既有 backend id，且 mem0 已经在向量库把它删掉了」——**在 v2.2.1 下不会发生**（prompt 在 `:176` 定义但无人调用）。
  - `src/thinkback/memory/service.py:7431-7432` 的「引擎（mem0 2.2.1）的写入路径只产 ADD、不裁决冲突」——**这句是对的**，与实测一致。
  - ⇒ **代码里的 UPDATE/DELETE 分支（`service.py:6899`）在当前锁定版本下是死路径**，不是活的能力。这不改变行为（死路径不产生错误），但**说明 Thinkback 对「引擎裁决冲突」的依赖是零** —— 冲突完全由 Thinkback 自己的槽位/属性名冲突键处理（`service.py:7562-7586`）。**这对 Thinkback 是好消息**（治理不依赖引擎），但文档表述必须更正。
- **且 v2.2.1 已经修掉了 mem0 静默失败的一部分**：`main.py:1055-1076` 用 `persisted_records` 追踪真正写入成功的记录，全部失败时 `raise VectorStoreError`；`main.py:1202-1204` 仍把 `entity_store.insert` 失败降级为 `logger.warning`（**issue #8201 依然成立**，实测确认 `logger.warning(f"Batch entity insert failed: {e}")` / `logger.warning(f"Batch entity linking failed: {e}")`）。
- **但 pymilvus 层的静默失败依然存在**：`mem0/vector_stores/milvus.py:145` `self.client.insert(...)` **不检查返回的 `insert_count`**，而 `pymilvus` 的 `MilvusClient.insert` 文档明确会 `raise MilvusException`（部分成功时返回 `{"insert_cnt": n}`）⇒ **部分插入被 mem0 当作全成功**。mem0 issue #7997 的 MongoDB 路径实测仍成立（`mem0/vector_stores/mongodb.py:147-148` `except PyMongoError: logger.error(...)` 后照常返回）。**⇒ Thinkback 的「写入后回读校验」（ADR-0015）在 v2.2.1 下仍是必需的门，不是冗余** —— 这条 ADR 成立。
- **mem0 2.2.1 已有 episodic/semantic/procedural 三分**：`mem0/configs/enums.py` 的 `MemoryType` = `SEMANTIC/EPISODIC/PROCEDURAL`；`_create_procedural_memory:2007-2050` 存在，但 `main.py:853` 标注「TODO: Remove procedural-memory support in a future breaking release」，且 `memory_type` 参数**只接受** `procedural_memory`（`:829-838` 其它值报错），而 **Thinkback 从不传 `memory_type`**（`mem0_library.py:581-590` 只传 `user_id`/`agent_id`/`metadata`/`infer`/`prompt`）⇒ **Thinkback 事实上只用到 semantic 记忆，procedural/episodic 分支完全未接**。
- **官方 README 的 v3 能力提升（LoCoMo 92.5 / LongMemEval 94.4）是 Platform-only**（README 明说「含开源 SDK 没有的专有优化」）⇒ 对 Thinkback **无效**。

**⑥ Graphiti 1.0 已解决 Thinkback ADR-0015 里点名的隔离问题。** `getzep/graphiti` issue #2254（2026-12-01 开，**2026-12-08 已关闭**）要求 `group_id` 必填；v1.0.1 release notes 明确：Group operations 不能再省略 group，`search()` 签名改为 `search(query, group_ids=[...], scope=...)`。**Thinkback ADR-0015 里「Graphiti `group_id` 可选、默认跨全部 group 读，等 1.0」这条否决理由已经过期** —— 现在 Graphiti 1.0.1 反而是**隔离最严格的图引擎候选**。

**⑦ MemOS 的「删除失败被吞」仍然成立。** `MemTensor/MemOS` `src/memos/memories/textual/tree.py:402-413`：`delete()` 里 `except Exception as e: logger.warning(...)` —— 吞异常，函数照常返回。Thinkback ADR-0016 引用它作为「不采信引擎自报」的论据，**2026-12-30 实测仍成立**。

**⑧ Cognee 已经做了 Thinkback 的一部分「证明」工作。** `cognee/modules/provenance/` 有 `integrity.py`（逐字段规范 JSON + `\x1f` 分隔符的 checksum 链）、`anchors.py`（**HMAC 签名的链头外部锚定**，防「改库后重算链」的攻击）、`access.py`（读权限按 dataset ACL）、`tombstones.py`。**这是 2026-12 全生态里最接近 Thinkback「擦除证明 + 独立复核」的东西**，而且它比 Thinkback 多一个维度：**链式防篡改**。Thinkback 的 `ins_admin_audit` 是**应用级追加、无哈希链无签名**（README 自己承认）。

**⑨ OpenViking 的 ACL 能力在 2026-12 已经是生产级**，但默认关：`acl.enabled` 默认 false；`semantic_processor.py:265-272` 聚合目录摘要时仍 `bypass_acl=True` —— **与 Thinkback ADR-0029 修订七点名的「聚合产物必须求交、不能用 bypass」是同一个坑，OpenViking 至今没修**。这是 Thinkback 治理设计仍然领先的一个具体点。

**⑩ Letta 的形态已经变成「后台 agent + 记忆」，不再是「记忆库」。** `letta-ai/letta` README 首段：「The current source code lives in `letta-ai/letta-code`」；`letta-ai/claude-subconscious` README：「A background agent that whispers to Claude Code… Watches every Claude Code session transcript, Reads your codebase…, Whispers guidance」；`letta-ai/learning-sdk`：`with learning(agent="my_agent"):` 一行接入。**趋势判断：2026 的主流正在把记忆从「被动事件管道」转成「agent 主动读写 + 后台巩固」**，而 Thinkback 恰好是纯被动管道。

---

## 3. 问题 (a)：有没有与 Thinkback 同定位的产品？

### 3.1 逐项能力对比大表

评分口径：**✓** = 开源仓库内实测具备；**△** = 部分具备/有条件/默认关；**✗** = 无；**商业** = 仅商业版。

| 能力维度 | **Thinkback** | mem0 (OSS server) | Hindsight | Graphiti 1.0.1 | cognee | OpenViking | TencentDB Memory Hub | Supermemory | Honcho | LangMem | 官方 MCP memory |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **分层记忆** | ✓ L1 原文 / L2 会话上下文视图 / L3 事实 | △ User/Session/Agent 三级（`mem0/memory/main.py`） | ✓ world facts / experiences / observations / mental models | △ episode + entity/edge | △ dataset + 图谱 + session | △ resources / memories / skills（viking:// 文件系统） | ✓ L0 Conversation / L1 Atom / L2 Scenario / L3 Persona | △ Memory + User Profile | ✓ peer representation | △ hot-path / background | ✗ |
| **引擎可插拔（真接口）** | ✓ `MemoryEngine` 协议 + 13 能力位 + 启动期校验 | ✗ 自家实现 | ✗ 自家实现 | ✗ 自家实现 | ✗ | ✗ | ✗ | ✗ | ✗ | △ LangGraph Store 抽象 | ✗ |
| **pre-top-k 权限过滤** | ✓ mem0 路径（每组一次标量等值查询，ANN 前）；hindsight 路径降级为「取回后裁剪」 | △ 仅按 user_id/agent_id/run_id | △ 仅 tags（上游支持 SQL 内 + 复合组，**适配器未接**） | ✓ group_ids 必填（1.0 起） | △ dataset 级 ACL | △ ACL（默认关） | △ Team/User/Agent ACL（面板层） | 商业 | △ workspace | ✗ | ✗ |
| **四态动作语义（answer/refuse/no_memory/redacted）** | ✓ | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ |
| **逐位置擦除证明 + 独立核验器** | ✓ 5 档 + 三态扫描 + `thinkback-verify-erase` 离线复核 | ✗ | ✗ | ✗ | △ provenance 链 + HMAC 锚定（非擦除证明） | ✗ | ✗ | ✗ | ✗ | ✗ | ✗ |
| **只追加审计** | △ 应用级追加，**无哈希链/无签名** | △ `request_logs` 追加（按 API 调用，非按记忆） | △ `audit_log` 表（默认关，存完整 request JSON） | ✗ | ✓ provenance ledger（链式 + 锚定） | △ 请求日志 | △ 面板 request-logger | 商业 | ✗ | ✗ | ✗ |
| **来源溯源（memory ← 原文）** | ✓ 每条记忆带 `source_refs` + 原文高亮 | ✗ OSS 无（issue #7047 open） | ✓ `source_fact_ids` + `proof_count` | ✓ episode 溯源 | ✓ provenance ledger | ✓ | ✓ L0 可回溯 | △ | △ | ✗ | ✗ |
| **bi-temporal（valid_at / invalid_at）** | ✓ 双时态 + 同槽位新事实优先 | ✗ | △ event_date + 时间检索 | ✓（图谱时序，边带有效期） | ✓（provenance 有 valid_from/valid_until） | ✗ | ✗ | △ 时间变化/矛盾自动消解 | △ | ✗ | ✗ |
| **协议面** | ✓ HTTP(24 端点) + gRPC(13 rpc) + MCP(6 tools) | ✓ HTTP + SDK + MCP | ✓ HTTP + SDK + MCP | ✓ MCP 2.0 | ✓ HTTP + MCP | ✓ HTTP + SDK | ✓ HTTP(3 套 v3 API) + Proxy | ✓ HTTP | ✓ HTTP | △ LangGraph | ✓ MCP |
| **Admin UI** | ✓ React 19，8 页（含记忆图谱） | ✓ dashboard（requests/memories/entities/keys/settings） | 商业 | ✗ | ✓ 前端 + permissions 模块 | ✓ Web Studio | ✓ Memory Panel（团队/资产/权限） | 商业 | ✗ | ✗ | ✗ |
| **企业 SSO / 租户隔离** | ✗ 路由内不做调用方鉴权；SSO 在 v1.2 计划 | △ JWT + API key + admin role | △ `DefaultTenantExtension` 默认不鉴权 | △ group 隔离 | △ 默认单用户（`ENABLE_BACKEND_ACCESS_CONTROL=false`） | ✓ account/user/peer + api_key/trusted 双模式 | ✓ System Admin / Team Admin / Member + OAuth2 provider | 商业 | ✓ org/workspace | ✗ | ✗ |
| **成熟度信号** | 1 维护者、Apache-2.0 | 71k★、Apache-2.0 | 77k★、MIT | 34k★、Apache-2.0 | 34k★、Apache-2.0 | 44k★、**AGPL-3.0** | 32k★、MIT（腾讯） | 32k★、MIT | 8.6k★、AGPL-3.0 | 1.8k★、MIT | 93k★（全 server 集合） |

### 3.2 逐项结论：a) 的明确回答

**没有任何开源项目与 Thinkback 同定位。** 判定依据是三项同时成立才有同定位：
1. **引擎端口中立 + 能力声明**（换引擎不改治理层）——**只有 Thinkback**。其余全部是「自家引擎 + 自家治理」。
2. **治理契约与引擎解耦且对外可核验**（擦除证明 + 独立核验器 + 可见降级）——**只有 Thinkback**。cognee 的 provenance 链最接近，但它是「来源溯源 + 防篡改」，不是「擦除证明」。
3. **有治理控制台**——Thinkback 有，但它的控制台**不含 SSO/租户**（v1.2 计划），而对手（TencentDB、OpenViking、Supermemory Enterprise）在这条上更强。

**但这不是护城河，理由有三：**
- **治理是竞品的商业 SKU，不是不可能**：claude-mem（124k★）明确把 Admin dashboard / SSO / RBAC / audit UI / DLP engine 列为「Reserved commercial/private areas」；Supermemory 把「server 源码不在公开仓库、Enterprise 才有组织级认证」写进文档。**只要有商业化压力，这些功能都会出现。**
- **Thinkback 自己的 ADR-0025 §4 决定了「不卖治理功能」** —— 把唯一的差异化做成了免费特性，等于放弃这条护城河的变现路径，也意味着没有商业团队来加固它。
- **四项关键治理默认关闭**（`memory_admission_enabled=false`、`memory_retention_enabled=false`、`memory_decay_enabled=false`、调用方鉴权不内置）—— **默认部署拿不到「治理优先」的任何实质**。

---

## 4. 问题 (b)：定位是否合理？致命弱点在哪？

### 4.1 合理性论证（支持 ADR-0025 / ADR-0034）

1. **不卷能力榜是正确的**：同期生态的实测数据支持。mem0 官方 README 自报 MGS **18.0**，而 GateMem 榜单的 Long-Context 基线是 **49.0**（`docs/research/positioning-final-verdict.md` §1.1，2026-12-16 取数自 `rzhub/GateMem` 的 `docs/assets/leaderboard.json`）。ADR-0034 记录的 2026-12-29 实测：Thinkback 在公平口径下 utility **0/4 域更好**，MGS 等价值均值 9.4 vs 参考实现 15.7。**在能力维度硬拼必输**，ADR-0034 选路径 B 是有数据支撑的。
2. **治理是可核验的稀缺能力**：OWASP LLM08:2025（1,575★，2026-08-05）明确把「multi-tenant shared vector DB 的 context leakage」列为风险面，防护建议是「permission-aware vector and embedding stores」—— **Thinkback 的准入层正对这个**。
3. **2026-12 的生态普遍把治理留给商业版**（claude-mem / Supermemory / cognee Postgres 生产版都是），**开源侧确实存在一个「治理可核验」的生态位**，Thinkback 站在这个位上。
4. **Hindsight 的出现反而强化了 Thinkback 的架构选择**：一个 77k★、MIT、v1.4.1、有 bi-temporal + 图检索 + 证据链的引擎出现后，「引擎可插拔 + 治理留在服务层」从「自研不划算」变成「**引擎会换，治理不能跟着换**」。ADR-0016 的判断在 2026-12 回头看是对的。

### 4.2 致命弱点（按严重度）

**① 能力上限被底层引擎锁死（结构性，0/10 可控）**
Thinkback 的 L3 抽取质量 **完全等于 mem0 2.2.1 的抽取质量**。而 mem0 的 v3 能力提升（LoCoMo 92.5 / LongMemEval 94.4）**是 Platform-only**，OSS 拿不到（README 明说「含开源 SDK 没有的专有优化」）。Thinkback 自己的 `domain/prompts.py:24-36` 那 8 条抽取约束是它对 mem0 的**补偿**，但补偿的是**格式与语言**，不是**抽取能力**。⇒ **「治理服务」的上限被「mem0 OSS」锁死，而 mem0 OSS 落后自家平台一代。**
唯一出路是 `extraction_mode=own`（`src/thinkback/memory/own_extraction.py`）—— 但它默认关闭，且真实栈 A/B 只证明「打平」，没有证明「更好」。**换句话说：Thinkback 拥有抽取权的那条路存在，但没人证明它值得走。**

**② hindsight 适配器三项治理关键能力全缺 ⇒ 「换引擎」实际上降级一半治理**
`src/thinkback/memory/backends/hindsight_adapter.py:127-138` 声明的能力集合**缺** `HISTORY_PURGE`（`:39-44`）、`CALLER_EXTRACTION`（`:45-47`）、`RETRIEVE_FILTERS_BEFORE_TOPK`（`:48-53`）。后果链：
- 擦除档位**封顶 `logical`**（`src/thinkback/memory/backends/hindsight_erase.py:141-165`），且 `llm_requests` / `audit_log` 两张表**无 HTTP 读入口** → 残留扫描只能报 `NOT_SCANNABLE`（`:167-211`）。
- `extraction_mode=own` 在 hindsight 上**直接抛错**（`:167-171`），服务层也会前置拒绝（`service.py:6438-6444`）—— **唯一能绕开 mem0 抽取瓶颈的逃生舱在 hindsight 上不可用**。
- 类型级抽取指令（ADR-0014 的 per-type prompt）**在 hindsight 上不生效**：抽取指令是 bank 级配置（`:159-162`）。
⇒ **「引擎可插拔」在治理强度上不是等价替换**。README 的能力表已经诚实写明，但这句话的商业含义是：**迁移到 hindsight 的主要动机（更强的检索与图能力）会换来更弱的治理**。

**③ 「不卖治理功能」+ 「治理默认全关」= 定位与产品形态不一致**
ADR-0025 §4 明确「不卖治理功能」「不做托管记忆服务 / 企业版 SSO-RBAC」「不承诺合规达标」。而 ROADMAP 里 SSO 在 **v1.2 Planned**、租户隔离也在 v1.2。**结果是：对外定位写「企业 AI 助手」，但产品形态（内网无鉴权、准入/保留/衰减默认关、无租户、无 SSO）服务的是「自己搭一套内部服务的工程师」，不是「企业」**。受众面因此被压窄到：①有合规压力但能自己运维 PG+Milvus+k8s 的团队；②做记忆层产品、需要把治理抽出来复用的开发者。**这与 ADR-0025 §5「个人侧先不做」叠加后，可服务市场被夹在中间。**

**④ 「检索前准入」在两个引擎上的强度差异没有对外的可比口径**
mem0 路径：每受众组一次 Milvus 标量等值查询（ANN 前，真过滤）；hindsight 路径：取回后裁剪（越权记录**占 top-k 名额**，README 自己在能力表里写了）。两者对同一请求返回的条数与质量不同，但**没有一条对外文档给出「选引擎 ⇒ 治理强度」的量化对照表**。这是把「诚实降级」落到了响应字段，却没落到选型决策。

**⑤ 治理台没有治理能力**
`web/src/pages/` 8 页里，`govern.tsx` 提供 delete / update / rebuild，`audit.tsx` 提供时间线，`config.tsx` 只读。**没有审批流、没有策略版本对比、没有按 namespace 的配额视图**。而 CONTEXT.md 自己写着「审批状态：**尚未实现**」。

---

## 5. 问题 (c)：它背后是否依赖记忆引擎？可插拔性有多真？

### 5.1 逐层依赖矩阵（代码级）

| 层 | 谁做 | 代码位置 | 引擎依赖度 |
| --- | --- | --- | --- |
| **L1 原文 journal** | Thinkback 自己（PG） | `ins_summary_round_journal`；`docs/ARCHITECTURE.md` §5 | **0** |
| **L2 拼接降级摘要** | Thinkback 自己 | `domain/summarization.py:80-92` | **0** |
| **L2 LLM 综合摘要** | **Thinkback 自己调 LLM**（`MEMORY_LLM_*`，OpenAI 兼容，同步） | `infra/llm.py:17-80`；`memory/l2_refresh.py:349-365`（`build_default_composer_with`）；prompt 在 `domain/summarization.py:51-57` | **0**（与引擎无关） |
| **L3 事实抽取（默认）** | **mem0 内建**（`infer=True`），指令由 Thinkback 拼 | `mem0_adapter.py:145-153`（`infer=not caller_extracted, prompt=instructions`）；指令在 `domain/prompts.py:24-36` + `profiles/prompts/thinkback/*.v1.md` | **完全依赖** |
| **L3 事实抽取（逃生舱）** | **Thinkback 自己调 LLM** | `memory/own_extraction.py:85-141`；服务层 `service.py:6410-6469`；解析 `domain/extraction.py` | **0**（但要求引擎支持 `CALLER_EXTRACTION`） |
| **Embedding** | **mem0 内部**（mem0 的 `EmbedderFactory`，Thinkback 只注入自定义 embedder 类） | `memory/embeddings.py:22-82`（`OpenAICompatibleEmbeddingNoDimensions`）；注册点 `mem0_library.py:179-186` | **完全依赖**（换引擎 → 换 embedding 管线） |
| **Rerank** | **无人配置**。mem0 侧有 5 种 reranker（cohere / huggingface / llm / sentence-transformer / zero_entropy），Thinkback **一个都没接**；Hindsight 侧有 `reranker_score` 分解，Thinkback 只读不用 | `mem0/memory/main.py:505-510`（`RerankerFactory.create`）；`mem0/reranker/`；`hindsight_adapter.py:285-286` | **未使用**（能力闲置） |
| **向量存储** | **mem0 内部（Milvus 硬编码）** | `mem0_library.py:157`（`"provider": "milvus"`）；集合 schema 在 `infra/milvus_collection.py`（`build_schema`，含 Milvus BM25 Function + ICU analyzer） | **完全绑死** |
| **Bi-temporal** | Thinkback 自己（PG `valid_at` / `invalid_at`） | `service.py:6932-6968`（`_index_lifecycle`）；`service.py:2459-2462`（召回双闸） | **0** |
| **冲突裁决** | **Thinkback 自己**（同槽位 supersede + 属性名兜底冲突键）。**mem0 2.2.1 已 ADD-only，不裁决冲突**（实测 `main.py:1209-1212` 恒返 ADD），所以这条**完全不依赖引擎** | `service.py:7562-7586`（`_conflict_key`）、`:7384-7422`（`_supersede_conflicting_memories`） | **0** |
| **准入判定** | Thinkback 自己（权威判定），引擎侧只做优化 | `domain/admission.py`；服务层 `service.py:617-634`（`_engine_admission_filter`）、`:2441-2448`（纵深防御） | **0**（但引擎不支持时 top-k 被越权条目占用） |
| **保留/过期** | Thinkback 自己（`expires_at` 落 metadata） | `service.py:7657-7660`；`memory/retention.py:79-189` | **0**（ADR-0016 §4 已从端口移除 `expiration_date`） |
| **衰减/遗忘** | Thinkback 自己（确定性策略，无 LLM） | `memory/decay.py:47-194` | **0** |
| **擦除执行** | **引擎执行、Thinkback 复核并定档** | `engine.erase` / `purge_residue` / `scan_residue`（`domain/engine.py:482-533`）；定档 `domain/erase.py:54-125` | **半依赖**（缺 `HISTORY_PURGE` ⇒ 封顶 logical） |
| **审计** | Thinkback 自己（`ins_admin_audit` 追加） | `repositories/sqlalchemy.py:2014-2043`；`infra/database/models.py:226` | **0** |

### 5.2 Milvus 泄露到服务层的证据（ADR-0019 完成度）

**结论：ADR-0019 标 `partially implemented` 是准确的；服务层没有 Milvus API 泄露，但「向量库是引擎的内部实现」这个假设在两个地方破功。**

- **服务层零泄露**：`grep -n "milvus" src/thinkback/memory/service.py` 只命中 **5 处，全是注释**（`:485`、`:2119`、`:2443`、`:6249-6250`）；`src/thinkback/memory/service.py` 的 import 列表里**没有任何 milvus / pymilvus**。`domain/` 层零 milvus 依赖（与 ADR-0019 §背景一致）。
- **泄露点 1：引擎配置硬编码**。`mem0_library.py:157` 写死 `"provider": "milvus"`，`:132-139` 写死 `milvus_url/token/db_name/collection/metric_type`。**没有 `memory_vector_store_provider` 配置项**（`infra/config.py` 中 grep `vector_store_provider` 无命中）。
- **泄露点 2：BM25 的实现位置随向量库变**。`mem0_library.py:718-800` 的 `_merge_keyword_results` 依赖 Milvus 集合上的 `text` + `sparse` 字段与 BM25 Function（`infra/milvus_collection.py` 的 `build_schema`）；集合没有 BM25 schema 时退化为纯语义并记 warning（`:778`），且 readiness 报 not_ready。
- **泄露点 3：独立核验器写死 pymilvus**。`cli/verify_erase.py:57-105` 直接 `from pymilvus import MilvusClient`，并硬编码 `--milvus-url` / `--milvus-database` / `--collection` 参数（`:415-424`）；`erase_scanner.py:23-40` 甚至**复刻了 mem0 的 session scope 拼法**（`mem0_session_scope`），注释直言「与 mem0 2.2.1 对齐」。**换引擎后核验器的向量库扫描路径失效**（只有 `engine_id` 分派覆盖了 engine_history，`:129-182`，向量库那部分没有分派）。
- **结论**：ADR-0019 §1 的抽象（「`VectorStoreAdmin` 端口」）**完全没有落地** —— `infra/milvus_collection.py` 仍是 Milvus 专属，`readiness.py` 直接调 Milvus 客户端。**ADR-0019 自己的「缺口」行说的就是这件事，代码与之一致。**

### 5.3 替换 mem0 → hindsight 实际丢了什么

| 维度 | mem0（默认） | hindsight | 换过去的净损失 |
| --- | --- | --- | --- |
| 抽取 | mem0 内建，8 条 Thinkback 指令生效 | 引擎自抽，**指令不逐次传递**（bank 级配置） | **类型级抽取策略失效**（ADR-0014 在 hindsight 上不生效） |
| 中文保留 | 实测 1.000（`docs/research/engine-comparison-hindsight-vs-mem0.md` §1） | 实测 **0.898**，且**配置改不动**（`LLM_OUTPUT_LANGUAGE` 与源语言规则互斥） | **约 10% 召回变英文**，企业中文场景硬伤 |
| 抽取粒度 | 一事一记忆（Thinkback 指令第 5/8 条） | `concise` 模式合一，需 `custom` 模式驱动 | 需额外配 `HINDSIGHT_API_RETAIN_EXTRACTION_MODE=custom` + 转写指令 |
| 性能 | 进程内 28.3s / 37 case | HTTP 独立服务 267.1s（**慢 9.4×**） | 跨进程往返 + pipeline 更深 |
| 准入 pre-top-k | ✓（每组一次标量等值 ANN 前查询） | ✗（适配器不映射 tags ⇒ 取回后裁剪） | **越权条目占 top-k，召回条数可能不足** |
| 擦除档位 | 可达 `logical`（`HISTORY_PURGE` 有，进程本地 SQLite） | 封顶 `logical`，且 `llm_requests` / `audit_log` **无读入口** ⇒ 残留扫描只能 `not_scannable` | **独立核验器在 hindsight 下无法复核引擎历史**（`cli/verify_erase.py:165-176` 明确如此） |
| 自建抽取逃生舱 | ✓ `CALLER_EXTRACTION` 有 | ✗ 抛错 | **唯一能绕开 mem0 抽取瓶颈的路在 hindsight 上不可用** |
| 图 / 时间 | ✗ | ✓ 图检索 + temporal + observations consolidation | **这是换过去的唯一真实收益** |
| 分数分解 | semantic/bm25/entity | semantic/keyword/reranker | 键名映射已做（`hindsight_adapter.py:277-286`），但 `breakdown["semantic_score"]` 是 Thinkback 读的那个键（`service.py:6187`）—— 对得上 |

**净判定：换到 hindsight = 「换来图/时间检索，赔上抽取可控性、中文保留、准入前过滤、自建抽取逃生舱」**。对中文企业场景，**目前不划算**——这与仓库内 `engine-comparison-hindsight-vs-mem0.md` §4.3 的结论一致，本次复核未推翻它。

### 5.4 新增第三个引擎要改多少地方

**协议侧（干净）**：
1. 实现 `MemoryEngine` 协议（`domain/engine.py:363-541`）的 12 个方法（`retain` / `recall` / `update` / `point_lookup` / `bulk_list` / `list_by_source_refs` / `erase` / `delete_scope` / `purge_residue` / `scan_residue` / `native` + `capabilities` / `engine_id`）。
2. 声明能力位；缺 `RETAIN`/`RECALL`/`SCOPED_ERASE` ⇒ **启动期硬失败**（`domain/engine.py:216-229`）。
3. 在 `memory/backends/registry.py` 注册一个 `EngineFactory`（`:177-195` 是两个现成样例）。
4. 若要 `verify-erase` 能复核它：**必须改 `cli/verify_erase.py` 的 `_scan_engine_history`**（`:108-182` 现在只认 `mem0` / `hindsight`，其余报 `not_scannable`）。

**服务层（基本不用改，但有几处硬编码）**：
- `service.py` 全部走 `self.engine.*` 端口（`grep` 确认无 `self.backend.add` 之类直调），治理路径（准入、定档、保留、衰减、审计）**一行不动**。这正是 ADR-0016 的设计意图，**成立**。
- **但有 3 处「引擎特定」的耦合点必须逐个处理**：
  1. `service.py:6174-6194` `_l3_item_relevant` 读 `breakdown["semantic_score"]` —— **新引擎必须提供这个键名**，否则阈值判定会退化（`semantic=None and combined=None` ⇒ 直接放行，`service.py:6189-6191`）。
  2. `service.py:6410-6469` `_add_with_own_extraction` 要求 `CALLER_EXTRACTION` —— 新引擎不支持则逃生舱不可用。
  3. `cli/verify_erase.py` 的向量库扫描写死 pymilvus —— 新引擎若不用 Milvus，独立核验的 `vector_store` 一项永远是 `not_scannable`。

**向量库侧（要额外做）**：ADR-0019 的 `VectorStoreAdmin` 抽象没落地 ⇒ 新引擎若用 pgvector/FalkorDB，**集合 schema、BM25 分路、readiness 探针、独立核验器扫描**四处都要重写。**这是「第三个引擎」的真实成本所在，不在引擎适配器里，在向量库与核验器里。**

### 5.5 可插拔性真实度评分

**两个随包适配器的能力声明逐项对照**（`EngineCapabilities` 共 13 个位，`src/thinkback/domain/engine.py:64-140`）：

| 能力位 | 强制? | mem0 | hindsight | 差异后果 |
| --- | --- | :---: | :---: | --- |
| `RETAIN` | **强制** | ✓ | ✓ | 缺则启动期硬失败（`domain/engine.py:216-229`） |
| `RECALL` | **强制** | ✓ | ✓ | 同上 |
| `SCOPED_ERASE` | **强制** | ✓ | ✓ | 同上 |
| `POINT_LOOKUP` | 可选 | ✓ | ✓ | 缺则跳过回读校验且不得声明「物理擦除」 |
| `BULK_LIST` | 可选 | ✓ | ✓ | 缺则重试对账退化为逐条点查 |
| `SCORE_BREAKDOWN` | 可选 | ✓ | ✓ | 缺则不暴露分数分解 |
| `HYBRID_KEYWORD_SEARCH` | 可选 | ✓ | ✓ | 缺则纯语义单路 |
| `SOURCE_REF_LOOKUP` | 可选 | ✓ | ✓ | 缺则同源兄弟事实擦除报 `not_scannable` |
| **`HISTORY_PURGE`** | 可选 | **✓** | **✗** | **hindsight：擦除档位封顶 `logical`**（`hindsight_erase.py:141-165`），`llm_requests`/`audit_log` 无 HTTP 入口 ⇒ 残留扫描只能 `not_scannable`（`:167-211`） |
| **`CALLER_EXTRACTION`** | 可选 | **✓** | **✗** | **hindsight：`extraction_mode=own` 直接抛错**（`hindsight_adapter.py:167-171`）⇒ 唯一能绕开 mem0 抽取瓶颈的逃生舱在 hindsight 上不可用 |
| **`RETRIEVE_FILTERS_BEFORE_TOPK`** | 可选 | **✓** | **✗** | **hindsight：取回后裁剪**，越权条目占 top-k 名额（`hindsight_adapter.py:48-53`）⇒ 召回 `degraded` + `engine_admission_filter_unsupported`（`service.py:2407-2408`） |
| `NATIVE_REFLECT` | 可选 | ✗ | ✓ | hindsight 独有的 `/reflect` 逃生舱（`hindsight_adapter.py:408-426`） |
| `TEMPORAL_QUERY` | 可选 | ✗ | ✗ | **两个引擎都没有**（Graphiti 的时序图谱未接） |
| **合计** | | **11** | **9** | **交集 8；mem0 独有 3 项治理关键能力** |

**服务层对能力位的使用是真实的**（不是装饰）：`service.py:617-634`（准入过滤器）、`:1823-1832`（BULK_LIST → SOURCE_REF_LOOKUP 回退）、`:3491-3502`（重试对账）、`:3569-3576`（同源兄弟查找）、`:3732`（POINT_LOOKUP 回读）、`:3760`（HISTORY_PURGE）、`:4015-4018`（擦除档位）、`:6438-6444`（CALLER_EXTRACTION 前置拒绝）。

| 维度 | 分 | 依据 |
| --- | ---: | --- |
| 端口设计（中立性、类型化、能力声明、逃生舱 `native`） | **9/10** | `domain/engine.py` 全套；`WriteKind`/`MemoryState` 用中性词（`:42`、`:49`） |
| 治理层与引擎解耦度 | **9/10** | 准入/保留/衰减/审计/定档全在服务层与 domain；实测 mem0 2.2.1 ADD-only ⇒ 冲突裁决也不依赖引擎 |
| 降级诚实度 | **9/10** | 13 个能力位、启动期强制校验、`degradation_reasons` 数据化、`engine_admission_filter_unsupported` 等 |
| 适配器能力对等性 | **3/10** | mem0 11 项 vs hindsight 9 项，交集 8，**mem0 独有的恰是三项治理关键能力** |
| 向量库可插拔 | **3/10** | ADR-0019 `partially implemented`；provider 硬编码 `"milvus"`；核验器写死 pymilvus |
| 独立核验器的引擎覆盖 | **4/10** | 只分派 mem0/hindsight；向量库那支不分派 |
| 默认部署的治理实际生效度 | **3/10** | admission/retention/decay 默认全关；调用方鉴权不内置 |
| **综合** | **6.5/10** | 架构是真的，配置与等价性是打折的 |

---

## 6. 问题 (d)：核心流程 vs 2026 行业趋势

### 6.1 Thinkback 的实际流程（逐跳核实）

```
POST /v2/memory/events
 → 幂等（event_id 指纹 / Idempotency-Key）
 → domain.safety 写入门禁（命中 ⇒ skipped，原文留库但隔离出召回）  service.py:892+
 → L1 写 PG journal
 → L2 写拼接占位摘要（永远先写）                                l2_refresh.py:1-16
 → L2 去抖后台 LLM 综合刷新（4 段结构化画像）                     l2_refresh.py:121-189
 → 排 L3 后台任务（队列满 ⇒ 503 背压）                          l3.py:71-96
 → L3 抽取（默认 mem0 内建；或 own 逃生舱）                      service.py:6471-6603
 → 写入后回读校验（查不到 ⇒ 判失败，不静默成功）                  service.py:6200-6260
 → 归属校验（ASCII 确定值 grounding；拒绝不入索引）              domain/attribution.py
 → P0 槽位源交叉校验（8 类槽位）                                domain/slots/support.py
 → 二次遮罩回滚（写期间被删 ⇒ 撤销）                             service.py:6604-6616
 → 写本地索引 ins_memory（ACTIVE），同槽位冲突记忆置 SUPERSEDED   service.py:6811+
 → P0 槽位回填（local-p0: 合成 ID，仅本地索引）

POST /v2/memory/recall
 → 无 requester + 装了准入层 ⇒ fail-closed（不碰引擎）            service.py:665
 → L1 缓存 / L2 摘要（DIRTY/REBUILDING 跳过，STALE 标降级）
 → L3 引擎召回（admission_filter 推入查询；limit × 2 放宽）        service.py:2401-2420
 → 逐条：阈值判定 → 本地索引白名单 → 准入权威判定 → 过期/失效双闸
   → 单槽位精确提问过滤                                            service.py:2432-2489
 → 槽位回填（也过准入）                                          ADR-0029 修订一
 → dedupe_and_clip（token 预算）
 → suggested_action + filtered_out + degraded
```

### 6.2 趋势对照：符合 / 领先 / 落后

| 趋势（2026） | Thinkback 状态 | 判定 | 证据 |
| --- | --- | --- | --- |
| **检索前权限过滤（permission-aware retrieval）** | mem0 路径真做；hindsight 路径降级 | **领先**（且是 OWASP LLM08 正面命中） | `service.py:617-634`、`:2397-2408`；`mem0_adapter.py:198-225` |
| **可核验的删除 / 擦除证明** | 5 档 + 逐位置证明 + **离线独立核验器** | **领先（全生态唯一）** | `domain/erase.py:54-125`；`cli/verify_erase.py:303-409` |
| **「我知道但你不能看」与「我没有」分离** | 四态语义，`refuse` ≠ `no_memory` | **领先** | `domain/admission.py:41-61`；ADR-0023 |
| **来源溯源（memory ← 原文高亮）** | 每条记忆带 `source_refs`，治理台可跳原文 | **领先** | `service.py:7630-7690`；README 截图 |
| **上下文视图结构化（不是自由文本摘要）** | L2 输出 4 段固定 schema | **领先** | `domain/summarization.py:51-57`；`l2_refresh.py:368-402` |
| **可见降级而非静默失败** | `degraded` + `degradation_reasons` 数据化 | **领先** | `service.py:2362-2557`；ADR-0015 |
| **双时态（bi-temporal）** | `valid_at`/`invalid_at` + 同槽位新事实优先 | **符合** | `service.py:6932-6968`、`:2459-2462` |
| **类型化记忆 + 策略版本** | 7 类型 profile + per-type prompt + `policy_version` | **符合（治理维度领先）** | `profiles/thinkback.json`；`domain/memory_types.py` |
| **衰减 / 遗忘（decay）** | 有，但默认关 | **符合但未启用** | `memory/decay.py:47-194`；`config.py:223` |
| **混合检索（dense + BM25）** | 有，但**实测无可测量收益**（候选池见底，换手率 1:1） | **符合但收益未证实** | HANDOFF「hybrid 混合召回没有可测量收益」：字面量 include 覆盖 43.5%→44.4%，逐 checkpoint 13 变好/14 变差，符号检验 **p = 1.00** |
| **知识图谱 / 实体关系边** | **没有**。冲突裁决靠 8 类 P0 槽位正则 + 属性名兜底 | **落后（最大缺口）** | `domain/slots/`（8 槽位）；`service.py:7562-7586`；对比 Graphiti 34k★ / cognee 34k★ / Hindsight 图检索 / TencentDB CodeGraph / OpenViking link graph |
| **episode / semantic / procedural 三分** | **没有**。类型是「画像/偏好/事件/状态/承诺/计划/约束」，**不是记忆形态学分类**。**并且是双重缺席**：①Thinkback 自己的类型注册表无形态维度（`domain/enums.py:23-31`）；②**引擎侧本来有**（mem0 2.2.1 `mem0/configs/enums.py` 的 `MemoryType` = `SEMANTIC/EPISODIC/PROCEDURAL`，`_create_procedural_memory` 实现在 `main.py:2007-2050`），但 **Thinkback 从不传 `memory_type`**（`mem0_library.py:581-590`），且 mem0 的 `add()` 对 `memory_type` **只接受** `procedural_memory`（`main.py:829-838` 其它值报错，`main.py:853` 标注即将移除该支持）⇒ **Thinkback 事实上只用 semantic 记忆** | **落后（双重缺席）** | `domain/enums.py:23-31`；`profiles/thinkback.json`；对比 Hindsight 明确分 world facts / experiences / observations / mental models |
| **后台巩固 / consolidation（sleep-time compute）** | 只有 L2 摘要的**去抖刷新**；**L3 事实没有后台巩固**（抽取即终态，无「多事实合成观察/心智模型」这一层） | **落后** | `l2_refresh.py:1-16`（自比 Letta sleep-time，但只覆盖 L2）；对比 Hindsight `engine/consolidation/`（`consolidator.py` / `triage.py` / `prompts.py`）、MemOS dreaming、Letta sleep-time、langmem background manager |
| **Agentic 主动记忆读写工具（hot path）** | **没有**。只有被动 `POST /events` + 服务端召回 | **落后** | Thinkback 只有 6 个 MCP 工具且无「让 agent 自己 decide 写不写」；对比 langmem `create_manage_memory_tool` / `create_search_memory_tool`、TencentDB `tdai_memory_search`（`auto-recall.ts` 的 `<memory-tools-guide>` 明确「每轮最多调用 3 次」）、Hindsight `reflect`、Letta `claude-subconscious` |
| **记忆投毒 / 不可信内容防护** | **只有写入侧词表门禁**（`domain/safety.py` 的 `RESTRICTED_PATTERNS`）+ 信任等级三档（`trust_level`）+ `quarantined` 标记 | **落后（部分）** | `domain/safety.py:28-45`；`service.py:7641-7649`；`domain/entities.py:206-214`。**缺口**：`quarantined` 在代码里**只被读、从未被写**（`grep quarantined` 只命中 `service.py:182`（保留键）与 `:4212`（读出））；无「低信任记忆不得进入召回 / 不得参与二次抽取」的传播规则；无「投毒检测」 |
| **多模态记忆** | **没有**。`messages` 只有 role/content 文本 | **落后** | 对比 MemOS「Native text, images, tool traces, personas」、OpenViking 多模态资源、TenantDB CodeGraph |
| **Just-in-time retrieval / context engineering 融合** | **部分**。有 token 预算裁剪与去重（`domain/recall_policy.py`），但没有「按需拉取」的上下文装配 API | **部分落后** | `domain/recall_policy.py`；无 prefetch / context-package 端点 |
| **参数化记忆 / 潜空间记忆** | 无 | **明确不追** | 对比 `EverMind-AI/MSA`（3,517★，潜记忆框架，2026-05 后无提交）；这是研究路线，与「可核验治理」不兼容 |

### 6.3 分级建议

#### **必须补（不做则定位受损）**

| # | 事项 | 理由 | 成本 |
| --- | --- | --- | --- |
| **M1** | **默认开启准入层 + 强制可信身份源**（ADR-0033 / ROADMAP P1 未决） | **「治理优先」在默认配置下是不成立的**（`config.py:186` 默认 false）。要么默认开 + 配 `TRUSTED_REQUESTER_HEADER`/`TRUSTED_GROUPS_HEADER`（两者必须成对，`config.py:306-310` 已校验），要么在 README 首屏明确写「治理是可选装配件」并调整定位措辞 | 配置 + 迁移文档 + 端到端用例（fail-closed / `answer_redacted` / `filtered_out`） |
| **M2** | **把 hindsight 的 ACL 映射到 item-level `tags`** | 上游 v1.4.1 已支持 `RetainRequest.items[].tags` + SQL 内 `tags_clause` + `tag_groups` 复合布尔 + `any_strict` 排除 untagged。**不接 = 主动放弃唯一能补齐「第二个引擎治理等价性」的机会**。接了之后 hindsight 可声明 `RETRIEVE_FILTERS_BEFORE_TOPK`，两个引擎的治理强度才可比 | 适配器改 ~30 行 + 能力位切换 + 降级测试 |
| **M3** | **独立核验器按引擎分派向量库扫描** | `cli/verify_erase.py:57-105` 写死 pymilvus，`:238-249` 无分派。**换引擎后 `vector_store` 位置永远 `not_scannable` ⇒ 独立复核能力随引擎消失** | 抽象 `VectorStoreAdmin`（ADR-0019 §1 已设计未做）+ 核验器改分派 |
| **M4** | **审计账本加哈希链（可选 HMAC 锚定）** | Thinkback 审计是「应用级追加，无哈希链无签名」（README 自述）。**cognee 的 `anchors.py` 已经证明这形态可行**（HMAC 签链头 + 库外 JSONL 锚定，防「改库后重算链」）。Thinkback 卖「可核验」，审计却不可抗篡改，是叙事漏洞 | `ins_admin_audit` 加 `prev_hash`/`entry_hash` + 锚文件 + 核验命令 |
| **M5** | **记忆形态学分类（episode / semantic / procedural）落到类型注册表** | 2026 全生态共识：Hindsight（world facts / experiences / observations / mental models）、MemOS（graph 可编辑）、TencentDB（L0–L3）、OpenViking（memories / skills / resources）。Thinkback 的 7 类型是**业务用途分类**（画像/偏好/事件…），**不是记忆形态分类** —— 而 CONTEXT.md 自己把 `procedure`（程序性规则，需审批）排除在默认注册表外（`domain/memory_types.py:141-148`），导致「procedural memory」这一形态**整类缺席**。**注意引擎侧本来就有**：mem0 2.2.1 的 `MemoryType` 枚举含 `SEMANTIC/EPISODIC/PROCEDURAL` 与 `_create_procedural_memory` 实现，只是 Thinkback 从不传 `memory_type` 且 mem0 对该参数只接受 `procedural_memory` ⇒ **形态维度是「已存在但未接线」**，接线成本低于从零设计 | 注册表加 `memory_form` 维度（不破坏现有 `memory_type`）+ 评审流落地 |
| **M6** | **更正仓库内对 mem0 2.2.1 的过期描述** | `src/thinkback/memory/service.py:6893-6896` 仍写着「mem0 让 LLM 对每条事实给出 ADD/UPDATE/DELETE/NONE… DELETE 事件带的是被删记忆的既有 backend id，且 mem0 已经在向量库把它删掉了」。**实测 v2.2.1 已 ADD-only**（`main.py:944` 用 `ADDITIVE_EXTRACTION_PROMPT`；`DEFAULT_UPDATE_MEMORY_PROMPT` 全仓只有定义与测试两处命中，无生产调用；`add()` 返回恒为 `"event": "ADD"`）⇒ 该分支是**死路径**，注释误导了后续维护者对「引擎裁决冲突」的依赖判断。同类过期描述见 `docs/adr/0015-engine-silent-failure-and-attribution.md`（仍按旧版 ADD/UPDATE/DELETE 描述 mem0） | 注释与 ADR 更新 + 补一条「锁定版本行为基线」的契约测试（断言 `add()` 只返 ADD） |

#### **值得补（提升趋势契合度，但不影响定位成立）**

| # | 事项 | 理由 |
| --- | --- | --- |
| **W1** | **L3 后台巩固（consolidation）** | Hindsight 有 `engine/consolidation/`（consolidator / triage / prompts）、MemOS 有 dreaming、langmem 有 background manager。Thinkback 抽取即终态，**没有「多条原子事实 → 一条更高层观察」这一层** —— 而这正是 Hindsight 的 `observations` 与 Thinkback 的 L2 结构化视图之间的结构性差距 |
| **W2** | **知识图谱 / 实体关系边的最小形态** | 冲突裁决目前靠 8 类 P0 槽位正则 + 属性名兜底（`domain/slots/`），**中文垂类属性（制程节点、常用机台）没有冲突键**，`_report_unresolvable_conflict_key`（`service.py:7428-7452`）会把它报成 warning 但**不解决**。最小可行形态：把 mem0 的 entity linking（`mem0/utils/entity_extraction.py`）+ `entity_boost`（已在 `score_details` 里）升格为 Thinkback 自己的实体-事实边，落在 PG，不必引入图数据库 |
| **W3** | **信任分层传播（memory poisoning）** | `quarantined` 字段已存在但**只读不写**；`trust_level` 三档已推导但**不参与召回过滤**。最小闭环：untrusted 来源（`SourceType.IMPORT`）的记忆不得参与二次抽取与槽位回填，且召回时降权 + 标注 |
| **W4** | **Active memory tools（hot path 写）** | 生态共识在往「agent 自己决定写不写」走（langmem / TencentDB / Hindsight reflect）。Thinkback 的「被动事件管道」对「什么值得记」没有发言权 —— 而这恰恰是抽取质量上限的根因之一（与 M1 同源：治理强但能力上限受制于引擎） |
| **W5** | **rerank 接上** | mem0 有 5 种 reranker、Hindsight 有 `reranker_score`，Thinkback **一个都没用**。语义+BM25 已实测无收益（候选池见底），**rerank 是同一问题的另一种解法**（在候选池内重排而非扩充），值得试 |
| **W6** | **多模态** | MemOS / OpenViking / TenantDB 都做了。Thinkback `messages` 只有 role/content ⇒ 图像、表格、代码块进不来。**但这是能力扩张不是治理扩张**，优先级低于 M 系列 |

#### **明确不追（追了会伤害定位）**

| # | 事项 | 理由 |
| --- | --- | --- |
| **N1** | **参���能力榜（LongMemEval / MemoryAgentBench / GateMem MGS）** | ADR-0034 已决；GateMem 数据（Long-Context 49.0 vs Mem0 18.0）说明这是输的战场；治理维度才是 Thinkback 能给出可核验差异的地方 |
| **N2** | **参���化 / 潜空间记忆** | `EverMind-AI/MSA`（3,517★，2026-05 后无提交）。训练型记忆与「可核验、可删除、可溯源」的治理契约**方向相反**（参数不可逐条删除、不可逐条举证） |
| **N3** | **自研向量检索 / 多信号融合引擎** | ADR-0015 已否决：「25 种向量库抽象 + 多信号融合是真实资产，重写是浪费」。**且 Thinkback 的差异化不是检索质量** |
| **N4** | **Fork / 基于 MemOS 或 memU 重构** | `docs/research/competitive-positioning.md` §6 已详审；且两者都无逐位置擦除证明，**重写会把已经落地的治理资产清零** |
| **N5** | **多模态 + 知识图谱 + 技能库三件套齐上** | OpenViking 的形态（knowledge + memory + skills 一体）对应的是「agent 平台」定位，不是「记忆服务」定位。**摊薄是当前最该避免的事** |

---

## 7. 具体改进选项（按投入产出排序）

### 选项 A：把「治理优先」从口号变成默认（1–2 周）
- `MEMORY_ADMISSION_ENABLED` 默认改 `true`，同时强制要求 `TRUSTED_REQUESTER_HEADER` + `TRUSTED_GROUPS_HEADER` 成对配置（`config.py:306-310` 已有此校验）。
- 存量数据无标签 ⇒ fail-closed 会「看起来记忆全丢」⇒ 需要**迁移路径**：给无标签记忆回填 `acl_audience=user:<owner>`，并把回填做成显式的一次性任务而非自动。
- README 首屏的能力表从「装了准入层之后」改成「默认即开」。
- **产出**：定位与默认行为一致；`degradation_reasons` 的价值（fail-closed、filtered_out）才在真实流量里出现过。

### 选项 B：补齐 hindsight 的准入对齐（3–5 天）
- `hindsight_adapter.retain`：把 `acl_audience` 映射成 item-level `tags`（v1.4.1 `items[].tags`），把 `acl_redact` 映射成第二个 tag。
- `hindsight_adapter.recall`：把 `admission_filter` 的受众组转成 `tags` + `tags_match="any_strict"`（**必须 strict** —— 默认 `any` 包含 untagged，语义与 fail-closed 相反）。
- 声明 `RETRIEVE_FILTERS_BEFORE_TOPK`，并**保留**服务层纵深防御。
- **产出**：两个引擎在治理强度上第一次可比；`engine_admission_filter_unsupported` 的降级路径有了实际使用者。

### 选项 C：核验器与向量库解耦（1 周）
- 落 ADR-0019 §1 的 `VectorStoreAdmin`（`ensure_collection` / `health` / `begin_mirror` / `finish_mirror`）。
- `cli/verify_erase.py` 的 `_scan_vector_store` 改为按 `engine_id`/provider 分派；`--milvus-url` 保留为兼容别名。
- `erase_scanner.mem0_session_scope`（`:23-40`）这类 mem0 专属拼法移到 mem0 适配器侧，核验器不再复刻 mem0 内部约定。
- **产出**：ADR-0019 从 `partially implemented` 走向 `implemented`；「换引擎后核验能力不丢」。

### 选项 D：审计账本加链（3–5 天）
- `ins_admin_audit` 加 `prev_hash` / `entry_hash`（规范 JSON + `\x1f` 分隔，参考 cognee `integrity.py` 的做法），锚头 HMAC 签名后写库外 JSONL。
- `GET /v2/memory/audit` 加 `verify` 模式与独立 CLI 子命令。
- **产出**：与 cognee 的 provenance ledger 同档；「可核验」从「删除可核验」扩展到「治理记录不可篡改」。

### 选项 E：记忆形态学 + 信任传播（1–2 周）
- 类型注册表加 `memory_form: episode | semantic | procedural`（不破坏既有 `memory_type`）。
- `procedure` 类型落地审批流（CONTEXT.md 写着「尚未实现」），先做「人工确认队列」最小版。
- `quarantined` 从「只读字段」变成「可写的降级状态」：untrusted 来源的记忆不进二次抽取、不进槽位回填、召回时标注。
- **产出**：补上 episode/semantic/procedural 三分与投毒防护两个最大缺口。

### 选项 F（可选，若要追能力）：把抽取权收回
- 把 `extraction_mode=own` 从「逃生舱」升级为「默认 + A/B 门控」：真实栈 A/B 已在 `tests/script/eval_extraction_mode_ab.py`（8 条半导体语料 / 13 个期望事实）证明与 mem0 打平（覆盖率 1.00 / 空抽率 0.00 / 中文合规 1.00）。
- 打平即换默认的判据应是「**可归因**」而非「更强」：own 抽取让归属校验作用于**抽取结果本身**，而不是作用于引擎二次改写后的文本（ADR-0015 §2 的口径）。
- **风险**：mem0 的实体内链与 BM25 融合在 own 模式下会失效（`infer=False` 时引擎只做嵌入），召回质量可能下降 ⇒ 必须先补 W5（rerank）再切。

---

## 8. 风险清单（对当前定位的威胁，按时间尺度）

| 威胁 | 触发条件 | 影响 | 现有缓解 |
| --- | --- | --- | --- |
| **mem0 OSS 追平 Platform** | mem0 把 v3 算法开源（README 暗示 Platform 与 OSS 有差） | Thinkback 的「治理外壳包着一个弱一点的引擎」叙事被削弱，但治理层不变 | 引擎可插拔 + 自建抽取逃生舱 |
| **Hindsight 补齐治理能力** | Hindsight 增加 history 删除入口 / 鉴权默认开 | 换引擎的收益变大，Thinkback 的「引擎换不动治理」价值上升 | 定位已就位；需补 M2/M3 |
| **TencentDB Memory Hub 向上做「可插拔引擎」** | 腾讯把 MemoryCore 的 backend 选择抽成端口（`store-configs.ts` 已有 `DbChoice` 抽象雏形：`sqlite` / `tcvdb` / `mongodb` 三选一，`MemoryCore/src/core/store/backend-selection/store-configs.ts`） | **最直接的竞争威胁**：有商业团队、有面板、有 SSO、有 ACL | 差异在逐位置擦除证明 + 独立核验器 + 四态语义 + 跨引擎治理等价 |
| **cognee 的 provenance 链成熟** | cognee 把 ledger 的 delete/erase 做成可核验的擦除证明 | 「可核验删除」不再是 Thinkback 独有 | Thinkback 的证明是**删除证明**（不是来源溯源），口径不同但需要说明 |
| **OpenViking 默认开 ACL + 修 aggregate bypass** | `acl.enabled` 默认 true；`semantic_processor.py` 的 `bypass_acl=True` 被修 | 「检索前 ACL + 聚合产物求交」不再独有 | Thinkback 的聚合受众交集（`narrowest_audience`，`domain/admission.py:143`）已修，是可引用的具体差异 |
| **Supermemory 开源 server 源码** | 「server 源码不在公开仓库」是当前边界 | 企业级治理能力变成免费 | 差异化在可核验性而非治理功能本身 |
| **生态注意力转移** | agent harness（openclaw 397k★、affaan-m/ECC 332k★）吸走开发者 | 独立记忆服务的采用面变窄 | 定位是企业后端，不是 harness |

---

## 9. 未核 / 明确不核清单

1. **未跑任何 Thinkback 测试、评测、mutation audit**（仓库约束）。所有代码结论均来自**静态阅读 + 行号引用**。
2. **未做 mem0/hindsight 的运行时 A/B**（需真实 Milvus + PG + LLM 环境）。引擎能力差异沿用仓库内已有实测（`docs/research/engine-comparison-hindsight-vs-mem0.md`）并用上游源码复核。
3. **未核 Hindsight v1.4.1 的 `llm_requests` / `audit_log` 保留期默认值**（本次未拉取其 alembic 与 config 默认；仓库内 `hindsight-engine-audit.md` 有 v1.3.2 的记录：默认开、存原文、单条删除不清理 —— 本次未逐条复核 v1.4.1）。**但 v1.4.1 的 `api/http.py` 确认 `audit_log` 是 per-bank 可覆盖开关（`:4524`）、且有 `@audited(...)` 装饰器（`:5819`），与「默认关、存完整 request JSON」的 v1.3.2 记录方向一致。**
4. **未核 OpenViking 的 `acl.enabled` 在 2026-12-30 的确切默认值**（文档写 default false；代码路径未逐行复核）。
5. **未核 Thinkback 各竞品的 SSO 是否已 GA**（TencentDB 的 `redirect-oauth2` provider 形态已确认存在，未确认生产可用性）。
6. **GateMem / LongMemEval 的数字沿用仓库内记录**（ADR-0034 引用的 2026-12-29 取数），本次未重取榜单。
7. **未复核 mem0 `main` 分支（2026-12-30）相对 v2.2.1 的其它行为差异** —— 本次只核了抽取路径、返回事件形状、entity linking 错误处理、vector store 过滤表达式、reranker 目录、MemoryType 枚举六处。

---

## 9b. 本次调研对仓库内既有描述的更正（供后续修订参考）

| # | 仓库内描述 | 位置 | 实测结论 |
| --- | --- | --- | --- |
| C1 | 「mem0 让 LLM 对每条事实给出 ADD/UPDATE/DELETE/NONE（`mem0/configs/prompts.py:176`），DELETE 事件带的是被删记忆的既有 backend id，且 mem0 已经在向量库把它删掉了」 | `src/thinkback/memory/service.py:6893-6896` | **过期**。锁定的 mem0 2.2.1 用 `ADDITIVE_EXTRACTION_PROMPT`（`main.py:944`），`DEFAULT_UPDATE_MEMORY_PROMPT` 全仓仅定义 + 测试两处命中、无生产调用，`add()` 返回恒为 `"event": "ADD"`（`main.py:1209-1212`）⇒ 该分支是死路径 |
| C2 | ADR-0015 用 mem0#7997/#8201 论证「引擎静默失败」 | `docs/adr/0015-engine-silent-failure-and-attribution.md` | **部分仍成立**。#8201 实测确认（`main.py:1202-1204` 两处 `logger.warning` 吞掉 entity linking 失败）；#7997 的 MongoDB 路径实测确认（`mongodb.py:147-148`）；但 **v2.2.1 已在向量库层修掉了一部分**（`main.py:1055-1076` 的 `persisted_records` + `VectorStoreError`）⇒ **ADR-0015 的核心结论（需要回读校验）仍成立**，但引用的具体失效形态需要按 v2.2.1 更新 |
| C3 | ADR-0015 否决换 graphiti 的理由「`group_id` 可选、默认跨全部 group 读（其 #2254 承认，等 1.0）」 | `docs/adr/0015-engine-silent-failure-and-attribution.md` | **过期**。Graphiti #2254 已于 2026-12-08 关闭，v1.0.1 起 `group_id`/`group_ids` 必填 ⇒ **该否决理由不再成立**，Graphiti 1.0.1 反而是隔离最严格的图引擎候选 |
| C4 | ADR-0016 称「mem0 v3 是 ADD-only（矛盾事实并存，issue #5867 / #4956）」 | `docs/adr/0016-engine-pluggable-and-capability-declaration.md` | **需要修订口径**。ADD-only 属实，但**锁定版本 2.2.1 已经是 ADD-only**（不是「v3 才 ADD-only」）⇒ 「换引擎解决冲突裁决」这条论证的前提要重写（结论不变：冲突由 Thinkback 自己裁决） |
| C5 | ADR-0025/0034 引用的 GateMem 数字 | 多处 | **沿用，未重取**（见 §9.6） |
| C6 | hindsight 适配器缺 `RETRIEVE_FILTERS_BEFORE_TOPK` 的表述「Hindsight 的召回过滤条件只认 tags，不认 metadata 里的键值对」 | `src/thinkback/memory/backends/hindsight_adapter.py:48-53` | **表述正确但归因要改**。上游 v1.4.1 的 `tags` 过滤**是 SQL 内 pre-top-k**（`engine/sql/postgresql.py:444-580` 的 `tags_clause`/`groups_clause` 在 WHERE 里），且支持 `tag_groups` 复合布尔与 `any_strict` 排除 untagged；**缺的只是 Thinkback 适配器没做 `acl_audience → tags` 的映射**（`retain` 的 payload 只带 `content`/`document_id`/`metadata`，`:181-197`）⇒ **这是「未接线」而非「上游做不到」** |

---

## 10. 最终结论

1. **定位合理**。「企业 AI 助手的可插拔记忆服务」在 2026-12 是**正确的反共识定位**：同期生态把治理普遍商品化/闭源化（claude-mem 明确列为商业保留区、Supermemory 服务端不开源、cognee 的 Postgres 生产版是授权产品），Thinkback 站在「开源 + 治理可核验 + 引擎中立」这个确实少人的位置。ADR-0034「不卷能力榜」的裁决有数据支撑（GateMem: Long-Context 49.0 vs Mem0 18.0；Thinkback 公平口径 utility 0/4 域领先参考实现）。

2. **但定位与默认行为不一致**（最需要立刻修的）：`memory_admission_enabled=false`、`memory_retention_enabled=false`、`memory_decay_enabled=false`、调用方鉴权不内置 ⇒ **默认部署拿不到「治理优先」的实质**。这是产品形态问题，不是路线问题。

3. **可插拔性真实度 6.5/10**：端口设计 9/10、治理解耦 9/10、降级诚实度 9/10；**适配器能力对等性 3/10、向量库可插拔 3/10、核验器引擎覆盖 4/10**。两个随包引擎**治理能力不对等**（mem0 11 项 vs hindsight 9 项，**交集 8 项**；mem0 独有 `HISTORY_PURGE`/`CALLER_EXTRACTION`/`RETRIEVE_FILTERS_BEFORE_TOPK`，hindsight 独有 `NATIVE_REFLECT`），因此「换引擎」在治理强度上不是等价替换。

4. **核心流程：治理维度领先，记忆形态维度落后**。领先项（准入前过滤、四态语义、逐位置擦除证明 + 离线核验器、溯源、类型 profile、可见降级、结构化上下文视图）是真领先；落后项（知识图谱/实体边、episode/semantic/procedural 三分、L3 后台巩固、agentic 主动记忆、投毒传播、多模态）是真落后。**必须补 6 项**（默认开准入、hindsight ACL 对齐、核验器解耦、审计加链、记忆形态分类、更正 mem0 2.2.1 的过期描述），**值得补 6 项**，**明确不追 5 项**（尤其不追能力榜与参数化记忆）。

5. **最锋利的外部威胁不是 mem0，是 TencentDB Memory Hub**：它有 31.7k★、MIT、腾讯商业团队、Memory Panel 管理台、OAuth2 provider registry、L0–L3 分层、Team/User/Agent ACL，而且 `MemoryCore/src/core/store/backend-selection/store-configs.ts` 已经在做「存储后端可选（sqlite/tcvdb/mongodb）」的抽象雏形。**Thinkback 的差异化必须从「有治理」收敛到「治理可被第三方独立核验」**——这是竞品短期内最难复制的一项（需要独立核验器、离线扫描器、多位置扫描结论的诚实语义）。

6. **本次调研发现的最有价值的一条「好消息」**：Thinkback 的治理**对引擎能力的依赖远低于预期**。实测确认 mem0 2.2.1 已 ADD-only（不裁决冲突）、L2 摘要与抽取指令由 Thinkback 自己拼、保留/衰减/准入/定档全在服务层 ⇒ **治理层的引擎依赖接近零，唯一真正不可替代的引擎依赖是「抽取 + 语义检索 + 嵌入」三件事**。这反过来把「可插拔性真实度」的短板定位得更准：**不是治理不可插拔，而是「抽取 + 检索」这两件事目前只有 mem0 一个实现真正接通了治理契约（hindsight 的抽取指令不生效、准入不推入）。**

---

### 附录 A：本次调研使用的外部命令（可复现）

```bash
# 元数据
gh api repos/<owner>/<repo> --jq '{full_name, stargazers_count, pushed_at, license: .license.spdx_id, archived, fork}'
# 重定向核实
gh api -i repos/vectorize-io/hindsight | head -1     # → 200, full_name=hindsightai/hindsight
gh api -i repos/EverMind-AI/EverMemOS | head -1      # → 200, full_name=EverMind-AI/EverOS
# 源码
gh api repos/mem0ai/mem0/contents/mem0/vector_stores/milvus.py?ref=v2.2.1 --jq '.content' | base64 -d
curl -sL https://raw.githubusercontent.com/hindsightai/hindsight/v1.4.1/hindsight-api-slim/hindsight_api/api/http.py
# 检索
gh search repos "agent memory in:name,description stars:>1500 pushed:>2026-10-01" --sort stars --limit 30
```

### 附录 B：关键代码位置索引

| 主题 | 位置 |
| --- | --- |
| 引擎端口与能力位 | `src/thinkback/domain/engine.py:64-140`、`:363-541` |
| 启动期强制校验 | `src/thinkback/domain/engine.py:216-249` |
| 引擎注册表 | `src/thinkback/memory/backends/registry.py:60-195` |
| mem0 适配器（能力声明 10 项） | `src/thinkback/memory/backends/mem0_adapter.py:93-117`、`:169-225` |
| hindsight 适配器（能力声明 7 项） | `src/thinkback/memory/backends/hindsight_adapter.py:126-138`、`:142-218`、`:222-299` |
| hindsight 擦除与残留 | `src/thinkback/memory/backends/hindsight_erase.py:61-118`、`:141-211` |
| 准入层与四态 | `src/thinkback/domain/admission.py:41-61`、`:304-352`、`:535-623` |
| 准入过滤器推入引擎 | `src/thinkback/memory/service.py:617-634`、`:2397-2420` |
| 阈值与分数分解 | `src/thinkback/memory/service.py:6174-6194`；`src/thinkback/memory/schemas.py:368-371` |
| 擦除档位推导 | `src/thinkback/domain/erase.py:54-125` |
| 擦除证明与扫描 | `src/thinkback/domain/proof.py:110-245`；`src/thinkback/memory/erase_scanner.py` |
| 独立核验器 | `src/thinkback/cli/verify_erase.py:108-182`、`:303-409` |
| 自建抽取 | `src/thinkback/memory/own_extraction.py:85-141`；`src/thinkback/memory/service.py:6410-6469` |
| L2 LLM 摘要 | `src/thinkback/memory/l2_refresh.py:121-189`、`:349-365`；`src/thinkback/infra/llm.py:17-80` |
| 抽取指令（8 条） | `src/thinkback/domain/prompts.py:24-36` |
| 冲突键与 supersede | `src/thinkback/memory/service.py:7384-7422`、`:7562-7586` |
| 保留 / 衰减 | `src/thinkback/memory/retention.py:79-189`；`src/thinkback/memory/decay.py:47-194` |
| 信任与隔离（内容门禁） | `src/thinkback/domain/safety.py:28-56`；`src/thinkback/memory/service.py:7641-7649` |
| 配置默认值（治理全关） | `src/thinkback/infra/config.py:81`、`:139`、`:186`、`:223`、`:257-258` |
| Milvus 硬编码 | `src/thinkback/memory/backends/mem0_library.py:132-139`、`:157`、`:718-800` |
| 核验器写死 pymilvus | `src/thinkback/cli/verify_erase.py:57-105`、`:238-249`、`:415-424` |

### 附录 C：上游源码引用（2026-12-31 实测）

| 上游文件（tag/ref） | 关键行 | 用途 |
| --- | --- | --- |
| `mem0ai/mem0` `mem0/memory/main.py` @ `v2.2.1` | `:944` `ADDITIVE_EXTRACTION_PROMPT`；`:1209-1212` 返回恒为 ADD；`:1055-1076` `persisted_records` + `VectorStoreError`；`:1202-1204` entity linking 吞异常；`:2007-2050` `_create_procedural_memory`；`:829-838` `memory_type` 只接受 procedural；`:853` procedural 待移除 TODO | C1/C2/C4 的证据 |
| `mem0ai/mem0` `mem0/utils/scoring.py` @ `v2.2.1` | `:110-112` 语义分先过阈；`:126-135` `score_details` 键名 | 阈值与分数分解口径 |
| `mem0ai/mem0` `mem0/vector_stores/milvus.py` @ `v2.2.1` | `:149-174` `_create_filter` 只接受标量；`:145` insert 不检查 `insert_count`；`:237-267` `keyword_search` | 准入过滤与 BM25 分路 |
| `mem0ai/mem0` `mem0/vector_stores/mongodb.py` @ `v2.2.1` | `:147-148` `except PyMongoError: logger.error(...)` | issue #7997 现状 |
| `mem0ai/mem0` `mem0/configs/enums.py` @ `v2.2.1` | `MemoryType` = SEMANTIC/EPISODIC/PROCEDURAL | 形态分类缺席 |
| `mem0ai/mem0` `mem0/configs/prompts.py` | `DEFAULT_UPDATE_MEMORY_PROMPT` @ `:176`（**无生产调用**）、`ADDITIVE_EXTRACTION_PROMPT` @ `:468` | C1 的证据 |
| `hindsightai/hindsight` `hindsight-api-slim/hindsight_api/engine/search/tags.py` @ `v1.4.1` | `:1-30` 五种 `TagsMatch`；`:92-106` index-only 判定；`:125+` `build_tags_where_clause` | 标签过滤语义（`any` 含 untagged） |
| `hindsightai/hindsight` `.../engine/sql/postgresql.py` @ `v1.4.1` | `:444-580` `tags_clause` / `groups_clause` 进 WHERE | **pre-top-k 的上游依据** |
| `hindsightai/hindsight` `.../engine/search/retrieval.py` @ `v1.4.1` | `:135-232` tags 透传 | 同上 |
| `hindsightai/hindsight` `.../api/http.py` @ `v1.4.1` | `:1332-1400` `MemoryItem.tags`（retain 侧 item-level tags）；`:700-720` `RecallRequest.tags/tags_match/tag_groups`；`:4524` `audit_log` per-bank 开关；`:5805-5841` `/memories/invalidate`；`:1394-1397` item tags 说明 | C6 的证据 |
| `getzep/graphiti` | issue #2254 状态 `closed`（2026-12-08）；release `v1.0.1`（2026-12-17）、`mcp-v2.0.0`（2026-12-27） | C3 的证据 |
| `MemTensor/MemOS` `src/memos/memories/textual/tree.py` | `:402-413` `delete()` 里 `except Exception: logger.warning(...)` | ADR-0016「不采信引擎自报」的论据仍成立 |
| `topoteretes/cognee` `cognee/modules/provenance/{integrity,anchors,access}.py` | `integrity.py` 逐字段规范 JSON + `\x1f` checksum 链；`anchors.py` HMAC 签链头 + 库外 JSONL 锚定；`access.py` 按 dataset ACL 读 | 审计加链（M4）的可行形态 |
| `volcengine/OpenViking` `openviking/storage/queuefs/semantic_processor.py` | `:265-272` 聚合时 `bypass_acl=True` | 聚合产物 ACL 泄漏仍未修 |
| `TencentCloud/TencentDB-Agent-Memory` `MemoryCore/src/core/store/backend-selection/store-configs.ts` | `DbChoice` = sqlite/tcvdb/mongodb 三选一 | 「存储后端可插拔」抽象雏形（最直接的竞争威胁） |
| `TencentCloud/TencentDB-Agent-Memory` `MemoryCore/src/metadata/service/permission-checker.ts` | `checkPermission` 七步判定（资源→owner→成员→visibility→角色→ACL→deny），`private` 连 admin 也不放行 | 竞品的准入强度基线 |
| `modelcontextprotocol/servers` `src/memory` | `@modelcontextprotocol/server-memory` v2.2.4，知识图谱 JSONL，无治理 | 第 4 层基准 |
