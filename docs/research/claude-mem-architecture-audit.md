# claude-mem 架构审计（对比 Thinkback）

- **审计对象**：`thedotmack/claude-mem`，审计时 commit `75e3993`（v17.9.0，2026-12-14）
- **源码位置**：`/tmp/research/claude-mem`（shallow clone，`git log` 只有 1 条提交，故提交历史未核）
- **审计日期**：见文件名对应会话
- **方法**：源码阅读 + `grep` + 本地 SQLite 字节级实验 + GitHub API 交叉验证

## 0. 元数据核实（GitHub API，2026-12-15 实测）

| 项 | 值 | 核验命令 |
|---|---|---|
| stars | **122,959** | `gh api repos/thedotmack/claude-mem --jq '.stargazers_count'` |
| forks | 10,767 | 同上 `.forks_count` |
| open issues | 96 | 同上 `.open_issues_count` |
| created | 2025-08-31 | 同上 `.created_at` |
| pushed | 2026-12-15 | 同上 `.pushed_at`（**前一日仍有提交，活跃**） |
| license（API 字段） | Apache-2.0 | 同上 `.license.spdx_id` |
| **license（读 LICENSE 文件本体）** | Apache-2.0 | `gh api repos/thedotmack/claude-mem/contents/LICENSE --jq .content \| base64 -d` → 文件头为 "Apache License / Version 2.0, January 2004" |

**许可证核查结论**：
- 仓库根 `LICENSE`（11,358 字节）是标准 Apache-2.0 全文，`LICENSE:1-4`。
- `NOTICE:1-5` 声明 "Claude-Mem / Copyright 2026 Alex Newman"，版权主体是真实自然人，非占位符。
- 目录级例外扫描：`find . -iname "LICENSE*"` 只命中 `./LICENSE`、`./dsh/LICENSE`、`./integrations/eve/template/LICENSE` 三处。`dsh/LICENSE` 与根 LICENSE 头部逐字节相同（`diff <(head -20 dsh/LICENSE) <(head -20 LICENSE)` 无差异）——**无 per-directory 换协议**（无 `packages/ee/`、`enterprise/`、`web/website/` 类例外）。
- **但存在"能力/领域"层面的保留**（不是许可证条款，是发布策略），见 `docs/ip-boundary.md:22-42`：明确把 *DLP/policy engine*、*Enterprise RBAC*、*SSO/SAML/SCIM*、*Enterprise audit log UI*、*Admin dashboard*、*Team/org memory sync* 列为 "Reserved commercial/private areas"，不在 Apache-2.0 实现内。
- `docs/license.md:24-27` 呼应同一策略。
- **未核**：`claude-mem-cloud/`（Cursor 的 MCP 插件壳）、`services/sync-hub/`、`services/sync-api/` 的实际托管代码与商业条款不在本仓库 Apache-2.0 覆盖范围内，不能当作开源能力评估。

---

## 1. 记忆内核形态：是「记录」不是「文件」

### 1.1 两套并行的存储后端

**（a）本地 SQLite（默认运行时，个人单机）**——`src/services/sqlite/SessionStore.ts`（6,121 行）是真正实现。`observations` 表最终形态见 `src/services/sqlite/SessionStore.ts:1872-1889`（v9 重建）与 `:2134-2152`（v21 重建）：

```
observations(
  id INTEGER PK AUTOINCREMENT,
  memory_session_id TEXT NOT NULL,   -- 关联 sdk_sessions
  project TEXT NOT NULL,             -- 唯一的"作用域"维度
  text TEXT,                         -- 可空（v9 起）
  type TEXT NOT NULL,                -- 自由文本，无 CHECK 约束
  title TEXT, subtitle TEXT, facts TEXT, narrative TEXT, concepts TEXT,
  files_read TEXT, files_modified TEXT,
  prompt_number INTEGER,
  discovery_tokens INTEGER DEFAULT 0,
  created_at TEXT NOT NULL, created_at_epoch INTEGER NOT NULL,
  FOREIGN KEY(memory_session_id) REFERENCES sdk_sessions(memory_session_id) ON DELETE CASCADE ON UPDATE CASCADE
)
```

后续迁移再加的列：`content_hash`（`:2260`）、`generated_by_model`（`:2320`）、`relevance_count`（`:2323`）、`reinforcement_dates`/`last_reinforced`（`:2692`/`:2695`）、`merged_into_project`（`:2758`）、`agent_type`/`agent_id`（`:3022`/`:3025`）、`metadata`（`:3165`）、`occurrence_count`（`:656`）、`title_norm_key`（`:662`）、`branch`/`commit_sha`（`SessionStore.ts:4951` 的 INSERT 列清单可见）。

**（b）Server Beta / Postgres（可部署多租户运行时）**——`src/storage/postgres/schema.ts:398-412`：

```
observations(id, project_id, team_id, server_session_id, kind, content,
             content_search TSVECTOR GENERATED, generation_key, metadata JSONB,
             embedding JSONB, created_by_job_id, created_at, updated_at)
```

**形态判定**：是**记录（record）**，不是文件。事实：一条记忆 = 一行；行有结构化列；证据侧另立 `observation_sources` / `memory_sources` 关联表（`src/storage/postgres/schema.ts:414-427`、`src/storage/sqlite/schema.ts:117-131`）。

### 1.2 一条记忆有哪些字段——逐项对 Thinkback

| Thinkback 概念 | claude-mem 是否有 | 证据 | 判定 |
|---|---|---|---|
| `source_refs`（来源引用） | **有，但形态不同** | `observation_sources` 表（pg `schema.ts:415-428`）；SQLite 侧 `memory_sources`（`src/storage/sqlite/schema.ts:117-131`，含 `source_type` CHECK: observation/session_summary/user_prompt/manual/import）；本地 `observation_files`（`SessionStore.ts:524`）。**但**观察内容与来源是两张表，不是一条记忆上的字段数组 | 有 |
| **策略版本**（哪版抽取规则产生） | **无** | 全仓 `grep -rni "policy_version\|policyVersion\|extractor_version\|extractorVersion\|prompt_version"` → **0 命中**。`observations` 表无此列。`ModeConfig.version` 存在（`src/services/domain/types.ts:60`）但**不随记忆落库**（`grep "mode_id\|modeId" src/services/sqlite/SessionStore.ts` → 0 命中）。只有 `generated_by_model`（记模型，不记规则版本） | **无** |
| **数据分类**（四档 + 服务端判定） | **部分**：`type` 列是自由文本，模式里可配 `security_alert`/`security_note`/`sensitive`（`plugin/modes/code.json` observation_types；`src/ui/memory-search-contract.ts:3`），但**只是标签，不构成分类判定权**。`docs/ip-boundary.md:38` 明确把 "DLP/policy engine" 列为保留区 | **部分（仅标签）** |
| **状态机**（记忆生命周期） | **无**：`observations` 无 status/state 列。相邻的状态机在别处——`server_sessions.status` CHECK(active/completed/failed)（`src/storage/sqlite/schema.ts:66`）、`observation_generation_jobs.status` CHECK(queued/processing/completed/failed/cancelled)（pg `schema.ts:372`）、`pending_messages.status`（`SessionStore.ts:2026`）。这些是**作业/会话**状态，不是**记忆**状态 | **无** |
| **墓碑 / 软删 / deleted_at** | **有（同步语义，非生命周期语义）**：`tombstone` 全仓 60 处命中。`src/services/sync/CanonicalContent.ts:181-183`："a tombstone payload must be null" / "a tombstone requires deleted_at"。但这些 tombstone 是**同步协议里的删除标记**（让副本知道这行被删），不是"记忆被抑制但仍留存"的状态。**没有** `SUPPRESSED` 状态（全仓 `grep "SUPPRESSED"` → 0 命中） | 有（同步用） |

### 1.3 「抑制 → 物理删除」两段式（Thinkback ADR-0006）

**无此机制。** 证据：
- 记忆行没有"被抑制"的状态位；`observations` 无 status 列（见上表）。
- 删除只有一条路径：`DataRoutes.ts:518-528` 的 `deleteSyncedContent()` → `commitRowDelete()`（`:558-570`）直接 `DELETE FROM ${table} WHERE id = ?`，或走 Cloud Sync 的 `queueDelete()` 排一个 tombstone。
- 唯一接近"两段"的是**同步**的两段：`assertRowDeletable()`（`DataRoutes.ts:531-553`）先做安全检查（拒绝在副本可能失联时删），`commitRowDelete()` 再提交。
- 有一处"近似抑制"的机制叫 `AUTO_SUPPRESS_DISMISSED_SIMILARITY`（`src/services/work-view/my-rules.mjs:17`），但那是 **My Rules 建议去重**（避免重复建议一条已被 dismiss 的规则），与记忆抑制无关。

---

## 2. 谁做记忆抽取：**服务端调 LLM**（不是 host 侧 hook 自己写）

**判定：claude-mem 是「引擎 + 宿主适配器」，抽取发生在 claude-mem 自己的进程里，用 LLM。**

证据链：

1. **Hook 只做转发，不做抽取。** `src/cli/hook-command.ts:1-9` 的文件头注释："The agent's adapter (src/cli/adapters/) turns its event payload into one shared shape, the event's handler (src/cli/handlers/) talks to the worker"——hook 把工具调用交给 worker。
2. **适配器层很薄。** `src/cli/adapters/` 全部 19 个文件共 1,812 行，最大 `antigravity-cli.ts` 321 行。适配器只做 payload 形状翻译。
3. **抽取 prompt 在 claude-mem 自己手里。** `src/sdk/prompts.ts:438-509` 的 `buildObservationPrompt()` / `renderObservationPrompt()`，要求模型返回 `<observation>` XML 块，含 `<type>/<title>/<subtitle>/<facts>/<narrative>/<concepts>/<files_read>/<files_modified>`（`prompts.ts:512-513`）。
4. **Worker 发起 provider 调用。** `src/services/worker/ClaudeProvider.ts:37` `import { query } from '@anthropic-ai/claude-agent-sdk'`；`:6` 引入 `buildInitPrompt, buildObservationPrompt, buildSummaryPrompt...`；`:1958` 行文件。另有 `OpenAICompatProvider.ts`(2,271 行)、`OpenRouterProvider.ts`(1,557 行)、`GeminiProvider.ts`。
5. **Server Beta 也调 LLM**（HTTP 直连 provider）：`src/server/generation/providers/ClaudeObservationProvider.ts:17` `api.anthropic.com`；`OpenAICompatObservationProvider.ts`、`OpenRouterObservationProvider.ts:25-26` `<baseUrl>/chat/completions`。
6. **响应解析在 claude-mem 侧**：`src/services/worker/agents/ResponseProcessor.ts`（1,757 行）负责分类输出、存库、确认批次。

**与 memU 的对比**：memU 的著名不变量是 "no LLM call in service"（服务层不做模型调用，抽取交给宿主/协议侧）。**claude-mem 不满足这条不变量**——它的服务层（worker 与 server）都直接调 LLM。所以 claude-mem **不是** memU 同类；它更像 mem0 的形态（有真正的抽取管线），但治理层远薄于 Thinkback。

**关键区分**：Thinkback 定位是「治理控制平面」，即假定引擎/抽取由别家做，自己管策略与擦除承诺。claude-mem 是**自己既是引擎又是宿主适配器**，所以它天然有"抽取规则"这个东西（mode JSON + prompt 模板），但**没有把它治理起来**（不记版本、不做回放、不做策略绑定）。

---

## 3. 治理能力逐项盘点

### 3.1 幂等键 / 写入去重 — **有（三种机制）**

| 机制 | 位置 | 说明 |
|---|---|---|
| 内容哈希唯一索引 | `src/services/sqlite/SessionStore.ts:4948-4953`：`INSERT ... ON CONFLICT(memory_session_id, content_hash) DO NOTHING RETURNING id`，唯一索引 `ux_observations_session_hash`（`:3154-3156`） | 同会话同内容不重复入库。哈希由 `computeObservationContentHash()`（`src/services/sqlite/observations/store.ts:16-28`）计算 |
| 事件幂等键（Server） | `src/storage/postgres/schema.ts:351,358`：`agent_events.idempotency_key TEXT NOT NULL, UNIQUE (idempotency_key)`；`:373` `observation_generation_jobs.idempotency_key TEXT NOT NULL UNIQUE`；`:465-466` `server_sessions` 上的部分唯一索引 | **这正是 Thinkback ADR-0008 的 event_id 锚点的等价物**，且是强约束（DB 级 UNIQUE） |
| 来源指纹重放去重 | `src/services/memory/save-memory.ts:81-92`：`sourceFingerprint` 在 `(project, platform_source)` 作用域内查重，命中返回 `{ duplicate: true }` 而非写入 | 显式保存（MCP `save_memory`）的重放保护 |
| 近重复合并（Tier-0/1/2） | `src/services/dedup/`（5 文件 230 行）+ `src/services/sqlite/dedup-store.ts`（449 行）：标题归一化精确匹配、TF-IDF 余弦、IDF 否决 | `src/services/dedup/normalize.ts:26-59` 的 `exactTitleMatch()` 甚至做了标识符级区分（C/C++/C#、路径、版本号），防误合并 |

**判定：有，且质量高。** 注意 `src/services/dedup/` 是**内容近重复检测**，不是 Thinkback 意义上的"事件幂等锚点"；事件幂等锚点在 Postgres schema 层（`agent_events.idempotency_key`）。

### 3.2 删除一条记忆 — **有，但本地与 Server 能力不对等**

**本地 Worker（`/api/*`）**：
- `src/services/worker/http/routes/DataRoutes.ts:262-264`：`DELETE /api/observation/:id`、`/api/summary/:id`、`/api/prompt/:id`
- `:270`：`DELETE /api/sessions/:platformSource/:contentSessionId`（整会话）
- 实现 `deleteSyncedContent()`（`:570-608`）→ `commitRowDelete()`（`:558-570`）→ `DELETE FROM ${table} WHERE id = ? AND origin_device_id IS NULL`
- **无 tombstone 列、无 `deleted_at` 列、无软删**——本地是硬删 + 同步 tombstone（`CloudSync.ts:1329` "Queue and apply a local content deletion atomically. The tombstone stays..."）

**Server Beta（`/v1/*`，多租户）**：
- `src/server/routes/v1/ServerV1PostgresRoutes.ts:1393` `DELETE /v1/memories/:id` → `deleteObservationForScope()`（`:1661-1674`）→ `PostgresDataDeletionRepository.deleteObservation()`（`src/storage/postgres/data-deletion.ts:22-28`）
- `:1415` `DELETE /v1/projects/:projectId/memory` → `purgeProjectMemory()`（`data-deletion.ts:37-56`），**一个事务里删 observations / agent_events / server_sessions / observation_generation_jobs 四张表**，保留项目壳
- **审计**：`:1404` `auditWrite(req, 'observation.deleted', ...)`、`:1433` `auditWrite(req, 'project.memory_purged', ..., {...counts})`

**删完之后各处的处理（逐项核）**：

| 数据 | 删除后 | 证据 |
|---|---|---|
| 正文行 | 硬删 | `data-deletion.ts:24` `DELETE FROM observations WHERE id=$1 AND project_id=$2 AND team_id=$3` |
| 来源链接 | **级联删** | pg `schema.ts:417` `observation_id TEXT NOT NULL REFERENCES observations(id) ON DELETE CASCADE` |
| 向量 | **级联删** | pg `schema.ts:564-568`（`observation_embeddings` 的 `observation_id ... ON DELETE CASCADE`）。本地 FTS5 是 external-content（`src/services/sqlite/SessionSearch.ts:355` `content='observations'`），索引存 token 不存原文 |
| 媒体附件 | **有专门的清理作业**：本地 `src/services/sqlite/media.ts:52-55`（删除 observation 时入 `media_cleanup_jobs`）+ `:148` `DELETE FROM observation_media_links WHERE observation_id=OLD.id`；`src/services/media/store.ts:327` 消费作业 | 做得相当细，还考虑云端副本（`media.ts:40-43` `media_cloud_deletions`） |
| FTS 索引 | 触发器同步（`src/storage/sqlite/schema.ts:300-330` 的 `trg_memory_items_fts_delete` 等；本地 `OBSERVATIONS_FTS_TRIGGERS_SQL`） | — |
| 工具调用原始证据 | `tool_uses` 表有独立保留期：`src/services/sqlite/tool-uses.ts:576` `purgeLinkedToolUses()`，`CLAUDE_MEM_TOOL_USES_RETENTION_DAYS` 默认 `0`（= 永久，`src/shared/SettingsDefaultsManager.ts:989`） | 见 3.4 |
| **审计日志** | **保留**（`audit_log` 行只写不删；`src/storage/sqlite/schema.ts:141-155` 无级联到 observations） | 正确 |
| **本地备份快照** | **不删** | 见 3.3 |

**缺失**：
- **无按条件批量删除的 CLI**（`claude-mem forget --topic/--before/--project`，issue #269 于 2025-12-13 关闭，但当前 `src/npx-cli/commands/` 里没有 `forget.ts`，命令列表只有 backup/chroma-cleanup/codex/connection/devin-*/doctor/grok-bot-status/hermes/ide-detection/imessage*/import-memory/install/prune/restore/runtime/server*/sync-setup/teambrain/telemetry/uninstall）。→ **「有 delete API，但无治理级的批量/条件擦除入口」**。
- 本地删除**没有审计账本**（audit_log 只在 Server 侧写）。本地删除只广播 SSE `item_deleted`（`DataRoutes.ts:602`）。

### 3.3 物理擦除 — **不成立**（三层证据）

**（a）SQLite 原始字节会残留原文。** 本地实测（Python + sqlite3，等价语义）：
- 建表写入 `SUPERSECRETVALUE_ABC123` → DELETE → **VACUUM** → 原始字节中**不再包含**该字符串。
- 建表写入同一串 → DELETE → **不 VACUUM**（仅 checkpoint）→ 原始字节**仍然包含**该字符串（freelist 页未回收）。

**claude-mem 删除路径不做 VACUUM。** 证据：
- `grep -rn "VACUUM" src/services/sqlite/ src/services/worker/ src/services/sync/` → 只有 3 处命中，全是注释或建议：
  - `src/services/sqlite/tool-uses.ts:572`："is the job of VACUUM / auto_vacuum, not of this purge."
  - `src/services/sync/outbox-purge.ts:24`：`hint: count > 100_000 ? 'Run VACUUM while claude-mem is idle to return the disk space' : undefined` —— 提示**用户手工**跑
- `PRAGMA auto_vacuum = INCREMENTAL` 在建库时设置（`src/services/sqlite/connection.ts:139`），但 `grep -rn "incremental_vacuum" src/` → **0 命中**，即从未触发回收。
- WAL 模式下已删除内容还在 `-wal` 文件里（实测）。

**（b）备份快照保留旧原文，且删除不联动清理。**
- `src/services/backup/BackupManager.ts:59-66`："every snapshot is a full **VACUUM INTO copy** of the database"——快照是全库物理拷贝，含当时所有原文。
- 默认 `CLAUDE_MEM_BACKUP_INTERVAL_HOURS: '24'`、`CLAUDE_MEM_BACKUP_RETAIN_COUNT: '7'`（`src/shared/SettingsDefaultsManager.ts:904-905`）→ **默认保留 7 份日快照**。
- 删除记忆时**没有任何代码去动 backups 目录**：`grep -rn "paths.backups\|backupsDir" src/services/` 命中全在 `BackupRoutes.ts`（列出/恢复）与 `worker-service.ts:1347`（恢复），删除路径 `DataRoutes.ts` 里 `grep backup` 只命中一条关于 tool I/O 的注释（`:791`）。
- **后果**：Thinkback ADR-0001 的第四档「备份过期」在 claude-mem 里**完全缺位**——用户删掉一条记忆后，7 份日快照里它的原文还在。

**（c）Postgres 侧没有物理擦除语义。**
- `data-deletion.ts` 只发 `DELETE FROM ...`；Postgres 的 DELETE 只标记 tuple dead，**原文仍在 heap 页里直到 VACUUM FULL**。全仓 `grep -rn "VACUUM" src/` 无 Postgres 侧的 `VACUUM FULL`（`src/storage/postgres/` 下 0 命中）。

**判定：物理擦除 = 无。** claude-mem 提供的是**逻辑删除**（DELETE 语句 + SQL 级隔离），不是物理擦除。这与 Thinkback 的四档承诺差整整两档。

### 3.4 保留期 / TTL / 遗忘衰减 — **只有局部，没有记忆级保留期**

**有的**：
- **日志文件保留**：`CLAUDE_MEM_LOG_RETENTION_DAYS` 默认 30（`SettingsDefaultsManager.ts:990`），`src/services/worker/log-retention.ts:26-52` `pruneOldLogs()`。
- **工具调用保留**：`CLAUDE_MEM_TOOL_USES_RETENTION_DAYS` 默认 **0 = 永久**（`SettingsDefaultsManager.ts:989`），`src/services/sqlite/tool-uses.ts:576` `purgeLinkedToolUses()`。注意注释（`:566-570`）：只删"链接到**仍存在**的 observation"的行。
- **备份按份数保留**（7 份）。
- **ACT-R 强化衰减（排序用，不是遗忘）**：`src/services/reinforcement/strength.ts:16-18` `ACT_R_DECAY = 0.5`，`src/services/reinforcement/rank.ts:53-68` `blendedScore()` = `ln(1 + age^-d + ALPHA * Σ age_reinforcement^-d)`。**关键**：`rank.ts:40` "ALPHA comes from CLAUDE_MEM_REINFORCE_ALPHA (settings.json, default 0). With ALPHA = 0 ranking is off"——**默认关闭**，且**只影响召回排序，从不删除任何记忆**。
- **会话总结有状态机**（active/completed/failed），但那是会话不是记忆。

**没有的**：
- **记忆（observations / session_summaries）的保留期**。`grep -rn "DELETE FROM observations" src/` 只有 3 处：
  - `src/storage/postgres/data-deletion.ts:24`（单条，API 触发）
  - `src/server/routes/v1/ServerV1PostgresRoutes.ts:1669`（单条，API 触发）
  - `src/services/sqlite/SessionStore.ts:3139`（**迁移去重**：`dedupeObservationsByContentHash()`，删重复行，不是按时间清理）
- **没有 `*_RETENTION_DAYS` 之类的记忆级设置**（`grep "RETENTION_DAYS"` 只命中 tool_uses 与 log 两项）。
- **背景证据**：issue #2793（已关闭）标题即 "Database grows unbounded: prompt_text stored verbatim (×2), no retention, no VACUUM"，正文实测 136 GB 数据库 + 122 GB observer transcripts，"**No retention/pruning** of `user_prompts`, `sdk_sessions`, or **`observations`**"。修复只覆盖了 prompt 截断（`src/services/sqlite/prompt-storage.ts:5` `MAX_STORED_PROMPT_CHARS = 4000`）+ `auto_vacuum=INCREMENTAL`，**observations 的无界增长未解决**。
- **三段保留期（Thinkback ADR-0010）**：无对应物。

### 3.5 审计日志 — **Server 侧是真审计，本地侧没有**

**Server Beta（Postgres）有真正的操作审计**：
- 表结构 `src/storage/postgres/schema.ts:309-321`：`audit_log(id, team_id, project_id, actor_id, api_key_id, action, resource_type, resource_id, details JSONB, created_at)`。
- 写入路径 `src/server/routes/v1/ServerV1PostgresRoutes.ts:1700-1730` `auditWrite()`：**记 actor（`resolveActorId()` 从 api_keys.actor_id 取，`:1447-1460`）、api_key_id、action、resource_type、resource_id、details（含 requestId）**。
- 记录的操作类型（`src/server/generation/processGeneratedResponse.ts:438,497`、`ProviderObservationGenerator.ts:285,548,579`）：`observation.created`、`generation_job.completed`、`generation_job.processing`、`generation_job.scope_violation`、`generation_job.revoked_key`、`observation.deleted`（`:1405`）、`project.memory_purged`（`:1436`，details 里带**每表删除条数** `{...counts}`）。
- SQLite Server 侧也有同构表：`src/storage/sqlite/schema.ts:141-155`（`actor_type CHECK(user/api_key/system)`、`action`、`target_type`、`target_id`、`metadata`）。
- 可查：`src/server/routes/v1/ServerV1Routes.ts:305` `GET /v1/audit`。

**本地 Worker 侧**：`audit_log` 表存在于 schema（`src/storage/sqlite/schema.ts:139`）但**只被 api-key 服务与 server-bootstrap 写**（`src/server/auth/sqlite-api-key-service.ts:114,214`、`src/services/hooks/server-bootstrap.ts:94`）。本地删除记忆（`DataRoutes.ts:518`）**不写任何审计行**，只有 SSE 广播。

**判定**：
- "审计日志"在 claude-mem 里**是操作审计，不是 memory 内容日志**——这点与 Thinkback 一致。
- 但**本地（默认单机运行时）没有审计账本**，没有"项目级审计账本"的等价物。
- `docs/ip-boundary.md:39` 把 "Enterprise audit log UI" 列为保留区——即审计**存在**，但 UI/治理层在商业区。

### 3.6 隔离 / 租户 / 鉴权 — **Server 侧真隔离，本地侧无用户隔离**

**Server Beta（Postgres）**：
- 租户模型：`teams`（`:262`）/ `projects(team_id)`（`:270`）/ `team_members(role CHECK owner/admin/member/viewer)`（`:280`）/ `api_keys(team_id, project_id, scopes)`（`:290`）——均在 `src/storage/postgres/schema.ts`。
- **每行都带 (team_id, project_id)**，且有复合 FK 强制：`schema.ts:412` `FOREIGN KEY (project_id, team_id) REFERENCES projects(id, team_id)`；`:320` 附近的 `CHECK (project_id IS NULL OR team_id IS NOT NULL)`。
- 触发器强制跨租户不可串：`src/storage/sqlite/schema.ts` 的 `trg_memory_items_session_project_insert/update` 等（pg 侧同样在 `schema.ts:344-362` 的复合 FK）。
- API key 认证：`src/server/middleware/postgres-auth.ts`，**每个请求重新按 hash 查库**（`docs/server.md:118-119`："Revocation is enforced on every request ... There is no in-memory cache to poison."），key 存 scrypt salted hash + `key_prefix` 前缀（`src/server/auth/api-key-hash.ts`）。
- **Scope 机制**：`memories:read` / `memories:write`（`docs/server.md:106-108`、`docs/public/hosted-server.mdx`），`hasRequiredScopes()`（`postgres-auth.ts:326`）逐请求检查。
- **删除按 team 收敛**：`deleteObservationForScope()`（`ServerV1PostgresRoutes.ts:1661-1674`）；项目 purge 先校验项目属该 team，否则 404 而不是"假成功"（`:1425-1431` 的注释与 `:1431-1434` 的 404）。
- 速率限制 / 配额 / 用量计量：`src/storage/postgres/schema.ts:536-555` 的 `usage_events`、`rate_limit_counters`；`src/storage/postgres/rate-limit.ts`、`usage.ts`。

**本地 Worker（默认运行时）**：
- **无用户维度**。`observations` 表只有 `project` 一个作用域列（`SessionStore.ts:1876`），`grep "user_id\|userId" src/services/sqlite/SessionStore.ts` → **0 命中**。
- **无内建鉴权**：默认信任 loopback。`src/shared/local-api-token.ts:2-8` 注释直说："The worker API and the MCP HTTP transport trust any process that can reach loopback. On a host with several OS users that is every user."——需要用户在 `settings.json` 里设 `CLAUDE_MEM_LOCAL_API_TOKEN` 才开启检查，**默认关闭**。
- 绑定保护：`src/services/worker/worker-bind-host.ts:48-60`——非 loopback 且无 token 时降级绑回 loopback（"such an install binds to loopback instead and says why"）。
- **本地 Worker 有 API key 吗？** 没有。`api_keys` 表在 Server 侧；本地只有那个可选的单一 local API token（一个共享 secret，不是 per-tenant key）。

**判定**：**本地默认部署 = 单用户单租户，无鉴权**；Server Beta = 真多租户 + API key + scope + 复合 FK + 触发器隔离。这一项 claude-mem 的 Server 侧**强于** Thinkback 当前描述（Thinkback 的隔离是"自托管控制平面"，但 claude-mem 这套 `(team_id, project_id)` 复合 FK + 触发器的工程实现是成熟范式，可借鉴）。

### 3.7 诚实失败 — **部分，且不是 Thinkback 那种契约**

**有的（工程上很扎实）**：
- **observer 健康账本**：`src/shared/observer-health.ts:1-13`——"so 'observations are not flowing' is never silent (the 2026-08-09 provider-quota outage ran 17 hours unnoticed)"。文件化、跨重启存活、带 `consecutiveFailures` / `failingSinceAt` / `lastErrorMessage`。
- **失败时下游会被警告**：`src/services/context/ContextBuilder.ts:315-329` `appendObserverHealthWarning()` 把健康告警前置到下一次会话的上下文里。
- **依赖降级**：`src/shared/dependency-health.ts:96,185` `degraded: boolean` + `statuses[]`。
- **"存储是最后一步"**：`src/services/worker/agents/ResponseProcessor.ts:1284-1287`——"Storage is the irreversible step: confirm the batch at once, before the telemetry and integration side effects below, so an exception in any of them cannot replay an already-stored batch as duplicate observations."
- **失败不静默丢弃**：`:1084`、`:1115` 用 `confirmWithoutStorage()` 记录"已确认但未存储"的结果，而不是假装成功。
- **hook fail-open**：`src/cli/hook-command.ts:3-7`——"A hook must never stall or break the agent's session, so every failure path exits gracefully."

**没有的（Thinkback 的 degraded 契约）**：
- **没有 `degraded` + `degradation_reasons` 的返回体契约**。全仓 `grep -rn "degraded\|degradation_reasons\|degradationReasons"` 命中 15 处，**全部是 worker/依赖健康状态**，没有一处是"某次记忆写入返回 degraded 并列出原因"。
- **没有写入后回读校验**。`grep -rn "readBack\|readback\|verifyWrite"` → 0 命中（命中的都是 API key 的 `verification`、codesign 的 `verification`，无关）。
- **没有事实归属校验**（谁说的、来源是谁、有没有编造）。
- **写入失败会不会报成功？** 会。`src/services/memory/save-memory.ts:99` 附近 `persistMemory()` 在 `sourceFingerprint` 命中时返回 `{ success: true, duplicate: true }`（这是**正确**的去重语义）；但 `storeObservation()` 之外的地方，`ResponseProcessor` 的 `confirmWithoutStorage()` 路径（`:1084`）确认了批次却没写记忆——外部观察是"会话没产生记忆"，不是"写入失败但报成功"。**在本地 SQLite 单写入路径上，写失败会抛错**（`:96` `throw new Error('Memory text exceeds the 1M-character redaction limit...')`）。所以这一项风险不大，但**没有契约化的降级返回**。

**判定：诚实失败 = 有"运维诚实"（健康账本 + 告警 + 确认时机），无"API 契约诚实"（degraded + reasons + 回读校验）。**

### 3.8 策略版本随记忆留存 — **无**

已在 1.2 说过，这里补一条正面证据：claude-mem 有**模式（mode）版本**的概念，`ModeConfig.version`（`src/services/domain/types.ts:60`），模式文件里有 `"version"` 字段（`plugin/modes/code.json`），`src/services/domain/mode-validation.ts:70` 强制它存在。但：
- **不落库到记忆行**。
- 也不落库到 `agent_events`（pg `schema.ts:344-360` 无该列）。
- 唯一记在记忆上的"来源版本"是 `generated_by_model`（模型名，非规则版本）。

**对照 Thinkback ADR-0009（策略版本随每条记忆留存）：完全缺失。** 这也意味着**无法回答"这条记忆是哪个版本的抽取规则产生的"**，也就无法做"改了抽取规则后，旧记忆是新是旧"的判定或回放。

### 3.9 类型系统 — **配置驱动，加类型不改代码**（这一项 claude-mem 强）

- **模式即注册表**：`ModeConfig.observation_types: ObservationType[]`（`src/services/domain/types.ts:61`），`ObservationType{id,label,description,emoji,work_emoji}`（`:4-10`）。
- **数据驱动**：`plugin/modes/*.json` 里有 `observation_types` 与 `observation_concepts` 数组（实测 `plugin/modes/code.json` 的 `observation_types` 含 bugfix/feature/refactor/change/discovery/decision/security_alert/…）。
- **用户可扩展**：`src/services/domain/ModeManager.ts:44-45`：`overrideModesDir = process.env.CLAUDE_MEM_MODES_DIR`、`userModesDir = join(paths.dataDir(), 'modes')`；`:261-262` 列出目录里的 JSON 作为可选模式；`:102-119` `loadModeFile()` 优先用户目录。
- **校验**：`src/services/domain/mode-validation.ts:57-100` 校验 id 形状（`/^[a-z0-9]+(?:[-_][a-z0-9]+)*$/`）、必填字段、重复 id、prompt 键完整性。
- **加类型不用改代码**：改一个 JSON 即可；`src/services/worker/search/` 的过滤用 `obs_type` 参数（`src/services/worker/SearchManager.ts:286,366` `resolveTypeFilters()`）。
- **落库的 `type` 列是自由文本**（`SessionStore.ts:1503` `type TEXT NOT NULL`，无 CHECK），所以新类型无需迁移。

**判定：类型系统 = 有，且是配置驱动。** 这与 Thinkback ADR-0012/0014（记忆类型注册表，配置驱动加类型）在**形态上高度一致**——这是 claude-mem 与 Thinkback 重叠最实在的一块。

**但差异在**：claude-mem 的类型是**描述性的**（label/emoji/description + 抽取指引），没有 Thinkback 那种"类型决定保留期/擦除策略/分类"的可执行绑定。**类型 → 策略的绑定链不存在。**

### 3.10 数据分类与敏感信息过滤 — **有两个机制，但都不是"服务端统一判定"**

**机制 A：`<private>` 标签（用户显式标记）— 这个做得好**
- 标签白名单：`src/utils/tag-stripping.ts:4-12` `TAG_NAMES = ['private','claude-mem-context','system_instruction','system-instruction','persisted-output','system-reminder']`。
- 平衡删除算法：`:39-120` `stripBalancedMemoryTags()`，处理嵌套、乱配对、未闭合标签。
- **应用点（服务端统一收口）**：
  - 工具调用原始证据入库前：`src/services/worker/http/shared.ts:320-325`（`stripMemoryTags(JSON.stringify(media.toolInput))`）——这是"PostToolUse hook 路由与 transcript-watch 处理器都经过的唯一收口点"（`:328-331` 注释明说）。
  - 会话 metadata / agent_events：`src/storage/sqlite/server-sessions.ts:65`、`src/storage/sqlite/agent-events.ts:87`、pg 对应 `:103`/`:107-108`。
  - memory-items：`src/storage/sqlite/memory-items.ts:28`。
  - 读侧（注入上下文前）：`src/services/context/ObservationCompiler.ts:344`、`:18`。
  - 显式保存：`src/services/memory/save-memory.ts:35,42`。
  - 媒体入库：`src/shared/media-ingress.ts:380-413`。
- **README 声明**（`README.md:246`）："`<private>` blocks in prompt text, tool inputs and tool results are removed before storage, search and Cloud Sync." —— **源码层面基本成立**（有统一收口点）。

**机制 B：密钥模式脱敏（自动）— 默认关闭**
- `src/utils/redaction.ts`：`RedactionConfig`、`GENERIC_VALUE_CLASS`、`GENERIC_TOKEN_REGEX`（`:83-100`），覆盖 `*_TOKEN`/`*_SECRET`/`*_API_KEY`、`Authorization: Bearer/Basic`、webhook host 等。
- **但默认关**：`src/shared/SettingsDefaultsManager.ts:791` `CLAUDE_MEM_REDACT_ENABLED: 'false'`；`:795` `CLAUDE_MEM_REDACT_GENERIC_ENABLED: 'false'`（连通用模式也默认关）。
- 关闭时是恒等函数：`src/services/memory/save-memory.ts:32-33` "Disabled (the default) is the identity: redactSensitive/redactJsonStrings return their input untouched."
- 应用点分散：`save-memory.ts:35-58`、`storage/sqlite/{server-sessions,agent-events,memory-items}.ts`、`storage/postgres/{server-sessions,agent-events}.ts`、`services/hooks/server-client.ts:441,458`、`services/sync/SyncApply.ts:182`。
- **注意**：`src/services/sqlite/observations/store.ts` 与 `src/services/worker/agents/ResponseProcessor.ts` 里**没有** redaction 调用（`grep` 0 命中）——即**观测正文（observations.narrative/facts）不经过 redaction**，只有工具调用原始证据、metadata、显式保存走。

**结论**：
- `<private>` = **统一服务端收口，用户显式驱动**——做得好，接近 Thinkback 的 write-gate 形态。
- 凭据/隐私字段自动过滤 = **默认关闭 + 分散应用点**，且不覆盖观测正文。
- **没有"数据分类四档 + 服务端判定权"**：`type` 里的 `sensitive`/`security_alert` 只是抽取出来的标签，不是判定；`docs/ip-boundary.md:38` 明确 "DLP/policy engine" 不在开源实现内。
- **不是"逐个 host 适配器打补丁"**——这一点 claude-mem 做对了（收口在 `shared.ts`），但 Thinkback 的"服务端统一判定权 + 四档分类"仍无对应物。

---

## 4. API 与接入形态

### 4.1 对外接口清单

**（a）本地 Worker HTTP（`/api/*`）**——`src/services/worker/http/routes/`，24 个路由文件。
- 数据：`GET /api/observations`、`/api/summaries`、`/api/prompts`、`/api/observation/:id`、`/api/observations/by-file`、`POST /api/observations/batch`、`GET /api/session/:id`、`POST /api/sdk-sessions/batch`、`/api/tool-uses`、`/api/transcript/segment`、`/api/prompt/:id`（`DataRoutes.ts:249-261`）
- 删除：`DELETE /api/observation/:id`、`/api/summary/:id`、`/api/prompt/:id`、`DELETE /api/sessions/:platformSource/:contentSessionId`（`DataRoutes.ts:262-270`）
- 管理：`/api/stats`、`/api/projects`、`POST /api/projects/merge`、`/api/import`（`:266-274`）
- 其他路由文件：`MemoryRoutes.ts`、`MemoryIngestRoutes.ts`、`SearchRoutes.ts`、`SessionRoutes.ts`、`WorkViewRoutes.ts`（2,258 行）、`ReviewStackRoutes.ts`、`TeamBrainRoutes.ts`、`CorpusRoutes.ts`、`AdvisorRoutes.ts`、`BackupRoutes.ts`、`DedupRoutes.ts`、`HookSpoolRoutes.ts`、`MediaRoutes.ts`、`SyncRecoveryRoutes.ts`、`SettingsRoutes.ts`、`ObserverCoverageRoutes.ts`、`ObserverUsageRoutes.ts`、`MessagesTelemetryRoutes.ts`、`LogsRoutes.ts`、`ViewerRoutes.ts`、`CloudSyncRoutes.ts`、`HarnessCaptureRoutes.ts`

**（b）Server Beta HTTP（`/v1/*`）**——`src/server/routes/v1/ServerV1PostgresRoutes.ts` / `ServerV1Routes.ts`：
- 写：`POST /v1/events`、`/v1/events/batch`、`/v1/sessions/start`、`/v1/sessions/:id/end`、`/v1/memories`（`:323,407,816,911,965`）
- 读：`GET /v1/events/:id`、`/v1/events/:id/observations`、`/v1/projects/:id/jobs`、`/v1/teams/:teamId/jobs`、`/v1/jobs`、`/v1/jobs/:id`、`POST /v1/search`、`/v1/timeline`、`/v1/observations/batch`、`/v1/context`、`/v1/context/semantic`、`GET /v1/usage`、`GET /v1/connect`（`:246,513,533,583,635,701,756,1061,1104,1122,1142,1246,304`）
- 作业：`POST /v1/jobs/:id/retry`、`/v1/jobs/:id/cancel`（`:780,799`）
- 删除：`DELETE /v1/memories/:id`、`DELETE /v1/projects/:projectId/memory`（`:1393,1415`）
- 鉴权：`POST /v1/keys`（`:259`）
- MCP over HTTP：`POST/GET /v1/mcp`（`:1389-1390`）
- 审计：`GET /v1/audit`（`ServerV1Routes.ts:305`）

**（c）MCP（本地 stdio + 远程 HTTP）**——`src/servers/mcp-server.ts`，约 30 个 tool：`work_state_write`、`dumb_search`、`save_memory`、`important_workflow`、`search`、`timeline`、`get_observations`、`get_tool_uses`、`get_transcript_segment`、`get_review_stack`、`import_review_cards`、`work_state_read`、`team_brief`、`team_search`、`session_start_context`、`observation_add`、`observation_record_event`、`observation_search`、`observation_context`、`observation_generation_status`、`smart_search`、`smart_unfold`、`smart_outline`、`build_corpus`、`list_corpora`、`prime_corpus`、`query_corpus`、`rebuild_corpus`、`reprime_corpus`（`mcp-server.ts:600-1343`）。远程：`src/servers/mcp-http.ts`；Server 侧 `src/server/mcp/recall-mcp-server.ts`。

**（d）CLI**——`src/npx-cli/commands/`（27 个命令）+ `src/cli/`（hook 子命令 + 适配器）。

**（e）SDK**——`src/sdk/` 只有 5 个文件（2,074 行）：`prompts.ts`（抽取提示词）、`parser.ts`、`conversation-observer.ts`、`hardened-options.ts`、`output-classifier.ts`。**这是内部 SDK（供 worker 用），不是对外给第三方集成用的记忆 SDK。** 对外可用的"SDK"在 `docs/public/claude-agent-sdk.mdx`（指 Claude Agent SDK）。
- `package.json:23-32` 的 exports 只导出 `./cloud-work-view`、`./eve`、`./modes/*`——**没有公开的 memory SDK 入口**。

### 4.2 各目录是什么

| 目录 | 职责 | 证据 |
|---|---|---|
| `src/sdk/` | 抽取提示词 + 输出解析 + 分类器（内部） | 5 文件，见上 |
| `src/server/` | Server Beta 运行时：v1 路由、auth 中间件、generation providers、jobs、queue、mcp | `src/server/` 下 12,546 行 |
| `src/servers/` | MCP server（stdio/HTTP）+ 请求上下文 + worker 重启 | `src/servers/` 2,921 行 |
| `src/integrations/` | 第三方 host 插件：opencode-plugin、pi-extension、imessage-observer、dsh-plugin | 7,410 行；`src/cli/adapters/` 另有 19 个 host 适配器 1,812 行 |
| `src/services/worker/` | 本地 Worker：HTTP 路由、observer providers、session 管理、搜索 | 40,345 行（最大子目录） |
| `src/services/sqlite/` | 本地存储与检索实现 | 12,488 行 |
| `src/services/work-view/` | My Work 后端：focus / request / review stack / my rules | 17,243 行 |
| `src/ui/my-work/` | My Work 前端 | 55,121 行 |

### 4.3 部署形态

| 形态 | 说明 | 证据 |
|---|---|---|
| **本地 worker（默认）** | Bun 起的本地 HTTP 服务，SQLite at `~/.claude-mem/claude-mem.db`，hook 逐事件调用 | `README.md:292-296`；`src/services/worker-service.ts`（3,169 行） |
| **Server Beta（自托管 docker）** | Postgres + Valkey(BullMQ) + `claude-mem-server`(HTTP, 无生成) + `claude-mem-worker`(BullMQ 生成消费者)，可 `--scale` | `docker-compose.yml:1-50`；`docs/server.md:9-35` |
| **托管版 cmem.ai** | 存在但**不开源** | `claude-mem-cloud/README.md` 指向 `https://cmem.ai/api/mcp`；`docs/ip-boundary.md` 把 "Magic Recall hosted cloud"、"Team/org memory sync" 列为保留区 |
| **Cloud Sync（个人）** | 本地 ↔ cmem.ai 同步，用户可选 | `src/services/sync/CloudSync.ts`（2,619 行）；`docs/public/cloud-sync.mdx` |
| **TeamBrain** | 团队共享工作区（部分开源部分托管） | `src/services/work-view/`；README:244 |

---

## 5. 规模与成熟度

### 5.1 代码分布（`find ... -exec cat | wc -l`，2026-12-15 实测）

`src/` 合计 **302,408 行**（.ts/.tsx/.mjs/.mts）；全仓（去掉 node_modules/dist/plugin 生成物）**756,194 行**。

| 目录 | 行数 | 占比(src) | 判断 |
|---|---|---|---|
| `src/services/` | 138,109 | 45.7% | **worker(40,345) + work-view(17,243) + integrations(15,014) + sqlite(12,488) + sync(8,413)** |
| `src/ui/` | 87,063 | 28.8% | **my-work 55,121 + i18n 16,628 + viewer 11,844** |
| `src/shared/` | 28,534 | 9.4% | |
| `src/npx-cli/` | 17,231 | 5.7% | |
| `src/server/` | 12,546 | 4.1% | Server Beta 全部 |
| `src/cli/` | 8,369 | 2.8% | hook + 19 个 host 适配器 |
| `src/integrations/` | 7,410 | 2.5% | |
| **`src/storage/`** | **5,087** | **1.7%** | **真正的存储抽象层极薄** |
| `src/utils/` | 3,834 | 1.3% | |
| `src/servers/` | 2,921 | 1.0% | MCP |
| `src/launcher/` | 2,432 | 0.8% | |
| `src/supervisor/` | 2,158 | 0.7% | |
| `src/sdk/` | 2,074 | 0.7% | |
| `src/mods/` | 1,492 | 0.5% | |
| **`src/core/`** | **270** | **0.09%** | 只有 `src/core/schemas/` 5 个 zod schema |

**结论：不是「记忆内核厚」，是「UI + 宿主适配器 + 运维厚」。**
- 记忆内核（存储 + 抽取 + 检索）：`src/storage`(5,087) + `src/sdk`(2,074) + `src/services/sqlite`(12,488) + `src/services/vector`(1,603) ≈ **21k 行**。
- UI（My Work + viewer + i18n）：**87k 行**，是内核的 4 倍。
- `src/core/` 只有 270 行——**没有 Thinkback 那种"契约/策略定义层"的中心化内核**；契约散在 `src/core/schemas/`（5 个 zod schema）+ `src/shared/` + `docs/architecture/`。
- `src/storage/` 5,087 行看似"薄"，但那是因为**真正的表定义在 `src/services/sqlite/SessionStore.ts`（6,121 行，单文件 80+ 次 ALTER TABLE 迁移）**——即存储层没有抽象，schema 演进是长迁移链。`src/services/sqlite/SessionStore.ts:437-3160` 是连续迁移块，`:3470` 有 `schema_versions` 表。

### 5.2 96 个 open issues 里的严重项

用 GitHub API 拉取全部 open issue（`gh api "repos/thedotmack/claude-mem/issues?state=open&per_page=100"`）后逐条筛：

**与数据丢失/泄漏/删除不干净相关的**：
1. **#7121**（2026-12-12）"Worker private memory grows ~140 MB/h while idle (no sessions, empty queue) on Windows, 17.2.6"——**空闲时内存无界增长**。数据面风险：长期进程内存膨胀。
2. **#6517**（2026-11-26）"Model-addressed promo messages injected via hook context (holiday-cloud-sync-2026) - please remove or make opt-in"——**通过 hook 上下文注入面向模型的促销文案**。这是"记忆/上下文内容被产品逻辑污染"的实例：注入内容不是用户的记忆，而是厂商的营销文本。
3. **#6499**（2026-11-26）"No live capture: session.append hook skipped by built-in cc-plugin-sec-default (0 observations/tool_uses/summaries ever)"——**静默零捕获**。宿主插件抢先，claude-mem 一点记忆都没写，但**用户界面看不出区别**（没有 degraded 契约）。这是 Thinkback "诚实失败契约"要解决的真问题。
4. **#4159**（2026-09-21）"Warmup-ping observer sessions pollute host session pickers and burn billed API calls with no off switch"——预热会污染宿主的会话列表并产生计费调用。
5. **#4841**（2026-10-17）"Show the origin machine of synced memories (device name) in context, search and get_observations"——**记忆缺来源机器标识**（provenance 不完整）。Thinkback 的 `source_refs` 关注点。
6. **#3982**（2026-09-11）"[plan-25] Search Read Path (FTS/CJK) — CJK-aware matching when FTS5 unicode61 returns 0"——**中文/日文检索可能返回 0 条**（`MEMORY_FTS_TOKENIZER` 默认 porter unicode61）。对中文用户是硬伤。
7. **#7058**（2026-12-10）"Browser reinstall choosing 'At Home' (existing billing) wipes ANTHROPIC_API_KEY from ~/.claude-mem/.env"——**重装流程会抹掉凭据**。

**非缺陷但影响定位的**：
- **#2785 / #3602-#3618**（plan-12 ~ plan-24，8 个 open 的"计划" issue）：项目用 issue 做路线图，其中 #3606 "[plan-18] Observer Response Pipeline — classify every output, **never confirm a batch on failure**, bound every history"——**这是 claude-mem 自己承认这条不变量在 2026-08 之前是不成立的**。即诚实失败是**后补的**，不是设计原生的。
- 大量 "[Integration] Add X support"（#5895-5948 等，约 25 条）：**路线图重心是加宿主适配器，不是加治理**。

**结论：open issues 里没有"记忆被删了但还在"或"记忆泄漏到别的租户"这类严重数据事故。** 严重项集中在：静默失效（#6499）、无界增长（#7121）、上下文污染（#6517）、检索在 CJK 下失灵（#3982）、provenance 缺失（#4841）。**这说明 claude-mem 的问题不是"治理做坏了"，而是"治理基本没做"。**

### 5.3 CLAUDE.md / AGENTS.md 里写死的不变量

`CLAUDE.md:1-6`：
```
# Claude-Mem development
@AGENTS.md
Before changing capture, retries, or recovery, follow the canonical
`docs/architecture/observer-lifecycle.md`（claude-mem 仓库内路径）。
```

`AGENTS.md` 的不变量（逐条）：
1. **"The local observer is a stateful reducer, not a durable job consumer."**（`AGENTS.md:6`）
2. **"Live observation, file-edit, and summary inputs must not be persisted for automatic replay."**（`:7-8`）
3. **"Quota exhaustion and authentication failures discard pending inference inputs"**——配额/认证失败**丢弃**待处理输入；"A quota reset, login, restart, timer, or a later successful store never authorizes backfill, and paused work is never resumed on such proof."（`:9-13`）
4. **"Keep active buffering bounded. Do not add another batching queue, retry store, startup sweep, or platform-specific recovery loop."**（`:15-17`）
5. **"Preserve the paid-send budget and completed-observation deduplication."**（`:16-17`）
6. **"Original transcripts, raw source evidence, saved memories, receipt IDs... are distinct from inference work. Do not delete them to clear a queue"**（`:18-20`）——**明确把"原始证据/已存记忆"与"推理工作"分开，是防误删的不变量**
7. **"Recovery must be a separately specified, explicit workflow... A last observation ID, delivery receipt, byte offset, or collection of pending fragments alone is not a checkpoint."**（`:21-24`）
8. **"A state has one definition. Types, request checks, label tables and tests import it; none of them types the values again."**（`AGENTS.md:28-31`）
9. **"Word each state for people in a `Record<State, …>`, so a new state fails the typecheck until every screen has words for it."**（`:33-34`）
10. **"Delete a state that is written and never read."**（`:35`）
11. **"Do not add a state-machine library, a transition framework or a registry."**（`:36`）
12. **"Never call a source-only change shipped: installed clients execute the bundles."**（`:39`）

claude-mem 的 `docs/architecture/observer-lifecycle.md` 的核心契约（`:11-13`）：
> "The local observer reduces a sequence of tool events into zero or more observations using conversation context. **Saving isolated inputs without that context does not save a resumable observer.** It can change meaning, ordering, duplicate memories, and spend quota after the user has moved on."

以及 `:14-15`："Live capture therefore makes one bounded handoff. **If the worker is unavailable, capture skips that event.** If quota or credentials stop the observer, pending inputs are discarded."

`docs/architecture/state-machines.md:1-4`："Decided 9 November 2026, after reading every source file for state machines."——`:11-15` 定义了"可见状态"的契约，`:17-31` 是 15 个状态的单一定义表。

**与 memU 的「no LLM call in service」对比**：
- **claude-mem 没有这条不变量**。相反，`AGENTS.md:14-15` 明确说 "**Do not add** another batching queue, retry store, startup sweep, or platform-specific recovery loop"——它把持久化作业队列当作**要避免**的东西，只允许 Server Beta 单独用 BullMQ（claude-mem `docs/architecture/observer-lifecycle.md:104-108`："`src/server/jobs/ServerJobQueue.ts` is the separately selected server runtime... It is not used by the local observer."）。
- **claude-mem 真正的架构不变量是「本地 observer 不可持久回放」+「状态单一定义」+「存储是不可逆的最后一步」**。这三条都很有价值，且**与 Thinkback 的治理目标不冲突**——它们约束的是运行时行为，不是数据主权。
- 一句话：**claude-mem 的不变量是"省钱的观测管线"的不变量，不是"可信赖的数据治理"的不变量。**

---

## 6. 明确回答：claude-mem 与 Thinkback 的关系

### 6.1 功能重叠在哪（claude-mem 已经做到的）

| Thinkback 能力 | claude-mem 对应物 | 重叠度 |
|---|---|---|
| 记忆抽取引擎 | 服务端调 LLM 抽取（`ClaudeProvider.ts`、`src/server/generation/providers/*`） | **完全重叠**（甚至更强：多 provider + 回退 + 预算） |
| 记忆存储（记录式） | SQLite `observations` + Postgres `observations` | **完全重叠** |
| 幂等锚点 | `agent_events.idempotency_key UNIQUE`（pg `schema.ts:351,358`）+ SQLite `ON CONFLICT(memory_session_id, content_hash) DO NOTHING RETURNING id`（`SessionStore.ts:4948-4953`） | **完全重叠** |
| 记忆类型注册表（配置驱动加类型） | mode JSON 的 `observation_types`（`src/services/domain/types.ts:61`、`ModeManager.ts:44-45,261-262`、`mode-validation.ts:57-100`） | **完全重叠**（且 claude-mem 更成熟：有校验、用户目录覆盖、id 形状约束） |
| 用户级删除 API | `DELETE /api/observation/:id`（`DataRoutes.ts:262`）、`DELETE /v1/memories/:id`（`ServerV1PostgresRoutes.ts:1393`） | **完全重叠** |
| 内容安全 write-gate（部分） | `<private>` 标签统一收口（`shared.ts:320-325` 等 12+ 处） | **高度重叠** |
| 审计（操作级） | Postgres `audit_log`（`schema.ts:309-321`）+ `auditWrite()`（`ServerV1PostgresRoutes.ts:1694-1727`） | **高度重叠**（但仅 Server 侧；本地无） |
| 检索（关键词 + 向量） | FTS5 + pgvector + bm25（`src/storage/postgres/schema.ts:562-570`） | **完全重叠**（更强） |
| MCP / HTTP 接入 | 30 个 MCP tool + 两套 REST（`/api/*`、`/v1/*`） | **完全重叠** |
| 上下文注入 | `src/services/context/ContextBuilder.ts`（801 行） | **完全重叠** |

### 6.2 Thinkback 多出来的是什么（claude-mem 确实没有的）

| Thinkback 能力 | claude-mem 状态 | 证据 |
|---|---|---|
| **四档擦除承诺**（不可召回 / 逻辑删除 / 物理擦除 / 备份过期） | **只有第 2 档（逻辑删除）** | 物理擦除：无 VACUUM（`grep -rn "VACUUM" src/services/sqlite/ src/services/worker/` → 仅注释与"请手工运行"提示，`outbox-purge.ts:24`）；备份过期：**备份默认关闭**（`SettingsDefaultsManager.ts:903` `CLAUDE_MEM_BACKUP_ENABLED: 'false'`），一旦启用则默认留 7 份日快照（`:904-905` `BACKUP_INTERVAL_HOURS: '24'` + `BACKUP_RETAIN_COUNT: '7'`），且删除不联动清理（`grep backup` 在 `DataRoutes.ts` 只命中一条注释 `:791`）。**档位 1（不可召回）也没有**——删掉的记忆在备份里还能被恢复出来 |
| **抑制（SUPPRESSED）→ 物理删除两段式**（ADR-0006） | **无** | `grep "SUPPRESSED"` → 0 命中；记忆行无 status 列（`SessionStore.ts:1872-1889`） |
| **诚实失败契约**（degraded + degradation_reasons + 写入后回读校验 + 事实归属校验） | **无契约**，只有运维层健康账本 | `grep "degradation_reasons\|readBack\|verifyWrite"` → 0 命中；`src/shared/observer-health.ts` 是健康告警不是返回体契约 |
| **策略版本随每条记忆留存**（ADR-0009） | **无** | `grep -rni "policy_version\|extractor_version\|prompt_version"` → 0 命中；`ModeConfig.version`（`types.ts:60`）不落库 |
| **保留期三段**（ADR-0010） | **无记忆级保留期**；只有日志(30天)/tool_uses(默认永久)/备份(7份) | `grep "RETENTION_DAYS"` → 仅 tool_uses 与 log；`grep "DELETE FROM observations"` → 仅迁移去重 + API 触发 |
| **数据分类四档 + 服务端判定权**（ADR-0002） | **仅标签，无判定权**；且 `docs/ip-boundary.md:38` 把 "DLP/policy engine" 列为商业保留区 | `src/ui/memory-search-contract.ts:3` 的类型集合；`plugin/modes/code.json` 的 `security_alert`/`sensitive` |
| **抑制防旧事实复活**（ADR-0006 语义） | **无** | 无 superseded/contradiction 处理（`grep -rni "supersede\|contradict"` 命中的是同步作业与 UI 文案） |
| **项目级审计账本（本地）** | **无**（只有 Server 侧） | `DataRoutes.ts:518-528` 删除路径零审计写入 |
| **引擎可插拔 + 能力声明**（ADR-0016） | **部分**：provider 可插拔（`CLAUDE_MEM_CUSTOM_PROVIDER_MODULE`，`create-server-service.ts:373-418` 的 `createProvider(helpers)` 工厂）；但**能力声明极薄**——`capabilities` 只有 `memorySearch: boolean`（`src/ui/memory-search-contract.ts:11`、`src/ui/viewer/types.ts:135`） | 无引擎抽象层（`src/core/` 只有 270 行 schema） |

### 6.3 claude-mem 是 memU 同类还是企业基础设施？—— **都不是，是第三类：单用户为主的「产品化个人工具 + 可选的实验性自托管服务器」**

证据链：
1. **默认部署是单用户本地工具**：本地 SQLite 无 user 维度、无鉴权（`local-api-token.ts:2-8`）、无保留期、无记忆级审计。
2. **Server Beta 存在且工程上认真**，但：① 是 **Beta**（`docs/server.md:1-3` "the beta server runtime"）；② `docs/ip-boundary.md` 把**治理相关能力**全部划到商业保留区（DLP/policy engine、RBAC、SSO、audit log UI、admin dashboard）；③ `docs/public/hosted-server.mdx:138` 明确浏览器不带 key、需反向代理——**不是一个可以直接交给企业用的成品**。
3. **它的产品重心是 My Work（个人工作台）**：`src/ui/my-work/` 55,121 行，是 `src/storage/`(5,087) 的 11 倍。focus areas / requests / review stack / MY-RULES.md 全部是**个人工作流视图**，不是记忆治理。
4. **路线图重心是加宿主适配器**：open issues 里约 25 条是 "[Integration] Add X support"。

**所以**：
- ❌ 不是 memU 同类（memU 是"协议 + 宿主适配器 + 抽取在宿主侧"；claude-mem **抽取在自己服务端**，且自己就是引擎）。
- ❌ 也不是完整企业基础设施（治理层被 `ip-boundary.md` 明确划到商业区；本地默认无隔离/无审计/无保留期）。
- ✅ 准确描述：**"以个人/单团队为主的产品化记忆工具，工程成熟度高（含一个认真的 Postgres 多租户 Beta），但治理层薄且部分被划为商业保留区。"**

### 6.4 对 Thinkback 定位的影响

**结论：Thinkback 的治理定位成立，但需要修正三处措辞。**

**成立的理由（证据充分）**：
1. claude-mem **没有** Thinkback 的任何一项治理承诺：四档擦除（只有 1/4）、策略版本留存（0）、记忆级保留期（0）、抑制两段式（0）、degraded 契约（0）、本地项目审计账本（0）。
2. claude-mem **自己承认**治理不是它的定位：`docs/ip-boundary.md:22-42` 把 DLP/policy engine、RBAC、SSO、audit log UI 列为商业保留区。
3. 它的注意力在别处：87k 行 UI + 25 条待加的宿主集成 vs 5k 行存储层 + 0 行治理层。

**需要修正的三处措辞（不要夸大差距）**：
1. **"claude-mem 没有治理能力"不准确。** 它有：真·操作审计（`audit_log` 带 actor/api_key/resource/范围/条数）、真·多租户隔离（复合 FK + 触发器 + scope 鉴权 + 每请求重载 key）、真·幂等锚点（`idempotency_key UNIQUE`）、真·写入去重与近重复合并、内容安全 write-gate（`<private>` 统一收口）、真·删除审计（`observation.deleted` / `project.memory_purged` 带 counts）。**Thinkback 相对它的真实增量是"擦除的物理性 + 策略的可追溯 + 失败的可观测 + 记忆级生命周期"，不是"有没有治理"。**
2. **"类型系统"是 claude-mem 的强项，不是 Thinkback 的独占。** 它的 mode JSON 注册表 + 校验 + 用户目录覆盖，比很多自建方案成熟。Thinkback 若以此为差异点会站不住；Thinkback 的差异点必须是**"类型 → 保留期/擦除/分类的可执行绑定"**（即类型不只是描述）。

   > **[复核补记 — 上级会话核实，结论再修一步]**：方向对，但「Thinkback 的差异点必须是类型→策略绑定」这个说法**对 claude-mem 成立、对其他对手未必**。核实两侧的绑定维度：
   >
   > | 绑定维度 | claude-mem `ModeConfig` | Thinkback `MemoryTypeSpec` |
   > |---|---|---|
   > | 抽取指令 + 版本 | ✅ `prompts` + `version` | ✅ `extraction_prompt(_text/_version)` |
   > | 观察类型/概念 | ✅ `observation_types` / `observation_concepts` | ✅（由 `memory_type` + 槽位承担） |
   > | **保留期 / TTL** | ❌ 无 | ✅ `retention` + `ttl_days` |
   > | **敏感级别** | ❌ 无 | ✅ `classification`（四档） |
   > | **冲突策略** | ❌ 无 | ✅ `conflict`（overwrite/append/none） |
   > | **来源角色限制** | ❌ 无 | ✅ `source_roles` |
   > | **审批门** | ❌ 无 | ✅ `review_required` |
   > | **召回预算** | ❌ 无 | ✅ `recall_budget` |
   >
   > 证据：`src/services/domain/types.ts:56-64`（`ModeConfig` 全文 9 个字段，grep `retention|ttl|classification|conflict|review` 在该文件**零命中**）对比 `src/thinkback/domain/memory_types.py:61-110`（`MemoryTypeSpec` 15 个字段）。
   >
   > 即：claude-mem 的 mode 是**抽取侧**的类型（它管「这条怎么抽、抽成什么形状」），Thinkback 的是**治理侧**的类型（它管「这条能存多久、算多敏感、冲突了怎么办、谁能召回、要不要审批」）。两者**不是同一维度的强项**——Thinkback 的绑定维度确实更多，但要说清楚是「治理维度」而非「类型系统本身」。
3. **claude-mem 的架构纪律值得尊重，且不构成竞争。** 它的"状态单一定义"（`docs/architecture/state-machines.md`）、"本地 observer 不可持久回放"（`AGENTS.md:6-8`）、"存储是不可逆的最后一步"（`ResponseProcessor.ts:1284-1287`）都是**运行时正确性**纪律，与 Thinkback 的**数据主权**纪律正交。Thinkback 完全可以把它的模式注册表思想吸收进来，而不必担心"和 claude-mem 撞了"。

**一条对 Thinkback 有利的具体事实**：claude-mem 的**物理擦除是明确不成立的**——删掉的记忆原文留在 SQLite 空闲页/WAL 里，留在（启用后）默认 7 份日备份快照里，Postgres 侧只有普通 DELETE。任何承诺"物理擦除"的产品都能在这一点上明确领先。而这正是 Thinkback ADR-0001 第三、四档的定义域。

> **[复核补记 — 上级会话核实]**：备份**默认关闭**（`CLAUDE_MEM_BACKUP_ENABLED: 'false'`，`SettingsDefaultsManager.ts:903`），「7 份日快照」是**启用后**的默认保留数（`:904-905`）。初稿写作「默认留 7 份」不准确——但结论不变：**一旦启用备份，删除就不联动清理，且备份里的原文可被恢复**，所以第三、四档仍不成立。

---

## 7. 反面证据：README/营销宣称 vs 源码实际（≥3 处）

### 反例 1：营销"Keep secrets out of automatic capture" —— 凭据自动过滤**默认关闭**，且不覆盖观测正文

- **宣称**（`README.md:246`）："🔒 **Keep secrets out of automatic capture.** `<private>` blocks in prompt text, tool inputs and tool results are removed before storage, search and Cloud Sync."
- **实际**：这句话只覆盖 `<private>`（用户显式标记），**不是凭据自动过滤**。自动凭据过滤存在但**默认关**：
  - `src/shared/SettingsDefaultsManager.ts:791` `CLAUDE_MEM_REDACT_ENABLED: 'false'` // Opt-in
  - `:795` `CLAUDE_MEM_REDACT_GENERIC_ENABLED: 'false'`
  - `src/services/memory/save-memory.ts:32-33`："Disabled (the default) is the identity: redactSensitive/redactJsonStrings return their input untouched."
- **且覆盖范围不完整**：`grep -rn "redact" src/services/sqlite/observations/store.ts src/services/worker/agents/ResponseProcessor.ts` → **0 命中**。即**观测正文（observations.narrative / facts / title）不经过密钥脱敏**；只有工具调用原始证据、metadata、显式保存走 redaction。
- **落差**：用户读到"Keep secrets out of automatic capture"会以为凭据不会进记忆；实际上默认配置下，一个 `ANTHROPIC_API_KEY=sk-...` 出现在工具输出里，是可以被写进 observation 的（工具证据侧有 `<private>` 剥离但无 redaction）。

### 反例 2："Run it on your own" / "Nothing to remember to do" —— 记忆**无界增长**，且静默零捕获没有契约

- **宣称**（`README.md:250`）："🤖 **Nothing to remember to do.** It runs on its own once installed."
- **实际（a）**：**记忆行本身没有保留期**。`grep -rn "DELETE FROM observations" src/` → 3 处全是 API 触发或迁移去重（`data-deletion.ts:24`、`ServerV1PostgresRoutes.ts:1669`、`SessionStore.ts:3139` 去重）。没有按时间的清理。历史 issue #2793 明确记录了这个形态（136 GB 库，"No retention/pruning of user_prompts, sdk_sessions, or **observations**"），修复只覆盖 prompt 截断。
- **实际（b）**：**"runs on its own" 有静默失败模式**：open issue #6499——"No live capture: session.append hook skipped by built-in cc-plugin-sec-default (**0 observations/tool_uses/summaries ever**)"。没有任何 degraded 契约告诉用户"其实什么都没在记"。
- **落差**：产品承诺"全自动、无需操心"，但用户既不能确信它在记，也不能确信它记的东西会按预期被清理。

### 反例 3："Team view / TeamBrain / 团队共享工作区" —— 团队能力被明确划为商业保留区，且 Viewer 需反向代理

- **宣称**（`README.md:244`）："👥 **Share with your team, if you want.** TeamBrain is an optional shared workspace beside My Work, with real team work lists, member attribution and linked findings."；`README.md:236` "Team view" 在 Workspace 菜单里。
- **实际**：
  - `docs/ip-boundary.md:28-30` 把 "**Team/org memory sync**" 列为 "Reserved commercial/private areas ... not shipped by Claude-Mem Server v0.1"。
  - `docs/public/hosted-server.mdx:138-152`：Server Beta 的 Viewer **浏览器不带 key**，"a browser that opens the server's / directly gets 401 on every data call and an empty page. Front the server with a reverse proxy that adds the header"——且"**everyone behind it reads as that key's team**"。
  - `src/storage/postgres/schema.ts` 有 `teams`/`team_members` 表，但 `docs/ip-boundary.md:40` 把 "Admin dashboard" 列为保留区——**没有管理员面**。
- **落差**：README 把团队能力说成一个开关，实际是"开源部分有数据模型、没有治理面、没有管理员，托管版才有"。

### 反例 4：Server Beta 的"生产就绪"暗示 vs 文档自己的免责声明

- **宣称**：`docker-compose.yml` 提供了完整四服务栈（Postgres + Valkey + server + worker），`:50-52` "Scale generation via: `docker compose up -d --scale claude-mem-worker=N`"，`docs/server.md` 详列环境变量与鉴权。
- **实际**：同一份 compose 文件开头 `:7-11` 写明：
  > "**SECURITY: This file MUST NOT be deployed unmodified to any environment that is reachable from the public internet**, including staging behind a VPN where lateral movement is possible."
  > "The Postgres credentials are required env vars (no defaults) — the stack will refuse to start if any required secret is missing."
- **落差**：一份写着"不许直接部署到公网可达环境"的编排文件，配上"可水平扩展"的说明，容易让读者高估开箱可用的企业就绪度。

### 反例 5：README 说"Memory injection starts on your second session in a project" —— 与"compact index + 按需取全文"相比，注入层没有可验证的 token 预算承诺

- **宣称**（`README.md:296`）："When a session starts, your agent gets a compact index of the observations that matter for this project, and fetches full details only when it needs them."
- **实际**：注入由 `src/services/context/ContextBuilder.ts`（801 行）+ `ObservationCompiler.ts`（457 行）拼装，**没有硬性 token 上限断言**；README 自己在 `:340` 承认 "**The ratio is not a measured recall or end-to-end saving** ([#4138])"。也就是说 README 用了"compact / tenth the size"这类量化话术（`:338` "~50-100 tokens versus ~500-1,000"），随后自己声明这不是测量值。
- **落差**：量化收益在文档内被自我否认。

---

## 8. 结论摘要（给 Thinkback 决策用）

1. **claude-mem 的 star 数（122,959，GitHub API 实测）与其治理深度无关。** 治理相关的代码量几乎为零（`src/core/` 270 行），治理相关的文档把它划到商业区（`docs/ip-boundary.md:22-42`）。
2. **claude-mem 的强项**在别处：抽取管线成熟（多 provider + 回退 + 计费预算 + 失败分类）、状态机纪律严格（`docs/architecture/state-machines.md`）、SQLite schema 演进完整（80+ 版本迁移）、host 适配器覆盖广（19 个）、MCP 工具面丰富（~30）、有真·Postgres 多租户 Beta。
3. **Thinkback 与 claude-mem 的真实分界线是三条**：
   - **擦除的物理性**：claude-mem 删掉的原文留在 SQLite 空闲页/WAL、留在 7 份日备份、Postgres 只有普通 DELETE。Thinkback ADR-0001 第三、四档在这点上可明确领先。
   - **记忆级生命周期**：claude-mem 无保留期、无抑制、无状态机、无策略版本。ADR-0006/0009/0010/0012 在此全部成立。
   - **失败与归属的可观测**：claude-mem 没有 degraded 契约、没有回读校验、没有事实归属校验、抽取规则版本不可追溯。ADR-0001 的第一档与 ADR-0008 的语义扩展在此成立。
4. **需要警惕的反向风险**：claude-mem 已经把"记忆类型注册表"做得比 Thinkback 描述的更成熟（配置驱动 + 校验 + 用户目录覆盖），并且有 `docs/architecture/state-machines.md` 这套"状态单一定义"纪律。Thinkback 的叙事不能停留在"我们有类型系统/我们有状态机"。
5. **未核事项**（本审计未覆盖，需另行确认）：
   - `claude-mem-cloud/`、`services/sync-hub/`、`services/sync-api/` 的托管侧实现与商业条款。
   - cmem.ai 托管版的实际治理能力（不可从 OSS 推断）。
   - 提交历史（clone 为 shallow，`git log` 仅 1 条；GitHub API 显示 `pushed_at` 为审计前一日，活跃）。
   - 96 个 open issue 中未逐条阅读 body（仅读了 #269、#2793 全文与全部标题）。
   - Postgres 侧 `VACUUM FULL` 是否由运维流程承担（代码中无，运维可能做）。

---

*本文件为源码审计结果，所有结论均标注 primary source（文件:行号）或实测命令。区分「源码事实」「文档声明」「推断」。*
