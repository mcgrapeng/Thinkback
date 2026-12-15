# Thinkback 定位方案：记忆治理控制平面

Date: 2026-12-14. 基于三份调研（`hindsight-engine-audit.md` / `memos-fork-audit.md` / `engine-port-redesign.md`）的定位与商业化方案。

本文是**决策提案**，不是已采纳的决定。落地前需要回答 §6 的三个问题。

---

## 0. 先纠正一个范畴错误

上一轮调研摘要里我写过一张表，把 Hindsight、Mem0、MemOS、Thinkback 四者并排比「擦除完整性 / 审计账本」。**这个比较不成立**：

| | 是什么 | 层次 |
|---|---|---|
| **Hindsight / Mem0 / MemOS / Graphiti** | 记忆引擎：抽取 + 组织 + 检索 | 引擎层 |
| **Thinkback** | 记忆服务：事件契约 + 策略 + 审计 + 擦除账本 + 引擎编排 | 治理层 |

Thinkback 的 `CONTEXT.md` 早就写清了这条边界：

> **引擎 (Engine)**: 负责事实抽取与语义检索的外部组件，当前固定为 Mem0。引擎不负责写入的完成语义、删除与保留、身份与策略、上下文装配。

**「Thinkback 的擦除比 Hindsight 强」这句话本身没有意义**——就像说「Kubernetes 的日志比 Nginx 的日志好」。正确的问题是：

1. **Thinkback 作为治理层，能把哪个引擎的能力安全地交付给企业？**
2. **多引擎可插拔对 Thinkback 是净收益还是净成本？**

本文按这个框架回答。

---

## 1. 定位

### 一句话

> **Thinkback 是自托管的记忆治理控制平面：让企业能安全地、可审计地、可合规地使用任何记忆引擎。**

### 三个支柱（2026-12-15 补）

治理层不只是「一套治理机制」，它是**三个正交的选择权**。少了任何一个，Thinkback 就退化为「又一个记忆引擎的包装」：

| 支柱 | 选择权 | 对应的 ADR | 为什么是差异点 |
| --- | --- | --- | --- |
| **治理** | 擦除可证明 + 策略可追溯 + 失败可观测 | ADR-0001 / 0009 / 0015 | 五份审计核实：**没有一个对手实现**（claude-mem / OpenViking / memU / supermemory / MemOS 的物理擦除全都不成立） |
| **引擎中立** | 不被单一引擎绑架 | ADR-0016 / 0019 | 引擎层在主干上高频迭代（Hindsight 近 30 天 457 次提交、cognee 871 次），押注「引擎会变」是成立的 |
| **存储与语言中立** | 向量库可插拔 + 多语言一等支持 | ADR-0018 / 0019 | Milvus 单绑定 + 中文单语是**现网的实际约束**，也是对手没做的部分 |

**「存储与语言中立」是 2026-12-15 新增的支柱**。理由：

- **向量库**：Thinkback 现在硬编码 `provider: "milvus"`（`memory/backends/mem0_library.py:112`），且集合 schema 用了 Milvus 特有的 BM25 Function + analyzer。这既是运维锁定（换后端要重建集合 + 回填），也让「引擎中立」打了折扣——换引擎时还得换存储。mem0 自带 26 个向量库适配器，但 **BM25 只在 Milvus / Qdrant / Weaviate 实现**（实测），所以这不只是驱动替换，是**检索能力分档**。
- **多语言**：Thinkback 的中文假设是**三处硬编码**（抽取指令、集合 analyzer 默认 `"chinese"`、槽位/来源校验正则），且都是静默降级——英文语料进去不会报错，只是不命中。四个目标语言（简体 / 繁体 / 英文 / 日语）里，**繁体与日式的处理都不是「换个语言包」**：繁体要求保持源字形（不归一化），日文既不能用 CJK 二字窗也不能用空格分词。

**三条支柱是乘法关系**：治理 × 引擎中立 × 存储语言中立。OpenViking 拿走了「可见性叙事 + 多租户基础设施」，但它的物理擦除同样不成立（git 快照历史保留原文）；Thinkback 要守住的不是「治理」这个词，而是**在对手都做不到的那几项上做到可证明**。

### 三层结构

```text
┌──────────────────────────────────────────────────────────────┐
│  接入方：Agent / 应用（HTTP / gRPC / MCP）                      │
└───────────────────────────┬──────────────────────────────────┘
                            │  事件契约（event_id 幂等锚点）
┌───────────────────────────▼──────────────────────────────────┐
│  Thinkback 治理控制平面                                        │
│  ┌─────────────┬──────────────┬─────────────┬──────────────┐ │
│  │ 写入完成语义 │ 身份与策略    │ 审计与擦除   │ 引擎注册表    │ │
│  │ 回执/降级    │ 类型/分类/信任 │ 四档承诺/账本 │ 能力声明     │ │
│  └─────────────┴──────────────┴─────────────┴──────────────┘ │
│  L1 轮次 │ L2 上下文视图 │ 本地索引 │ 策略版本 │ 保留期          │
└───────────────────────────┬──────────────────────────────────┘
                            │  MemoryEngine 端口 + 能力声明
        ┌───────────────────┼───────────────────┐
        ▼                   ▼                   ▼
   ┌─────────┐        ┌──────────┐        ┌──────────┐
   │ Hindsight│        │  mem0    │        │ Graphiti │
   │ 4路检索  │        │  现役     │        │ 时序图谱  │
   └─────────┘        └──────────┘        └──────────┘
```

**Thinkback 卖的不是「记得更准」，是「敢用记忆」。** 企业不敢把记忆引擎接进生产，拦路虎从来不是召回率——是「这条记忆哪来的 / 谁能看 / 存多久 / 删干净了吗 / 出事能查吗」。

### 为什么这个定位站得住

`docs/research/2026-11-01-memory-oss-landscape.md` §8 早就列了「mem0 到哪为止 = Thinkback 的正当工作区」。三份新调研把它扩展到全引擎层：

| 治理问题 | 引擎层的答案 | Thinkback 的答案 |
|---|---|---|
| 这条记忆从哪来 | Hindsight 有 `source_fact_ids`（最优秀的）；mem0 issue #7047 open；MemOS 无 | **来源引用 + P0 槽位源校验 + 归属门禁**（ADR-0015） |
| 写入真的成功了吗 | Hindsight batch 路径默认静默；mem0 #7997 静默；MemOS `tree.py:410` 静默 | **写入后回读校验 + `degraded` + `degradation_reasons`** |
| 删干净了吗 | Hindsight trace 留原文（可配置关）；mem0 history 留原文；MemOS 失败静默 | **四档擦除承诺 + 引擎侧物理清理 + 擦除后复核** |
| 谁能看 | 三家都是应用层 filter，默认无鉴权 | **scope-by-caller 绑定 + fail-closed** |
| 存多久 | Hindsight 无 per-memory TTL；mem0 只 hide 不删；MemOS 无 | **保留期三段 + 类型级策略 + 衰减清扫** |
| 出事能查吗 | Hindsight `audit_log` 默认关；mem0 只有 per-memory history；MemOS 无 | **项目级事件日志 + 策略版本随每条记忆留存** |
| 策略变了怎么办 | 三家都没有 | **策略版本留在每条记忆上**（ADR-0009） |

**七行里引擎层没有一行给出完整答案**，而 Thinkback 七行都有实现 + ADR + 测试。这是护城河，不是包装。

---

## 2. 多引擎可插拔：是净收益，但有前提

### 2.1 用户的判断成立

**Hindsight 在引擎层确实比 mem0 强**，证据（`hindsight-engine-audit.md` §9）：

| 能力 | Hindsight v1.3.2 | mem0 2.2.1 |
|---|---|---|
| 检索路数 | 4 路（semantic / BM25 / graph / temporal） | 3 信号（BM25 需 fastembed） |
| 融合策略 | RRF **或** interleave，可配 | 固定 fusion |
| 时间感知检索 | 有（temporal arm + `temporal_window`） | **Platform-only** |
| 证据链 | `source_fact_ids` + `proof_count` + `source_facts` | **issue #7047 open** |
| 矛盾处理 | 精化而非覆盖（Observations） | **v3 ADD-only**（#5867 / #4956） |
| 幂等 | `operation_id` + chunk `content_hash` + 崩溃恢复 checkpoint | **无** |
| 覆盖写入护栏 | append 单调性断言（#3989） | **无** |
| 多语言保留 | 抽取 prompt 强制 same language and script | **无** |

对一个做中文记忆的服务，最后一行值得单独说：mem0 没有任何机制保证中文事实不被翻译或改写，Hindsight 有。

### 2.2 但「可插拔」不是免费的

**引擎可插拔的收益**：
- 不被单一引擎绑架（mem0 v3 改 ADD-only 时，Thinkback 的矛盾处理策略不必跟着坏）；
- 按场景选引擎（对话记忆用 Hindsight、需要时序图谱用 Graphiti）；
- 引擎升级风险可控（换引擎不需要改治理层）。

**成本**（`engine-port-redesign.md` §1）：
- 现有 `MemoryBackend` 端口是 mem0 形状——`add` 的返回 dict 形状、`explain` 的三路分解、`purge_history` 的内部表耦合；
- 服务层 4 处显式耦合（`local-p0:` 前缀 / `ADD` 事件 / `by_backend_id` / `explain`）；
- 205 处 `"event"` 断言 + 102 个测试替身要适配；
- **擦除语义必须按引擎能力降级**——这是最难的部分（§4）。

### 2.3 我的判断

**做，但不是「同时支持 N 个引擎」，而是「引擎注册表 + 能力声明，默认一个引擎」。**

理由：
- 治理层的价值来自**契约的严格性**，不是引擎数量。三个引擎各实现一遍擦除降级语义 = 三份可能不一致的合规逻辑；
- 端口重写成本 900–1350 行，可分 4 步落地（每步 `make check` 可绿）；
- 能力声明机制**已经在实践里存在**——`service.py:4770-4776` 的注释写着「17 处 mock 只实现 `add`，用 `getattr` 防御」，`purge_history` 的返回带 `supported: bool`。**把隐式约定显式化，不是新发明。**

**具体建议**：
1. 引擎注册表 + `EngineCapabilities` 声明落地（`engine-port-redesign.md` §4.2）；
2. **第一个新引擎选 Hindsight**，因为它补的正是 Thinkback 的弱项（4 路检索 + 时间感知 + 证据链）；
3. mem0 保留为第二个引擎（现役，不动），**不做第三个**直到有明确场景；
4. 擦除档位由**服务层按能力 + 复核结果判定**，不由引擎自报。

> **⚠️ 2026-12-14 实测修正**：本节原先写着 Hindsight 补强 Thinkback 的「4 路检索 + 时间感知 + 证据链 + **中文保留**」。
> 实测（`docs/report/2026-12-14-engine-comparison-hindsight-vs-mem0.md`）后：
> - **「中文保留」被推翻** —— 中文语料上 Hindsight 中文保留率 **0.898**，mem0 **1.000**。Hindsight 对纯英文技术术语句会整句翻英文，且**配置改不动**（`LLM_OUTPUT_LANGUAGE` 与「保持源语言」规则互斥）。这是接 Hindsight 的**阻塞项**。
> - 4 路检索 / 时间感知 / 证据链**本次语料测不到** —— 既没验证也没推翻，需要另建语料。
> - 抽取粒度差异（Hindsight 默认不做「一事一记忆」）**可修**：custom 模式 + 转写指令后，词命中从 0.960 升到 0.980。

---

## 3. Hindsight 接入的部署基线（关键）

调研发现的三个治理缺口**都是默认配置问题，不是硬伤**，必须写进部署基线并用契约测试钉住：

| 缺口 | 配置 | 生效点 | 代价 |
|---|---|---|---|
| trace 存原文 | `HINDSIGHT_API_LLM_TRACE_ENABLED=false` | `llm_trace.py:808-818` | 丢失全部 LLM 可观测性 |
| trace 存原文（精筛，**推荐**） | `HINDSIGHT_API_LLM_TRACE_EXCLUDE_SCOPES=retain_extract_facts,reflect*,memory_think,final_rewrite,consolidation_dedup` | `llm_trace.py:814`（支持 `*` 前缀，exclude 优先于 allowlist） | 只去**确认含原文**的 scope，保留 embeddings / rerank / decision 可观测性 |
| 删文档不清 trace | `HINDSIGHT_API_LLM_TRACE_DELETE_WITH_DOCUMENT=true` | `memory_engine.py:11980` | **不解决单条删除**（只在 `delete_document` 生效）+ 0.5s 竞态 |
| 无鉴权 | 内置 `ApiKeyTenantExtension` 或自实现 `TenantExtension` | `extensions/builtin/tenant.py` | 单 key 单 schema；多租户要自己写 |
| batch 抽取静默 | `HINDSIGHT_API_FAIL_ON_EXTRACTION_ERRORS=true` | `memory_engine.py:6085` | 只把 operation 标 failed，**不等于** Thinkback 的 `degradation_reasons`，需额外翻译 |

**Thinkback 的价值在这里体现**：把这些约束变成**可审计、可验证的部署契约**——启动期校验、契约测试钉住、擦除档位如实声明。Hindsight 本身不提供这些。

### 3.1 哪些 scope 真含原文（逐个核过）

**[SRC]** 全部 13 个 scope 的判定：

| scope | 含原文 | 依据 |
|---|---|---|
| `retain_extract_facts` | **是** | `fact_extraction.py:2511` —— 抽取 input 就是事件原文 |
| `consolidation_dedup` | **是** | `consolidator.py:374-377` —— `_DEDUP_PROMPT.format(new=anchor_text, existing=best_text)` |
| `reflect` / `reflect_structured` / `reflect_tool_call` | **是** | reflect 读记忆文本推理 |
| `memory_think` | **是** | 同上 |
| `final_rewrite` | **是** | 改写记忆文本 |
| `decision_recall_dedup` / `decision_recall_rerank` / `decision_consolidation_triage` | 可能 | `decision_reranker.py:125` 传入 `state`（候选记忆），需按实际 payload 判定 |
| `mental_model_delta_ops` / `mental_model_retraction_ops` | 可能 | 同上 |
| `verification` | **否** | `xai_oauth_llm.py:665-673` —— 只发 `"Say 'ok'"` 做 provider 连通性探测 |
| `embedding_*`（前缀） | **待实测** | `llm_trace.py:658` 单独归类；embeddings 的 input 是文本，**接入前应实测** |

**[INF]** 保守做法是连 `decision_*` / `mental_model_*` / `embedding_*` 一起排除，代价是丢失重排与 embedding 的可观测性。**建议接入时先跑一次 trace 表审计**：写入几条记忆后 `SELECT scope, length(input) FROM llm_requests` 看实际落了什么，再定排除列表。

---

## 4. 擦除降级：多引擎下必须诚实

这是多引擎最难的部分，也是 Thinkback 最该守住的地方。

**核心原则：擦除档位由服务层根据引擎能力 + 复核结果判定，不由引擎自报。**

| 档位 | 达成条件 | 对外声明 |
|---|---|---|
| 不可召回 | 引擎无 `SCOPED_ERASE` | 「不再被召回，记录与墓碑保留」 |
| 逻辑删除 | 引擎删了记录，但无 `HISTORY_PURGE` | 「记录已删；引擎侧残留将在保留期内过期」+ **必须写明位置与期限** |
| 物理擦除 | `HISTORY_PURGE` + 复核通过 | 「原文已从所有存储位置清除」 |
| 备份过期 | 无机制 | **不宣称**（沿用 ADR-0001） |

**约束**：没有 `HISTORY_PURGE` 能力时**绝不能报「物理擦除」**。Hindsight 默认配置下是「逻辑删除 + trace 残留」，必须如实声明——这正是 Thinkback 的差异化（对比 Hindsight README 完全不提这一档）。

**对比三家引擎的删除语义**：

| | Hindsight | mem0 | MemOS | Thinkback 需要做的 |
|---|---|---|---|---|
| 物理删除 | ✅ `DETACH DELETE` / PG DELETE | ✅ 硬删向量 | ✅ `DETACH DELETE` | — |
| 删除失败可见 | ✅ 抛异常 | ❌ 静默（#7997） | ❌ `logger.warning`（`tree.py:410`） | 擦除后复核 |
| 引擎侧残留清理 | ⚠️ 按文档 / 按 bank / 按时间，**单条不适用** | ❌ history 留原文 | ❌ | `HISTORY_PURGE` 能力位 |
| 墓碑防复活 | ✅ 有 | ❌ | ❌ | 抑制（已实现） |

---

## 5. 商业化路径

### 5.1 现状

Apache-2.0 全开源，自托管，内网部署，无鉴权（ADR 明确「进程内不做调用方鉴权」）。

### 5.2 治理能力为什么难收费

**治理能力（审计、擦除承诺、策略版本）恰恰是开源用户最想要的那部分。** 把它们闭源会让开源版变成「一个没有护城河的壳」——因为引擎层能力是别人的（Hindsight 72.9k stars、mem0 70.5k），开源用户会直接去用引擎。

### 5.3 三条路径

| 路径 | 做法 | 收益 | 风险 |
|---|---|---|---|
| **A. 开源内核 + 托管控制平面** | 治理层开源（保持 Apache-2.0），卖托管版（运维、SLA、合规认证、多租户） | 与现有开源策略一致；社区继续贡献；不破坏已有用户 | 需要运维能力；与 Hindsight Cloud / Mem0 Platform 正面竞争 |
| **B. 开源内核 + 企业版** | 核心治理开源；SSO / 多租户 / 审计导出 / 合规报告进企业版（类似 GitLab EE） | 商业化路径清晰；企业功能边界明确 | 仓库结构要拆（`ee/` 目录）；开源版功能被阉割可能招致社区反弹 |
| **C. 全开源 + 服务收费** | 保持全开源，卖实施、定制、培训 | 最简单，零结构改动 | 收入天花板低；无法支撑产品化投入 |

### 5.4 我的建议：先 A，成熟后转 B

**理由**：
- Thinkback 现在是 v0.1.0（README），没有用户基数，**过早拆 EE 会在没有收入时先付出结构成本**；
- 路径 A 与现状兼容，唯一的增量是「托管版」，可以在不改动仓库结构的前提下验证付费意愿；
- 验证成功后再把「SSO / 多租户 / 合规报告」划进企业版，此时已有收入支撑拆分成本。

**A 路径下开源版必须保留的（不能移进闭源）**：
- 四档擦除承诺 + 审计账本（护城河本身，开源才有信任）
- 类型注册表 + 策略版本
- 引擎注册表 + 能力声明
- `degraded` 契约 + 回读校验 + 归属校验

**可以进托管/企业版的**：
- 多租户隔离（`TenantExtension` 级别的运维）
- SSO / OIDC
- 审计导出与合规报告（CSV/JSON/SIEM 对接）
- 跨区域备份与恢复
- 引擎托管（代运维 Hindsight / Milvus / PG）

---

## 6. 需要你定的三件事

### 问题 1：客户是谁？

- **(a) 自托管企业内网**（现状）→ 定位不变，只是把内核从「mem0 单绑定」升级为「引擎可插拔 + 治理控制平面」
- **(b) 面向合规敏感行业**（金融 / 医疗 / 政务）→ 治理层要加合规报告、审计导出、数据驻留证明
- **(c) Agent 平台 / SaaS 厂商**（给他们提供记忆治理 API）→ 需要 SDK、多租户、SLA

**我的倾向**：(a) 起步，(b) 是最有付费意愿的方向（合规是硬预算），(c) 需要的产品能力最重。

### 问题 2：Hindsight 是不是第一个新引擎？

- **是** → 补齐 4 路检索 + 时间感知 + 证据链，但要按 §3 写部署基线 + 契约测试
- **否，先做端口抽象** → 风险更低，但短期没有可见收益
- **是，且同时把 mem0 降为备选** → 最激进，要验证 Hindsight 在真实中文语料上是否真的更强

> **⚠️ 2026-12-14 实测结论**：第三个选项的前提**已被推翻** —— Hindsight 在真实中文语料上**不比 mem0 强**（词命中 0.980 vs 1.000，中文保留 0.898 vs 1.000）。
> 选项二（先做端口抽象）现在是更稳的选择；选项一的前提成立与否取决于能否解决中文保持问题。

**我的倾向**：先做端口抽象（第 1、2 步，2 周内可落地且不改行为），再接 Hindsight。不建议同时做。

### 问题 3：商业化走哪条路？

- **A / B / C**（见 §5.3）
- 或者**暂不商业化**，先做纯开源项目，定位为「企业自托管记忆治理的事实标准」

**这个决定影响仓库结构**，越早定越好。

---

## 7. 如果按我的建议走，第一步是什么

**不写代码，先做三件事**（都在现有仓库结构内）：

1. **写 ADR-0016「引擎可插拔与能力声明」** —— 采纳 `engine-port-redesign.md` §4 的端口设计，明确哪些能力是端口强制、哪些是能力声明可选、擦除降级语义是什么。
2. **写 ADR-0017「Hindsight 部署基线」** —— 把 §3 的五条配置写成契约，配一个契约测试（配置缺失即启动失败）。这是 Thinkback 治理价值的第一个具体体现。
3. **补 Hindsight 的中文语料评测** —— 现有评测集合（`agent_semantic_memory_eval`）跑一遍 Hindsight vs mem0，验证「Hindsight 更强」在中文场景是否成立。**这一步会验证或推翻 §2.1 的判断**，应该在接引擎之前做。

第 3 步最关键：如果中文场景下 Hindsight 不比 mem0 强，那接它的理由就只剩「时间感知 + 证据链」，收益要重新估。

---

## 8. 什么会推翻本方案

- **中文语料评测显示 Hindsight 不比 mem0 强** → §2.1 的收益缩水，多引擎的紧迫性下降，可能应该先做治理层的产品化（合规报告、审计导出）而不是接引擎。
- **治理能力无法变现**（用户只要免费开源）→ 定位虽然成立但商业价值低，应该重新评估是否值得继续投入。
- **Hindsight 的治理缺口无法通过配置关闭**（已复核：可以，见 §3）→ 擦除承诺无法在 Hindsight 上兑现，只能用它做「逻辑删除档」的引擎。
- **端口重写实际成本远超估算**（900–1350 行）→ 退回到「mem0 单绑定 + 治理层产品化」，放弃多引擎。

---

## 9. Sources

### 本次调研

- `docs/research/hindsight-engine-audit.md`（1253 行）— Hindsight v1.3.2 源码审计：4 路检索、证据链、trace 擦除缺口与配置解、`chunks` 模式、隔离强度、能力矩阵
- `docs/research/memos-fork-audit.md`（350 行）— MemOS v2.0.36：LoCoMo 88.83 vs mem0 92.5、`tree.py:410` 删除静默、MemCube 四槽位、MemScheduler 的 Redis Streams
- `docs/research/engine-port-redesign.md`（310 行）— `MemoryBackend` 的 mem0 泄漏清单、新端口设计、擦除降级、4 步落地

### Thinkback 现状

- `CONTEXT.md` — 领域词汇表（含「引擎不负责写入的完成语义、删除与保留、身份与策略、上下文装配」）
- `docs/adr/0001` — 四档擦除承诺 + 绑定 mem0 内部表的代价
- `docs/adr/0003` — 引擎分数只在同一次查询内可比
- `docs/adr/0008` / `0009` / `0010` — 幂等锚点 / 策略版本 / 保留期三段
- `docs/adr/0013` — 上下文视图分段结构化
- `docs/adr/0015` — 引擎静默失败与归属校验
- `docs/research/2026-11-01-memory-oss-landscape.md` §7/§8 — mem0 哪里强 / 到哪为止
- `src/thinkback/domain/ports.py:399-525` — `MemoryBackend` Protocol
- `src/thinkback/memory/own_extraction.py`（141 行）— 自建抽取逃生舱
- `src/thinkback/memory/service.py:295-298` — `verify_l3_writes` / `attribution_mode` / `extraction_mode`
- `src/thinkback/infra/replica_guard.py`（97 行）— 多副本五项前置
