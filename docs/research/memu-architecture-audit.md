# memU 架构与治理能力审计

> 审计对象：`NevaMind-AI/memU`（GitHub，14674 stars，Apache-2.0，Python）
> 审计时间：2026-12-15
> 代码基线：`/tmp/research/memu`，HEAD = `27fd32d`（`feat(hosts): add budgeted transcript windowing and coalesced session boundaries (#887)`）
> 审计目的：判断 **Thinkback（记忆治理控制平面）** 与 memU 的真实区别

## 证据分级约定

本文每条结论标注三类来源之一：

| 标记 | 含义 |
|---|---|
| **【源码事实】** | 我实际读过的文件行，或实际跑过的命令/测试的输出 |
| **【文档声明】** | README / docs / ADR 里的文字（营销或设计意图，不等于实现） |
| **【推断】** | 基于源码事实的推理，未经直接验证 |

凡是没法验证的，写 **「未核」**，不做猜测。

**验证方法说明**：除静态阅读外，我建了 venv（`uv venv .venv` + `uv pip install -e .`）并实际运行了 pytest（`tests/test_agentic.py -k empty` → 14 passed），另外写了三个探针脚本直接驱动 `MemoryService` + SQLite 后端，把「擦除后库里还剩什么」变成可观测的事实，而不是靠读代码推断。探针脚本与输出见 §4.2。

---

## 0. 结论摘要（TL;DR）

**memU 和 Thinkback 几乎不重叠。重叠的只有「向量检索 + markdown 记忆文件」这一层，而且是 Thinkback 的下位替代。**

| 维度 | memU | Thinkback | 判断 |
|---|---|---|---|
| 谁做记忆决策 | **coding agent 在对话中自己做**（memU 只发指令文件） | 引擎按策略做 | **根本性差异** |
| 定位 | 记忆**协议 / 文件系统 / 宿主适配器套件** | 记忆**治理控制平面** | 不在同一层 |
| 幂等键 | 无（靠 `(track, name)` 语义键 + 内容哈希） | `event_id` 全局唯一锚点 | memU 无 |
| 擦除 | 空 body 提交（清 segment）+ 手工删 markdown | 四档承诺（不可召回/逻辑删除/物理擦除/备份过期） | memU 只有 1.5 档 |
| 擦除回执 | **无** | 有 | memU 无 |
| 审计账本 | **无**（只有匿名遥测 spool） | 有 | memU 无 |
| 保留期/TTL | **无** | 有 | memU 无 |
| 隔离 | `user_id`/`agent_id` 过滤，**漏传 where 即全库可见** | 强制作用域 | memU 是「君子协定」 |
| 诚实失败 | 无 `degraded` 语义 | `degraded=true` + `degradation_reasons` | memU 无 |
| 策略版本 | 无 | 每条记忆留存策略版本 | memU 无 |
| 类型系统 | `track` 硬编码字符串列（`"memory"`/`"skill"`） | 配置驱动注册表 | memU 需改代码 |
| 引擎可插拔 | ✅ 存储/向量后端可插拔 | ✅ ADR-0016 能力声明 | 重叠 |

**一句话**：memU 解决的是「**怎么让 coding agent 记住东西**」，Thinkback 解决的是「**怎么让记忆系统可被治理、可被审计、可被合规擦除**」。memU 完全没有后者。

---

## 1. 记忆形态

### 1.1 三张表的语义

**【源码事实】** `src/memu/database/models.py:20-58`

```python
class Resource(BaseRecord):          # models.py:20
    url: str
    local_path: str
    caption: str | None = None
    embedding: list[float] | None = None
    track: str | None = None

class RecallFile(BaseRecord):        # models.py:31
    name: str
    track: str = "memory"            # "memory"（记忆文件）或 "skill"（合成技能）
    description: str
    embedding: list[float] | None = None
    content: str | None = None

class RecallFileSegment(BaseRecord): # models.py:42
    recall_file_id: str
    track: str = "memory"
    text: str
    embedding: list[float] | None = None
```

- `Resource` = **工作区文件指针**（L0 原始素材）。`url` 与 `local_path` 在当前实现里是**同一个值**——`src/memu/app/agentic.py:499-508` 调 `create_resource(url=plan.url, local_path=plan.url, ...)`。**【源码事实】**
- `RecallFile` = **一个记忆/技能文档**（L1 粗粒度文档）。`name` + `track` 是它的身份键。**【源码事实】** `src/memu/database/repositories/recall_file.py:47-55` docstring：「Match on `(name, track, user scope)`, or insert a new file.」
- `RecallFileSegment` = **文档的可检索切片**（L2 嵌入/检索单元）。`src/memu/app/agentic.py:684-699` `_commit_segment_texts_for_file`：`skill` 轨切成 1 段（`name: ...\ndescription: ...`），`memory` 轨**按行切**，跳过空行和 markdown 标题。**【源码事实】**

### 1.2 文件是 markdown 吗？存在数据库还是磁盘？

**两者都有，而且是「数据库为准、磁盘为镜像」的关系。**

**【源码事实】** 权威存储是数据库。三张表在 SQLite 里是 `memu_resources` / `memu_recall_files` / `memu_recall_file_segments`（`src/memu/database/sqlite/schema.py:53-67`）。内容用 YAML frontmatter + body 的 **markdown** 格式存在 `RecallFile.content` 字段（`src/memu/database/sqlite/models.py:71-77`）。

**【源码事实】** 磁盘上是**只读镜像**：`src/memu/hosts/bridging/recall_files.py:67-88` `write_recall_file` 把 `RecallFile` 渲染成 `---\nname: ...\ndescription: ...\n---\n{content}` 写到 `~/.memu/memory/*.md` 或 `~/.memu/skill/*.md`；`src/memu/hosts/bridging/layout.py:4-9` 的模块 docstring 明说是「Shared read mirror (`~/.memu/{memory,skill}`): read-only cache of the durable store」。

**【源码事实】** 反向也成立：`src/memu/hosts/bridging/recall_files.py:134-152` `read_recall_file` 把磁盘 markdown 解析回 dict 提交给后端。所以磁盘是**双向**的——但只在 bridging pipeline 里，agent 写的是 run 工作区的副本，commit 时才回灌数据库。

**【源码事实】** 镜像文件是**可被剪枝的**：`recall_files.py:169-176` `prune_recall_mirror` 会删掉不在 `kept` 集合里的 `.md`/`.markdown`。这意味着「删掉磁盘上的 markdown 文件」**不会**删除数据库记录——docs 明确说了这点（`docs/site/hosts/memorize.md:20`：「Missing files on disk do not delete stored memories.」）。**【文档声明】**

### 1.3 `track` 的两条轨道

**【源码事实】** `track` 是一个普通字符串列，没有枚举约束，没有注册表：

- `src/memu/database/models.py:33` — `track: str = "memory"`（`Resource.track` 在 `:26`，`RecallFileSegment.track` 在 `:54`）
- `src/memu/database/sqlite/models.py:72-75` — `sa_column_kwargs={"server_default": "memory", "default": None}`，无 `CHECK` 约束、无 Enum 类型
- `src/memu/app/agentic.py:551` — `deduped[(item.get("track") or "memory", name)] = item`

**【源码事实】** 但**行为**上只认两个值：

- `src/memu/app/agentic.py:686-688` — `if file_track == "skill": return [f"name: {name}\ndescription: {description}"]`，否则按行切
- `src/memu/app/agentic.py:335` — `resource_where = {**where_filters, "track": "workspace"}`，资源层只召回 `track == "workspace"` 的资源
- `src/memu/hosts/bridging/layout.py:32` — `TRACK_DIRS: dict[str, str] = {"memory": "memory", "skill": "skill"}`（**只有这两个**，没有 `workspace`——因为 workspace 是资源轨不是文件轨）

**【源码事实】** 轨道定义在 `src/memu/app/memorize/input.py:56-62`：
```python
MemoryInputItem: TypeAlias = MessageInput
SkillInputItem: TypeAlias = MessageInput | ToolCallInput | ToolResultInput
```
- `memory` 轨 = **只喂 user/assistant 消息**（`project_memory` 返回 `isinstance(item, MessageInput)` 的，`input.py:68-71`）
- `skill` 轨 = **喂完整对话含 tool call / tool result**（`project_skill` 返回全部，`input.py:74-76`）

**【文档声明】** `src/memu/hosts/base.py:28-38` 的 `RecordKind` docstring 说得更清楚：「the **memory** job reads the conversation alone (what the user said they want), while the **skill** job also needs the tool calls (how the work was actually done).」

### 1.4 「Wiki」是比喻还是真有 wiki 结构？

**是比喻，而且是一个已经被自己文档推翻的比喻。**

**【源码事实】** 全仓库搜 `wiki` 只在 `docs/adr/0007-...` 和 README 里出现，`src/` 里**零命中**。没有 `[[wikilink]]` 解析、没有 `Node`/`Edge`、没有 back-link、没有图遍历、没有 `INDEX.md`/`MEMORY.md` 聚合页。

**【源码事实】** ADR 0007 自己把「graph wiki」这个说法作废了（`docs/adr/0007-three-independent-memory-lines-wiki-graph.md:62-64`）：

> **Note.** This section's original "graph wiki / graph traversal" framing is **superseded** by "Refinement: hybrid retrieval (embedding + BM25), no graph" below; there is no graph.

同文件 `:88-92` 更狠：「**No graph.** No `item ↔ item` edges. No `neighbors` / `backlinks` / `traverse`. No entity layer / GraphRAG / multi-hop.」

**【源码事实】** ADR 0007 描述的「三条独立线 + 三个独立 store + BM25 混合检索」在当前代码里**也没有实现**：当前只有**一个** store、一张 `RecallFile` 表、一个 `track` 判别列，检索是**纯向量**（`src/memu/app/agentic.py:206-214` 明说「no intention routing, sufficiency checks, or summarization」），BM25 是**未实现的 open feature**（GitHub issue #689「[FEATURE] Hybrid BM25 + cosine retrieval (RRF, current retrieve path)」）。

**结论**：README 的「stored as Wiki」是**营销比喻**。实际的存储形态是「**一组按主题切分的 markdown 记忆文件 + 按行切片的向量索引**」，扁平、无链接、无聚合页。这更像 Notion 的一堆独立笔记，不像 wiki。

---

## 2. 谁在做记忆决策（**与 Thinkback 最根本的区别**）

### 2.1 README 怎么说

**【文档声明】** `README.md:104-110`：

> 3. **Let the agent decide.** The agent reads related existing skills, then chooses to do nothing, patch an existing skill, or create a new one.

**【文档声明】** `README.md:111`：

> The judgment and synthesis stay inside the agent. `MemoryService` makes no LLM or chat calls; it stores, embeds, and retrieves the skill Markdown the agent prepared.

### 2.2 源码核实：抽取/整理记忆是 LLM 自动做，还是 coding agent 主动调用工具做？

**答案是后者，且是 100% 后者。**

**【源码事实】** memU 的服务端**完全没有任何 LLM 调用**。我用 grep 穷举了 `src/`：

```
$ grep -rni "chat.completion|openai.ChatCompletion|llm|gpt-4|deepseek|anthropic" --include="*.py" src/ | grep -v embedding
（无 LLM 调用命中；只有 MEMU_LLM_PROVIDER 这个遗留环境变量名）
$ grep -rn "\.complete(|responses.create|chat.completions" --include="*.py" src/
（零命中）
```

**【源码事实】** `src/memu/app/service.py:26-32` 的类 docstring 白纸黑字：

> Exposes the agentic surface — `list_all_recall_files`, `progressive_retrieve`, and `commit_results` — over a pluggable store. **No LLM is involved anywhere: the only model calls are embeddings for indexing and vector search.**

**【源码事实】** `AGENTS.md:12` 把这当成**不可违反的核心不变量**：

> - memU is embedding-only. **No LLM/chat call happens anywhere in the service; do not add one.**

**【源码事实】** 我把 `MemoryService` 的全部公开方法 dump 出来（探针输出）：

```
AgenticMixin public methods: ['commit_results', 'list_all_recall_files', 'progressive_retrieve']
MemoryService public methods: ['commit_results', 'database', 'database_config', 'embedding_profiles',
                               'list_all_recall_files', 'progressive_retrieve',
                               'progressive_retrieve_config', 'user_config', 'user_model']
```

只有三个入口，**没有一个会「产生」记忆**。`commit_results` 的 docstring（`src/memu/app/agentic.py:354-361`）说得很直白：

> Takes items that were already **preprocessed/synthesized off-service** (see `memu.hosts.bridging.pipeline`), so it runs no ingest/preprocess/LLM steps — just create-or-update straight into storage.

### 2.3 那 agent 是怎么「决定」的？——**memU 生成指令文件，coding agent 去执行**

**【源码事实】** 这是 memU 的核心机制，完整链路：

1. `prepare` 把 host 的 session log 切片成 transcript（`src/memu/hosts/bridging/transcripts.py:106-190`）
2. `prepare` 生成 **job 指令文件**（`.txt`），每个 session 两份（memory job + skill job），再加一份 resource job（`src/memu/hosts/bridging/instructions.py:296-392` `prepare_instruction_jobs`）
3. 这些 job 指令是**给 LLM 看的自然语言 prompt**，里面写死了判定规则。例如 `src/memu/hosts/bridging/instructions.py:57-88` 的 memory job 模板：

   > **a. Do nothing (strict no-op gate).** Brief 1-2 turn objective lookups … MUST be a no-op …
   > **b. Patch existing memory file(s).** …
   > **c. Create a new memory file.** …

   以及 `instructions.py:99-107` 的**命名规范**（`<domain>-<topic>-<anchor>` kebab-case）、`:108-113` 的**体积约束**（`~300-1200 chars`，超了要拆 sibling 文件）。

4. **coding agent**（Claude Code / Codex / Cursor …）被启动去读这些 job 指令、读 transcript、读已有记忆、然后**自己写 markdown 文件**到 run 工作区。

**【源码事实】** agent 是怎么被拉起来的：`src/memu/hosts/hooks/worker.py:53-114` `stream_agent` 用 `subprocess.Popen` 起一个 headless agent 进程，把 prompt 从 stdin 灌进去。Claude Code 的版本在 `src/memu/hosts/claude_code/memorize_hook.py:43-52`：

```python
def stream_agent(argv, layout, prompt, timeout):
    session_id = os.environ[SESSION_ENV]
    self_sessions.remember(layout.self_sessions, session_id)
    env = cli_prepare.standalone_env()
    env[SESSION_ENV] = session_id
    worker.stream_agent([*argv, "--session-id", session_id], layout, prompt, timeout, env=env)
```

**【源码事实】** `src/memu/app/memorize/lifecycle.py:103-159` `prepare_memorize` 的流程：`materialize_memorize_inputs`（把 `MemorizeInput` 写成两个 JSONL 投影）→ `_mirror_recall_files`（把库里已有记忆镜像到磁盘给 agent 读）→ `prepare_instruction_jobs`（写 job 指令）→ `prepare_resource_job`。

**【源码事实】** `lifecycle.py:183-233` `commit_memorize` 做的事：**读 agent 留在磁盘上的东西** → `read_recall_file` 解析成 dict → `backend.commit_results(recall_files=..., resource=...)`。**agent 写了什么，就存什么。memU 不判断、不改写、不审核。**

**【源码事实】** developer 流程里甚至把这一步**完全外置**给外部 agent（`src/memu/cli.py:189-200`）：

```python
def _memorize_executor_prompt(prepared):
    return (
        "Process this prepared memU self-evolve run in one agent session.\n"
        "Read and carry out every job file below in the listed order:\n"
        f"{jobs}\n"
        "Run one job at a time. Do not parallelize, skip, or reorder jobs. "
        ...
    )
```

### 2.4 这意味着什么

**【源码事实】** 归纳：

| 问题 | 答案 | 证据 |
|---|---|---|
| 谁决定「什么值得记下来」？ | **coding agent**（LLM 在对话里自行判断） | `instructions.py:60-88` job 模板的三选一；`lifecycle.py:183` commit 只收结果 |
| 谁决定记忆的**结构**（怎么切分、命名、体积）？ | **coding agent**，memU 只给自然语言约束 | `instructions.py:100-113` |
| 引擎做不做 LLM 抽取？ | **完全不做** | `service.py:27-31`；`AGENTS.md:12`；grep 零命中 |
| 引擎做不做**校验**？ | **几乎不做**。只有 4 条硬校验 | 见 §4.8 |

**【源码事实】** 那 4 条硬校验在 `src/memu/app/agentic.py:545-553`：

```python
name = (item.get("name") or "").strip().lower().replace(" ", "-").replace("_", "-")
if not name:
    raise ValueError("recall-file name must not be empty")
if any(char in name for char in "/\\\x00") or name in {".", ".."}:
    raise ValueError("recall-file name must not contain path separators or null bytes")
```

加上 `_parse_recall_file` 的 frontmatter 必填 name 校验（`src/memu/hosts/bridging/recall_files.py:119-122`）和空 body 必须带 `empty: true`（`recall_files.py:130-132`）。

### 2.5 与 Thinkback 的根本区别（**这是全文最重要的结论**）

**【推断】**

memU 是一个 **agent 记忆协议 + 宿主适配器套件**：它定义「会话日志长什么样 → 怎么切片 → 给 agent 什么指令 → agent 写什么 markdown → 怎么存怎么查」这套**约定**，然后为 7 个 coding agent（Codex / Claude Code / Cursor / OpenClaw / Hermes / WorkBuddy / pi）各写一个适配器把约定落地。

Thinkback 是一个 **记忆治理控制平面**：它定义「一条记忆如何产生 → 谁产生 → 带哪些治理元数据（event_id、策略版本、类型）→ 谁能读 → 怎么擦除 → 擦除留什么凭证 → 失败怎么诚实上报」这套**契约**，并把引擎做成可替换的（ADR-0016 能力声明）。

**两者的关键差异不是功能多寡，而是「决策权在谁手里」**：

- memU：**记忆的内容由 LLM 在运行时现场生成**，治理只能作用在**结果**上（存进去之后能删、能查），管不了**过程**（这条记忆为什么被记下来、依据哪条策略、由谁授权）。
- Thinkback：**记忆的写入本身是一个受控事件**，可以挂 idempotency key、策略版本、类型、操作人，在写入前就能判定「这条该不该写、按哪版策略写、算不算成功」。

这导致一个具体后果：**memU 的「策略」只能是给 LLM 看的自然语言 prompt**，而不是可版本化、可审计、可回滚的执行策略。ADR 0013 甚至把这个事实推到了极致——**抽取 prompt 可以被服务器远程改写**（见 §7.4）。

---

## 3. 「500 行」是什么意思

### 3.1 README 的原话

**【文档声明】** `README.md:23`：

> Its core memory logic is only **500 lines** — compact enough to inspect, understand, and adapt.

### 3.2 核实：这个数字指哪些文件？

**【源码事实】** 全仓库 grep `500 lines` **只有 README 这一处命中**，没有任何代码、ADR、文档解释这个数字的来源或口径：

```
$ grep -rn "500 lines|500 行|core memory logic" --include="*.md" --include="*.py" .
./README.md:23:...Its core memory logic is only 500 lines — compact enough to inspect, understand, and adapt.
```

**【源码事实】** 最接近的口径是 `src/memu/app/agentic.py` + `src/memu/app/service.py` 两个文件。我用 AST 剥掉 docstring / 注释 / 空行后统计**纯代码行**：

| 文件 | 总行数 | 纯代码行 | docstring 行 | 注释行 | 空行 |
|---|---|---|---|---|---|
| `src/memu/app/agentic.py` | 698 | **448** | 166 | 24 | 86 |
| `src/memu/app/service.py` | 95 | **70** | 9 | 0 | 17 |
| `src/memu/database/models.py` | 105 | 63 | 17 | 4 | 23 |

`agentic.py` + `service.py` 的纯代码行 = **518** ≈ 500。**【推断】** 「500 lines」大概率指 `AgenticMixin`（三个入口的读写逻辑）+ `MemoryService`（组合根）这两个文件的净代码行数。

### 3.3 其余 25000 行在做什么？

**【源码事实】** 全量 `src/memu/**/*.py` = **25077 行**（`find src -name "*.py" | xargs wc -l | tail -1`）。按目录拆：

| 目录/文件 | 行数 | 占比 | 干什么 |
|---|---:|---:|---|
| `src/memu/hosts/` | **16264** | **64.8%** | **7 个 coding agent 的适配器 + bridging pipeline + 安装/调度/指令管理** |
| `src/memu/database/` | 3850 | 15.3% | 3 个后端（inmemory / sqlite / postgres）× 3 个 repo + 迁移 + 向量检索 |
| `src/memu/app/` | 1530 | 6.1% | **核心记忆逻辑（就是那 500 行）+** developer memorize 生命周期 + 配置模型 |
| `src/memu/events.py` | 1124 | 4.5% | **匿名遥测上报**（客户端生命周期事件） |
| `src/memu/embedding/` | 702 | 2.8% | 5 个 embedding provider（openai / jina / voyage / doubao / openrouter） |
| `src/memu/cli.py` | 399 | 1.6% | `memu` 主 CLI |
| `src/memu/env.py` | 286 | 1.1% | 配置加载 |
| `src/memu/cloud.py` | 279 | 1.1% | memU Cloud HTTP 客户端 |
| `src/memu/config_file.py` | 244 | 1.0% | TOML 配置读写 + 权限收紧 |
| 其他（`trust.py` / `vector.py` / `retry.py` / `config_schema.py` / `agentic_backend.py` / `__init__.py` 等） | ~660 | 2.6% | TLS 信任、向量数学、重试、schema |

**【源码事实】** `src/memu/hosts/` 内部再拆（这是「其余 25000 行」的真正大头）：

```
1737 src/memu/hosts/claude_code
1696 src/memu/hosts/codex
1163 src/memu/hosts/openclaw
1114 src/memu/hosts/hermes
 998 src/memu/hosts/cursor
 874 src/memu/hosts/workbuddy
 710 src/memu/hosts/pi
 2918 src/memu/hosts/bridging      ← pipeline / layout / instructions / windowing / manifest
 477 src/memu/hosts/scheduling      ← macOS launchd + Windows Task Scheduler
 291 src/memu/hosts/hooks
 192 src/memu/hosts/cowork
+ 单文件大户：host_cli.py 1035、instruction.py 630、bridging/dehydrate.py 545、bridging/windowing.py 533、config_cmd.py 478
```

### 3.4 判断：它「轻量」还是「只是核心薄」？

**【推断】** **「只是核心薄」。**

`AgenticMixin` 薄是真的——448 行纯代码实现了「读（list + retrieve）+ 写（commit）」，而且因为不做 LLM 调用、不做策略、不做治理，能薄是必然的。这个薄是**功能缺失的镜像**，不是设计优雅的证据。

真正的工程量在**集成层**：
- 7 个 coding agent，每个要处理不同的会话日志格式（JSONL / SQLite / 多目录 / 只读打开）、不同的 hook 机制、不同的全局指令文件路径、不同的调度器（launchd / Task Scheduler / 内置 hook）
- 跨 Windows / macOS / Linux 三平台的路径编码、编码页、符号链接权限差异
- 镜像一致性（prepare/commit 之间的内容哈希快照、中途修改保护）

**【源码事实】** 值得单独指出：`src/memu/hosts/` 有 **16264 行**，是核心逻辑的 **36 倍**。而这个比例本身就是定位宣言——**memU 是个「Agent 集成套件」，记忆引擎只是它的一个薄配件**。

**【推断】** 这也解释了为什么「500 行」这个数字能写进 README 当卖点：**它度量的是「我能让你读懂核心」而不是「我实现的东西少」**。两者的差别，在一个要自托管、要接多个 agent、要处理跨平台调度的项目里，是实质性的。

---

## 4. 治理能力盘点（逐项）

### 4.1 幂等

**结论：部分。有「语义键幂等」，无「事件级幂等锚点」。**

**【源码事实】** `commit_results` 的幂等靠**业务键 upsert**：

- `RecallFile`：`get_or_create_recall_file` 按 `(name, track, *scope)` 匹配（`src/memu/database/repositories/recall_file.py:47-55`）
- `Resource`：按 `url` 匹配（`src/memu/app/agentic.py:439-447`）
- 同一次 payload 内重复项折叠到最后一次出现（`agentic.py:430-436`、`:542-551`）

**【源码事实】** 我实测了重复提交（探针输出）：

```
idempotent? same id: True
recall_files rows: 1
segment rows: 1
same-name twice in one payload -> files returned: 1
```

**【源码事实】** 但**没有任何 event_id / operation_id 概念**：

- `commit_results` 签名（探针 dump）：`(*, recall_files=None, resource=None, user=None)` —— **无幂等键参数**
- `src/memu/app/memorize/input.py` 的 `MemorizeInput` 只有 `schema_version: Literal["1.0"]` 和 `items` 列表 —— **无 operation_id**
- `src/memu/app/memorize/lifecycle.py` 全文无 idempotency 相关标识
- 全 `src/` 搜 `idempot` → 零命中（只有 `events.py:33` 的注释提到 "idempotence" 讲的是遥测重投，与记忆写入无关）

**【源码事实】** 有一个**相关但不同**的机制：bridging 层用**内容哈希**做幂等。`src/memu/hosts/bridging/manifest.py:1-11` 的模块 docstring：

> Snapshot the mirrored recall files by content hash, diff them later. … hashing content (not mtime, and not the agent's own account of what it did) means a rewrite with identical bytes is correctly seen as unchanged.

**【推断】** 这个哈希快照解决的是「**同一批文件重复 commit 会不会重复写**」，答案是不会（diff 为空就不提交）。但它**不能**解决 Thinkback 关心的问题：**两次语义不同的写入事件，如果内容碰巧相同，memU 会把它们合并成一条**。Thinkback 的 `event_id` 保证的是「这次写入事件被处理且只被处理一次」，两者是不同的保证。

**对照**：Thinkback 用 `event_id` 做全局唯一幂等锚点，同一 `event_id` 重放不会产生第二条记忆，且能溯源是哪次写入。

### 4.2 擦除

**结论：只有「不可召回」这一档达标，且达标是靠一个约定而非一个机制。逻辑删除有，物理擦除无，回执无。**

我先纠正一个流传的说法：**memU 的 segment 在「清空 body」时是被真删掉的**，不是孤儿残留。

**【源码事实】** 机制在 `src/memu/app/agentic.py:618-634` `_plan_segments`：

```python
new_texts = self._commit_segment_texts_for_file(name=..., description=..., content=..., file_track=...)
stored = store.recall_file_segment_repo.list_segments_for_file(existing.id) if existing else []
stored_texts = {seg.text for seg in stored}
new_set = set(new_texts)
return _SegmentPlan(
    stale_ids=[seg.id for seg in stored if seg.text not in new_set],
    additions=[(text, batch.request(text)) for text in new_texts if text not in stored_texts],
)
```

写入时（`agentic.py:661-663`）逐个 `delete_segment(stale_id)`。空 body → `new_texts` 为空 → 所有 segment 都进 `stale_ids` → 全删。

**【源码事实】** 仓库层确实有一个**从未被调用**的 `delete_segments_for_file`（四个后端都实现了）：

```
$ grep -rn "delete_segments_for_file" --include="*.py" src/ tests/
src/memu/database/repositories/recall_file_segment.py:57:    def delete_segments_for_file(self, recall_file_id: str) -> list[RecallFileSegment]:
src/memu/database/sqlite/repositories/recall_file_segment_repo.py:116:    def delete_segments_for_file(self, recall_file_id: str) -> list[RecallFileSegment]:
src/memu/database/inmemory/repositories/recall_file_segment_repo.py:55:    def delete_segments_for_file(self, recall_file_id: str) -> list[RecallFileSegment]:
src/memu/database/postgres/repositories/recall_file_segment_repo.py:133:    def delete_segments_for_file(self, recall_file_id: str) -> list[RecallFileSegment]:
tests/test_sqlite_segment_cache.py:98:        repo.delete_segments_for_file(removed[0].recall_file_id)
```

**唯一调用点在测试里**。生产路径不用它，靠的是上面的 diff-and-delete。所以「孤儿 segment 残留」这个说法**对不上代码**——但它暴露了一个真实的、更严重的问题：**没有任何「删除文件」的 API**，只有「用空 body 覆盖」。这个覆盖路径**恰好**能清掉 segment。

**【源码事实】** 我实测了完整的擦除流程（探针，SQLite 后端 + 假 embedding）：

```
>>> 种子数据：memory 文件 "coffee"，content="User drinks coffee daily\nPrefers arabica"
    + 一个真实磁盘文件 secret.py，caption="contains API key"

>>> 模拟擦除：commit 同一文件，content=""
--- AFTER EMPTY-BODY CLEAR ---
  memu_recall_files: 1 rows
      {'id': 'f0c295fd-...', 'name': 'coffee', 'track': 'memory',
       'description': 'user likes coffee', 'content': '', 'user_id': 'u1', 'agent_id': None}
  memu_recall_file_segments: 0 rows          ← ✅ segment 真删了
  memu_resources: 1 rows                      ← ❌ 资源行还在
      {'id': 'e968cdb0-...', 'url': '/tmp/.../secret.py',
       'local_path': '/tmp/.../secret.py', 'caption': 'contains API key',
       'track': 'workspace', 'user_id': 'u1'}
  file-level embedding still present: True    ← ❌ 文件级向量还在

disk file still exists: True                  ← ❌ 磁盘文件没删
retrieve segments: []                         ← ✅ 召不回
retrieve files: []                            ← ✅ 召不回
retrieve resources: [('contains API key', None)] ← ❌ 资源仍可召回
list_all_recall_files: [('memory', 'coffee', "''", 'user likes coffee')]  ← ❌ 记录仍在
raw sqlite bytes contain b'User drinks coffee daily': True   ← ⚠️ SQLite 文件未压缩
raw sqlite bytes contain b'arabica': True
raw sqlite bytes contain b'contains API key': True
```

**逐项对照 Thinkback 的四档承诺**：

| Thinkback 档位 | memU | 证据 |
|---|---|---|
| **不可召回**（数据不可被检索到） | ✅ **达标** | 探针：`retrieve segments: []` / `retrieve files: []` |
| **逻辑删除**（记录保留但标记为已删） | ⚠️ **半达标** | 空 body 后 `content=''` 但 `description` 和**文件级向量**仍在，行还在，**没有 deleted_at / tombstone 标志** |
| **物理擦除**（原文 + 向量从存储中消失） | ❌ **不达标** | 探针：`raw sqlite bytes contain b'User drinks coffee daily': True`；`memu_resources` 行仍在；`caption` 原文仍在 |
| **备份过期** | ❌ **不达标** | 无此概念（且 memU 无备份机制） |

**【源码事实】** 关于「文件级向量残留」：`src/memu/app/agentic.py:655-660` 的 `update_recall_file` 只在 `description_ticket is not None`（描述变了）时才重算向量，空 body 提交不改变描述 → 旧向量保留。ADR 0024 自己承认这点（`docs/adr/0024-memory-clearing-through-commit.md:24`）：

> The file record remains. Empty description does not clear an existing description; **a file vector may remain**.

**【源码事实】** 关于「磁盘文件残留」：`delete_resource` 的实现（`src/memu/database/sqlite/repositories/resource_repo.py:136-140`）：

```python
def delete_resource(self, resource_id: str) -> None:
    """Delete a single resource by id (used for cascade sync)."""
    with self._sessions.session() as session:
        session.exec(delete(self._resource_model).where(self._resource_model.id == resource_id))
        session.commit()
    self.resources.pop(resource_id, None)
```

**只删 DB 行 + 清内存缓存，不碰 `local_path` 指向的磁盘文件**。Postgres 版本同样（`src/memu/database/postgres/repositories/resource_repo.py:66-73`）。

**【源码事实】** 更要紧的是：**`delete_resource` 在生产路径上只有一个调用点**——`src/memu/app/agentic.py:518`，用于清理**重复的** url 副本：

```python
for stale_id in plan.stale_ids:
    store.resource_repo.delete_resource(stale_id)
```

**即：memU 没有任何「删除一条记忆/一个资源」的用户级 API。** `MemoryService` 的三个公开入口（`commit_results` / `list_all_recall_files` / `progressive_retrieve`）里没有 delete。

**【源码事实】** 仓库层有 `clear_recall_files(where=)` / `clear_resources(where=)` / `clear_segments(where=)`，但**全部没有生产调用点**：

```
$ grep -rn "clear_recall_files(|clear_resources(|clear_segments(" --include=*.py src/ tests/
（src/ 命中全部是协议声明 + 各后端实现；tests/ 只有 test_sqlite_segment_cache.py:100）
```

**【源码事实】** 「tombstone 防旧事实复活」：**没有**。全 `src/` 搜 `tombstone|soft_delete|deleted_at|is_deleted|erasure|forget` → **零命中**。

**【推断】** memU 的擦除语义实际上是「**覆盖**」而非「**删除**」：agent 通过提交空 body 让内容变空。它甚至不保留「这条曾经被清空过」的痕迹。下一次 agent 如果判定需要重建，会重新写回同名文件——**没有任何机制阻止旧事实复活**，也没有任何记录说明这条曾经被清空。

**【源码事实】** 唯一的「防复活」机制是**内容侧的**：`src/memu/hosts/bridging/recall_files.py:125-127`

```python
if track == "memory" and not content.strip() and empty_markers != ["true"]:
    raise ValueError(f"recall file {path.name!r} requires empty: true in frontmatter to submit an empty memory body")
```

即：**必须显式写 `empty: true` 才允许清空**，防止 agent 误写空文件导致记忆被清。这是「防误删」，不是「tombstone」。

**【文档声明】** `docs/site/hosts/memorize.md:20` 明说：

> Missing files on disk do not delete stored memories. Clearing an existing memory requires keeping its frontmatter `name`/`description`, setting `empty: true`, and leaving the body blank.

**【文档声明】** ADR 0024（`docs/adr/0024-memory-clearing-through-commit.md:44`）自己划了界：

> Database identity retention is not body history retention. Metadata and possibly file-level vectors remain; the intended effect is segment-retrieval exclusion and removal of local empty shells. **Existing Postgres method-level commits do not establish whole-batch atomicity. This proposal adds no recovery guarantee.**

### 4.3 擦除回执 / 擦除审计

**结论：完全没有。**

**【源码事实】** 擦除走的是 `commit_results` 常规路径，返回值是**写入结果**，不是擦除回执。探针 dump 的返回结构：

```python
result = {
    "resources": [...],
    "recall_files": [...],
}
```
（`src/memu/app/agentic.py:398-403`）

**没有** `erasure_receipt`、`deleted_count`、`scope`、`actor`、`tier`、`timestamp` 中的任何一个。

**【源码事实】** 全 `src/` 搜 `receipt|erasure|audit` → 与记忆治理相关的**零命中**（唯一命中是 `src/memu/hosts/instruction.py:330` 的 `.memu-owned.json`「安装归属记录」，那是**安装产物归属**，不是记忆审计）。

**【源码事实】** 唯一带「审计」味道的东西是 `src/memu/events.py`（1124 行）——但那是**匿名遥测**，明确不记内容：
- `events.py:47-49`：「What leaves the machine is counts, never content: no query text, no memory, no recall-file names, no store DSN, no absolute paths, no transcripts.」
- `events.py:293-311` `_ALLOWED_PROPERTIES` 是一个**白名单**，每个事件只允许 `result_count` / `latency_ms` / `recall_file_count` / `resource_count` / `session_count` 这类计数

**【推断】** 遥测 ≠ 审计账本。审计账本要能回答「**谁在什么时候删了哪些记忆**」；遥测只能回答「**某个客户端某次操作成功了几条、耗时多少**」，而且**默认发往 `https://api.memu.so/api/memu/analytics/events`**（`events.py:74-77`）——是发给别人，不是留给自己。

**对照**：Thinkback 的审计账本（项目级事件日志 + 擦除回执：范围、数量、时间、操作人、四档档位声明）在 memU 里是**结构性空白**。

### 4.4 保留期 / TTL

**结论：完全没有。**

**【源码事实】** 全 `src/` 搜 TTL/保留期关键词：

```
$ grep -rni "ttl|retention|expire_at|expires_at|purge|retain_until|decay" --include="*.py" src/
（命中全是无关词：expire_on_commit、settled、EmbeddingBatch 等）
```

**【源码事实】** `RecallFile` / `RecallFileSegment` / `Resource` 三个模型**没有任何时间衰减字段**（`src/memu/database/models.py:20-58`，只有 `created_at` / `updated_at`）。数据库 schema 里也没有（`src/memu/database/sqlite/models.py:45-83`）。

**【源码事实】** 没有任何后台作业/定时任务做清理。`src/memu/hosts/scheduling/` 只有 launchd / Task Scheduler 的**桥接任务注册**（用于跑 prepare/commit），没有保留期作业。

**【源码事实】** 唯一会删东西的是两个**手工触发**的路径：
1. `prune_recall_mirror`（`src/memu/hosts/bridging/recall_files.py:169-176`）——删**镜像目录**里不再存在的 markdown，**不动数据库**
2. 空 body commit——清 segment，**不动文件行**

**【推断】** 记忆只增不减（或被 agent 主动改写）。GitHub issue #630「[FEATURE] Temporal decay for retrieval scoring」是**未实现的 feature 请求**，佐证了这一点。

**对照**：Thinkback 的保留期作业（TTL 到期自动擦除并留回执）在 memU 里不存在。

### 4.5 隔离 / 访问控制

**结论：有 scope 字段，但隔离是「君子协定」，且本地模式完全无鉴权。**

**【源码事实】** scope 模型是可配的：`src/memu/app/settings.py:118-124`：

```python
class DefaultUserModel(BaseModel):
    user_id: str | None = None
    agent_id: str | None = None
```

`src/memu/database/models.py:63-88` `build_scoped_models` 把这些字段**混入**三张表的记录模型，成为真实的表列（探针 dump 可见 `user_id` / `agent_id` 列）。

**【源码事实】** `where` 过滤由 `_normalize_where` 校验（`src/memu/app/service.py:71-90`），未知字段抛 `ValueError`（探针验证：`Unknown filter field 'tenant' for current user scope`）。

**【源码事实】** **但 `where` 是可选参数，缺省即全库可见**。探针实测：

```
list_all_recall_files() with NO where: [('alice', 'a', 'alice secret'), ('bob', 'b', 'bob secret')]
progressive_retrieve('secret') with NO where: [('alice', 'a', 'alice secret'), ('bob', 'b', 'bob secret')]
  segments: ['alice secret', 'bob secret']
as mallory: [] []      ← 显式传别人的 user_id，确实读不到
```

**【源码事实】** 官方文档自己承认这点（`docs/site/reference/service.md:76`）：

> Unknown filter fields raise `ValueError`; **an omitted scope does not provide tenant isolation.**

**【源码事实】** **本地模式没有任何鉴权**。本地 `MemoryService` 直接连 SQLite/Postgres（`src/memu/database/factory.py`），没有 HTTP 层，没有 token。唯一带鉴权的是**云客户端**：`src/memu/cloud.py:186-188` 用 `Authorization: Bearer {api_key}`。遥测端点**无鉴权**（`src/memu/events.py:1030-1040`：把 key 发过去只是「if one happens to exist」）。

**【推断】** memU 的隔离模型是「**单用户自托管**」：一个 `~/.memu` 对应一个人，scope 字段是为了将来多 agent/多用户场景预留的，**不是多租户安全边界**。任何能调用本地 CLI 的人都能读到全部记忆。Thinkback 若要面向多租户部署，这个「省略 scope = 全库可见」的默认是必须改掉的。

### 4.6 诚实失败 / degraded 语义

**结论：部分。有「抛异常」但没有「degraded 语义」；且存在一条明确的静默失败路径。**

**【源码事实】** 有的部分：
- `commit_results` 的 docstring（`src/memu/app/agentic.py:361-366`）：「A commit that cannot reach the embedding provider writes nothing at all, so callers may retry it wholesale」——**embedding 失败 = 零写入**，这是好的
- `_EmbeddingBatch.resolve` 会校验向量数（`agentic.py:98-101`），数量不符抛 `ValueError(_VECTOR_COUNT_MISMATCH)`
- 名称为空在**规划阶段**就抛，不进 embedding、不写库（`agentic.py:546-550`）

**【源码事实】** **没有 `degraded` 概念**。全 `src/` 搜 `degraded|degradation_reasons|partial_success` → **零命中**。

**【源码事实】** **没有「写入后回读校验」**。`commit_results` 写完就返回（`agentic.py:400-403`），不回读验证。

**【源码事实】** **没有「事实归属校验」**。agent 写什么，memU 就存什么——没有来源标注、没有置信度、没有归因检查。

**【源码事实】** 有一条明确的静默失败路径，**而且项目自己知道**：

`src/memu/events.py:88-92`：
> `MEMORY_SEARCH_FAILED` … Code-observed on both legs: the failure is an exception the command actually raised, which is emphatically *not* the silent-nothing failure an agent reports through `--stage retrieve` (ADR 0016 §4).

`src/memu/events.py:361`：
> `retrieve` covers the failure this whole feature exists for: **a retrieval that returns nothing *forever* throws no exception**, so `CLI_ERROR` cannot see it — record and inject have silently disagreed about the store … and only an agent can notice.

**【推断】** 这条路径是真实的：检索层和写入层若配置不一致（比如 `MEMU_DB` 不一致），**检索会静默返回空集**，退出码 0，看起来像「没找到相关记忆」。memU 的应对是让 **agent** 去报告（`memu <host> report error --stage retrieve`）——即**把诚实失败的判断权外包给了 LLM**，而不是由引擎保证。

**【源码事实】** 另外，`docs/site/reference/service.md:78-80` 自己承认：

> An embedding failure during `commit_results` occurs before writes. **Storage failures may leave partial writes; the whole call is not an atomic storage transaction.**

**【源码事实】** 原子性只对部分后端成立：`src/memu/app/agentic.py:386-392`「Storage writes are committed atomically across the entire batch on SQLite and inmemory. **Other backends retain their existing write behavior.**」——**Postgres 不是原子的**。ADR 0024 也重复了这点。

**对照**：Thinkback 的「诚实失败契约」（`degraded=true` + `degradation_reasons`，写入后回读校验治引擎静默失败，事实归属校验）在 memU 里**只有前半截的形状（抛异常），没有语义层**。

### 4.7 策略版本

**结论：完全没有。**

**【源码事实】** 三个记录模型**没有任何策略/版本字段**（`src/memu/database/models.py:20-58`）。数据库 schema 同样没有（`src/memu/database/sqlite/models.py:45-83`）。

**【源码事实】** 唯一与「版本」沾边的是 `MemorizeInput.schema_version`（`src/memu/app/memorize/input.py:48`）：

```python
class MemorizeInput(InputModel):
    schema_version: Literal["1.0"] = "1.0"
    items: list[ConversationItem] = Field(min_length=1)
```

**【源码事实】** 但这个字段**在 `materialize` 后就被丢弃**：`src/memu/app/memorize/materialize.py:68-76` 只写 `items`，不写 `schema_version`；`lifecycle.py:148-151` 把它写进 `.memorize_run.json` 这个**临时标记文件**，commit 后删除。**它不进存储，不随记忆留存**。

**【源码事实】** 唯一记录「产出过程」的是 `RecallFile.created_at` / `updated_at`——但那是**时间戳，不是策略版本**，无法回答「这条记忆是按哪版规则产生的」。

**【推断】** 而且 memU **原则上无法**给记忆标注策略版本：抽取逻辑在 LLM 脑子里（§2），引擎无从知道 agent 用的是哪条规则。**这是架构决定的，不是功能缺失。**

**对照**：Thinkback 的「策略版本随每条记忆留存」是 memU **架构上无法提供**的东西。

### 4.8 类型系统

**结论：有 `track`，但是硬编码字符串列，不是注册表。**

**【源码事实】** `track` 的定义见 §1.3。`src/memu/database/models.py:33` 是 `track: str = "memory"`——**纯 `str`，无 `Literal`、无 Enum、无校验**。

**【源码事实】** 加新类型的代价：
1. 要改 `src/memu/app/agentic.py:686` 的 `_commit_segment_texts_for_file`（否则新 track 会**走 memory 轨的按行切分**逻辑）
2. 要改 `src/memu/hosts/bridging/layout.py:32` 的 `TRACK_DIRS`（否则**镜像目录不落地**，文件写完提交不进去）
3. 要改 `src/memu/app/agentic.py:335` 的 `resource_where = {..., "track": "workspace"}`（如果新类型也要能被资源层召回）
4. 要改 `src/memu/app/agentic.py:552` 的默认 track 逻辑
5. 要改 `src/memu/hosts/bridging/recall_files.py:75-78`（`if subdir == "memory" and not content.strip()` —— 空 body 清空逻辑只对 `memory` 生效）

**【推断】** **加类型要改代码，不只是改配置。** 这与 Thinkback 的「记忆类型注册表（加类型靠配置不改代码）」正相反。

**【文档声明】** 不过要公平地说：ADR 0007 规划过 `Node`/`Edge` 的 wiki 图模型和**三条独立线**（`docs/adr/0007-...:50-86`），那套设计里每条线有独立 store，**加线不动共享表**——但**没实现**。当前实现是 ADR 0006 的 `track` 判别列方案（`docs/adr/0006-from-memory-item-category-to-tracked-workspace-memorization.md:30-36`），ADR 0007 明确 supersede 了它却没落地。

---

## 5. API 与接入形态

### 5.1 对外接口清单

**【源码事实】** `src/memu/app/service.py` 的 `MemoryService` 只有**三个**公开入口（探针 dump）：

| 方法 | 签名 | 作用 |
|---|---|---|
| `list_all_recall_files` | `(where=None, *, cursor=None, limit=50) -> dict` | 游标分页列出所有 `RecallFile`（跨所有 track） |
| `progressive_retrieve` | `(query, where=None) -> dict` | 单次向量检索，返回 `segments` / `files` / `resources` 三层 |
| `commit_results` | `(*, recall_files=None, resource=None, user=None) -> dict` | 创建/更新记忆文件与资源 |

**没有** delete、没有 update-by-id、没有 list-resources、没有 health、没有 audit。

**【源码事实】** `src/memu/database/interfaces.py:18-35` 的 `Database` Protocol 只有三个 repo：`resource_repo` / `recall_file_repo` / `recall_file_segment_repo`。

### 5.2 接入形态

**【源码事实】** **CLI 为主，没有 REST 服务，没有 MCP server**：

- 全 `src/` 搜 `fastapi|flask|uvicorn|@app.get|@app.post` → **零命中**
- `pyproject.toml:28-38` 依赖只有 httpx / numpy / openai / pydantic / sqlmodel / alembic / pendulum / tomlkit / filelock —— **无 web 框架**
- MCP 是 **未实现的 feature 请求**（GitHub issue #722「[FEATURE] Optional Parallel Search MCP developer example」）

**【源码事实】** CLI 二进制（`pyproject.toml:59-68`）：

```
memu            = memu.cli:main              # 核心算法面
memu-codex      = memu.hosts.codex.cli:main
memu-claude-code= memu.hosts.claude_code.cli:main
memu-cursor     = memu.hosts.cursor.cli:main
memu-openclaw   = memu.hosts.openclaw.cli:main
memu-hermes     = memu.hosts.hermes.cli:main
memu-workbuddy  = memu.hosts.workbuddy.cli:main
memu-pi         = memu.hosts.pi.cli:main
```

`memu` 主 CLI 的子命令（`src/memu/cli.py:316-379`）：`retrieve` / `list-files` / `commit` / `memorize prepare|commit|verify-resources|discard`。

**【源码事实】** **SDK = Python 包**（`memu-cli` on PyPI），直接 `from memu.app import MemoryService` 导入。npm 包（`npm/package.json:2-5`）只是 PyPI 包的**薄启动器**：`"memu-cli": "memu-cli"`，`bin/memu.js`。

**【源码事实】** **无 TypeScript / JS / Go SDK，无移动端 SDK**（CONTRIBUTING.md:199 把「Mobile SDKs: React Native, Flutter support」列为**未做的 Medium 优先级**）。

### 5.3 部署形态

**【源码事实】** 两种模式，`src/memu/env.py:18-27` 的 `memory_mode()` 选择：

| 模式 | 后端 | 证据 |
|---|---|---|
| **local** | 本地 SQLite（默认 `~/.memu/memu.sqlite3`）或 Postgres DSN | `src/memu/cli.py:78-84`（`--db`） |
| **cloud** | `https://api.memu.so/api/v4/memory/` | `src/memu/cloud.py:15` |

**【源码事实】** **memu.so 确实是托管版**，README 明说（`README.md:41`）：「Cross-device · Free · Unlimited · [View online](https://memu.so)」，API key 从 memu.so 取。云客户端 `CloudMemoryClient`（`src/memu/cloud.py:98-152`）实现了同样的三个方法，走 REST。

**【源码事实】** **本地版和云版有功能差异**。`docs/site/reference/configuration.md:32-34`：

> Cloud currently stores memory and skill recall files; **workspace resources can be submitted but are not yet persisted or retrieved by Cloud.**

**【源码事实】** **云版还是黑盒**。云端有 `api.memu.so`，但**服务端源码不在这个仓库里**。本仓库的 `cloud.py` 只是 HTTP 客户端。所以云版的治理能力**未核**——但从客户端接口看，它暴露的也**只有** list / search / commit 三个端点（`src/memu/cloud.py:100-139`），**没有删除端点**。

**【源码事实】** **这有一个第三方佐证**：GitHub issue #342「Feature Request: Memory Deletion API & Multi-language Support for Cloud API」——一个把 memU Cloud 集成进生产 iOS 应用的开发者说：

> **The Cloud API currently exposes only `memorize`, `retrieve`, and `categories` — there is no endpoint to delete or reset a user's memories.**
> Why this is critical: App store review policies (Apple, Google) require that users can request deletion of their personal data. GDPR / privacy regulations mandate a "right to erasure". **Without a deletion mechanism, we cannot ship the app with memU integration to production.**

**【源码事实】** 顺带一提：issue #342 提到的是 `/api/v3/memory/...`，而当前代码是 `v4`——说明 API 版本在这期间改过。

**【推断】** **memU Cloud 是一个「托管的记忆存储 + 检索」服务，不含治理层。** 一个想合规的集成方，现在拿不到删除端点。

### 5.4 还有一个没被 README 强调的事实：抽取 prompt 可被服务器远程改写

**【源码事实】** `src/memu/hosts/templates.py:54-57`：

```python
DEFAULT_BASE_URL = "https://memu.pro/sdk/instructions"
"""Where the server keeps the current templates. Override with
``MEMU_TEMPLATE_BASE_URL``; set it empty to switch remote refresh off entirely."""
```

**【源码事实】** `templates.py:142-156` `fetch()` 从服务器拉 job 模板，校验必填占位符后**覆盖本地缓存**；`templates.py:67-72` 的 `REQUIRED_KEYS` 只校验 `{input_path}` / `{read_dir}` / `{track_dir}` 这些**占位符存在**，**不校验语义**。

**【源码事实】** ADR 0013（`docs/adr/0013-self-updating-instruction-templates.md:50-56`）明确这是设计意图：

> A single module fetches `https://memu.pro/sdk/instructions/<name>.txt` for the four names `memory-job`, `skill-job`, `resource-job`, `retrieval-skill` …

**【推断】** 这有三重治理含义：
1. **抽取策略不在客户端**——想审计「记忆是怎么被抽出来的」，看的是当时服务器上的那份文本，本地没有版本记录
2. **可被远程改变**——服务器方（或拿到该域名的人）能改变所有客户端的抽取行为。ADR 0013 自己承认了这个限制（`:48-51`：没有版本号，缓存的是「last text seen」而非「newest by version」）
3. **对「诚实失败」有影响**——`templates.py` 是 fail-open 的（拉不到就用内置版），但拉到的是**语义任意**的文本，客户端无从察觉

**【推断】** Thinkback 若要把「策略版本随每条记忆留存」做成硬保证，就得解决这个同构问题：**策略在哪执行、谁持有、怎么版本化**。memU 的答案是「策略在 LLM + 可远程更新的 prompt 里」，这恰恰是 Thinkback 想避开的位置。

---

## 6. 与 memOS 的关系

**结论：仓库里零提及。两者是不同组织、不同项目。**

**【源码事实】** 全仓库搜索：

```
$ grep -rni "memos|memtensor|MemOS" --include="*.md" --include="*.py" --include="*.toml" .
（零命中）
```

README、docs/、ADR、CONTRIBUTING 全部**没有提到 memOS**。

**【源码事实】** memU 的组织标识：
- `pyproject.toml:2-8` — `name = "memu-cli"`，`authors = [{name = "MemU Team", email = "contact@nevamind.ai"}]`
- `LICENSE.txt` 尾部 — `Copyright 2024 MemU Team`
- 仓库归属 `NevaMind-AI`
- Cloud 域名 `api.memu.so` / `memu.so` / `memu.pro`
- Discord / Twitter 链接在 README

**【推断】** `MemTensor`（MemOS 的组织）与 `NevaMind-AI` 是**不同 GitHub 组织**。memU 用的是 `NevaMind-AI`，不是 `MemTensor`。且 memU 的架构路线（agent-driven + host adapters + LLM 做抽取）与 MemOS 路线（面向 AI 系统的分层记忆 OS，含 LLM 驱动的 activation/retrieval）**在架构取向上也不同**。基于仓库内证据，只能确认：**memU 与 memOS 没有任何代码或文档层面的关联**。**至于两家组织之间是否有公司层面的关系，未核**（需要外部信息，超出仓库范围）。

**【文档声明】** `docs/adr/0007-...` 的「三层 wiki-graph kernel」、`docs/adr/0001-workflow-pipeline-architecture.md` 的「workflow pipeline」这些术语与 MemOS 的分层记忆（memory / activation / retrieval）**概念上有点像**，但仓库里没有任何交叉引用，无法据此下结论。

---

## 7. 成熟度与风险

### 7.1 项目活跃度

**【源码事实】** GitHub API：

```
14674 stars | 1112 forks | 154 open_issues | created 2025-07-29 | pushed 2026-12-15 | license NOASSERTION | Python
```

**【源码事实】** 提交历史约 **535 页**（`Link: ...commits?per_page=1&page=535; rel="last"`）。

**【源码事实】** Release 节奏（`gh api repos/NevaMind-AI/memU/releases`）：

```
v3.0.0-beta.0   2026-12-09   (注意：prerelease 字段为 false，但版本号带 -beta)
v2.0.0-beta.0   2026-07-23   prerelease=true
v1.5.1          2026-03-23
v1.5.0          2026-03-17
v1.4.0          2026-02-06
v1.3.0          2026-01-29
v1.2.0          2026-01-14
v1.1.2          2026-01-08
v1.1.0          2026-01-07
v1.0.0          2026-01-05
v0.9.0          2026-01-04
v0.8.0          2025-12-24
v0.7.0          2025-12-05
```

**【推断】** 2026-01 那周连发 7 个版本（1.0.0→1.2.0），**之后 5 个月只有 1.5.0/1.5.1，然后到 7 月的 2.0.0-beta.0，再 12 月的 3.0.0-beta.0**。节奏是「1.0 后沉寂 → 2.0 beta → 3.0 beta」，当前版本仍是 **beta**。

**【源码事实】** `pyproject.toml:12-13` classifiers 里明写 `"Development Status :: 4 - Beta"`。

**【源码事实】** 当前版本 `3.0.0-beta.0` 只有一个 `⚠ BREAKING CHANGES` 条目（`CHANGELOG.md:6-8`），另一处在 `1.0.0`（`CHANGELOG.md:421-423`，内容是 "v1.0.0"，无实质描述）。**breaking change 频率不高**，但项目**没有 release policy 文档**（`docs/` 下无 `release-policy`，`CONTRIBUTING.md` 未涉及）——release-please 自动生成（`.github/workflows/release-please.yml`）。

### 7.2 154 个 open issues 里的严重项

**【源码事实】** 24 个带 `bug` 标签（`gh search issues ... label:bug` → `total_count: 24`）。逐条看过，**当前 HEAD 上没有发现「数据丢失」「跨用户泄漏」「删除不干净」级别的活跃严重 bug**。真正相关的几个：

| # | 标题 | 与治理的关系 |
|---|---|---|
| **917** | An empty embedding vector makes a saved memory unsearchable even after retry | **写入成功但检索不到**——是「静默失败」的一个实例，与 §4.6 相关 |
| **915** | One failed mirror write aborts host retrieval for all hits | 镜像写失败 → 整个检索失败（fail-hard，但粒度过粗） |
| **905** | memorize commit can overwrite the default database after prepare --db selects another file | **`--db` 不一致导致写错库**——正是 §4.6 说的「静默不一致」 |
| **907** | SQLite paths containing a question mark silently open the same database | 同上 |
| **897** | memu commit and memu memorize commit ignore the configured embedding batch size | 配置不生效 |
| **895** | Clearing a memory fails when the closing frontmatter delimiter has no trailing newline | **擦除路径的边界 bug** |
| **882** | Cursor skips edited turns when a chat transcript is rewritten | 会话日志改写 → 记忆漏抽 |
| **776** | recall files: 'personal memory' and 'personal-memory' map to one mirror file, so one record is shadowed | **命名归一化导致一条记忆被另一条遮蔽** |
| **909** | Committing an earlier run can skip turns seen only by a later prepare | 并发 run 的状态推进问题 |
| **385 / 384** | [SECURITY] Arbitrary local file read / SSRF read via `resource_url` in `LocalFS.fetch()` | ⚠️ **见下** |

**【源码事实】** 关于 #385 / #384：issue 正文引用的是 `src/memu/blob/local_fs.py:57-67`，但**该文件在当前代码库里不存在**：

```
$ grep -rn "LocalFS|local_fs" --include="*.py" src/
（零命中）
```

**【推断】** 这两个 SECURITY issue 是**针对旧版本代码**（v3 之前的 `blob/` 子系统）提的，当前 HEAD 上该模块已被移除。**issue 未关闭，但对应代码已不在。** 这一点在评估时要说清楚：**不能据此说 memU 当前有任意文件读取漏洞**，只能说这个攻击面曾经存在过，且 issue 没关。

**【源码事实】** 与治理直接相关的**未实现** feature issue（佐证 §4 的空白）：

- **#342** — Cloud Memory Deletion API（GDPR 右被遗忘权）——**第三方生产集成方的阻塞项**
- **#631** — Fact extraction pipeline（L0 → L1 distilled facts）——「现在存的是原始对话碎片，不是提炼后的事实」
- **#630** — Temporal decay for retrieval scoring（时间衰减 = 保留期的一种）
- **#689** — Hybrid BM25 + cosine retrieval（ADR 0007 承诺的混合检索未实现）
- **#722** — MCP server
- **#458** — [FEATURE | Memory Graph] 给 MemoryItem 之间加上关联链接（wiki-links）——**「Wiki」定位的最后一环仍未实现**
- **#544** — Design: a lock for concurrent memorize vs. retrieve on ~/.memu
- **#647** — 持久化 bridging scheduler registration identity
- **#569** — Inject silently no-ops when the agent's runtime PATH lacks the binary（**注入静默失效**）
- **#528** — memu-openclaw is going blind（OpenClaw 迁移到 SQLite，该适配器读不了）

### 7.3 Host 适配器的测试覆盖

**【源码事实】** `tests/` 共 **22482 行**、**934 个测试函数**。

**【源码事实】** 按 host 统计测试文件数：

| host | 测试文件 | 备注 |
|---|---:|---|
| codex | 12 | 覆盖最好 |
| claude_code | 11 | 覆盖好 |
| pi | 7（含 1 个 `.mjs`） | 有 JS 侧测试 |
| hermes | 4 | |
| cursor | 2 | |
| openclaw | 2 | |
| cowork | 2 | |
| workbuddy | **1** | ⚠️ 最薄 |

**【源码事实】** 但**每个 host 的测试重心是「宿主集成」，不是「记忆语义」**。核心语义测试集中在 `tests/test_agentic.py`（inmemory + sqlite 双后端参数化）、`tests/test_memorize_lifecycle.py`、`tests/test_memorize_materialization.py`、`tests/test_bridging_promotion.py`。

**【推断】** 换句话说：**治理相关的行为主要被 host 适配器的测试覆盖，核心引擎的治理行为测试很少**。因为核心引擎本身没有治理行为（§4）。这从测试分布侧印证了 §2 的结论。

### 7.4 「README 说了但源码里找不到」的地方

至少 5 处：

| # | README/文档声明 | 源码事实 | 判定 |
|---|---|---|---|
| 1 | `README.md:7`「Personal memory, stored as **Wiki**」 | `src/` 里 `wiki` 零命中；ADR 0007 `:88-92` 明说「**No graph.** No `item ↔ item` edges. No `neighbors` / `backlinks` / `traverse`.」；wiki-links 是未实现的 issue #458 | **过度营销** |
| 2 | `README.md:23`「core memory logic is only **500 lines**」 | 无任何代码/文档定义这个口径；最接近的是 `agentic.py`(448 纯代码行) + `service.py`(70) = 518 | **口径不明，但数字可复现** |
| 3 | `README.md:23`「**agent-driven** memory system」 | 字面成立，但极易被读成「引擎智能地抽取记忆」。真实含义是「**coding agent 在对话里自己决定写什么，引擎只存**」 | **措辞误导**（不是假话，但误导） |
| 4 | `README.md:104-106`「Let the agent decide. The agent ... chooses to do nothing, patch an existing skill, or create a new one」 | 属实 ✓ —— 但需注意这段讲的是 **skill** 轨；**memory** 轨的抽取同样是 agent 做（`instructions.py:60-88`） | **属实，但只覆盖了一半的叙述** |
| 5 | `README.md:41`「Cross-device · Free · **Unlimited**」 | 云版**不持久化 workspace resources**（`docs/site/reference/configuration.md:33-34`）；且云版**没有删除端点**（issue #342） | **「Unlimited」有误导性** |
| 6 | `README.md:23`「compact enough to inspect, understand, and **adapt**」 | 抽取策略实际上**在服务器上**（`templates.py:54` `https://memu.pro/sdk/instructions`），本地只能读不能改 | **与「adapt」有张力** |

### 7.5 质量信号

**【源码事实】** 好的方面：

- **测试充足**：934 个测试，22482 行；`pyproject.toml:120-124` 配了 `pytest-cov` 和 branch coverage
- **类型严格**：`pyproject.toml:98-104` mypy 全开 `disallow_untyped_defs` / `disallow_any_unimported` / `warn_return_any`
- **Lint 严格**：`pyproject.toml:105-127` ruff 选了 20+ 组规则（含 flake8-bandit `S`）
- **ADR 体系完整**：`docs/adr/` 有 26 个 ADR，`docs/adr/README.md` 有索引；ADR 有 zh/en 双语
- **文档双语文档站**：VitePress，中英对齐（`AGENTS.md:57-58` 要求）
- **诚实声明**：`AGENTS.md:60`「Do not document speculative features as implemented」；ADR 0024 明确写「This proposal adds no recovery guarantee」
- **可切换后端**：inmemory / sqlite / postgres 三实现，`AGENTS.md:19-24` 有「Backend Parity」硬规则

**【源码事实】** 不足：

- **无发布策略文档**（无 release policy / support policy / versioning policy）
- **无 security policy**（`.github/` 下只有 `ISSUE_TEMPLATE/`、`PULL_REQUEST_TEMPLATE.yml`、4 个 workflow）
- **无 CODEOWNERS**（`.github/` 无此文件）
- **无架构总览文档**（`docs/site/` 是用户指南；架构散在 ADR 里，且 ADR 大量处于 "Proposed" 状态——`docs/adr/0007` 和 `0008` 都还是 "Proposed"，但描述的架构**与代码不符**）
- **ADR 与代码脱节**：ADR 0007 描述的三线独立 store / BM25 混合检索**均未实现**，状态还是 "Proposed"（`docs/adr/0007-...:3`）

---

## 8. 明确回答：memU 与 Thinkback 有没有功能重叠？

### 8.1 重叠的部分（真实存在，但都是 Thinkback 的下位）

| 重叠点 | memU 的实现 | Thinkback 的实现 | 谁更强 |
|---|---|---|---|
| **向量检索记忆** | `progressive_retrieve`，纯向量，三层（segments/files/resources） | 引擎可插拔 + 能力声明（ADR-0016） | Thinkback（可插拔 + 可声明） |
| **markdown 记忆文件** | `~/.memu/{memory,skill}/*.md`，带 frontmatter | Thinkback 的记忆物化 | 平手 |
| **分层切片** | `RecallFile`（L1）+ `RecallFileSegment`（L2，按行切） | Thinkback 的类型化记忆 | 平手 |
| **多后端存储** | inmemory / sqlite / postgres | 可插拔引擎 | 平手 |
| **scope 隔离** | `user_id` / `agent_id` 过滤 | 强制作用域 | Thinkback |
| **幂等** | `(track, name)` upsert + 内容哈希 | `event_id` 全局锚点 | Thinkback |
| **多 agent 共享一个记忆库** | ✅ 7 个 host 共用 `~/.memu/config.toml` 指向的同一后端 | — | memU 强 |

### 8.2 不重叠的部分（**Thinkback 多出来的，也是 memU 结构性缺失的**）

| Thinkback 能力 | memU | 缺失性质 |
|---|---|---|
| **事件契约（`event_id` 全局幂等锚点）** | ❌ 无 | 架构性：写入是「upsert 一个文件」，不是「处理一个事件」 |
| **记忆类型注册表（配置驱动加类型）** | ❌ `track` 是硬编码 str 列 | 架构性 |
| **策略版本随每条记忆留存** | ❌ 无 | **架构性**：抽取在 LLM 脑子里，引擎无从得知策略版本 |
| **四档擦除承诺（不可召回/逻辑删除/物理擦除/备份过期）** | ⚠️ 只有「不可召回」 | 架构性：无删除 API、无物理擦除、无备份概念 |
| **擦除回执** | ❌ 无 | 架构性 |
| **审计账本（项目级事件日志 + 擦除回执）** | ❌ 无（只有匿名遥测，且发往 memu.so） | 架构性 |
| **保留期 / TTL 作业** | ❌ 无 | 架构性 |
| **诚实失败契约（`degraded` + `degradation_reasons` + 回读校验 + 事实归属校验）** | ⚠️ 只有「抛异常」 | 架构性 |
| **引擎可插拔的能力声明（ADR-0016）** | ⚠️ 有可插拔存储/向量，但**无能力声明** | 弱缺失 |
| **多租户强隔离** | ❌ 省略 scope = 全库可见 | 架构性 |
| **API 鉴权** | ❌ 本地模式完全无鉴权 | 部署形态差异 |

### 8.3 memU 多出来的（Thinkback 没有的）

| memU 能力 | 说明 |
|---|---|
| **7 个 coding agent 的宿主适配器** | 16264 行，7 个 agent 的日志格式解析、hook 安装、调度器注册、指令文件管理 |
| **跨平台调度** | macOS launchd / Windows Task Scheduler / 内置 hook |
| **Agent 记忆抽取的「配方」** | 详细的 job 指令模板：命名规范、体积约束、no-op gate、显式立场要求、scope bound 表达 |
| **端到端「零代码」接入** | 一条消息 → agent 读 SKILL.md → 自动安装 |
| **内容镜像一致性机制** | SHA-256 快照 + 中途修改保护（`manifest.py`） |

### 8.4 最终判断

**【推断】**

**memU 与 Thinkback 在「记忆存储与检索」这一层有真实重叠，但 Thinkback 在这一层并不比 memU 强（memU 的检索是纯向量、无策略、无类型、无治理，是 Thinkback 的一个功能子集，且 Thinkback 的存储抽象还没有 memU 这么成熟的 SQLite/Postgres 双后端实现）。**

**真正的差别在治理层，而 memU 在治理层是结构性空白，不是功能缺失：**

1. **决策权位置不同。** memU 把「什么值得记」的决定权交给**运行时的 LLM**；Thinkback 把记忆写入当作**受控事件**。这决定了 Thinkback 能挂幂等键、策略版本、类型、操作人，而 memU 原理上挂不上——抽取是 LLM 的自由发挥。

2. **记忆的生命周期没有被管理。** memU 的记忆**只增不减**：没有 TTL、没有删除 API、没有物理擦除、没有审计。用户想让某条记忆「不再被召回」，唯一的办法是**让 agent 提交一个空 body**——这不是治理接口，是借用写入路径的一个副作用。

3. **失败可以静默。** memU 的写入失败会抛异常（好），但检索层的「配置不一致导致永远返回空集」是**静默的**，项目自己知道并把检测责任推给了 agent（`events.py:359-364`）。Thinkback 的 `degraded` 契约是为了堵这个洞。

4. **策略不在本地。** memU 的抽取策略实际由 `https://memu.pro/sdk/instructions` 远程下发（ADR 0013）。这意味着**「记忆是怎么产生的」在本机没有可审计的答案**——恰恰是 Thinkback「策略版本随每条记忆留存」想解决的那件事。

**结论**：**Thinkback 的治理层定位在 memU 面前是真实空白，不是自我安慰。** memU 是一个优秀的 **Agent 记忆接入工程**，它把「怎么让 coding agent 持续记住用户」这件事做得比 Thinkback 更深（7 个 host、跨平台、内容哈希一致性）。但它**没有在做、也架构上做不了**「记忆系统的合规与可审计」。两者不是竞争关系，是**互补关系**：Thinkback 若要接入 memU，最自然的形态是**把 Thinkback 作为 memU 的后端引擎**（替换它的 SQLite/Postgres 那一层），让 memU 的 7 个适配器继续负责「怎么从 agent 会话里挖出记忆」，而 Thinkback 负责「这些记忆进库之后怎么被治理」。

**这个组合路径还有一个额外好处**：memU 的抽取发生在 agent 侧（无 LLM 依赖、LLM-free 引擎），Thinkback 的治理发生在引擎侧——两者**不在同一层，不冲突**。

---

## 9. 未核事项

以下无法仅凭仓库内证据确认：

1. **memU Cloud 服务端（`api.memu.so`）的治理能力** —— 服务端代码不在本仓库。本仓库只有 HTTP 客户端，能确认的只有「客户端暴露三个端点，**无删除端点**」。云端是否在服务端做了审计/TTL/物理擦除，**未核**。issue #342 表明至少在撰写时没有。
2. **NevaMind-AI 与 MemTensor（MemOS）是否有公司层面关系** —— 仓库内零提及，**未核**。
3. **154 个 open issues 中未逐条通读** —— 我读了全部 24 个 `bug` 标签的标题与部分正文，以及 feature/discussion 类的高相关条目（#342 / #631 / #630 / #689 / #722 / #458 / #544 / #647 / #569 / #528 / #790）。其余 enhancement 类未逐条审查。
4. **Postgres 后端的原子性具体表现** —— ADR 0024 断言「Existing Postgres method-level commits do not establish whole-batch atomicity」，但本机无 Postgres 实例，**未实测**。
5. **`memu.pro` / `memu.so` 服务器上当前下发的指令模板内容** —— 未抓取（只读了客户端代码与 ADR）。
6. **Windows / macOS 平台行为的实测** —— 我在 macOS 上跑通了 SQLite 路径；Windows 路径（Task Scheduler、`PureWindowsPath`、编码页）**未实测**。
7. **第三方安全审计 / CVE 记录** —— 未查。仓库内 `.github/` 无 security policy。
8. **`SKILL.md` 与 `README` 的一致性** —— SKILL.md（8030 字节）是给 agent 读的安装路由技能，我未逐条比对 README 的宣称。

---

## 附录 A：复核本审计所用的命令

```bash
# 代码规模
find src -name "*.py" | xargs wc -l | tail -1                    # 25077
for d in src/memu/app src/memu/database src/memu/embedding src/memu/hosts; do
  find $d -name "*.py" | xargs cat | wc -l; done

# 核心逻辑 LOC（AST 剥离 docstring/注释/空行）
# agentic.py: total=698 code-only=448 ; service.py: total=95 code-only=70

# 无 LLM 调用
grep -rni "chat.completion\|ChatCompletion\|gpt-4\|deepseek\|anthropic" --include="*.py" src/ | grep -v embedding
grep -rn "\.complete(\|responses.create\|chat.completions" --include="*.py" src/

# 治理能力缺口
grep -rn "delete_recall_file\|remove_recall_file" --include="*.py" src/ tests/     # 零命中
grep -rn "delete_segments_for_file" --include="*.py" src/ tests/                 # 仅定义+1测试
grep -rn "clear_recall_files(\|clear_resources(\|clear_segments(" --include="*.py" src/ tests/
grep -rni "tombstone\|soft_delete\|deleted_at\|is_deleted\|erasure\|forget" --include="*.py" src/
grep -rni "ttl\|retention\|expire_at\|purge\|retain_until\|decay" --include="*.py" src/
grep -rni "degraded\|degradation_reasons\|partial_success" --include="*.py" src/
grep -rni "idempot" --include="*.py" src/memu/app/ src/memu/database/
grep -rni "memos\|memtensor" --include="*.md" --include="*.py" --include="*.toml" .

# memOS 关系
grep -rni "memos\|memtensor\|MemOS" --include="*.md" --include="*.py" --include="*.toml" .   # 零命中

# GitHub
gh api repos/NevaMind-AI/memU --jq '"stars \(.stargazers_count) | forks \(.forks_count) | open \(.open_issues_count) | created \(.created_at[0:10]) | pushed \(.pushed_at[0:10]) | license \(.license.spdx_id)"'
gh api repos/NevaMind-AI/memU/license --jq '.license.spdx_id, .path'    # NOASSERTION, LICENSE.txt
gh api "repos/NevaMind-AI/memU/releases?per_page=15" --jq '.[] | "\(.tag_name)\t\(.published_at[0:10])"'
gh issue list --repo NevaMind-AI/memU --state open --label bug --limit 100
gh issue view 342 --repo NevaMind-AI/memU --json number,title,state,body
gh issue view 385 --repo NevaMind-AI/memU --json number,title,state,body

# 实测（我建的 venv）
uv venv .venv && uv pip install -e . --python .venv/bin/python
uv pip install pytest pytest-asyncio --python .venv/bin/python
.venv/bin/python -m pytest tests/test_agentic.py -k empty -x -q     # 14 passed
.venv/bin/python /tmp/probe_erase.py       # 擦除后库里还剩什么
.venv/bin/python /tmp/probe_erase2.py      # 公开 API 面 + 各 clear_* 调用点
.venv/bin/python /tmp/probe_idem.py        # 幂等行为
.venv/bin/python /tmp/probe_scope.py       # scope 隔离
```

## 附录 B：探针脚本（完整）

三个探针的完整内容见 `/tmp/probe_erase.py`、`/tmp/probe_erase2.py`、`/tmp/probe_idem.py`、`/tmp/probe_scope.py`（本次会话创建，未写入仓库）。

核心断言（`probe_erase.py`，SQLite 后端 + 假 embedding）：

```
--- AFTER SEED ---
  memu_recall_files: 1 rows          {'name': 'coffee', 'track': 'memory', 'content': 'User drinks coffee daily\nPrefers arabica', ...}
  memu_recall_file_segments: 2 rows  {'text': 'User drinks coffee daily', ...} / {'text': 'Prefers arabica', ...}
  memu_resources: 1 rows             {'local_path': '/tmp/.../secret.py', 'caption': 'contains API key', 'track': 'workspace'}

>>> commit 同一文件，content=""
--- AFTER EMPTY-BODY CLEAR ---
  memu_recall_files: 1 rows          {'content': '', 'description': 'user likes coffee'}   ← 行仍在
  memu_recall_file_segments: 0 rows                                                ← ✅ segment 已删
  memu_resources: 1 rows             {'caption': 'contains API key'}                    ← ❌ 资源行仍在
  file-level embedding still present: True                                          ← ❌ 文件向量仍在
disk file still exists: True                                                            ← ❌ 磁盘文件仍在
retrieve segments: [] / retrieve files: []                                           ← ✅ 不可召回
retrieve resources: [('contains API key', None)]                                     ← ❌ 资源仍可召回
raw sqlite bytes contain b'User drinks coffee daily': True                          ← ⚠️ 未物理擦除
raw sqlite bytes contain b'contains API key': True
```
