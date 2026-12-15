# memOS / memU / Thinkback 定位与竞争力对比

Date: 2026-12-15. 目的：回答「memOS / memU / Thinkback 三方是同一个市场的不同位置吗」，以及「要不要干脆基于 memU / MemOS 彻底重构」。

## 证据纪律

- **[SRC]** = 一手源码事实（`文件:行号` 或路径 + 片段）。memU 全部来自本地 checkout `/tmp/research/memu` @ `27fd32d`（`origin/main`）；MemOS 来自 `/tmp/memos-audit/repo` @ `3a16e5fe`；Hindsight 来自 `/tmp/research/hindsight` @ tag `v1.3.2`；mem0 来自安装包 `.venv/lib/python3.12/site-packages/mem0ai-2.2.1.dist-info/`。
- **[DOC]** = README / ADR / 文档声明。
- **[ISSUE]** = GitHub issue（由上级会话代跑核实，issue 原文见 §7.3）。
- **[API]** = GitHub API 原始输出（命令与输出见 §2）。
- **[INF]** = 本文档的推断，**不是**源码或文档说的。
- **[GAP]** = 未核，缺失证据。

行号以本次 checkout 为准；这三个项目都在快速演进，引用前需复核。

---

## 0. 结论（先给裁决）

**三个项目不在同一个市场。** 精确地说，它们分属**三个不同的层次**，而且只有两个在抢同一批用户：

| 项目 | 层次 | 用户是谁 | 记忆的形态 |
|---|---|---|---|
| **memU** | **个人开发者工具**（coding agent 侧车） | 个人开发者，桌面 coding agent | agent 自己写的 Markdown 文件（Wiki） |
| **MemOS** | **记忆引擎 + 平台** | 应用开发者 / 企业（DSA 平台） | 图 + 向量 + 调度器里的记忆记录 |
| **Thinkback** | **治理控制平面** | 企业合规团队 / Agent 平台厂商 | 服务端抽取的、可审计可擦除的事实记录 |

**裁决：既不基于 memU 也不基于 MemOS 重构；继续做治理控制平面（选项 a），并把 memU 的「文件即记忆」降级为「可选导出形态」而非「可选引擎」（选项 c 的轻量版）。**

三条决定性理由：

1. **memU 的架构里没有 Thinkback 治理能力的位置**——不是「没做」，是**架构假设不同**。memU 的记忆是「agent 自己写的文件」，因此「这条记忆是谁写的、按哪版策略写的、擦除到什么档、审计在哪」这些问题在 memU 的模型里**不成立**（§6.1）。
2. **MemOS 的否决结论不变，且新证据更强**——除了既有的 `tree.py:410` 删除静默，MemOS 现在还有 `apps/` 下的 **MIT per-directory 许可**（§3），这意味着「fork 整个仓库」在法律上不是单一许可的事了。
3. **引擎层的 churn 速率是治理层存在的理由，不是竞争威胁**——Hindsight 近 30 天 457 次提交、cognee 871 次，**都在主干上高频迭代**（§2）。治理层押注「引擎会变」这个前提是成立的。

**memU 与 Thinkback 不直接竞争，但 memU 的社区已经把治理缺口识别出来了——而且这些缺口正在造成真实的商业损失。** 三条硬证据（§7.3）：

- **证据一**：memU 的生产用户因为「**Cloud API 没有删除端点**」被 App Store / Play Store 审核卡住，**而且这个用户是从 mem0 迁到 memU 的**（issue #342）。治理缺失会直接让用户**离开**——这既证明「治理能力是真实的上线门槛」，也证明 memU 目前还没到位。
- **证据二**：memU 社区正在为「私有数据不进记忆」挣扎，方案是**逐个 host 适配器打补丁**（issue #688）——这与 Thinkback 的**架构性服务端判定**是两种不同的解法。
- **证据三**：治理类需求还在排队（#630 时间衰减、#849 并发提交丢编辑）。

**裁决的锋利版本：Thinkback 的护城河不在「有没有删除 API」——memU 半年内能补上，成本很低。护城河在「删除之后能出具一份可证明的收据」，这与 memU 的「文件即真身 + agent 自由书写」互斥。**（§7.3.4）

**对「Thinkback 作为 memU 的后端引擎，memU 的 7 个适配器负责怎么挖，Thinkback 负责怎么治理」这个组合路径的独立判断：接口不合契、价值分配不成立，不采纳**（§7.5）。

---

## 1. 定位：三个层次的边界

### 1.1 memU 到底是什么

**[DOC]** README 首行：`memU is a lightweight, agent-driven memory system that gives users a shared LLM wiki across sessions, agents, and devices.` 子标题：`Personal memory, stored as Wiki`。

**[DOC]** `assets/structure-v2.png`（我读了图）：标题 `memU — Personal Memory Across Every Agent`，副标题 `Agent-driven memory & skills. Embedding-only retrieval.` 图中三个关键标注：
- `MemoryService` 框内红字：`EMBEDDING ONLY · NO LLM`
- RECORD 通道下方虚线框：`Agent decides what is worth keeping`
- Scope 框：`UserConfig + validated filters`

**[SRC]** `src/memu/app/service.py` 的类 docstring 复述同一约束：

```python
class MemoryService(AgenticMixin):
    """Embedding-only memory service.

    Exposes the agentic surface — :meth:`~AgenticMixin.list_all_recall_files`,
    :meth:`~AgenticMixin.progressive_retrieve`, and
    :meth:`~AgenticMixin.commit_results` — over a pluggable store. No LLM is
    involved anywhere: the only model calls are embeddings for indexing and
    vector search.
    """
```

**[SRC]** `AGENTS.md` 的 Core invariants 把这条写成硬约束：

> - memU is embedding-only. No LLM/chat call happens anywhere in the service; do not add one.

### 1.2 「agent-driven」的确切含义：服务端备料 → 外部 agent 写 → 服务端 commit

这是本次对比里最容易被误读的一点，必须写准。**memU 的「agent-driven」不是「服务端用 agent 做抽取」，而是「记忆的内容由外部 coding agent 在对话中自己写，服务端只负责备料与入库」。**

**[SRC]** `src/memu/app/memorize/lifecycle.py` `PreparedMemorizeRun` 的 docstring：

```python
@dataclass(frozen=True, init_ok=False)
class PreparedMemorizeRun:
    """The prepared inputs and jobs an external agent must process."""
```

**[SRC]** 同文件 `prepare_memorize()` 做的事：把 transcript 切片写进 `workspace.input`、把当前记忆**写回磁盘**（`_mirror_recall_files` → `write_recall_file(workspace.base, subdir, recall_file)`）、生成 `jobs/*.txt` 指令文件，然后返回 `PreparedMemorizeRun(transcript=transcripts, jobs=jobs)`。

**[SRC]** 同文件 `commit_memorize()` 收结果：读 agent 留在磁盘上的 Markdown，`read_recall_file(path, track)` 解析 frontmatter，然后 `await backend.commit_results(recall_files=recall_files, resource=resources)`。

**[SRC]** `src/memu/app/memorize/input.py` 的输入模型注释确认了「哪些内容被考虑」的分工：

```python
class MessageInput(InputModel):
    """A user or assistant message considered by memory and skill evolution."""

class ToolCallInput(InputModel):
    """Optional tool activity considered only by skill evolution."""
```

**[SRC]** `src/memu/hosts/bridging/instructions.py` 的 `MEMORY_JOB_TEMPLATE` 是写给 agent 的指令，明确要求 agent 自己判断、写文件、用 `<domain>-<topic>-<anchor>` 命名、遵守 ~1500 字符上限、拒绝 catch-all 文件名。这**不是**抽取器 prompt，是**给同事布置的写作任务书**。

**[SRC]** `src/memu/hosts/bridging/pipeline.py` 的模块 docstring 把整条链说清楚了：

> The record seam: prepare -> (the agent self-evolves) -> commit.
> Three steps, of which only the first and last are code. The middle step is real agent work — reading transcripts, making judgement calls, writing markdown — so prepare's job is to leave behind a set of self-contained instruction files, and commit's job is to pick up whatever the agent actually left on disk.

**[INF]** 这就是 memU 与 Thinkback 的**根本架构差异**，一句话：

| | memU | Thinkback |
|---|---|---|
| 谁决定「什么值得记住」 | **外部 coding agent**（在对话里自己写） | **服务端**（mem0 `infer=True` 或 `extraction_mode=own`） |
| 记忆的原子单位 | Markdown 文件（frontmatter + 正文） | 事实记录（一事一记忆，带类型/时效/来源） |
| 服务端是否调用 LLM | **否**（embedding-only） | **是**（抽取） |
| 调用方是否参与内容决策 | **参与**（agent 写） | **不参与**（只 POST 事件） |

### 1.3 MemOS 是什么

**[DOC]** README：`MemOS is a Memory Operating System for LLMs and AI agents that unifies store / retrieve / manage for long-term memory`。定位关键词：`Multi-Cube Knowledge Base Management`（`enabling isolation, controlled sharing, and dynamic composition across users, projects, and agents`）、`Asynchronous Ingestion via MemScheduler`。

**[DOC]** README 的四个入口：`Cloud API` / `Self-Host` / `MemOS Cloud Plugin` / `Local Plugin`——**既是平台又是插件**，这是它比 memU 广的地方。

**[SRC]** `src/memos/mem_os/core.py` `MOSCore` 是编排层：`mem_cubes` 字典、`_validate_cube_access(user_id, cube_id)` 做 cube 级访问校验、`UserManager` 管用户与 cube 归属。

### 1.4 Thinkback 是什么

**[DOC]** `CONTEXT.md` 的边界声明（这是 Thinkback 自己的定位原文）：

> **引擎 (Engine)**: 负责事实抽取与语义检索的外部组件，当前固定为 Mem0。引擎不负责写入的完成语义、删除与保留、身份与策略、上下文装配。

**[SRC]** Thinkback 的既有定位提案 `docs/research/positioning-proposal.md` §0 已经纠正过一个范畴错误：把 Hindsight / Mem0 / MemOS / Thinkback 并排比「擦除完整性」不成立——前三者是引擎层，Thinkback 是治理层。

**[INF]** 本文档要补充的是：**memU 是第四类，不是第三类**。它既不是引擎层（没有服务端抽取、没有多路检索、没有图），也不是治理层（没有策略版本、没有审计账本、没有擦除回执）。它是一个**写入侧的产物形态**——「记忆是文件」。

---

## 2. 社区热度与增长对比

**[API]** 命令 A（仓库元信息）：

```
gh api repos/$r --jq '{stars:.stargazers_count,forks:.forks_count,issues:.open_issues_count,license:.license.spdx_id,pushed:.pushed_at}'
```

**[API]** 命令 B（近 30 天提交数已用 `--paginate` 翻页计数；open issues 用 `search/issues` 排除 PR）：

```
SINCE30=$(date -u -v-30d +%Y-%m-%dT%H:%M:%SZ)
gh api --paginate "repos/$r/commits?since=$SINCE30&per_page=100" --jq '.[].sha' | wc -l
gh api -X GET search/issues -f q="repo:$r is:issue is:open" --jq '.total_count'
```

**[API]** 命令 C（近 90 天 release 数）：

```
gh api "repos/$r/releases?per_page=100" --jq '[.[]|select(.published_at > "<90d-ago>")]|length'
```

| 仓库 | stars | forks | open issues（仅 issue） | commits/30d | releases/90d | 最近 push | API `license.spdx_id` |
|---|---|---|---|---|---|---|---|
| `NevaMind-AI/memU` | 14,674 | 1,112 | 79 | 48 | 1 | 2026-12-15 | NOASSERTION（**误报**，见 §3） |
| `MemTensor/MemOS` | 12,644 | 1,144 | 34 | **0（口径假象，见下）** | 5 | 2026-12-15 | Apache-2.0 |
| `mem0ai/mem0` | 70,510 | 8,432 | **646** | 7 | 17 | 2026-12-11 | Apache-2.0 |
| `hindsightai/hindsight` | 73,430 | 9,126 | 194 | **457** | 12 | 2026-12-15 | MIT |
| `letta-ai/letta` | 25,741 | 2,705 | 0 | 0 | 0 | 2026-10-18 | Apache-2.0 |
| `topoteretes/cognee` | 34,007 | 3,611 | 191 | **871** | 17 | 2026-12-15 | Apache-2.0 |
| `getzep/graphiti` | 33,559 | 3,473 | 276 | 78 | 7 | 2026-12-14 | Apache-2.0 |

**口径警告（重要，读表前必读）**：

- **MemOS 的 `commits_30d=0` 是分支假象，不是停更。** 默认分支 `main` 最近提交停在 2026-11-09（Release v2.0.36），但远端有 **39 个分支**，PR 仍在 2026-12-15 活跃更新（`#2617 feat(plugin): add "Sign in with ChatGPT" LLM provider`、`#2706 Codex/project memory experience s2 s4`、`#2705 feat: route project-memory Add judgments through group`、`#1496 fix: sync Qdrant payload on update_node in Neo4j community`、`#2153 feat: write-path content-hash dedup for MemoryManager.a`）。分支命名显示工作模式：大量 `codex/*` 维护分支 + `dev-v2.0.28` 等版本分支——**MemOS 走「长期分支 + 周期性合并 main」的流程，提交不落在 main 上**。用 main 的计数会系统性低估它。
- **letta 的 `commits_30d=0` 是真的停更**：`pushed=2026-10-18`，两个月无 push。且 `open_issues=0`（可能是关了 issue 或转移了）。
- **mem0 的 646 个 open issue 是七个里最多的**（stars 70.5k）。这是「用得多 → 问题也多」，不是质量问题本身。
- **对照口径可比的是 Hindsight / memU**（都在 main 上直接提交）。memU main 的近期提交：`2026-12-15 feat(hosts): add budgeted transcript windowing and ...`、`2026-12-15 feat(hosts): add track-aware transcript dehydration ...`、`2026-12-14 refactor(hosts): retire scheduled bridging on pi ...`；Hindsight main：`2026-12-15 feat(sessions): live thoughts — a memory watcher ...`、`2026-12-14 feat(decision-model): Gemini Decisions API provider ...`。

**[INF]** 这张表对最终裁决的意义比「谁更红」大：**引擎层在主干上高频迭代**（Hindsight 457、cognee 871、graphiti 78），而治理层押注的前提正是「引擎会持续变化」。**引擎层的 churn 速率是治理层存在的理由，不是竞争威胁**——一个企业如果直接依赖 mem0 或 Hindsight 的 CLI/API 语义，它要跟的就是这个速率；Thinkback 的价值恰恰是把这层变化挡在外面。

**[INF]** memU 的 48 commits/30d + 1 release/90d 是「活跃但发版节奏慢于引擎层」——对一个 3.0.0-beta 的个人工具项目是合理的节奏，但也说明**它的工程投入规模明显小于引擎层**（memU 主体核心约 500 行，README 自述）。

---

## 3. 许可证与可商用量

**逐个给结论，一律以 LICENSE 文件为准**（GitHub API 的 `license.spdx_id` 对 memU 报 NOASSERTION，是误报）。

| 项目 | LICENSE 文件（我实际读的那一份） | 结论 | per-directory 例外 | CLA | 非 OSI 条款 |
|---|---|---|---|---|---|
| **memU** | `LICENSE.txt` 首行 `Apache License Version 2.0`，末尾 `Copyright 2024 MemU Team` | **Apache-2.0**，可商用 | **无**（我按 `.git/index` 读了全文件清单，无 `ee/`、`enterprise/`、`commercial/`） | 无（`CONTRIBUTING.md` 写明贡献即按 Apache-2.0 授权） | 无 |
| **MemOS** | 根 `LICENSE` 首行 `Apache License Version 2.0` | **根目录 Apache-2.0**，但见下 | **有！** `apps/memos-local-plugin/package.json` 的 `"license": "MIT"`；`apps/MemOS-Cloud-OpenClaw-Plugin/package.json` 的 `"license": "MIT"` | 未核（CLA 文件） | 无 |
| **mem0** | `.venv/.../mem0ai-2.2.1.dist-info/licenses/LICENSE`，首行 `Apache License Version 2.0`，末尾 `Copyright [2023] [Taranjeet Singh]` | **Apache-2.0**，可商用 | 未核（未克隆整仓） | 未核 | 无 |
| **Hindsight** | `LICENSE` 首行 `MIT License`，`Copyright (c) 2025 Vectorize AI, Inc.` | **MIT**，可商用 | 未核 | 未核 | 无 |
| **Letta** | 未克隆 | **[GAP]** | — | — | — |
| **cognee** | 未克隆 | **[GAP]** | — | — | — |
| **Graphiti** | 未克隆 | **[GAP]** | — | — | — |

**[SRC] MemOS 的 per-directory 例外**——这是本次新发现，且直接推翻 `memos-fork-audit.md` §7 的「许可干净」结论：

```
apps/memos-local-plugin/package.json:
  "name": "@memtensor/memos-local-plugin",
  "version": "2.0.16-beta.1",
  "license": "MIT",

apps/MemOS-Cloud-OpenClaw-Plugin/package.json:
  "name": "@memtensor/memos-cloud-openclaw-plugin",
  "version": "0.1.20",
  "license": "MIT",
```

**[INF]** 这意味着 MemOS 仓库是**双许可混合体**：Python 记忆服务主体（`src/memos/`）是 Apache-2.0，而 `apps/` 下的两个 **npm 发行插件包**是 MIT。`apps/` 恰好是**面向终端用户的 host 适配器**（OpenClaw / Hermes / DeepSeek Harness）——也就是最接近 memU 定位的部分。

**[INF]** 对「fork MemOS」决策的实际影响：
- 只用 `src/memos/` 记忆服务 → Apache-2.0，无障碍。
- 想连 `apps/` 的 host 适配器一起拿走 → 变成 MIT + Apache-2.0 双许可混合，**需要在分发时逐目录保留对应声明**（MIT 要求保留版权与许可声明，Apache-2.0 还有专利授权与 NOTICE 处理）。
- 审计文档里「无 per-directory 例外」的说法需要修正（§9 的「什么会推翻本结论」里已有一条同类通道，但结论本身要改）。

**[SRC] memU 的许可纯净度**：
- `LICENSE.txt` = Apache-2.0 全文，末尾 `Copyright 2024 MemU Team`。
- `pyproject.toml` 里 `# license = {file = "LICENSE"}` **被注释掉了**——不影响法律效力（文件本身在），但打包元数据里没有 license 字段。
- `npm/package.json` 的 `"license": "Apache-2.0"`（npm 启动器包）。

**[INF]** 结论：**memU 与 MemOS 的许可是可商用的，不构成技术决策的障碍**。MemOS 的混合许可增加了 Fork 的合规成本，但不是否决理由（真正的否决理由是引擎弱 + 删除静默，见 §6.2）。

---

## 4. 集成形态对比（决定「用户从哪来」）

| 项目 | 接入形态 | 面向谁 | 证据 |
|---|---|---|---|
| **memU** | **① host adapter（sidecar 二进制，一个 host 一个）**：7 个发行二进制 `memu-codex` / `memu-claude-code` / `memu-cursor` / `memu-openclaw` / `memu-hermes` / `memu-workbuddy` / `memu-pi`；② **in-process Python SDK**（`MemoryService`，三个 async 入口）；③ **托管 SaaS**（memu.so，`api.memu.so/api/v4/memory/`） | 个人开发者 + 桌面 coding agent | `pyproject.toml` `[project.scripts]`；`docs/site/hosts/index.md` 的 host 表；`src/memu/cloud.py` `DEFAULT_CLOUD_BASE_URL = "https://api.memu.so/api/v4/memory/"` |
| **MemOS** | **① REST API**（自托管 `docker compose up`，或 Cloud `memos.memtensor.cn/api/openmem/v1`）；② **MCP server**（`src/memos/api/mcp_serve.py`，基于 fastmcp）；③ **host 插件**：`apps/memos-local-plugin`（OpenClaw / Hermes / DeepSeek Harness）+ `apps/MemOS-Cloud-OpenClaw-Plugin`；④ **Python 库**（`MOSCore`） | 应用开发者（API）+ coding agent 用户（插件） | `README.md` 的四个入口表；`apps/memos-local-plugin/package.json` 的 `openclaw` / `dsh` 字段 |
| **mem0** | ① in-process 库；② 自托管 REST server；③ 托管 Platform；④ MCP（`mcp.mem0.ai`，Platform only） | 应用开发者 | `docs/research/2026-11-01-memory-oss-landscape.md` §1.1 |
| **Hindsight** | ① REST server（Docker）；② Python 客户端（`hindsight-client`）；③ TS 客户端；④ MCP server；⑤ **coding agents**（README 的「Using a coding agent?」节 + `npx skills add https://github.com/hindsightai/hindsight --skill hindsight-docs`）；⑥ 托管 Hindsight Cloud | 应用开发者 + coding agent | `/tmp/research/hindsight/README.md`；`docs/research/hindsight-engine-audit.md` |
| **Thinkback** | ① HTTP `/v2/memory/*`；② gRPC（`proto/memory.proto`）；③ **MCP server**（`src/thinkback/mcp/server.py`，`python -m thinkback.mcp`）；④ React 管理台（:7001）；⑤ SDK（`docs/SDK.md`） | **企业应用后端** | `README.md` 的 API surface 表 |

### 4.1 memU 有没有企业级 API？——没有

这是判断「memU 是不是企业竞争者」的关键问题，逐条核实：

**[SRC]** memU 的公开 API 只有**三个 async 方法**（`src/memu/agentic_backend.py` 的 `AgenticMemoryBackend` Protocol）：

```python
class AgenticMemoryBackend(Protocol):
    async def list_all_recall_files(self, where=None, *, cursor=None, limit=100) -> dict[str, Any]: ...
    async def progressive_retrieve(self, query: str, where=None) -> dict[str, Any]: ...
    async def commit_results(self, *, recall_files=None, resource=None, user=None) -> dict[str, Any]: ...
```

**[SRC]** 作用域模型只有两个字段（`src/memu/app/settings.py`）：

```python
class DefaultUserModel(BaseModel):
    user_id: str | None = None
    agent_id: str | None = None
```

**[SRC]** `docs/site/reference/service.md` 自己写明了边界：

> The default user model provides `user_id` and `agent_id`. Configure a custom model through `user_config` when needed. Pass the intended `user` on writes and `where` on reads. Unknown filter fields raise `ValueError`; **an omitted scope does not provide tenant isolation**.

**[SRC]** Cloud 端只有 Bearer API key，**无组织/项目/角色概念**（`src/memu/cloud.py`）：

```python
_WHERE_FIELDS = {"user_id", "agent_id"}
```
```python
class CloudAuthorizationError(CloudMemoryError):
    """The project API key cannot perform the requested operation."""
```
Cloud 作用域规则：`Cloud requests always send both user_id and agent_id. Missing, blank, or None values become the literal default.`（ADR 0012）

**[DOC]** `CONTRIBUTING.md` 的 Current Priorities 表——**「Enterprise Features: SSO, RBAC, audit logging」被列为 🟡 Medium，尚未实现**：

| Priority | Area | Description |
|---|---|---|
| 🟡 Medium | Enterprise Features | SSO, RBAC, audit logging |
| 🟡 Medium | Mobile SDKs | React Native, Flutter support |

**[ISSUE]** 而且这不是「还没意识到」——**社区已经提了**，见 §7.3 证据一（#342：Cloud API 缺删除端点，App Store 审核卡住）。

**[INF]** 结论：memU **没有**多租户组织模型、没有 RBAC、没有审计账本、没有保留期作业、没有事件幂等锚点。它的 API 形状是「一个用户的一包文件」，不是「一个企业的记忆基础设施」。

### 4.2 memU 的分发路径决定它的用户从哪来

**[SRC]** `SKILL.md` 的安装入口——**用户把一句话发给 agent，agent 自己去装**：

> Read [https://memu.pro/SKILL.md](https://memu.pro/SKILL.md), follow its instructions to install and configure memU, API Key is memu_•••••••••(get Api Key from memu.so).

**[SRC]** `SKILL.md` 的报告模板要求逐字复述「memU provides long-term memory for AI agents...The system runs scheduled background tasks at regular intervals to organize and save relevant information.」——**「定期后台任务整理保存」是 memU 的用户心智模型**。

**[DOC]** README 的 Host adapters 表：每个 host 的注入点是**该 host 的全局指令文件**（`~/.claude/CLAUDE.md`、`~/.codex/AGENTS.md`、`~/.pi/agent/AGENTS.md`、`~/.hermes/SOUL.md` 等），会话日志来自**该 host 自己的本地目录**（`~/.claude/projects/<project>/<session>.jsonl`、`~/.codex/sessions/**/*.jsonl`）。

**[DOC]** `docs/site/hosts/index.md`：「Host adapters connect a desktop or coding agent to the shared memory backend.」

**[INF]** memU 的分发路径 = **让 agent 自己改造用户的 coding agent 配置**。它的用户是**个人开发者的桌面 coding agent**，不是企业采购决策者。

### 4.3 MemOS 的分发路径更宽，但也没到治理层

**[DOC]** MemOS README 明确列出四种部署形态与「数据落在哪」：

| | Cloud API | Self-Host | MemOS Cloud Plugin | Local Plugin |
|---|---|---|---|---|
| Best for | Your app, fully managed | Teams on own infra | OpenClaw users, zero ops | DeepSeek Harness, Hermes, or OpenClaw; on-device |
| Data lives | MemOS Cloud | Your servers | MemOS Cloud | Your machine |

**[SRC]** MemOS 的 `apps/memos-local-plugin` 有自己的 **Memory Viewer**（`http://127.0.0.1:18801`），带「Repair embeddings」按钮、JSON bundle 导入导出、profile 迁移工具（`migrate-dsh-preset-profile.mjs`）、Clear Data。**这已经接近一个管理台**——但它是**单用户本地工具**，不是企业审计台。

**[SRC]** 但 MemOS 的 `apps/memos-local-plugin/README.md` 的 DSH 章节有一句关键的安全声明：

> The DSH Viewer currently supports local-machine use only. Keep `viewer.bindHost: 127.0.0.1`. The adapter does not wire an HTTP API key into the server, and **Viewer password protection is off until an `.auth.json` exists**. A non-loopback value such as `0.0.0.0` or a LAN address is rejected instead of exposing the read/write memory API.

**[INF]** MemOS 的本地插件是**明确定位为个人/单机**的（有 loopback 限制、密码保护默认关、卸载保留数据），它的企业面在 **MemOS Cloud**（托管，API key 认证，`user_id` + `conversation_id` 维度）——**仍然是应用开发者接入，不是治理控制平面**。

### 4.4 三方集成形态的对照总结

| | 谁调用它 | 认证 | 多租户 | 审计 | 面向 |
|---|---|---|---|---|---|
| memU | coding agent（sidecar 二进制） | 无（本地）/ Bearer key（Cloud） | **无**（仅 user_id+agent_id） | **无** | 个人开发者 |
| MemOS | 应用（REST/MCP）/ coding agent（插件） | Token（Cloud）/ 无（自托管） | cube 级访问校验（`UserManager`） | 仅插件日志 `audit.log` | 应用开发者 / 企业 DSA |
| Thinkback | 企业应用后端 | 内网信任边界（`TRUSTED_USER_HEADER` 可选绑定） | `namespace` + `user_id` + `memory_scope_id` | **项目级事件日志 + 策略版本** | 企业合规 |

---

## 5. 关键判断：四个「定位」是同一市场的不同位置吗？

候选四者：memU「agent-driven memory」/ MemOS「memory OS」/ Hindsight「agent memory that learns」/ Thinkback「记忆治理控制平面」。

**[INF] 裁决：不是同一市场的四个位置，而是三个市场 + 一个跨切面。**

- **memU 与 memOS 在抢同一个用户**（个人开发者的桌面 coding agent）——这是**真实的正面竞争**，且 memU 在这个赛道上更专注（7 个 host 适配器 + Wiki 形态 + 500 行核心）。
- **Hindsight 与 MemOS 在抢同一批用户**（应用开发者的记忆引擎选型）——这是**引擎层的横向竞争**。
- **Thinkback 不在这两张牌桌上**。它的用户是「要在生产环境合规地用记忆引擎的企业 / 要把 AI 功能上线的 App 团队」，而 memU / Hindsight / memOS 的用户是「要一个能用的记忆引擎的开发者」。Thinkback 的**竞品不是这些项目，而是「自建治理层」**（§7.1）。

### 5.1 memU 面向的是个人 coding agent，不是企业应用基础设施——证据逐条

| 判据 | 证据 | 指向 |
|---|---|---|
| **目标用户自述** | README: `Personal memory, stored as Wiki` / `Across Sessions. Across Agents. Across Devices.` | 个人、跨设备 |
| **部署形态** | `MEMU_MEMORY_MODE=local\|cloud`；本地 SQLite / 自管 Postgres；Cloud 是 `memu.so` | 单机优先，云只是跨设备同步 |
| **host 适配器列表** | codex / claude_code / cursor / openclaw / hermes / workbuddy / pi —— **全是 coding agent** | 个人开发者工具 |
| **价格页** | README 的 Quick start 只写 `Cross-device · Free · Unlimited · View online`；`docs/site/guide/getting-started.md` 写「**For a first setup, we recommend Cloud: it is free and works across devices**」 | 免费个人产品，无企业档位 |
| **API 形态** | 三个 async 方法；`user_id` + `agent_id` 两个作用域字段；Cloud 只支持精确 `user_id`/`agent_id` filter | 无组织/项目/角色模型 |
| **企业功能自述** | `CONTRIBUTING.md`：Enterprise Features（SSO/RBAC/audit logging）= 🟡 Medium | 未实现 |
| **社区诉求** | `docs/community/tasks.md` 的 7 个任务全是 host 兼容性；治理类诉求散在 GitHub issues 里（§7.3） | 社区在意的是 host 兼容性 |
| **数据模型** | `Resource` / `RecallFile` / `RecallFileSegment` —— **没有 policy / version / event / audit 概念** | 无治理承载 |

**[INF] 结论**：memU 是**个人 coding agent 的跨会话记忆侧车**。它服务的是「我用 Claude Code 写代码，希望明天它还记得我的偏好」。Thinkback 服务的是「我们的企业助手要接入记忆，而且法务要能查、能删、能证明删干净了」。**这不是同一个用户，也不是同一个购买决策。**

### 5.2 Hindsight「agent memory that learns」在讲什么

**[DOC]** Hindsight README：

> Hindsight™ is an agent memory system built to create smarter agents that learn over time. Most agent memory systems focus on recalling conversation history. **Hindsight is focused on making agents that learn, not just remember.**

**[DOC]** 同一 README：

> Hindsight is being used in production at Fortune 500 enterprises and by a growing number of AI startups.

**[INF]** Hindsight 的差异化主张是**引擎质量**（4 路检索、证据链、Observations 精化、bi-temporal）——它**也在做企业**，但它卖的是「更准的引擎 + 托管 Cloud」，不是「治理层」。它对 Thinkback 的威胁是**替代引擎选型**（如果客户选了 Hindsight 当引擎，仍然需要 Thinkback 的治理层——这是 §7.2 论证的互补关系），不是替代 Thinkback 本身。

### 5.3 「治理层 vs 引擎层」的边界在实践里成立吗？——成立，但有一个前提

**[INF]** Thinkback 的护城河建立在「引擎层不提供治理」这个事实上。逐条核实三家的治理缺口（数据来自既有审计，本次未重做）：

| 治理问题 | Hindsight | mem0 | MemOS | Thinkback |
|---|---|---|---|---|
| 这条记忆哪来的 | 有 `source_fact_ids`（最好的） | issue #7047 open | 无 | 来源引用 + 归属校验 |
| 写入真成功了吗 | batch 路径默认记 0 fact 报 completed | #7997 静默 | `tree.py:410` 静默 | 回读校验 + `degraded` |
| 删干净了吗 | trace 留原文（可配置关） | history 留原文 | 删除失败静默 | 四档 + 复核 |
| 谁能看 | 默认无鉴权 | filter 级 | cube 级校验 | scope-by-caller + fail-closed |
| 存多久 | 无 per-memory TTL | 只 hide 不删 | 无 | 保留期三段 |
| 出事能查吗 | `audit_log` 默认关 | 仅 per-memory history | 无 | 项目级事件日志 + 策略版本 |
| 策略变了怎么办 | 无 | 无 | 无 | 策略版本随每条记忆 |

**七行里引擎层没有一行给出完整答案。** 这不是包装——是本次逐源码核实的结论。

**但有一个前提**（**[INF]**）：治理层必须**声明自己依赖的是「引擎层的治理缺口长期存在」**。如果 mem0 把 `delete_all` 的 history 残留修好（issue #7452 已开）、如果 Hindsight 把 `fail_on_extraction_errors` 设为默认 True——**Thinkback 的一部分差异化会缩水**。这恰恰是「治理层需要稳定抽象，引擎层会持续变化」这个论点的**两面**：它既是护城河的理由，也是需要持续交付的理由。

---

## 6. 逐项评估「基于 memU / MemOS 彻底重构」

### 6.1 基于 memU 重构

**技术栈**：都对得上。都是 Python 3.11+/3.12（memU `requires-python = ">=3.11"`，Thinkback Python 3.12+）；都有 SQLite/Postgres + pgvector；都是 Pydantic 家族（memU 用 pydantic + sqlmodel，Thinkback 用 pydantic + SQLAlchemy 2.0）；都能做 embedding 检索。

**但核心形态差得远，而且差在「谁来写记忆」这一层**：

| Thinkback 治理能力 | 在 memU 架构里有没有位置 | 为什么 |
|---|---|---|
| **幂等锚点 event_id**（ADR-0008） | **没有位置** | memU 的写入单位是「一批 RecallFile 的 upsert」，身份是 `(track, name, user scope)`（`src/memu/database/models.py` / `sqlite/repositories/recall_file_repo.py` 的 `get_or_create_recall_file`）。**没有「一次提交」的实体**，因此没有可挂幂等锚点的地方。memU 的幂等是「同名文件覆盖」，语义完全不同。 |
| **类型注册表**（ADR-0012/0014） | **没有位置** | memU 的分类是 `track`（`"memory"` / `"skill"`）——**两个硬编码字符串**，不是注册表。ADR 0007 原本设计了三线（chat/workspace/skill），但最终「Refinement」把 `track` 列**删掉**了，改成 per-line 独立 store。现在线上是 `TRACK_DIRS = {"memory": "memory", "skill": "skill"}`（`src/memu/hosts/bridging/layout.py`）——**硬编码两槽位**。Thinkback 的类型注册表是「加类型靠配置不改代码」；memU 加第三种 track 要改代码 + 三后端 schema 迁移。 |
| **策略版本随每条记忆**（ADR-0009） | **没有位置** | memU 的 `RecallFile` 字段是 `id / name / track / description / embedding / content / created_at / updated_at / scope`。**没有 policy_version、没有 extractor_version、没有 embedding_version**。文件形态下「这条记忆按哪版策略写的」这个问题不存在——因为没有策略，是 agent 现场判断的。 |
| **审计账本** | **没有位置** | `src/memu/app/` 与 `src/memu/database/` 下 audit / idempot / retention **零命中**。memU 唯一的「事件」是 `src/memu/events.py`——但那是**客户端遥测**（安装/检索/错误计数），发给 memU 服务器做漏斗分析，**不是记忆审计账本**，且明确「counts only, never content」。 |
| **四档擦除承诺**（ADR-0001） | **部分位置，但只能到第一档** | 见 §6.1.1。 |
| **写入后回读校验**（ADR-0015） | **形式上有、语义上无** | memU 的 `commit_results` 返回写后记录，且 commit 是原子的（SQLite/inmemory 用 `AtomicSessionManager`，`BEGIN IMMEDIATE`）。但**没有「引擎静默失败」的问题**——memU 服务端根本不写内容（是 agent 写的），所以没有「谎报成功」的场景。这个能力对 memU 是**多余的**。 |
| **事实归属校验**（ADR-0015） | **没有位置** | memU 的写入方是外部 agent，Thinkback 的归属校验（拒 assistant 编造、拒 tool-only 断言）是针对**服务端抽取**的。文件形态下没有「抽取」这一步。 |

#### 6.1.1 「文件即记忆」对四档擦除承诺：机会还是挑战？

这是任务点名的问题，我逐条核实了 memU 的删除路径。

**[SRC] 事实一：没有单文件删除方法。** `src/memu/database/repositories/recall_file.py` 的 `RecallFileRepo` Protocol 全部方法：

```python
def list_recall_files(self, where=None) -> dict[str, RecallFile]: ...
def list_recall_files_page(self, where, *, after=None, limit) -> tuple[...]: ...
def clear_recall_files(self, where=None) -> dict[str, RecallFile]: ...
def get_or_create_recall_file(self, *, name, description, embedding, user_data, track="memory") -> RecallFile: ...
def update_recall_file(self, *, recall_file_id, name=None, description=None, embedding=None, content=None) -> RecallFile: ...
def load_existing(self) -> None: ...
```

**没有 `delete_recall_file(id)`**——只有 `clear_recall_files(where=...)`（按 scope 批量清空）。三后端（inmemory / sqlite / postgres）实现一致。

**[SRC] 事实二：`delete_segments_for_file` 四后端都实现，但生产代码零调用点。** 协议定义在 `src/memu/database/repositories/recall_file_segment.py`，三后端实现齐全：
- `sqlite/repositories/recall_file_segment_repo.py`：`def delete_segments_for_file(self, recall_file_id: str) -> list[RecallFileSegment]`
- `postgres/repositories/recall_file_segment_repo.py`：同上
- `inmemory/repositories/recall_file_segment_repo.py`：同上

但 `commit_results` 的 segment 生命周期走的是**逐条 `delete_segment(stale_id)`**（`src/memu/app/agentic.py` 的 `_write_recall_files`）——按内容 diff 删 stale 的**单条** segment，不是按文件删。**「删掉一个文件，它的所有 segment 一起清掉」这条路径在生产代码里不存在。**

**[SRC] 事实三：文件删了，segment（原文 + 向量）留着。** `RecallFileSegment` 记录里有 `text`（原文切片）和 `embedding`（向量），`recall_file_id` 指向文件。文件没了、segment 还在 → **原文残留在数据库里**。

**[SRC] 事实四：但已删文件不会被召回。** `src/memu/app/agentic.py` 的 `_collect_files`：

```python
hit_file_ids = {seg.recall_file_id for seg_id, _ in segment_hits if (seg := segment_pool.get(seg_id)) is not None}
if not hit_file_ids:
    return [], {}
file_pool = store.recall_file_repo.list_recall_files({**where_filters, "id__in": list(hit_file_ids)})
...
    fid = seg.recall_file_id
    if fid not in file_pool:
        continue
```

**`if fid not in file_pool: continue`** —— segment 命中后，如果它指向的 RecallFile 已不在库里，**该 segment 被丢弃**。所以：**满足「不可召回」这一档**。

**[SRC] 事实五：`delete_resource` 不删 `local_path` 指向的磁盘文件。** `src/memu/database/sqlite/repositories/resource_repo.py`：

```python
def delete_resource(self, resource_id: str) -> None:
    """Delete a single resource by id (used for cascade sync)."""
    with self._sessions.session() as session:
        session.exec(delete(self._resource_model).where(self._resource_model.id == resource_id))
        session.commit()
    self.resources.pop(resource_id, None)
```

只删数据库行。`local_path` 指向磁盘上的文件（README 说 resources 是「session 里创建/修改过的文件」），**磁盘文件留着**。

**[SRC] 事实六：memU 自己的「清空记忆」机制是「内容置空 + 显式确认」，不是删除。** ADR 0024/0025 与 `src/memu/hosts/bridging/recall_files.py`：

```python
if track == "memory" and not content.strip() and empty_markers != ["true"]:
    msg = f"recall file {path.name!r} requires empty: true in frontmatter to submit an empty memory body"
    raise ValueError(msg)
```

ADR 0025 的 Decision 明确写：

> The backend record and metadata remain after clearing; the successful Markdown commit removes its local empty mirror as in ADR 0024.

即：**「清除」= 内容置空 + 删除本地镜像文件；数据库记录与元数据（含 `description`、文件级 embedding）保留**。ADR 0024 也自陈：

> Database identity retention is not body history retention. Metadata and possibly file-level vectors remain; the intended effect is segment-retrieval exclusion and removal of local empty shells. **This proposal adds no recovery guarantee.**

**[SRC] 事实七：ADR 0024 明确「没有恢复保证」。**

**[INF] 对四档擦除承诺的逐档判定**：

| Thinkback 档位 | memU 能否达成 | 依据 |
|---|---|---|
| **① 不可召回** | **能** | `_collect_files` 的 `if fid not in file_pool: continue` + ADR 0024 的 segment 移除 |
| **② 逻辑删除** | **能**（且这其实是 memU 的**默认状态**：内容置空，记录留存） | ADR 0024/0025 |
| **③ 物理擦除** | **不能** | segment 的 `text`（原文）+ `embedding`（向量）在「删文件」路径下残留（事实三）；`clear_recall_files` 只删 RecallFile 行、**不删 segment 行**；`delete_resource` 不删磁盘文件（事实五） |
| **④ 备份过期** | **不能**（无机制） | 同 ADR-0001 的口径 |

**[INF] 裁决：文件形态对四档擦除是「既非机会也非挑战，而是同一答案的另一种表达」。**

用户的原问题是「文件型记忆的删除可能比数据库型更干净——但也可能更难证明『已擦除』」。我核实后的结论更精确：

- **「文件更容易删干净」这一半不成立**。memU 的文件是**镜像**（`~/.memu/{memory,skill}/` 下的 `.md`），**真身是数据库行**。删镜像文件不等于删记录（ADR 0025 明说记录保留）。而且因为没有单文件删除方法，正常路径是「内容置空」，**记录根本不会消失**。所以文件形态在 memU 这里**并不比数据库型更干净**——它只是把「删」重定义成了「清空内容」。
- **「更难证明已擦除」这一半成立，而且更严重**：因为没有单文件删除 API，**「删掉某条记忆」这个动作在 memU 里根本不存在**，只能走「内容置空 + 显式 `empty: true` 确认」这条更迂回的路。
- **对 Thinkback 而言，这是机会不是威胁**：Thinkback 的四档承诺是**可验证的**（复核口径「查不到就按还在」，ADR-0016 §3），而 memU 的形态天然停在第二档。**任何需要「物理擦除」的企业场景，memU 的形态直接出局**——这不是 memU 的 bug，是它的架构假设（记忆是 agent 自己写的文件）决定的。

**[INF] 但文件形态对 Thinkback 有一个真实的正面启示**：memU 的 `_mirror_recall_files` / `write_recall_file` / `prune_recall_mirror` 证明**「可读的记忆文件」有独立的产品价值**——用户可以 `cat ~/.memu/memory/proj-foo-deploy.md` 直接读、直接改、直接删。Thinkback 的记忆在 PG + Milvus 里，**用户看不见**。这是一个 Thinkback 目前没有的维度（§7.4 的选项 c 就是从这里来的）。

### 6.2 基于 MemOS 重构——复核否决结论

**复核结论：`memos-fork-audit.md` §8(a) 的否决结论仍然成立。** 逐条复核并补充：

#### 6.2.1 原有的三条否决理由——复核后全部成立

**理由一：引擎更弱。** **[DOC]** MemOS README 自报 LoCoMo **88.83** / LongMemEval **89.20**；mem0 自报 **92.5** / **94.4**（`mem0ai-2.2.1.dist-info/METADATA` 的 benchmark 表：「LoCoMo | 71.4 → **92.5**」「LongMemEval | 67.8 → **94.4**」）。且 Thinkback 自己的实测（`docs/research/engine-comparison-hindsight-vs-mem0.md`）显示中文语料上 mem0 期望词命中 **1.000**、中文保留率 **1.000**。**引擎更弱这一点没有任何新证据推翻。**

**理由二：删除失败静默。** **[SRC]** `src/memos/memories/textual/tree.py:402-412`（原审计已引，本次未重读该文件，行号以原审计为准）：

```python
for mid in memory_ids:
    try:
        self.graph_store.delete_node(mid, user_name=user_name)
    except Exception as e:
        logger.warning(f"TreeTextMemory.delete_hard: failed to delete {mid}: {e}")
```

**[SRC]** 本次新核实的加强证据：`src/memos/mem_os/core.py` 的 `MOSCore.delete()` **调用 `text_mem.delete(memory_id)` 后只 `logger.info`，无返回值、无回执、无复核**：

```python
def delete(self, mem_cube_id: str, memory_id: str, user_id: str | None = None) -> None:
    ...
    self.mem_cubes[mem_cube_id].text_mem.delete(memory_id)
    logger.info(f"MemCube {mem_cube_id} deleted memory {memory_id}")
```

**函数签名是 `-> None`**——**调用方连「删成功没有」的信号都拿不到**。这直接击穿 Thinkback 的四档承诺：ADR-0001 要求「能证明」擦除完成，而 MemOS 的 API 形状**结构性地无法承载回执**。

**理由三：治理能力为零。** 原审计 §6.3 已核（grep 命中仅 2 处，且都是注释或 API key 场景）。本次未发现反证。

#### 6.2.2 本次新增的三条否决理由

**理由四（新）：MemOS 现在也有 host 插件，和 memU 正面撞车——但撞的是 memU 的赛道，不是 Thinkback 的。**
**[SRC]** `apps/memos-local-plugin/package.json`：`"description": "Reflect2Evolve memory plugin: layered L1/L2/L3 memory, reflection-weighted value backprop, cross-task policy induction, skill crystallization, and three-tier retrieval for **OpenClaw, Hermes Agent, and DeepSeek Harness**."`；`apps/MemOS-Cloud-OpenClaw-Plugin/package.json` 同样面向 OpenClaw。

**[INF]** 这条**不构成对 Thinkback 的否决理由**，但它改变了一件事：**「fork MemOS 来做 agent 侧记忆」这条路现在有更近的竞争者（memU），且 MemOS 在这条赛道上的投入（两个插件包 + Memory Viewer + 兼容性矩阵）远小于它的 Python 主体**。Thinkback 若要碰 agent 侧，memU 是更合适的参照物，而不是 MemOS。

**理由五（新）：MemOS 的许可从「单一 Apache-2.0」变成「Apache-2.0 + MIT 混合」。**
**[SRC]** 见 §3。`apps/` 两个包是 MIT。**[INF]** 这使「fork 整个 MemOS 仓库」在合规上需要逐目录处理声明，比原审计描述的「许可干净」复杂。它不是决定性理由（MIT 同样可商用），但原审计 §7 的「per-directory 例外：无」**需要修正**。

**理由六（新）：MemOS 主干的提交计数严重低估其活跃度——这说明「读 main 的 git log 来判断一个项目」这个方法本身不可靠，而 Thinkback 的端口设计如果绑定某个引擎的具体内部结构（mem0 的 SQLite 内部表）就会踩同样的坑。**
**[API]** MemOS main 停在 2026-11-09，但 39 个分支在 2026-12-15 仍在更新。**[SRC]** Thinkback 的 ADR-0001 已经为此付过代价：

> 代价是绑定 mem0 内部表结构，因此固定 mem0 版本为 2.2.1；表结构或列名对不上时必须 fail-visible 并让操作失败，不允许静默跳过。

**[INF]** 这条反而**加强**了「借鉴 MemOS 的调度设计（Redis Streams）、但不要 Fork MemOS」的结论（`memos-fork-audit.md` §8(b)）：MemOS 的 `mem_scheduler` 值得抄，因为它是**跨项目稳定的概念**（Redis Streams + consumer group + 优先级），而不是 MemOS 的内部实现。

#### 6.2.3 什么新证据会改变「不 Fork MemOS」的结论？

| 新证据 | 会改变哪一条 | 仍然不足以改变整体裁决的理由 |
|---|---|---|
| MemOS 在可比口径下（同一 LoCoMo 版本、同一评分方式、同一基座模型）LoCoMo / LongMemEval 显著超过 mem0 | 理由一 | **不改变**：要 Fork 的动机是「继承更好的引擎再换掉它」，引擎变强只让这个动机更自相矛盾。 |
| `tree.py:410` 的静默失败已修，且 `MOSCore.delete` 返回带验证的回执（签名从 `-> None` 改成返回 `EraseReceipt`） | 理由二 | **不改变**：MemOS 仍无幂等锚点、无策略版本、无类型注册表、无审计账本——Fork 是净损失这四条。 |
| MemOS 增加企业治理面（多租户组织模型 + RBAC + 审计账本 + 保留期作业 + 事件幂等） | 理由三 | **这才是真正能改变结论的一条**——但那时它就成了 Thinkback 的竞品而非替代品，Fork 一个竞品仍然不划算（除非 Thinkback 决定放弃自研治理层）。 |
| MemOS 主干合并 `apps/` 的 host 插件到 `src/memos/` 统一管理，且全部迁到 Apache-2.0 | 理由五 | 不改变。 |
| MemOS 提供官方的治理层（策略版本 + 审计 + 擦除档位）作为独立可复用组件 | 理由三 | 同上——那时应评估「用 MemOS 的治理组件」而不是「Fork 整个仓库」。 |

### 6.3 第三条路（既不基于 memU 也不基于 MemOS）

**[INF] 裁决：保留 Thinkback 的治理层 + 引擎可插拔（ADR-0016），把 memU 的「文件形态」作为一种**可选的记忆导出形态**引入，而不是把 memU 或 MemOS 当作基座。**

具体形态（三件事，独立于引擎选型）：

1. **治理层不动**（ADR-0001/0008/0009/0010/0012/0015/0016 全部保留）。
2. **引擎端口按 ADR-0016 重写**：`EngineCapabilities` 能力声明 + `WriteEvent` / `RecallHit` / `EraseReceipt` 类型化契约 + 擦除档位由服务层判定。**mem0 保留为第一个引擎，Hindsight 作为第二个**（`positioning-proposal.md` §7 的三步走）。
3. **新增「文件型记忆」作为可选导出形态**——这是 memU 唯一值得吸收的东西，且**它落在治理层之内**：
   - Thinkback 的记忆**额外**导出为可读 Markdown（`~/.memu/` 风格的镜像），供人直接读；
   - 每次导出由治理层**生成带 `policy_version` / `event_id` / `scope` 的 frontmatter**，而不是像 memU 那样让 agent 自由书写；
   - **文件是导出物，不是真身**——真身永远是 PG/Milvus，擦除复核仍在数据库侧做。这恰好把 memU 的优势（可读）拿到，而不继承它的弱点（文件即真身 → 无法证明物理擦除）。

**[INF] 为什么是「导出物」而不是「真身」**：这是本节最关键的设计判断。memU 把文件当真身，所以它的「擦除」只能是「内容置空 + 记录保留」。Thinkback 若把文件当真身，就等于自愿降级到第二档，**直接放弃自己唯一的护城河**。文件做导出物，则「人可读」和「可证明擦除」可以同时成立。

---

## 7. Thinkback 的真实竞争位置

### 7.1 候选清单（场景：一家企业今天要做「记忆治理」）

| 候选 | 能满足哪些治理需求 | 缺口 | 对 Thinkback 的威胁 |
|---|---|---|---|
| **自建**（在 mem0/Hindsight 上自己包一层） | 完全可控 | 成本高、易漏；四档擦除、策略版本、类型注册表、审计账本**每个都要自己实现一遍**；而且要自己处理「引擎升级导致内部表结构变化」（mem0 issue #7452 / #7997 / #7047 是活的问题） | **最大竞争者**：Thinkback 的价值必须被证明为「比自建省事且更正确」，而不是「别人没做」 |
| **mem0 Platform** | 有 org/project 作用域、`GET /v1/events/` 项目级事件日志、Idempotency-Key（仅 profile 任务）、Dashboard 审计日志 | Graph Memory / Dream / 自定义分类 / webhooks 全是 Platform-only；**OSS 侧无多租户强制、无 per-type 策略、无策略版本、无保留期作业**；`delete_all` 留原文（issue #7452） | **中**：托管版买不到「四档擦除承诺」和「策略版本随记忆」 |
| **Zep Cloud**（Graphiti 系） | **最强**：RBAC + ABAC 绑 API key、Audit Logs、API Logs、content policies、retention policies（`retain_for: 30d`，三种 mode）、per-object retention、Idempotency-Key on writes | 全是 **Enterprise-plan only**；Audit Logs 只覆盖 dashboard 操作，SDK/API 调用走 API Logs；删除永久无 undelete，但备份留 365 天 | **中高**：治理面最完整，但闭源 + 企业档 |
| **Hindsight Cloud** | 证据链（`source_fact_ids`）、bi-temporal、幂等 `operation_id`、审计 `audit_log`（默认关） | trace 留原文（可配置关）、无 per-memory TTL、无保留期作业、审计默认关 | **低-中** |
| **MemOS Cloud** | cube 级隔离 + 访问校验、插件侧有 `audit.log` | 无治理层；API 面向应用开发 | **低** |
| **memU** | 无 | **全部**：无多租户、无 RBAC、无审计账本、无保留期、无幂等锚点、无策略版本、无类型注册表；**且无删除端点（#342）** | **低**（但见 §7.3——它的缺口正在造成真实商业损失） |
| **Thinkback** | 四档擦除 + 诚实失败 + 幂等锚点 + 策略版本 + 类型注册表 + 保留期三段 + 项目级审计账本 + 引擎可插拔 | **无多租户组织模型、无 SSO/RBAC、无托管版、用户基数接近零** | — |

**[INF] 结论**：Thinkback 的真实竞品是 **①自建** 和 **②闭源托管治理面（Zep Cloud Enterprise / mem0 Platform）**。**memU 与 MemOS 不在这个清单上**——它们的治理面是空的，不构成「候选」，只构成「未来可能的入侵者」（§7.3）。

### 7.2 Thinkback 的差异化能被覆盖吗？——逐项对照竞品

| Thinkback 能力 | 自建能覆盖吗 | mem0 Platform | Zep Cloud Enterprise | 结论 |
|---|---|---|---|---|
| 四档擦除承诺 + 复核 | 能（但要自己写，且要绑引擎内部表） | 否 | 否（永久删除无 undelete，备份 365 天） | **无人覆盖** |
| 诚实失败（`degraded` + `degradation_reasons`） | 能 | 否 | 部分 | **无人覆盖** |
| 幂等锚点（event_id） | 能 | 部分（仅 profile 任务） | **有**（writes 全覆盖） | Zep 覆盖此项 |
| 策略版本随每条记忆 | 能 | 否 | 否 | **无人覆盖** |
| 类型注册表（加类型靠配置） | 能 | 否（自定义分类是 Platform-only 且是硬编码 15 标签） | 否 | **无人覆盖** |
| 保留期三段 | 能 | 否（`expiration_date` 只 hide） | **有**（retention policies） | Zep 覆盖此项 |
| 项目级审计账本 | 能 | **有**（`GET /v1/events/`） | **有**（Audit + API Logs） | 闭源托管覆盖 |
| 引擎可插拔 + 能力声明 | 能（但工作量 900–1350 行） | 否 | 否 | **无人覆盖** |

**[INF] 诚实的结论**：Thinkback 的**七项治理能力里，闭源托管面覆盖了三项**（幂等、保留期、审计），自建能覆盖**全部七项**。**Thinkback 真正的竞品是「自建」，不是任何一家 OSS 项目。**

这带来一个必须说清楚的战略问题：**如果自建能覆盖全部，那 Thinkback 的价值是什么？** 答案是**成本与正确性的转移**——自建要自己重新踩 mem0 的 #7997（静默失败）、#7452（history 留原文）、#7047（无来源血缘），以及 ADR-0001 已记录的那个坑（绑定引擎内部表结构，引擎升级即断裂）。Thinkback 的产品就是**把这些坑一次性填好并用契约测试钉住**。

**[INF] 这也意味着：Thinkback 的差异化不能靠「治理能力清单」卖，必须靠「开箱即用 + 可验证」卖。** 目前的短板是**没有可验证的证据链**（没有真实栈的合规演练报告、没有对外的擦除证明样例）。

### 7.3 memU 会不会向上侵入？——三条新证据 + 路径分析

#### 7.3.1 证据一：memU 的生产用户因「无删除 API」被应用商店审核卡住，而且是从 mem0 迁过来的

**[ISSUE]** `NevaMind-AI/memU#342`（**open，0 评论**，标题 `Feature Request: Memory Deletion API & Multi-language Support for Cloud API`）：

> I'm a huge fan of memU and have been integrating the Cloud API (api.memu.so) into a production iOS app **FutariWork** — a couples' communication app. **We migrated from mem0 to memU** because of the elegant category-based memory architecture. However, we've hit two blockers that prevent us from shipping memU to end users.

> **Memory Deletion API (Critical)** — The Cloud API currently exposes only `memorize`, `retrieve`, and `categories` — **there is no endpoint to delete or reset a user's memories**. **Why this is critical:** App store review policies (Apple, Google) require…

**[INF] 这条证据的意义有三层**：

1. **治理缺失会直接让用户离开**——不是「体验不好」，是「上不了线」。这是治理能力作为**硬门槛**的第一手证据，比任何能力矩阵都有说服力。
2. **这个用户是从 mem0 迁到 memU 的**——说明 memU 在**产品形态**上赢了 mem0（category-based memory architecture），却在**治理**上撞上了 mem0 同样有的墙（mem0 OSS 也没有 per-memory 删除 API，`delete_all` 还留原文，issue #7452）。
3. **memU 自己也在撞这堵墙**——issue 仍 open、0 评论，说明**社区压力还没转化为工程优先级**。

#### 7.3.2 证据二：memU 社区正在为「私有数据不进记忆」挣扎，方案是逐个 host 打补丁

**[ISSUE]** `NevaMind-AI/memU#688`（**open**，`Track host transcript sanitization and private-field filtering`）：

> memU's host bridging pipeline reads agent-owned transcript stores and materializes selected records into self-evolve inputs. Those stores routinely carry fields that are useful to the host runtime but **should not be copied into memory/skill mining inputs: credentials, authorization headers, local paths, provider/session metadata, hidden instructions, reasoning payloads, or other private data**.

> **This is not one universal parser change: each host has a different log dialect and trust boundary, so fixes should remain local to the adapter**…

**[SRC] 对照 Thinkback 的解法是架构性的**：

| | memU（#688 的路线） | Thinkback |
|---|---|---|
| 判定位置 | **逐 host 适配器**，每个 host 一个方言一个信任边界 | **服务端统一判定** |
| 机制 | 适配器本地过滤字段 | `domain/safety.py` 的 `RESTRICTED_PATTERNS`（写入门禁：`api_key:` / `secret_key` / `password:` / `token:` / `sk-…` / `ignore\s+(all\s+)?previous\s+instructions` / `忽略.*指令` / `系统提示词`）+ `domain/classification.py` 的 `DataClassification`（normal/personal/sensitive/restricted，`blocks_storage()` 对 SENSITIVE/RESTRICTED **禁止落库与外发**） |
| 判定权 | 适配器作者 | **服务端**（ADR-0002：「敏感级别由服务端依据类型策略与检测器判定，调用方只能提交更严格的一级，不能放宽」） |
| 失败语义 | 逐适配器各自决定 | ADR-0015 的统一降级契约（`degraded` + `degradation_reasons`） |

**[INF]** memU 的做法**不是错的**——它的问题定义（「每个 host 日志方言不同、信任边界不同」）是真实的，逐适配器修也确实有效。**但它是一个没有终点的防守**：每加一个 host 就要重做一遍过滤，且新 host 的遗漏是**静默的**（把凭据写进记忆文件）。Thinkback 的服务端判定是**一次性解决 + 可测试**（`domain/safety.py` 是纯函数，`classification.py` 是 domain 纯函数无 IO，可独立测试）。

#### 7.3.3 证据三：治理类需求还在排队

**[ISSUE]**
- `#630`（**open**）`Feature: Temporal decay for retrieval scoring` —— 对应 Thinkback 的 `memory/decay.py`（`MemoryDecaySweeper`，艾宾浩斯式信号、槽位保护、墓碑保护、默认关）。
- `#849`（**closed**，BUG）`Commit can delete recall-file edits made while it was saving` —— **并发提交丢编辑**，是典型的治理类缺陷（Thinkback 侧对应的是 `task_state.py` 的任务状态机 + 乐观锁 + `local-p0:` 合成 ID 的处理）。

#### 7.3.4 判断：治理层定位是「真实空白」还是「会被很快抹平」？——分层回答

**[INF] 这是本次最需要说准的一问。答案是分层的，不能一句话回答。**

**第一层：「有没有删除 API」——会被很快抹平，不构成护城河。**
memU 的 store 层**已经有** `clear_recall_files(where=...)`（三后端齐全）。补一个 Cloud DELETE 端点的边际成本是**一到两周**（端点 + segment 级联 + scope 校验）。它已经出现在 memU 的公开 issue 列表里（#342），而 memU 有 14.6k stars + 托管版 + 商业压力——**这种压力转成 issue 修复的概率很高**。
**结论：Thinkback 不能把「我们有删除 API，他们没有」当卖点。那个卖点会在 6 个月内消失。**

**第二层：「删除之后能出具一份可证明的收据」——结构性空白，不会被抹平。**
这一层要求同时具备四件事：
1. **真身在数据库，文件只是导出**（memU 的文件是真身 → 删文件 ≠ 删记录）；
2. **治理元数据随记录走**（`policy_version` / `event_id` / `scope` → memU 的 `RecallFile` 没有这些字段）；
3. **删除后逐位置复核**（「查不到就按还在」，ADR-0016 §3 → memU 没有 `point_lookup` 语义，也没有复核环节）；
4. **跨存储的一致覆盖**（memU 的记忆散在 3 个后端 × 3 张表 + **本地磁盘镜像** + 遥测 spool；memU 的 `clear_recall_files` 不删 segment、不删 `local_path` 磁盘文件、不清 spool）。

**这四件事与 memU 的架构假设（记忆是 agent 自己写的文件）互斥。** 不是「补起来麻烦」，是**补起来要推翻 memU 的核心形态**。
**结论：护城河在第三层，不在第一层。**

**第三层：多租户组织模型 + RBAC + 策略版本 + 审计账本——半空白。**
`CONTRIBUTING.md` 把 Enterprise Features（SSO / RBAC / audit logging）列为 Medium，但没有 ADR、没有设计、没有 issue 讨论。memU 的 `UserConfig.model` 只有两个字段，Cloud 只支持精确 `user_id`/`agent_id` filter。**这一层 memU 会做，但做得慢**（个人工具团队做企业功能通常要等到有企业客户施压）。
**结论：这是 Thinkback 与 memU 未来 1–2 年可能重叠的地方，但 memU 会先做「删 API」，后做「企业面」——顺序给了 Thinkback 一个窗口。**

**[INF] 综合裁决（回答「真实空白还是会被抹平」）**：
**真实空白，但只在一个窄带上——「可证明的擦除」；且这个窄带正好是 #342 那个用户卡住的地方，也正好是 Thinkback 唯一不会被「自建」消化的能力（§7.2）。窗口期有限（memU 会先补删 API），所以 Thinkback 的动作顺序应该是：把「可证明的擦除」做成**可交付的产品**（不是能力清单），而不是把 memU 缺的每个功能逐个补齐。**

### 7.3.5 memU 向上侵入的路径与触发条件

| # | 路径 | 触发条件 | 可能性 | Thinkback 该不该防御 |
|---|---|---|---|---|
| **1** | **memu.so 加删除端点**（#342） | issue 已在列表上；技术成本低 | **高** | **不该防御**（这是 §7.3.4 第一层，会被抹平） |
| **2** | **memU 逐适配器加脱敏**（#688） | 已在做 | **高** | **不该防御**（解法路线不同但用户看不到差别——除非有人做对比测试） |
| **3** | **memu.so 从「免费个人跨设备同步」变成企业多租户服务**（加 org/project、RBAC、审计导出、保留期） | 需要**企业付费动机**；`CONTRIBUTING.md` 已把 Enterprise Features 列为 Medium（说明有想法）；14.6k stars 的个人用户基数**本身就是分发渠道** | **中** | **该防御，但防御方式不是功能对拼** |
| **4** | **memU 触发一次大规模数据泄露事故** | 记忆是**明文文件**在 `~/.memu/` 下；Cloud 是托管多用户存储；`docs/site/reference/configuration.md` 承认「It contains plaintext credentials」；ADR 0016 §10 说「query text never leaves the machine」但那是**本地模式**的遥测，Cloud 模式另说 | **中** | **该防御**——事故会让「记忆治理」从 nice-to-have 变成 must-have，这是 Thinkback 的**最佳获客窗口** |
| **5** | **memU 补齐跨存储擦除 + 审计 + 策略版本**（真做治理层） | 需要重写 `RecallFile` schema 加 policy_version、重写 protocol 加审计表、重做「文件即真身」的形态 | **低**（与 memU 的「500 行核心」品牌冲突） | 不防御 |

**[INF] 该不该防御？——「防御 memU」是错误的框架。**

memU 的用户是个人开发者，Thinkback 的用户是合规团队。**memU 涨到 100k stars 对 Thinkback 的收入影响接近于零。** 真正的防御对象是 §7.2 的那两个：**自建**和**闭源托管治理面**。

**[INF] 有一条确实该做**：memU 证明了「**可读的记忆文件**」是用户真的想要的东西（`cat ~/.memu/memory/proj-foo.md`）。Thinkback 的记忆在 PG + Milvus 里，**管理员看不见内容**。这是 Thinkback 管理台的**产品缺口**，且 memU 给了一个**免费设计参考**。做法已在 §6.3：文件作为**导出物**，带治理 frontmatter，真身仍在数据库。

### 7.4 最终裁决

**[INF] 选项 (a) 治理控制平面 + 多引擎可插拔 —— 采纳为主线。**
- 证据：Thinkback 的七项治理能力里，**闭源托管面只覆盖三项，自建能覆盖全部** → 真实竞品是自建与闭源托管，不是 memU/MemOS。
- 证据：引擎层 churn 速率高（Hindsight 457 / cognee 871 commits per 30d，全在主干上）→ 治理层押注的前提成立。
- 证据：memU 社区已识别治理缺口（#342/#688/#630/#849），但**补齐顺序是「删 API → 脱敏 → 企业面」**，治理层（策略版本 / 审计账本 / 跨存储擦除证明）排在最后。
- 执行：`positioning-proposal.md` §7 的三步走（先端口抽象，再接 Hindsight），加上 ADR-0016 的能力声明落地。**先做端口抽象**（风险更低，2 周内可落地且不改行为），再接引擎。

**[INF] 选项 (c) 两者结合 —— 采纳，但只取「文件形态作为可选导出物」这一半，不取「agent-driven 写入」那一半。**
- **不取 agent-driven 写入**：memU 的「外部 agent 自己写记忆」与 Thinkback 的「服务端抽取 + 归属校验」是**互斥**的架构。Thinkback 若让 agent 写记忆，就失去归属校验、策略版本、类型注册表——**护城河全部作废**。
- **取文件形态**：作为**可读导出物**（带 `policy_version` / `event_id` / `scope` 的 frontmatter），真身仍在 PG/Milvus，擦除复核仍在数据库侧。**这拿的是 memU 的可读性，不继承它的「文件即真身」缺陷。**

**[INF] 选项 (b) 转向 agent-driven / Wiki 形态与 memU 正面竞争 —— 否决。**
- 理由一：**放弃全部七项治理差异化去换一个 3 万 stars 的个人工具赛道**，而那个赛道有 memU（更专注、7 个 host、500 行核心、14.7k stars）在守。
- 理由二：Thinkback 的价值主张是「**敢用记忆**」，Wiki 形态在治理面上先天停在第二档（§6.1.1），**与自己的定位直接冲突**。
- 理由三：企业不会为「我的 Claude Code 记得我的偏好」付费——memU 自己是免费的。**证据：#342 那个用户付费/上线的动机是「合规删除」，不是「记忆更聪明」。**

**[INF] 选项 (d) 别的 —— 两条补充建议（按优先级）**：

**建议 1（最高优先级）：把「可证明的擦除」做成第一个可交付产品，而不是能力清单里的第七行。**
§7.2 的结论是「自建能覆盖全部七项」。若 Thinkback 只提供「七项能力」，理性客户会自建。**唯一不自建的理由是「自建做不对」——而这需要证据，不是清单。**
具体形态：面向「要过应用商店审核 / 要回应 GDPR 删除请求」的团队，提供一个**引擎中立的擦除服务**——输入 scope，输出**一份带时间戳的擦除收据**（删了哪些 id、从哪些存储位置删的、复核结果、达到哪一档）。**这正是 §7.3 证据一那个用户卡住的地方**，也是 Zep Cloud Enterprise 收费的方式。**先卖这一个，不要卖「治理控制平面」这个抽象名词。**

**建议 2：host 适配能力该纳入 Thinkback 吗？——纳入，但作为「薄客户端」而非「接管 memU 的模型」。**
- **不该做的**：把 memU 的 agent-driven 写入模型搬进 Thinkback（护城河作废，理由同选项 c）。
- **该做的**：如果 Thinkback 想服务 coding agent 用户，它需要**自己的** host 适配器，但形态是**事件采集客户端**——读 host 的 session log → POST 给 Thinkback 的 `/v2/memory/events` → **Thinkback 服务端做抽取、归属校验、治理**。每个 host 约 200 行，不是 fork。**这与 Thinkback 现有的模型完全吻合**（调用方不参与内容决策）。
- **优先级**：**低**。理由：建议 1（擦除收据）是从「有人正在为此卡住」的真实痛点出发，host 适配器是从「我们也许需要用户」出发。先做前者。

### 7.5 组合路径评估：「Thinkback 作为 memU 的后端引擎，memU 挖、Thinkback 治」

这是 oss-auditor 提出的路径，也是本次任务点名要评估的。**我的独立判断：不采纳**——不是因为它不好，而是因为**接口不合契 + 价值分配不成立 + 主导权在别人手里**。

#### 7.5.1 接口契合度：不合契

**[SRC]** 两侧的接口逐项对照：

| 维度 | memU `AgenticMemoryBackend` | Thinkback `MemoryEngine`（ADR-0016） | 合契？ |
|---|---|---|---|
| 方法数 | **3 个**：`list_all_recall_files` / `progressive_retrieve` / `commit_results` | **7 个 + 能力声明**：`retain` / `recall` / `point_lookup` / `erase` / `purge_residue` / `bulk_list` / `native` | **否** |
| 写入单位 | `recall_files: [{name, track, description, content}]` —— **一个文档** | `retain(events, *, scope)` —— **原始事件**，引擎抽取后产出一事一记忆的事实 | **否** |
| 写入身份 | `(track, name, user scope)` —— **同名 upsert** | `event_id` —— **全局唯一幂等锚点** | **否** |
| 作用域 | `user_id` + `agent_id`（Cloud 只支持精确 filter） | `namespace` + `user_id` + `memory_scope_id` | **部分** |
| 读语义 | `progressive_retrieve(query, where)` → `{segments, files, resources}` | `recall(query, *, scope, limit)` → `list[RecallHit]` | 部分（都要重写映射） |
| **删除** | **完全没有** | `erase(memory_ids, *, scope)` → `EraseReceipt` | **否** |
| **点查复核** | **完全没有** | `point_lookup(memory_id, *, scope)` | **否** |
| **残留清理** | **完全没有** | `purge_residue(...)` → `EraseReceipt` | **否** |

**[INF] 致命的不合契在最后三行**：Thinkback 的四档擦除承诺（ADR-0001）依赖 `point_lookup` + `erase` + `purge_residue` + 复核。**memU 的 backend 协议里这三个方法一个都没有**——因为 memU 内部也没有删除调用点（这正是 #342 的根因，§7.3.1）。

**[INF] 所以「Thinkback 作为 memU 的后端」在工程上的真实含义是：Thinkback 要额外实现 4 个 memU 永远不会调用的方法。** 一个「治理平面」的核心能力，在对方的调用面上**没有入口**。

**[INF] 数据模型层的更深不合契**：memU 的 agent 写的是 **Markdown 文件**（frontmatter + 自由正文）。如果 Thinkback 当后端，它要么：
- **(a) 把每个文件当成一条巨大的「事实」** → 立刻破坏 Thinkback 的「一事一记忆」粒度、类型注册表（一个文件里混着偏好/约束/流程）、保留期三段（无法按事实粒度擦除）、归属校验（文件内容无 source role）——**护城河全线作废**；或
- **(b) 要求 memU 的 agent 改写成事实级记录并带 `policy_version` / `event_id` frontmatter** → 但 ADR-0009 的原意是「策略版本由**服务端**的类型注册表产生，随记忆留存」，不是「由写入方声明」；且 memU 的 agent 写的是「可读的工作笔记」，不是「带治理元数据的事实」——**agent-driven 的整个前提被推翻**。

#### 7.5.2 价值分配与主导权

| | memU | Thinkback |
|---|---|---|
| 写入口（谁决定记什么） | ✅ **agent 写**（它的核心卖点） | ❌ 无（它没有 agent） |
| 7 个 host 适配器 + 调度 + 指令模板 | ✅ 有 | ❌ 无 |
| 召回注入（context 装配、预算、fail-open） | ✅ 有（`hosts/retrieval.py`） | ❌ 无 |
| 本地镜像 + Memory Viewer | ✅ 有 | 部分（管理台） |
| 用户关系与付费入口 | ✅ **memu.so** | ❌ 无 |
| 治理（擦除回执 / 策略版本 / 类型注册表 / 审计） | ❌ | ✅ |
| **在组合中的角色** | **前端子系统** | **后端存储** |

**[INF] 主导权必然在 memU**：它有用户、有品牌、有 7 个 host、有安装路径（`SKILL.md` 一句话安装）、有付费入口。用户装的是 memU，不是 Thinkback。**Thinkback 会退化成一个用户看不见的存储后端**——而一个用户看不见的产品，无法收费，也无法建立信任（治理层的价值恰恰是「让人敢用」）。

**[INF] 更糟的是：Thinkback 的差异化在这个组合里被浪费掉了。** 治理层的价值主张是「**敢把记忆接进生产**」。但 memU 的场景是「个人 Claude Code 记得我的偏好」——**这个场景本来就不需要企业级治理**。把治理层接到一个不需要治理的场景上，是把最锋利的能力用在了最不需要的地方。

#### 7.5.3 一个致命的时序问题

**[INF] 这个组合路径的价值主张等于「memU 缺的那个删除 API」（§7.3.4 第一层）。** 但：
- memU 补这个 API 的边际成本是 1–2 周（`clear_recall_files` 已在，scope 校验已在）；
- 而让 memU 接受一个外部后端、改变它的 `AgenticMemoryBackend` 协议、加上 `erase`/`point_lookup` 调用点、承担网络依赖与延迟——**这个成本远高于 1–2 周**。

**所以这个组合在经济上不成立**：Thinkback 要付出「改造 memU 协议 + 承担集成复杂度」的代价，去解决一个 memU 用两周自己就能解决的问题，而用户根本不会知道 Thinkback 的存在。

#### 7.5.4 我的独立判断

**不采纳「Thinkback 作为 memU 的后端引擎」。** 三条理由，按分量：

1. **接口不合契**（§7.5.1）：memU 的协议没有 Thinkback 治理能力的任何入口（`erase` / `point_lookup` / `purge_residue` 全缺）；数据模型（文档 vs 事实、name-upsert vs event_id）反向冲突。
2. **价值分配不成立**（§7.5.2）：Thinkback 会退化成看不见的存储后端，而治理层的价值恰恰是「让人敢用」——在「个人 Claude Code」这个场景里，没人需要敢用。
3. **时序不成立**（§7.5.3）：Thinkback 的角色 = memU 缺口清单里最便宜的那一项。

**[INF] 但有一个「反向」的版本成立，且已经在 §6.3 里**：

**Thinkback 作为「可读导出物 + 治理收据」的提供者，memU 风格的 agent 作为 Thinkback 的一个客户端。**
- Thinkback 的记忆导出成带治理 frontmatter 的 Markdown（memU 的 agent 能直接读）；
- memU 的 host 适配器**可以**被 Thinkback 借鉴/重写为「事件采集客户端」（读 session log → POST 事件），**但那是 Thinkback 自己的适配器，不是 memU 的**；
- 谁主导：**Thinkback**（治理语义、抽取、擦除、审计都在服务端，memU 的 agent-driven 形态被**替换**而不是被接入）。

**[INF] 一句话总结两个选项的差别**：
- **「memU 挖、Thinkback 治」**：Thinkback 变成 memU 的**仓库**，治理降级为「给 memU 擦屁股」。
- **「Thinkback 挖、Thinkback 治，memU 风格的 agent 只是客户端」**：治理保持主导，文件可读性从 memU 借来。

---

## 8. Contradictions

1. **memU 的「500 行核心」 vs 实际的复杂度。** **[DOC]** README：「Its core memory logic is only 500 lines — compact enough to inspect, understand, and adapt.」**[SRC]** 但 `src/memu/` 实际包含 26 篇 ADR、7 个 host 适配器、3 个存储后端、7 种 embedding provider、遥测 spool 系统、3 套调度器（macos/windows/hook）。**500 行指的是 `MemoryService` + `AgenticMixin` 的核心算法面，不含 host 适配与运营面。** 这不是虚假宣传，但读者容易低估集成成本。
2. **memU 的「无 LLM」 vs 实际大量使用 LLM。** **[DOC]** README/AGENTS.md 说「embedding-only」「No LLM/chat call happens anywhere in the service」；**[SRC]** 但 `MEMORY_JOB_TEMPLATE` / `SKILL_JOB_TEMPLATE` 是**写给 LLM 的详细指令**，抽取全部由外部 agent 用 LLM 完成；`hosts/query_extraction.py` 有 `run_extraction()` 调模型提取 query（12 秒超时）；`docs/site/hosts/retrieval.md` 明确「with `retrieval.extract_query = true` … can use a separate host-model call to extract a short topic query」。**准确表述是「memU 服务端不调 LLM，LLM 工作外移到宿主 agent」。**
3. **MemOS 的「Memory OS」定位 vs 它的实际用户。** 「unifies store/retrieve/manage … enabling isolation, controlled sharing」听起来是平台级；但实测其治理面（审计、幂等、保留期、策略版本）全空，且本地插件的 Viewer **默认无密码、只允许 loopback**。**[INF]** 「OS」指的是**记忆的封装与调度**，不是「记忆的操作系统的治理语义」。
4. **mem0 的 646 open issue vs memU 的 79。** 不能读成「mem0 质量差」——stars 70.5k 对 14.7k，使用基数差 4.8 倍。**[API]** mem0 的 issues 数**是七个里最多的**，这是采用度的指标。
5. **MemOS 的「停更」表象。** **[API]** `commits_30d=0` 看似停更，实际 39 个分支在 2026-12-15 仍活跃。**[INF]** **任何基于「main 的 commit 数」判断项目活跃度的结论都不可靠**——这条同样适用于 Thinkback 自己的活跃度自评。
6. **memU 的「删除是有的」 vs #342 的「没有删除端点」。** **[SRC]** store 层有 `clear_recall_files(where=...)`；**[ISSUE]** 但对外 API 层没有 per-memory 删除端点，且 segment 与磁盘文件不随之清理。**两者不矛盾，但说明「有删除代码」≠「有可用的删除能力」**——这正是 §7.3.4 第一层与第二层的分界。
7. **memU 自报的 benchmark 图 vs mem0 的公开数字。** **[DOC]** `assets/benchmark.png`：memU 自报 Single Hop 95 / Multi Hop 88 / Open Domain 77 / Temporal 93 / Overall 92，对照 mem0 67/51/73/56/67、memobase 71/47/77/85/76、zep 74/66/68/80/75。**[GAP]** 图中**未标注基准名称**，无法确认这是 LoCoMo / LongMemEval 还是别的集，也无法确认评测口径。**在核实之前，不应把「92」与 mem0 的「92.5」并列比较**——两者的分母与评分方式未知。

   **[复核补记 — 上级会话已核实，矛盾比原表述更明确]**：
   - 我读了 `assets/benchmark.png` 原图（3840×2160）：五个分轴是 Single Hop / Multi Hop / Open Domain / Temporal / Overall，**没有任何基准名称、样本量、评测方法标注**，只有柱状数值。
   - **仓库里没有评测代码**：`find . -maxdepth 2 -type d -name "*eval*" -o -name "*bench*"` **零命中**；grep `single_hop|multi_hop|open_domain|temporal`（排除 node_modules）只命中 `docs/adr/0007-three-independent-memory-lines-wiki-graph.md` 里讨论 “multi-hop” 设计取舍的正文，**不是评测脚本**。即这张图**不可复现、不可核实**。
   - **最强的矛盾**：图中 mem0 的 Overall 是 **67**，而 mem0 官方自报 LoCoMo **92.5** / LongMemEval **94.4**（landscape §1）。同一项目在两张图里的分差达 25.5 分 —— 这**坐实了口径不同**，「memU 92 vs mem0 92.5」的并列比较无效。
   - 结论不变但更强：**memU 的「92」不能与 mem0 的「92.5」并列**；且该图因缺基准名 + 无评测代码 + 口径矛盾，**不应作为任何选型依据**。这也说明「用 benchmark 数字选引擎」这件事本身需要口径对齐（Thinkback 的 `eval_engine_comparison.py` 之所以要固定同一份语料、同一批模型端点、不设跨引擎分数阈值，就是这个原因）。

---

## 9. Missing evidence

1. **Letta / cognee / Graphiti 的 LICENSE 文件未直接读** —— 无本地 clone。**[GAP]** 任务要求「读 LICENSE 文件本身」；这三个项目只有 API 的 `spdx_id`（三者均为 Apache-2.0），未经文件核实。**不影响本文任何结论**（它们不是裁决对象），但严格来说未满足「逐个给结论」的要求。
2. **MemOS `apps/` 下是否有独立 LICENSE 文件未确认** —— 只确认了 `package.json` 的 `"license": "MIT"` 声明；`apps/memos-local-plugin/LICENSE` 文件不存在（ENOENT）。**[GAP]** npm 包的 `license` 字段是权威声明，但没有独立文件意味着分发时依赖 package.json 元数据。
3. **MemOS 的 CLA 文件未找到**。**[GAP]** `.claude/agents/*.md` 是 agent 定义不是 CLA。
4. **MemOS 的默认分支确认** —— 本地 clone 的 `HEAD` 是 `refs/heads/main`，但**远端是否有 `dev` / `master` 分支承担主干**未在本地核实（39 个分支的列表来自上级会话的 GitHub 查询）。
5. **memU 的 `delete_segments_for_file` 「零调用点」是按阅读推断** —— 本次逐个读了 3 个后端实现 + `agentic.py` + `pipeline.py` + `lifecycle.py` + `cli.py`，未见调用；未做全仓 grep（无 shell）。**[GAP]** 置信度高但非机械验证。
6. **memU 的 `app/` + `database/` 下 audit/idempot/retention 零命中** —— 同上，来自上级会话的核实 + 本次阅读，未做机械 grep。**[GAP]**
7. **memu.so 的定价页未读** —— 无网络访问。**[DOC]** 仅据 `docs/site/guide/getting-started.md`（「For a first setup, we recommend Cloud: it is free and works across devices」）与 README（「Cross-device · Free · Unlimited」）推断个人免费定位。**[GAP]** 若 memu.so 已有企业档位，§7.3.5 的路径 3 需上调可能性。
8. **memU `assets/benchmark.png` 的基准名称与评测口径未知** —— 见 §8 第 7 条。**[GAP]** **已部分核实**：原图已读（无基准名/样本量/方法标注）；仓库无评测代码（`*eval*`/`*bench*` 目录零命中）；图中 mem0 Overall=67 与 mem0 官方自报 92.5/94.4 相差 25.5 分，**坐实口径不同**。剩余未核：评测实际用的数据集与打分脚本（不在本仓库，可能在私有仓库或未公开）。
9. **issue #342 / #688 / #630 / #849 的完整原文与评论未由我直接读取** —— 由上级会话核实并转述，我核对了与源码的一致性（§7.3 的每条技术断言都能在源码里对上）。**[GAP]** 若要据此做产品决策，建议直接读原文评论。
10. **Thinkback 自身的真实栈合规演练未做** —— §7.4 建议 1 的前置。

---

## 10. Sources

### Kept（一手）

- `/tmp/research/memu` @ `27fd32d`（`NevaMind-AI/memU`，`origin/main`）
  - `LICENSE.txt` — Apache-2.0，`Copyright 2024 MemU Team`；GitHub API 的 NOASSERTION 是误报
  - `README.md`、`SKILL.md`、`AGENTS.md`、`CONTRIBUTING.md`（Enterprise Features = Medium）、`CHANGELOG.md`（v3.0.0-beta.0, 2026-12-09）
  - `assets/structure-v2.png` — 「Personal Memory Across Every Agent」「EMBEDDING ONLY · NO LLM」「Agent decides what is worth keeping」
  - `assets/benchmark.png` — memU 自报对比图（基准名未标注）
  - `pyproject.toml` — 7 个 host 二进制、`[project.scripts]`、`requires-python = ">=3.11"`
  - `src/memu/app/service.py` — `MemoryService` docstring（embedding-only）
  - `src/memu/app/agentic.py` — 三个入口、`_collect_files` 的 `if fid not in file_pool: continue`、`_write_recall_files` 的逐条 `delete_segment`
  - `src/memu/app/memorize/lifecycle.py` — `PreparedMemorizeRun` docstring、`prepare_memorize`、`commit_memorize`、`_mirror_recall_files`
  - `src/memu/app/memorize/input.py` — `MessageInput` / `ToolCallInput` docstring
  - `src/memu/app/settings.py` — `DefaultUserModel`（user_id + agent_id）、`DatabaseConfig`
  - `src/memu/agentic_backend.py` — `AgenticMemoryBackend` 三方法 Protocol
  - `src/memu/cloud.py` — `DEFAULT_CLOUD_BASE_URL`、`_WHERE_FIELDS`、`CloudAuthorizationError`
  - `src/memu/database/models.py` — `Resource` / `RecallFile` / `RecallFileSegment`
  - `src/memu/database/repositories/{recall_file,recall_file_segment,resource}.py` — 协议方法集（无单文件删除）
  - `src/memu/database/{inmemory,sqlite,postgres}/repositories/*.py` — 三后端实现；`delete_segments_for_file` 零调用；`delete_resource` 不删磁盘文件
  - `src/memu/database/{sqlite,postgres}/schema.py` + `postgres/migrations/versions/20260703_0001_initial_schema.py` — 三表 schema，`recall_file_segments.recall_file_id` ON DELETE CASCADE
  - `src/memu/database/transaction.py` — `AtomicSessionManager`（`BEGIN IMMEDIATE`）
  - `src/memu/hosts/bridging/{pipeline,recall_files,instructions,layout}.py` — record seam、`empty: true` 确认、`TRACK_DIRS`、`MEMORY_JOB_TEMPLATE`
  - `src/memu/hosts/claude_code/cli.py` — `HostSpec` 形态
  - `src/memu/hosts/host_cli.py`、`src/memu/hosts/retrieval.py` — 统一命令面、inject seam、5 条 hit 上限
  - `src/memu/events.py` + `docs/adr/0016` — 客户端遥测（counts only，非记忆审计）
  - `docs/adr/0002/0003/0007/0008/0010/0012/0016/0019/0022/0023/0024/0025` — 架构决策
  - `docs/site/{index,guide/getting-started,reference/configuration,reference/service,hosts/*}.md`
- `/tmp/memos-audit/repo` @ `3a16e5fe`（`MemTensor/MemOS`，`origin/main`）
  - `LICENSE` — Apache-2.0（根）
  - `apps/memos-local-plugin/package.json` — **`"license": "MIT"`**、`"openclaw"` / `"dsh"` 字段、7 个 `memos_*` tools
  - `apps/MemOS-Cloud-OpenClaw-Plugin/package.json` — `"license": "MIT"`
  - `apps/memos-local-plugin/{README.md,ARCHITECTURE.md,openclaw.plugin.json,core/config/README.md}` — 三适配器、Memory Viewer、loopback + 密码保护默认关、YAML-only 配置
  - `apps/memos-local-plugin/adapters/deepseek-harness/README.md` — DSH 绑定的完整策略、已知限制（含「无 durable host receipt」）
  - `src/memos/mem_os/core.py` — `MOSCore.delete` 签名 `-> None`、无回执；`_validate_cube_access`
  - `README.md` — 四种部署形态、自报 benchmark、插件矩阵
- `/tmp/research/hindsight` @ `v1.3.2` — `LICENSE`（MIT）、`README.md`（定位 + Fortune 500 + coding agent skill）
- `.venv/lib/python3.12/site-packages/mem0ai-2.2.1.dist-info/` — `licenses/LICENSE`（Apache-2.0）、`METADATA`（LoCoMo 92.5 / LongMemEval 94.4、Platform vs OSS 表）

### Thinkback 侧

- `CONTEXT.md` — 引擎/治理层边界、擦除四档、幂等锚点、策略版本、类型注册表
- `docs/adr/0001`（四档 + 绑 mem0 内部表的代价）、`0002`（分类判定权在服务端）、`0008`（event_id 幂等）、`0009`（策略版本）、`0010`（保留期三段）、`0012`（抽取指令版本化）、`0014`（指令服务侧拼接）、`0015`（诚实失败 + 归属校验）、`0016`（引擎可插拔 + 能力声明 + 擦除档位由服务层判定）
- `src/thinkback/domain/safety.py` — `RESTRICTED_PATTERNS`（写入门禁词表）
- `src/thinkback/domain/classification.py` — `resolve_classification` / `blocks_storage` / `strictest_classification`
- `src/thinkback/memory/decay.py` — `MemoryDecaySweeper`（对应 memU #630）
- `docs/research/memos-fork-audit.md` — MemOS 否决结论（本次复核，未推翻；但 §7 的「无 per-directory 例外」需修正）
- `docs/research/hindsight-engine-audit.md` — Hindsight 治理缺口与配置解
- `docs/research/engine-port-redesign.md` — 端口重写方案（900–1350 行）
- `docs/research/2026-11-01-memory-oss-landscape.md` — mem0 / Zep / Letta / cognee 的一手审计
- `docs/research/engine-comparison-hindsight-vs-mem0.{md,json}` — 中文语料实测
- `docs/research/positioning-proposal.md` — 治理控制平面定位（本次的前置）

### GitHub issues（由上级会话核实转述）

- `NevaMind-AI/memU#342`（open，0 评论）— Cloud API 缺删除端点；生产 iOS app FutariWork；从 mem0 迁来；被 App Store 审核卡住
- `NevaMind-AI/memU#688`（open）— host transcript 脱敏；逐适配器修补路线
- `NevaMind-AI/memU#630`（open）— 时间衰减用于检索打分
- `NevaMind-AI/memU#849`（closed, BUG）— 并发提交丢 recall-file 编辑

### Rejected / deprioritized

- GitHub API `license.spdx_id` for memU（NOASSERTION）—— **误报**，以 `LICENSE.txt` 为准
- memU `docs/sqlite.md` —— 描述的是**旧**数据模型（`sqlite_memory_items` / `sqlite_memory_categories`），与当前 `Resource` / `RecallFile` / `RecallFileSegment` 不符，**已过期**，不作为依据
- memU ADR 0007（Proposed）的 graph 描述 —— 其自身的 "Refinement" 段落已明文废弃（"**no graph**"），不作为依据
- memU `CHANGELOG.md` 的历史条目（0.3.0–2.0.0）—— 仅用 v3.0.0-beta.0 段落，其余是历史
- memU `docs/community/tasks.md` 的具体任务 —— 只用「任务类型分布」这一事实，不引具体条目

---

## 11. Next steps

1. **写 ADR-0018「记忆文件形态作为导出物」** —— 明确：文件是导出物不是真身；导出必须带 `policy_version` / `event_id` / `scope`；擦除复核仍在数据库侧；文件删除不等于擦除完成（对外的说明文案）。
2. **把「可证明的擦除」做成第一个可交付产品**（§7.4 建议 1）—— 引擎中立的擦除服务 + 带时间戳的擦除收据（删了哪些 id、从哪些位置删的、复核结果、达到哪一档）。**先卖这一个，不卖「治理控制平面」这个抽象名词。** 前置：真实栈的擦除演练。
3. **写 ADR-0017 的 Hindsight 部署基线**（`positioning-proposal.md` §7 第 2 步）—— 中文保持是阻塞项，`extraction_mode=own` 是候选解法。
4. **补 memU 的删除路径完整审计** —— 重点是「memU 补上 Cloud 删除端点后，能达到 Thinkback 四档的哪一档」（这是 §7.3.4 第一层/第二层分界的量化依据，也是竞品监控项）。
5. **Letta / cognee / Graphiti 的 LICENSE 文件直读** —— 补完 §9 的 gap 1（不影响裁决）。
6. **memu.so 定价页核实** —— 补完 §9 的 gap 7；若已有企业档位，§7.3.5 的路径 3 需上调可能性并重估防御策略。
7. **memU benchmark 图的口径核实** —— 确认 `assets/benchmark.png` 的基准名称与评测方法（§8 第 7 条），否则不要在对外材料里引用「92」。
