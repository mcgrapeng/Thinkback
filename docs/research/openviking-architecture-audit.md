Now writing the report.]<]minimax[>[<invoke name="bash">]<]minimax[>[<command>cat > /Users/zhangpeng/workspace/liaohe/Thinkback/docs/research/openviking-architecture-audit.md << 'MDEOF'
# OpenViking 架构与治理能力审计

> 审计对象：`volcengine/OpenViking`（GitHub，**43675 stars**，AGPL-3.0 + Apache-2.0 分目录，Python，2401 个 `.py`）
> 审计时间：2026-12-15
> 代码基线：`/tmp/research/openviking`，HEAD = `83ed545`（`fix(server): 移除 wait 与 observer 接口的 scope 参数并按角色自动隔离 (#9396)`，2026-12-15，浅克隆）
> 审计目的：判断 **Thinkback（记忆治理控制平面）** 与 OpenViking 的真实竞争关系

## 证据分级约定

本文每条结论标注三类来源之一：

| 标记 | 含义 |
|---|---|
| **【源码事实】** | 我实际读过的文件行，或实际跑过的命令的输出 |
| **【文档声明】** | README / docs / ADR 里的文字（营销或设计意图，不等于实现） |
| **【推断】** | 基于源码事实的推理，未经直接验证 |

凡是没法验证的，写 **「未核」**，不做猜测。

**验证方法说明**：除静态阅读外，我用 `gh api` 拉取了实时仓库元数据（stars / issues / releases / contributors）、用 `gh api search/issues` 检索了 open issue 的具体条目，并对 LICENSE / LICENSING.md / SECURITY.md / CONTRIBUTING.md 逐字读过。本审计**没有**搭建运行环境（未安装依赖、未跑 pytest），因此所有「运行时行为」结论均为源码阅读推断，标注为【推断】。唯一一处例外是 `usage_audit` 模块的删除语义，我读了 SQLite/PG 两份实现与 SQL 脚本，可判定。

---

## 0. 结论摘要（TL;DR）

**OpenViking 是本次审计中唯一一个「与 Thinkback 正面撞定位」的对手——但它撞的是 Thinkback 定位的**前半段**（可看见的记忆 + 可用的 ACL + 可审计的请求），不是后半段（可证明的擦除契约 + 记忆级策略治理）。**

它的自我定位是「The Context Database for AI Agents」（`README.md:15`），主张「Most agent memory is a black box… nobody can see what was actually stored」（`README.md:49`）。**这与 Thinkback「记忆治理控制平面」的叙事几乎正面对撞**——两者都在回答「记忆系统不可见、不可控」这个问题。

但拆开看，两者的落点完全不同：

| 维度 | OpenViking | Thinkback | 判断 |
|---|---|---|---|
| 产品叙事 | 「一个 `viking://` 文件系统装下知识+记忆+技能，**看得见**」 | 「记忆**治理控制平面**」 | **正面重叠，OpenViking 叙事更强** |
| 四档擦除承诺 | **无**。只有一句 "irreversible" | 四档（不可召回/逻辑删除/物理擦除/备份过期） | **OpenViking 无** |
| 擦除回执 | **无**。只回 `estimated_deleted_count`（自称"估算"） | 有 | **OpenViking 无** |
| 物理擦除 | **无**。无 VACUUM / 覆写；向量是 tombstone+compaction；**git 快照历史保留原文**；**OVPack 备份保留原文且擦除流程不碰它** | 物理擦除档 | **OpenViking 无** |
| 保留期/TTL | **有，但只覆盖 3 个命名空间**（events/sessions），**全部语义记忆无 TTL** | 三段保留期 | **OpenViking 部分有** |
| 策略版本 | **无**。记忆上只有 `last_update_trace_id` | 每条记忆留存策略版本 | **OpenViking 无** |
| 类型系统 | ✅ **配置驱动 YAML 注册表**，加类型不用改代码 | 配置驱动注册表 | **打平** |
| 类型 ↔ 策略绑定 | **无**。`MemoryTypeSchema` 里没有 TTL/抽取/访问规则字段 | 有 | **OpenViking 无** |
| 事件幂等锚点 | **记忆写入无**。`Idempotency-Key` 只在 compile/agent-runtime/session-create | 全局 `event_id` | **OpenViking 无** |
| 诚实失败 | **半有**。有 `degraded` 日志标志 + 逐 URI `errors[]`，但**无 API 级 degraded 契约**；隐私净化**失败开放** | `degraded=true` + `degradation_reasons` | **Thinkback 强** |
| 数据分类/敏感过滤 | ✅ **有，而且很强**（写时抽取+占位符+读时还原+版本历史） | 四档分类 + 服务端判定权 | **OpenViking 强**（机制维度） |
| ACL 粒度 | ✅ **文件树级**（read/write/manage + 继承/restricted 边界），但**仅覆盖 `viking://resources/`** | namespace filter | **OpenViking 强**（但见 §3.1 限制） |
| 多租户 | ✅ **强**（account/user/role + OAuth + OTP + 路径级租户隔离） | namespace 无安全隔离 | **OpenViking 明显强** |
| 审计 | ✅ `usage_audit` 模块完整度**高于** Thinkback 的 `ins_admin_audit` | 项目级审计账本 | **OpenViking 强**（但是**请求审计**不是**记忆治理审计**） |
| 让人看见记忆 | ✅✅ **Studio（可视化）+ L0/L1 摘要 + `ov compile`** | 弱 | **OpenViking 明显强** |

**一句话裁决**：OpenViking 抢走了 Thinkback 的**「可见性叙事」和「多租户基础设施」**两块地盘，但**完全没有实现 Thinkback 的核心承诺**——可分档、可证明、可回执的擦除，以及记忆级的策略版本/保留期/幂等锚点。它是一个**优秀的记忆数据库**，不是一个**记忆治理控制平面**。

---

## 1. 它有没有 Thinkback 缺的东西？——逐项核实

### 1.1 四档擦除承诺 + 可证明回执：**没有**（OpenViking 缺）

**【源码事实】** `openviking/server/mcp_endpoint.py:2944-2956`（MCP `forget` 工具）：

```python
async def forget(uri: str, recursive: bool = False) -> str:
    """Permanently delete a viking:// URI from OpenViking. Irreversible — confirm with user before calling.

    Deleting a skill directory this way leaves the skill's stored privacy values behind:
    remove a skill with ``ov skills remove <name>`` or ``DELETE /api/v1/skills/{name}``."""
    service = get_service()
    ctx = _get_ctx()
    resolved_uri = _resolve_mcp_workspace_uri(uri, ctx)
    await service.fs.rm(resolved_uri, ctx=ctx, recursive=recursive)
    return f"Deleted: {resolved_uri}"
```

核实结果：

1. **对外表述只有"irreversible"一档**。全仓 `docs/` 目录里 `erase` / `erasure` / `GDPR` / `right to be forgotten` / `擦除` **零命中**（`grep -rni` 全目录）。没有分档声明。
2. **没有回执**。返回值就是字符串 `"Deleted: {uri}"`。底层 HTTP 层返回的也只是 `{"uri": ..., "estimated_deleted_count": N}`（`openviking/server/routers/filesystem.py:325-328`）。
3. **"estimated" 是字面意思**——`openviking/storage/viking_fs/_ops.py:342-344` docstring：

   ```
   Returns:
       Dict with 'estimated_deleted_count' indicating the number of vector
       records submitted for deletion, without waiting for index visibility.
   ```

   即"提交给删除的向量记录数，**不等待索引可见性**"。这是**估算**，不是**证明**。
4. **无操作人 / 时间 / 范围 / 档位**字段。审计侧 `request_audit` 表（`openviking/observability/usage_audit/schema.py:83-100`）记录 `request_id / account_id / user_id / method / route / api_type / status_code / duration_ms / error_code / error_message / error_details / created_at`——**有操作人与时间，但没有"删了什么内容、删了多少、什么档位"**。
5. **反向证据（诚实的不足）**：MCP `forget` 的 docstring 自己承认了一个尾巴——「Deleting a skill directory this way leaves the skill's stored privacy values behind」（`mcp_endpoint.py:2947-2948`）。这是**源码级自认的擦除不完整**。

**结论**：**没有四档承诺，没有回执。** Thinkback 在这一项上是完整的领先。

---

### 1.2 物理擦除：**没有**（OpenViking 缺，且有三个具体泄漏面）

**【源码事实】** 逐层核实删完之后原文还在不在：

**（a）SQLite / PG 原始字节：无 VACUUM、无覆写、无 secure_delete。**
全仓 `grep -rn "vacuum|VACUUM|secure_delete"` **在 `openviking/` 下零命中**（只在 `benchmark/` 的打印语句和 `ovpack/overwrite.py` 的"覆盖写"语义里出现，与擦除无关）。`openviking/observability/usage_audit/sqlite_store.py:72-74` 只设了 `PRAGMA journal_mode=WAL / synchronous=NORMAL / foreign_keys=ON`——**没有 `secure_delete=ON`**。因此 SQLite 删除行后，**原文字节仍留在 .sqlite 文件与 WAL 文件里**，直到复用空闲页。

**（b）向量索引：逻辑删除，不是物理擦除。**
**【源码事实】** `openviking/storage/vectordb/index/index.py:70-88`：

```python
def delete_data(self, delta_list: List[DeltaRecord]):
    """Delete data records from the index.
    ...
    Note:
        Depending on implementation, deleted data may be marked for deletion
        and physically removed during index rebuild or compaction.
    """
```

> "deleted data **may be marked for deletion** and physically removed during index rebuild or compaction"

这是**源码级承认**的软删除语义。而且向量集合里存的是**原文**：`openviking/storage/collection_schemas.py:140` 定义了 `{"FieldName": "content", "FieldType": "text"}`——**向量库里有明文 content 字段**。

**（c）Git 快照历史：删除的内容留在 git 历史里，擦除流程不碰它。** ← **这是最严重的发现**
**【源码事实】** OpenViking 内置了一套 git 式版本控制系统：
- `openviking/storage/viking_fs/_snapshot.py:49` — `class _SnapshotMixin: """Snapshot/git-like version control (commit/restore/show/diff/log)."""`
- 方法清单：`_snapshot.py:242 commit` / `:398 delete_snapshots` / `:465 restore` / `:715 show` / `:751 show_blob_raw` / `:798 diff` / `:918 log`
- `docs/en/api/11-snapshot.md:5`：**"maintaining one logical Git repository per `account_id`"**

也就是说 `rm` 掉一个记忆文件后，**它的原文仍在该 account 的 git object store 里**，`show_blob_raw` 可以读回。

而**擦除流程完全不碰 git 快照**：
**【源码事实】** `openviking/service/deletion.py:316-431`（`_process`，账号/用户删除的全部清理动作）逐项是：
gateway 数据（`:355`）→ watches（`:359`）→ 取消任务（`:361`）→ TTL（`:364-368`）→ task store（`:370-374`）→ **向量库 account/user 范围（`:376-387`）**→ OAuth token 撤销（`:388-392`）→ **usage_audit（`:393-397`）**→ account 文件目录（`:405-410`）→ uploads（`:411`）→ user 文件（`:412`）→ compile 配置（`:416-418`）→ 身份落库（`:419-422`）。

**全文件无 `delete_snapshots` 调用**（`grep -rn "delete_snapshots|snapshot" openviking/service/deletion.py` 只命中 `queue.snapshot()` 的队列快照，与 git 快照无关）。`delete_snapshots` 本身存在（`_snapshot.py:398`），但**只能由 ROOT/ADMIN/USER 手动调用**，不在自动擦除流程里。

**（d）OVPack 备份：保留原文，且擦除流程不碰它。**
**【源码事实】** `openviking/server/routers/pack.py:121` 与 `:127`：

```python
"OVPack backup and restore are not supported for multi-user accounts"
```

（两处都抛这个错。）备份导出走 `openviking/storage/ovpack/full_dump.py:160 backup()`，**默认包含向量快照**（`:115-116` 注释："Vector snapshots are included by default"）。
而 `grep -rn "ovpack|\.ovpack" openviking/service/ openviking/server/` 的命中全部集中在 `openviking/service/pack_service.py`（备份服务本身），**`deletion.py` 里零命中**。

**（e）文档自己也承认会话删除不连带删记忆。**
**【文档声明】** `docs/en/api/05-sessions.md:1004`：

> "Delete the session directory, including messages, archives, and session audit records. **Long-term memories already extracted into user or Peer memory directories remain**; locate and delete those URIs separately when needed."

**结论**：**OpenViking 没有物理擦除这一档。** 它有的是「**活数据删除**」：文件没了、向量记录提交删了、审计行删了。但**原始字节（SQLite/WAL）、向量 tombstone 前的原文、git 历史、OVPack 备份**四处都留着原文。这正是 Thinkback ADR-0001 里「备份过期」那档要处理的问题——**而 Thinkback 那一档恰恰是「无机制故不宣称」的**（见 §6 裁决：这一项 OpenViking 不是缺 Thinkback 的强项，而是**双方都缺**）。

---

### 1.3 保留期 / TTL：**有，但只覆盖 3 个命名空间，语义记忆全部无 TTL**

**【源码事实】** TTL 子系统是真的，不是文档画饼：`openviking/ttl/`（adapter.py / internal.py / runtime.py / README.md）+ `openviking/scheduling/expiry/`（含 Lua 脚本、Redis 调度器）+ `openviking/config/ttl.py`。`openviking/ttl/README.md` 有 200+ 行精确的契约说明（Redis 必需、软删除语义、每小时窗口、失败退避上限 60 秒等）。

**但是覆盖范围极窄。**
**【源码事实】** `openviking/config/ttl.py:15-27`：

```python
class TTLIndexType(str, Enum):
    USER_EVENTS = "user_events"
    PEER_EVENTS = "peer_events"
    SESSIONS = "sessions"
```

`openviking/config/ttl.py:39-65` `classify_ttl_uri()` 精确匹配：
- `user/{uid}/memories/events[/...]` → USER_EVENTS
- `user/{uid}/peers/{peer_id}/memories/events[/...]` → PEER_EVENTS
- `user/{uid}/sessions[/...]` → SESSIONS
- **其它一律 `return None` → `EffectiveTTL.off(None)`**（`config/ttl.py:66-68`）

对照 `docs/en/api/16-memory.md:7-17` 的内置记忆类型表，**TTL 完全不覆盖的类型**：
`profile`、`preferences`、`entities`、`cases`、`trajectories`、`experiences`、`tools`、`skills` —— **全部长期语义记忆，一个都没有 TTL**。

只有 `events` 有。而 events 恰恰是**最应该留的**（审计轨迹），最不该留的 preferences/profile（隐私面最大的）反而没有。

**【文档声明】** `openviking/ttl/README.md:52-53` 明确承认 TTL 是软删除：

> "TTL is soft: searches and reads keep returning expired content until physical deletion."

**【文档声明】** `openviking/ttl/README.md:157-160` 还承认了两个泄漏面：

> "Rare late vectors may remain after directory recycling; once the directory index is removed, another TTL round is not guaranteed to find them. **No automatic orphan-vector repair is added.**"

**结论**：**OpenViking 的 TTL 是「会话/事件保质期」，不是「记忆保留期」。** Thinkback ADR-0010 的三段保留期（活跃/冷却/归档）在 OpenViking 里**没有对应物**。这一项 Thinkback 领先。

---

### 1.4 策略版本（记忆由哪版抽取规则产生）：**没有**

**【源码事实】** 记忆文件落盘时的元数据由 `openviking/session/memory/utils/memory_file_utils.py:75-131` `_serialize_with_metadata()` 生成，内容是 `MEMORY_FIELDS` 注释里的 JSON。字段来源是 `MemoryFile.to_metadata()`（`openviking/session/memory/dataclass.py:381-396`）：

```python
metadata = {key: value for key, value in dict(self.extra_fields).items() if key not in {"user_id", "user_ids", "_uri"}}
metadata.setdefault("version", 1)
metadata["content"] = self.content
... links / backlinks ...
metadata["memory_type"] = self.memory_type
```

即：**schema 字段 + content + links/backlinks + memory_type + 一个恒为 1 的 `version`**。

`extra_fields` 里唯一的运行期元数据是 **`last_update_trace_id`**（`openviking/session/memory/memory_updater.py:178` 与 `:2355`）——一个 trace id，**不是抽取规则版本，也不是策略版本**。

**【源码事实】** 全仓搜 `extractor_version|prompt_version|schema_version|rule_version|policy_version|generated_by`，在记忆路径上只有：
- `openviking/storage/queuefs/session_commit_msg.py:37` `memory_policy_version: int = 1` —— 这是**队列消息**里的版本，不是**记忆**上的；且 `:58-62` 表明 v0 只是"default-off 前后的兼容开关"。
- `openviking/storage/abstract_overview.py:42` `_METADATA_ORDER = ("directory", "source", "generated_by", "maintenance", "freshness")` —— 这是 **`.abstract.md` 目录摘要**的元数据（`generated_by.component` / `generated_by.trigger`），**只覆盖 L0/L1 摘要文件，不覆盖记忆正文**。

**结论**：**OpenViking 的记忆不携带"我由哪一版抽取规则/策略产生"。** 一条 2026-03 由 v0.5.1 抽取的记忆，在 v0.5.9 部署里**无法与 v0.5.9 抽取的记忆区分**。这是审计与合规场景的硬伤。Thinkback ADR-0009 领先。

**【补充证据 — 社区也在要这个功能，说明确实没有】**
**【源码事实】** GitHub open issue **#5745**「[Feature]: Deterministic source provenance tracking for long-term memory extraction and merge」，**2026-10-08 开，至今 open**。原文：

> "OpenViking currently lacks deterministic source provenance tracking throughout the memory lifecycle (`archive -> extract -> merge -> apply`). Specifically: 1. When memory is extracted from a session transcript (`archive`), raw transcript identities (message IDs, physical line ordinals, timestamps, and message content hashes) are **not preserved as immutable source metadata** on the resulting memory entries. 2. During multi-session memory merges (`merge`), prior source collections are either replaced or summarized away. After several consolidation iterations, memories become **ungrounded claims ("rootless facts")** that cannot be traced back to the exact session or tool receipt that produced them."

**这与 Thinkback ADR 里的"事实归属校验"是同一件事，OpenViking 是「feature request」状态。**

---

### 1.5 类型系统：**配置驱动注册表（打平），但类型 ↔ 策略无绑定（Thinkback 领先）**

**（a）加新类型不用改代码 —— 这一项 OpenViking 做对了，且做得好。**

**【源码事实】** `openviking/session/memory/memory_type_registry.py:41-108`：
- `_load_schemas()`（`:55`）先加载内置模板目录，再加载 `config.memory.custom_templates_dir`（`:66-84`），再用 `resolve_memory_templates_dir()` 的配置目录覆盖（`:86-99`）。
- `load_from_directory(dir_path, replace)`（`:169`）遍历 `*.yaml` / `*.yml`。
- `_parse_memory_type(data)`（`:239-281`）解析字段：`memory_type / description / fields / filename_template / content_template / embedding_template / directory / enabled / operation_mode / stage / peer_enabled / overview_template / abstract_template / directory_maintenance`。

内置模板 11 个 YAML 文件：`openviking/system_assets/memory/memory_templates/builtin/{events,trajectories,experiences,tools,cases,entities,preferences,skills,profile}.yaml` + `experimental_memory/{entities,profile}.yaml`。

**【源码事实】** 还有**运行时 CRUD API**：
- `openviking/server/routers/admin.py:795` `PUT /accounts/{account_id}/memory-templates/{memory_type}`（`:797-816`）
- `admin.py:819` `DELETE /accounts/{account_id}/memory-templates/{memory_type}`
- `admin.py:747` `GET /accounts/{account_id}/memory-templates`
- 全部标 `@require_auth_root_or_admin`

Studio 侧也有对应的管理页：`web-studio/src/features/admin/extraction-rules/components/memory-templates-page.tsx`。

**（b）但 account 级可编辑的类型是白名单，只有 4 个。**
**【源码事实】** `openviking/session/memory/account_templates.py:60-65`：

```python
EDITABLE_MEMORY_TEMPLATE_FIELDS = {
    "profile": ("content",),
    "events": ("event_name", "summary"),
    "preferences": ("topic", "content"),
    "entities": ("category", "name", "content"),
}
```

**（c）关键缺陷：类型与策略没有绑定。**
**【源码事实】** `openviking/session/memory/dataclass.py:245-279` `class MemoryTypeSchema(BaseModel)` 的**全部**字段：

```python
memory_type, description, fields, filename_template, content_template,
embedding_template, directory, enabled, operation_mode, stage,
peer_enabled, overview_template, abstract_template, directory_maintenance
```

**没有 TTL、没有保留期、没有抽取策略、没有访问规则、没有分类标签。** 一个新加的记忆类型在注册表里就是「目录 + 模板 + 字段」，**它继承不到任何治理策略**。

**【源码事实】** 唯一的「策略」载体 `MemoryPolicy`（`openviking/session/memory_policy.py:84-90`）只有 4 个字段：

```python
@dataclass
class MemoryPolicy:
    self_enabled: bool = True
    peer_enabled: bool = True
    memory_types: Optional[set[str]] = None
    enable_working_memory: bool = False
```

`memory_types` 是**白名单**（"这次 commit 允许抽哪些类型"），`enabled` 是**布尔开关**。**没有按类型的 TTL、没有按类型的保留期、没有按类型的敏感级别。** `_POLICY_KEYS = {"self", "peer", "memory_types", "working_memory"}`（`:17`）——**策略键集合是封闭的**。

**结论**：类型系统**打平**（都是配置驱动），但**类型 ↔ 策略绑定 OpenViking 没有**，Thinkback ADR-0012/0014 有。

---

### 1.6 事件契约幂等锚点：**记忆写入路径上没有**

**【源码事实】** `Idempotency-Key` 在全仓只出现在三处业务：
- `openviking/server/routers/compile.py:46` — compile 提交
- `openviking/service/compile_service.py:305,334,722,863` — compile 任务
- `openviking/service/external_task_service.py:222,272` — agent runtime 任务提交

**记忆抽取/写入路径（`extract_loop.py` / `streaming_memory_updater.py` / `memory_updater.py` / `content_write.py`）里没有任何幂等键。**

**【文档声明】** `docs/en/agent-integrations/16-capability-reference.md:423`（记忆写入相关的集成说明）：

> "Delivery is **at least once**. If the server accepts a write but its acknowledgement is lost, retrying can duplicate a message. **Stable `turn_id` metadata does not provide server-side idempotency.**"

**【文档声明】** `docs/en/context-compilation/01-overview.md:42` 主动划清了边界：

> "This is **not permanent submission history or a cross-instance exactly-once guarantee**."

**【源码事实】** 社区也确认：open issue **#2560**「Resource upload lacks a staging buffer — the fully automatic pipeline has **no idempotency guarantee**」（2026-06-11 开，open）；open issue **#5667**「Session message append is not idempotent: retrying after a lost response stores the turn twice」。

**【源码事实】** 唯一接近幂等的东西是**目录级 identity 字段**：`openviking/session/memory/dataclass.py:298-304`

```python
def identity_fields(self, *, include_peer_id: bool = True) -> tuple[str, ...]:
    """Return fields whose values determine the memory object's URI identity."""
    identity = ["peer_id"] if include_peer_id and self.peer_enabled else []
    uri_template = f"{self.directory}/{self.filename_template}"
    referenced = TemplateUtils.referenced_variables(uri_template)
    identity.extend(field.name for field in self.fields if field.name in referenced)
    return tuple(dict.fromkeys(identity))
```

这是**语义键（内容寻址到 URI）**，不是**事件锚点**。它能防「同一事实重复写两个文件」，但**不能防「同一事件被重放两次」**——重放会写进同一个 URI（后写覆盖），审计上无法分辨。

**结论**：**OpenViking 没有 Thinkback 那种「写入事件带全局唯一幂等锚点」的契约。** 这是硬差距。

---

### 1.7 诚实失败：**半有（且隐私净化那处是失败开放的）**

**（a）有的部分 —— 逐 URI 错误追踪做得不错。**
**【源码事实】** `openviking/session/memory/memory_updater.py:850-873`：

```python
class MemoryUpdateResult:
    def __init__(self):
        self.written_uris: List[str] = []
        self.edited_uris: List[str] = []
        self.deleted_uris: List[str] = []
        self.skipped_operations: List[SkippedMemoryOperation] = []
        self.errors: List[Tuple[str, Exception]] = []
```

`memory_updater.py:1026-1044` 在多处 `result.add_error(uri, ...)` 后 `return result`（**不静默吞掉**）；`:1391-1402` 写日志时带 `extra={"failed": ..., "skipped": ..., "degraded": bool(result.errors or result.skipped_operations)}`。

**【源码事实】** 抽取层还有**结构化 skip 码**：`openviking/session/memory/dataclass.py:185-215` `MemoryOperationSkipCode` / `MemoryOperationSkip`（`INVALID_PEER_ID` / `INVALID_RANGES` / `AMBIGUOUS_TARGET` / `NO_WRITABLE_TARGET` / `PAGE_ID_TYPE_MISMATCH` / `INVALID_URI_TEMPLATE_VARS`），用于 `extract_loop.py:83-86, 983-984, 1029-1030`。

**（b）但 `degraded` 只是日志标志，不是 API 契约。**
**【源码事实】** 全仓 `grep -rn "degraded"` 的命中**全部**是 `logger.*(..., extra={"degraded": True})` 形式（`openviking/metrics/`、`openviking/privacy/`、`openviking/ttl/`、`openviking/parse/`、`openviking/core/directories.py:421`）。**没有任何一个 HTTP 响应体里带 `degraded` 字段或 `degradation_reasons` 数组。**

对比 Thinkback：`degraded=true` + `degradation_reasons[]` 是**调用方可依赖的机器可读契约**。OpenViking 的等价物是「HTTP 200 + `status: "ok"` + 结果里没有告诉你哪条失败了」。

**（c）写路径没有「写后回读校验」。**
**【源码事实】** `openviking/storage/viking_fs/_ops.py:243-261` `write()`：

```python
async def write(self, uri, data, ctx=None) -> str:
    await self._ensure_access(uri, ctx, action=AclAction.WRITE)
    path = self._uri_to_path(uri, ctx=ctx)
    if isinstance(data, str):
        data = data.encode("utf-8")
    existed = await file_exists_before(self, path)
    result = await self._async_agfs.write(path, data)
    emit_file_change(uri, ctx, "modified" if existed else "added" if existed is False else None)
    await self._notify_post_write(uri, ctx)
    return result
```

**写完就返回，不回读校验。**（`grep -n "verify|read_back|readback" openviking/storage/content_write.py` 零命中。）

**（d）最要命的一处：隐私净化失败时「保留原文」，即失败开放。**
**【源码事实】** `openviking/privacy/sanitizer.py:337-371`：

```python
async def sanitize_for_write(self, content, *, ctx, uri, settings=None) -> str:
    """Apply automatic matching, keeping input on overflow or structure failure."""
    ...
    reason = "match_limit_exceeded"
    try:
        result = await self.sanitize(content, ctx=ctx, uri=uri, settings=settings, fail_on_match_limit=False)
        if not result.match_limit_exceeded:
            return result.content
    except InvalidArgumentError as exc:
        if exc.details.get("reason") != "privacy_structure_changed":
            raise
        reason = "privacy_structure_changed"
    self.write_failures[reason] += 1
    logger.error("privacy write kept original content ...")
    return content          # ← 保留原文！
```

**匹配数超限或结构变化时，把未脱敏的原文写进存储**，只记一条 error 日志。对比 `openviking/privacy/seal.py:60-63`（seal 路径是**失败关闭**的）：

```python
if privacy is None:
    # Callers fail closed on errors; never report unsealed text as sealed.
    raise FailedPreconditionError("Privacy configuration service is unavailable")
```

**同一个隐私子系统里，写入净化是 fail-open，seal 是 fail-closed。**

**结论**：**Thinkback 在这一项领先。** OpenViking 有"逐 URI 错误列表"（比多数同类强），但**没有 API 级 degraded 契约、没有写后回读、且隐私净化在边界情况下失败开放**——最后这一条直接违反 Thinkback ADR-0002「服务端判定权」的立意。

---

### 1.8 数据分类与敏感信息过滤：**有，而且机制上比 Thinkback 更完整**（OpenViking 领先）

**【源码事实】** `openviking/privacy/` 共 19 个文件、4439 行，是一个完整子系统：

| 能力 | 文件:行 |
|---|---|
| 敏感值抽取（写时） | `openviking/privacy/session_extractor.py`、`skill_extractor.py` |
| 占位符替换（seal） | `openviking/privacy/seal.py:47-79` `seal_texts()` |
| 读时还原 | `openviking/privacy/session_restore.py:39-50`、`skill_restore.py`、`restore.py` |
| 版本历史 | `openviking/privacy/models.py:60-93` `UserPrivacyConfigVersion`（`version / category / target_key / values / created_at / created_by / change_reason`） |
| 元数据 | `openviking/privacy/models.py:12-56` `UserPrivacyConfigMeta`（`active_version / latest_version / labels`） |
| 跨语言内容改写 | `openviking/privacy/content.py`（JSON/YAML 结构保持型字符串改写） |
| 已落盘内容的扫描修复 | `openviking/privacy/scan.py:65+` `scan_privacy_content()` |
| 规则检测（原生 Rust） | `openviking/privacy/rules.py:87-100` `prepare_privacy_extractor()`；`crates/ragfs/src/privacy_extractor.rs`、`privacy_matcher.rs` |
| 分类器 | `openviking/privacy/sanitizer.py:108` `PrivacySanitizer` |
| 数据策略（GLOBAL / frozen） | `openviking/privacy/data_policy.py:82-87` `UserDataPolicyService` |
| 校验 | `openviking/privacy/validation.py` |

**关键：写时净化确实挂在记忆写入路径上。**
**【源码事实】** `openviking/storage/content_write.py:271-280`：

```python
async def _sanitize_text(self, content: str, *, uri: str, ctx: RequestContext) -> str:
    if self._privacy_sanitizer is None:
        return content
    return await self._privacy_sanitizer.sanitize_for_write(content, ctx=ctx, uri=uri)
```

调用点 `:2752`（abstract-overview）、**`:2766`（`context_type_for_uri(uri) == "memory"` 分支——记忆正文）**、`:2778`/`:2782`/`:2786`（资源/技能 append/replace）。**记忆写路径是被覆盖的。**

**【源码事实】** 「什么内容不进记忆」的统一服务端判定确实存在：`openviking/privacy/service.py:54-59` 定义了类别常量：

```python
AUTO_CATEGORY = "auto"
AUTO_ENROLL_RULE_LABEL = "ov.rule"
SEALED_CATEGORIES = ("credential", AUTO_CATEGORY)
```

配合 `openviking/privacy/operations.py:22-27` `require_privacy_owner()`（跨用户引用直接 403，管理员也不行）与 `openviking/system_assets/user/GLOBAL_POLICY.md`（`default: deny` 的 YAML 规则 + "不要提取的内容"清单：闲聊/情绪、健康家庭请假、薪资绩效、密钥账号密码、未成结论的讨论）。

**【文档声明】** `docs/en/concepts/13-privacy.md:11-15`：

> "When enabled, extract sensitive values at write time and replace with placeholders; Auto-restore values at read time according to the content type; Provide version query, switching, and auditability"

**结论**：**在「敏感信息过滤」这一能力项上，OpenViking 领先 Thinkback。** Thinkback ADR-0002 是「数据分类四档 + 服务端判定权」——**分类**维度 Thinkback 更强（OpenViking 的 `category` 是隐私配置分类，不是数据分类分级）；但**脱敏-占位符-还原-版本-审计-跨用户拒绝**这条完整链路，OpenViking 做得更细。

**唯一败笔**：§1.7(d) 的 fail-open。

---

## 2. 它比 Thinkback 强在哪（如实写）

### 2.1 ACL：文件树级继承模型（比 Thinkback 细），**但只覆盖 `viking://resources/`**

**【源码事实】** `openviking/storage/acl.py`（692 行）：
- `:41-45` `class AclAction(str, Enum): READ = "read"; WRITE = "write"; MANAGE = "manage"`
- `:47-51` `class AclMode(str, Enum): NONE = "none"; INHERIT = "inherit"; RESTRICTED = "restricted"`
- `:31-39` `class AclLevel`（read=1 / write=3 / manage=7，位掩码）
- `:68-74` `class AclEntry: principal / level`
- `:102` `class DirectAcl` / `:136` `class EffectiveAcl`
- `:205-213` `acl_principals(ctx)` → `{user:{me}, user:*, group:{gid...}}`
- `:253-276` `acl_filter(ctx, action, denied)` → 向量库的 `RawDSL({"op": "must", "field": "acl_direct_grants", ...})`

**继承语义**（`docs/en/concepts/15-acl.md:44-48`）：

```
effective(node) = direct(node) + (acl_mode(node) == "restricted" ? empty : inherited(node))
```

**这是标准的文档协作模型（Google Docs 式）：目录授权向下继承，子节点可设 restricted 边界切断继承。** Thinkback 的 namespace filter 是**平面的命名空间谓词**，没有继承、没有 restricted 边界、没有"direct vs inherited vs effective"三视图。

**但有三个必须说清的限制：**

1. **ACL 只作用于共享资源。**
   **【源码事实】** `docs/en/concepts/15-acl.md:9-17`：

   ```
   ## Supported URIs
   ACL applies only to shared resources:
       viking://resources/...
   ```
   并且明确：`viking://user/{user_id}/resources/...` 是私有的，**不接受 ACL**。

   **即：ACL 不覆盖记忆（memories）。** 记忆的隔离靠的是 user 命名空间本身，不是 ACL。

2. **默认关闭。**
   **【文档声明】** `docs/en/api/12-acl.md:64`：

   > "The account's `acl.enabled` **defaults to false**: namespace rules apply and ACL is ignored for access decisions. When enabled, the shared root permanently grants `user:* = manage`."

   **也就是说 ACL 这套精细模型，默认部署里根本不生效**——此时靠 namespace 规则。

3. **ACL 与异步索引不同步。**
   **【文档声明】** `docs/en/api/12-acl.md:66`：

   > "ACL stays in the context index and follows existing asynchronous processing and wait semantics. **Temporary inconsistency is accepted.**"

   **这是一条明确的、有文档承认的短暂不一致窗口。**

**结论**：**模型本身 Thinkback 弱（无继承、无 restricted、无 effective 三视图），但落地范围窄（只有 resources）+ 默认关 + 承认短暂不一致。** 综合看：**ACL 机制设计 OpenViking 强，ACL 的实际覆盖度 OpenViking 弱于它的模型给人的印象**。Thinkback 的"不提供 namespace 安全隔离"这点上，OpenViking 确实强（见 §2.2）。

### 2.2 多租户：**OpenViking 明显强**，这是它最硬的护城河之一

**【源码事实】** 三层隔离：

**（a）路径级租户隔离（物理隔离，不是过滤）**
**【源码事实】** `openviking/storage/viking_fs/_access.py:943-958`：

```python
def _uri_to_path(self, uri: str, ctx: Optional[RequestContext] = None) -> str:
    """Map virtual URI to account-isolated AGFS path.
    Pure prefix replacement: viking://{remainder} -> /local/{account_id}/{remainder}.
    No implicit space injection — URIs must include space segments explicitly.
    """
    real_ctx = self._ctx_or_default(ctx)
    account_id = real_ctx.account_id
    ...
    safe_parts = [self._shorten_component(p, self._MAX_FILENAME_BYTES) for p in parts]
    return f"/local/{account_id}/{'/'.join(safe_parts)}"
```

**跨租户不是靠 WHERE 过滤，是靠文件系统路径前缀。** 这比"漏传 where 即全库可见"（memU）强一个数量级。

**（b）user 级隔离 + GLOBAL 委托受控**
**【源码事实】** `openviking/storage/viking_fs/_access.py:185-225` `authorize_read()`：
- GLOBAL 角色必须指定**单一** owner（`:208-210` 抛 `GLOBAL_ACCESS_DENIED`）
- `ctx.data_access.owner_user_id` 锁定（`:212-214`）
- GLOBAL 跨用户读必须落在 `memories/resources/peers/skills` 范围（`_snapshot.py:65-72`）
- GLOBAL 只能读，不能写（`_access.py:439-440`：`"Delegated GLOBAL access is read-only"`）

**（c）身份与认证**
**【源码事实】** `openviking/server/identity.py:26-44` `class Role`：`ROOT / ADMIN / USER / GLOBAL`，支持自定义角色注册与**token 降级白名单**（不是靠 privilege rank 比较）。`openviking/server/oauth/`（provider.py / router.py / otp.py / storage.py）提供 OAuth + OTP。`openviking/server/account_stores/` 有 file / sql / redis_mysql / http 四种实现。

**【文档声明】** `docs/en/concepts/11-multi-tenant.md:1-3`：

> "OpenViking multi-tenancy does not mean 'deploy one isolated server per team.' A single OpenViking Server uses `account` and `user` identity boundaries to control data sharing and isolation."

**结论**：**多租户这一项 OpenViking 明显领先 Thinkback。** Thinkback 的 namespace filter 不提供安全隔离——这是一个真实且重要的差距，Thinkback 若面向企业多租户场景必须补。

**但一个 OpenViking 自己也承认的坑**（open issue **#2351**，2026-06-01 开，open）：
> 「[Bug]: Account/user created on one instance is invisible to other instances in multi-instance deployment」

**多实例部署下的身份可见性有已知 bug 且未修。** 这是选型时必须知道的。

### 2.3 `usage_audit` 模块完整度：**高于 Thinkback 的 `ins_admin_audit` + `TaskEntry`**

**【源码事实】** `openviking/observability/usage_audit/` 目录（16 个文件）：

| 文件 | 行数 | 作用 |
|---|---|---|
| `store.py` | 96 | Protocol 定义（SQLite + PG 两实现） |
| `sqlite_store.py` | ~900 | SQLite 实现 |
| `postgres_store.py` | ~800 | PG 实现 |
| `schema.py` | 102 | SQLite schema（`SCHEMA_VERSION = 5`） |
| `postgres_schema.py` | ~100 | PG schema |
| `sql/001_usage_audit_postgres.sql` | — | 建表脚本 |
| `sql/002_usage_audit_deletion_fence.sql` | — | **删除栅栏迁移脚本** |
| `projection.py` | ~300 | 事件 → 投影 |
| `worker.py` | ~200 | 后台批量写 |
| `inventory.py` | ~100 | 当前数据量快照 |
| `README.md` | ~500 | 完整口径文档 |
| `subscriber.py` / `runtime.py` / `api_service.py` / `time.py` | — | 接线 |

**多后端一致性做得很扎实**：
**【源码事实】** `openviking/observability/usage_audit/README.md:149-159`：

> "四类投影的累加和裁剪在同一事务中完成，并使用 **account 级事务 advisory lock** 协调多实例写入与删除。… 删除还会在同一事务中递增共享删除版本并保存账号或用户范围的 **fence**。事件入队时捕获 writer 已观察到的版本；其他实例随后写入旧队列时会先比较版本，**拒绝已删除范围的旧事件**，再生成投影。判断不依赖事件时间或机器时钟。… fence 不随投影保留策略或账号数据删除而清理，**以防止旧队列重新写回**。"

**这是分布式环境下防「删除后旧队列复活」的正确设计**，Thinkback 的审计账本没有对等物。

**【源码事实】** `delete_data` 在三处实现：
- `openviking/observability/usage_audit/store.py:29`（Protocol）
- `openviking/observability/usage_audit/sqlite_store.py:137-165`（事务内删 4 张表，返回 `dict[str,int]`）
- `openviking/observability/usage_audit/postgres_store.py:396`
- `openviking/observability/usage_audit/runtime.py:39-42`

**【源码事实】** 保留策略也在：`usage_retention_days`（默认 14）、`audit_retention_days`（默认 7）、`audit_retention_per_account`（默认 1000）——`README.md:59-61`。

**但是——这是关键的「但是」：**

**`request_audit` 审计的是「HTTP 请求」，不是「记忆变更」。**
**【源码事实】** `openviking/observability/usage_audit/schema.py:83-100` 的 `request_audit` 表字段：`request_id / account_id / user_id / method / route / api_type / status_code / duration_ms / error_code / error_message / error_details / created_at`。

**没有**：内容摘要、变更前后 diff、涉及的 URI、策略版本、擦除档位。
**【文档声明】** `README.md:245-256` 明确说明「上下文提交热力图」的来源是 4 个写路由的 `2xx/3xx` 计数（`POST /api/v1/resources`、`/api/v1/skills`、`/api/v1/sessions/{id}/messages`、`/api/v1/sessions/{id}/commit`）——**只是计数，不是逐条记忆变更记录**。

**结论**：**OpenViking 的审计是「谁在什么时候调了哪个 API、成功了没有」——是运维/用量审计。Thinkback 的项目级审计账本是「哪条记忆被哪条策略、按哪一版规则、擦到哪一档」——是治理审计。两者不重叠。** 但**基础设施层面（多后端一致性、删除栅栏、事务 advisory lock、异步投影、保留裁剪）OpenViking 明显更成熟**，Thinkback 若要做项目级审计账本，可以借鉴这套工程模式。

### 2.4 「知识 + 记忆 + 技能统一在一个 `viking://` 文件系统」：**产品叙事上 OpenViking 更强，且这是它最大的优势**

**【文档声明】** `README.md:49-51`：

> "Most agent memory is a black box: text goes in, embeddings come out, and **nobody can see what was actually stored**. OpenViking organizes context as a virtual filesystem under `viking://` instead. Agents navigate it like files — `ls`, `tree`, `read`, `write`, `grep` — and you can open any directory to inspect and edit what your agent knows. **Every directory carries a generated summary**, so agents can scan summaries first and decide what to read."

**【文档声明】** `README.md:56-62` 四条 "Why"：一个文件系统装下三者 / 搜目录而非搜全索引 / **先读摘要再读原文** / **会话变成可读文件**。

**「先读摘要再读原文」（L0/L1/L2 三层）确实是真实实现，不是话术：**
**【源码事实】** `openviking/storage/abstract_overview.py:42` `_METADATA_ORDER = ("directory", "source", "generated_by", "maintenance", "freshness")`；`:147-164` 校验 `generated_by` 必须含 `component` 与 `trigger`；`:532+` `render_abstract_overview()`。`openviking/storage/viking_fs/_semantic.py:755` 与 `openviking/service/fs_service.py:619` 在建目录时生成 `generated_by` 元数据。

**Studio：确实存在，且覆盖了「让人看见记忆」的完整需求。**
**【源码事实】** `web-studio/src/routes/` 下的页面清单：`memories.tsx`、`arranger/`（记忆编排）、`filesystem/`、`permissions/`（权限管理）、`compile/`（含 `new.tsx` 与 `tasks/`）、`sessions/`、`retrieval/`、`agent-experience/`、`monitoring/`、`request-logs/`、`tasks/`、`admin/`、`skills/`、`directory/`、`playground.tsx`、`usage.tsx`。`web-studio/src/features/` 下有 `admin/{account-configuration, extraction-rules, gateway, groups, server-configuration, spaces, users, vikingbot}` 与 `resource-acl/`。

**`ov compile` 存在，但定位要辨析清楚。**
**【文档声明】** `docs/en/context-compilation/01-overview.md:3-5`：

> "`ov compile` reads documents, notes, web pages, or session records from OpenViking and uses a Skill to organize them into a **Wiki, knowledge graph, daily report, or other output** stored in OpenViking."

**【源码事实】** `crates/ov_cli/src/commands/compile.rs:31-62`（`ov compile create --compile-name ...` / `ov compile --compile-name ...`）；`openviking/service/compile_service.py:691 create_compile_task()` / `:1277 get_run()`；HTTP 路由 `openviking/server/routers/compile.py`；`openviking/service/rule_service.py:565 create_compile()` / `:664 _compile()`（编译「规则」）。

**辨析**：`ov compile` 是**内容编排工具**（把资料变成 wiki/图/报告），**不是记忆治理工具**。它让资料**可见**，但**不回答「这条记忆是谁写的、为什么被保留、擦掉会怎样」**。

**结论**：
- **产品叙事：OpenViking 更强。** Thinkback 的「治理控制平面」是一句工程定位；OpenViking 的「一个文件系统装下你 Agent 知道的一切 + Studio 可视化 + 目录摘要」是一句**用户能立刻理解、能立刻看见**的产品承诺。**在争取用户注意力上，Thinkback 目前是输的。**
- **但「让人看见记忆」≠「让人能治理记忆」。** Thinkback 缺的确实是可视化；但 OpenViking 的可视化不解决 Thinkback 的核心问题（可证明的擦除、策略版本、幂等锚点、degraded 契约）。**这既是 Thinkback 的短板，也是 Thinkback 的机会——Thinkback 应该补一个 Studio，而不是跟 OpenViking 比文件系统。**

---

## 3. AGPL-3.0 的实际约束

### 3.1 许可证结构（**不是单一 AGPL，有分目录例外**）

**【源码事实】** `LICENSING.md:5-7`：

> "The default license for this repository is **AGPL-3.0**, which covers the OpenViking core server (`openviking/`, `openviking_gateway/`, `openviking_cli/`), frontends (`frontend/`, `web-studio/`), VikingBot (`bot/`), and any directory not explicitly listed below."

**【源码事实】** `LICENSING.md:11-25` 的 Apache-2.0 例外：
- `sdk/`（python / typescript / go）
- `crates/ov_cli/` 与 `npm/cli/`
- `crates/ragfs/` 与 `crates/ragfs-python/`
- `agent-plugins/`
- `examples/`（`examples/hermes-plugin/node/` 单列）
- `integrations/frameworks/langchain/`

**【源码事实】** `LICENSING.md:29-34` 的 MIT 例外：
- `examples/hermes-plugin/`（排除 node/）
- `integrations/frameworks/microsoft-agent-framework/`

**【源码事实】** 我逐个读了 LICENSE 文件头：
- `LICENSE`（661 行）= GNU AGPL v3，版权行 "Copyright (C) 2007 Free Software Foundation, Inc."（**标准 FSF 模板**）
- `sdk/python/LICENSE`、`sdk/typescript/LICENSE`、`sdk/go/LICENSE` = "Apache License, Version 2.0, January 2004"（**标准 Apache 模板**）
- `crates/ragfs/LICENSE`、`crates/ov_cli/LICENSE` = 同上 Apache 2.0

**【源码事实】** 版权持有者是真实实体：`openviking/server/mcp_endpoint.py:1`、`openviking/storage/acl.py:1`、`openviking/ttl/adapter.py:1` 等文件头均为：

```python
# Copyright (c) 2026 Beijing Volcano Engine Technology Co., Ltd.
# SPDX-License-Identifier: AGPL-3.0
```

**没有 CLA、没有 steward 权利保留条款、没有自定义非 OSI 条款**（`grep -ni "cla|contributor license|dco|sign-off" CONTRIBUTING.md` 只命中 "C++17 compiler"、"Common Vulnerability Scoring System" 等无关词）。**没有 Sustainable Use / Elastic / BSL / SSPL 式的附加限制。**

**关键发现**：`crates/ragfs/`（Rust RAGFS 内核，含 `privacy_extractor.rs`、`privacy_matcher.rs`、`global_policy/`、`crypto/`）是 **Apache-2.0**，不是 AGPL。**这是 Thinkback 唯一可以直接依赖而不触发 copyleft 的实质代码路径**——但它只是存储/文件系统内核，没有治理语义。

### 3.2 三种使用方式的义务对比

**【源码事实】** AGPL v3 §13 的核心义务是：**若你修改了程序，让用户通过网络与之交互，你必须向这些用户提供修改后版本的完整源码**。

| Thinkback 的用法 | copyleft 义务 | 判断 |
|---|---|---|
| **A. 只做 HTTP 客户端**（Thinkback 作为客户端调 OpenViking Server） | **无义务**。Thinkback 不分发 OpenViking 代码，只是通过网络调用它。AGPL §13 的触发是「修改了程序并让用户通过网络交互」——**Thinkback 没修改 OpenViking**。 | ✅ **最干净** |
| **B. 独立进程部署 OpenViking Server**（Thinkback 与 OpenViking 各自跑，Thinkback 调其 API） | **无义务**。AGPL 的网络条款约束的是「被修改的作品」；OpenViking 未被修改，且你未把它与自己的作品合并。**类比**：Thinkback 用 AGPL 的 PostgreSQL 不会变成 AGPL。 | ✅ **可行** |
| **C. 把 OpenViking 代码复制/改写进 Thinkback**（"基于它重构"） | **触发**。修改后的整体必须以 AGPL-3.0 分发，Thinkback 自己的代码也要 AGPL；且必须提供完整对应源码 + 安装信息。 | ❌ **不可接受** |
| **D. 把 OpenViking 作为 Python 依赖 import 进 Thinkback**（同一进程） | **触发**。AGPL §13：即使不分发二进制，只要「让用户通过网络与修改后的版本交互」，就必须向网络用户提供源码。Thinkback 若保持闭源 SaaS 并内嵌 OpenViking，**违反 §13**。 | ❌ **不可接受** |
| **E. fork OpenViking 改造成 Thinkback** | **触发**，且改动必须公开。 | ❌ **不可接受** |

**补充事实**：
**【源码事实】** `README.md:440` 明确声明主项目是 AGPLv3；`README.md:358`："Run the open-source server in your own environment under AGPLv3. It requires **no activation key**."
**【文档声明】** 商业版是 BYOC/私有部署 + license key（`README.md:379`），**开源版本身无 license 限制**——即 AGPL 是这个项目自愿选的，不是被收购后加的。

**【源码事实】** SDK 是独立的轻量 HTTP 客户端：
`sdk/python/pyproject.toml`：
```toml
name = "openviking-sdk"
license = { text = "Apache-2.0" }
requires-python = ">=3.8"
dependencies = ["httpx>=0.25.0"]
```
`sdk/python/README.md:5-7`："It avoids the heavier local-runtime, server, and CLI dependencies from the main `openviking` package."

**即：Thinkback 可以 `pip install openviking-sdk`（Apache-2.0，只依赖 httpx），把它当一个纯 HTTP 后端用，零 copyleft 义务。**

### 3.3 裁决

> **Thinkback 可以参考它的设计吗？**
> **可以。** 许可证不禁止参考设计、阅读源码、研究架构。AGPL 甚至明确允许学习与借鉴。**但要注意：把 OpenViking 的具体代码片段抄进 Thinkback（哪怕只抄一个函数），那一小段就变成 AGPL 作品了**（AGPL §10 的「更大作品的授权」条款：更大作品可以采用其他许可，但被包含的部分必须保持 AGPL）。**实务建议：参考架构与思想，不抄代码；若要抄，改写为自己的实现并留下独立创作记录。**

> **可以直接依赖它的代码吗？**
> **可以，但仅限三条路径，且推荐第一条：**
> 1. ✅ **依赖 Apache-2.0 的 `openviking-sdk`（Python/TS/Go）作为 HTTP 客户端** —— 零 copyleft 义务，最干净。**这是 Thinkback 与 OpenViking 集成的推荐方式。**
> 2. ✅ **独立部署 OpenViking Server，Thinkback 通过 HTTP 调它** —— 各自独立进程，不触发 §13。**这也意味着 Thinkback 可以把 OpenViking 当「一个后端实现」，保持自己的许可。**
> 3. ⚠️ **依赖 Apache-2.0 的 `crates/ragfs`** —— 可以，但要意识到它只是存储内核，没有治理语义，价值有限。
>
> **绝对不可以**：把 `openviking/`（AGPL 核心）代码复制进 Thinkback，或把 OpenViking 作为 Python 依赖内嵌进闭源 Thinkback 服务。

**给 Thinkback 的具体建议**：**不要 fork、不要 vendor、不要 pip install `openviking` 核心包。** 如果要用 OpenViking 做后端对照实验或做互操作，走 `openviking-sdk` 或直接用 HTTP API。

---

## 4. 它的 benchmark 目录

### 4.1 目录结构（**比 memU 丰富，且结构更规范**）

**【源码事实】** `benchmark/` 下 15 个子目录：

| 目录 | 内容 |
|---|---|
| `locomo/` | LoCoMo 评测，**7 个被测系统并列**：`vikingbot/`、`openviking/`、`openclaw/`、`hermes/`、`claudecode/`、`mem0/`、`supermemory/`。每个子目录有 `eval.py` / `import_to_ov.py` / `judge.py` / `stat_judge_result.py` / `run_full_eval.sh` |
| `longmemeval/openviking/` | LongMemEval：`import_to_ov.py` / `run_eval.py` / `judge.py` / `stat_judge_result.py` / `longmemeval_prompts.py` |
| `memory_organization/` | **OpenViking 自己的记忆组织方案 A/B 评测**（见 §4.2） |
| `aml/` | Agent Memory Leaderboard 适配器：`server.py`（AML Add/Search API）+ `eval/run_public.py` + `eval/evaluate.py` |
| `RAG/` | RAG 评测（`run.py` / `src/` / `config/`） |
| `document_understanding/` | OmniDocBench / PureDocBench |
| `custom/`, `skillsbench/`, `cuvs/`, `vectordb_perf/`, `retrieval/grep/` | 其它 |
| `policy_optimization_real_llm_e2e.py`, `vector_config.py` | 顶层脚本 |

**【文档声明】** `benchmark/README.md:5-8`（很对的一处自省）：

> "**Memory evaluation and RAG evaluation are different. Do not use RAG to evaluate memory.**
> - Memory: conversation history → session messages and commit → persistent memory extraction → recall by user / Peer → answer.
> - RAG: source material → `add_resource` → search `viking://resources` → read documents → answer."

**并且给出了防污染的具体建议**（`benchmark/README.md:20-24`）：用独立测试账号、避免 RAG 默认的 `all`/`del` 递归删除根目录、批量评测限制并发。

### 4.2 自己的记忆组织方案（`benchmark/memory_organization/models.py`）

**【源码事实】** `benchmark/memory_organization/models.py`（**仅 67 行**，我全读了）：

```python
_FACT_RE = re.compile(r"\[(F\d{2})\]")

@dataclass(frozen=True, slots=True)
class OrganizationCase:
    case_id: str
    category: str
    canonical_topics: tuple[str, ...]
    initial_files: dict[str, str]
    expected_files: dict[str, tuple[str, ...]]
    expected_replacements: dict[str, str]
    max_fact_lines_per_file: int | None = None
```

**这是「文件组织质量」的评测模型，不是「记忆治理」的评测模型。**

**评测什么**（`benchmark/memory_organization/grader.py:12-28` 的 `Grade`）：

```python
content_organization_success: bool
organization_success: bool
file_tree_accuracy: float
fact_recall: float
placement_precision: float
replacement_accuracy: float
duplicate_fact_count: int
altered_fact_count: int
unexpected_fact_count: int
misplaced_fact_count: int
missing_fact_count: int
unexpected_file_count: int
```

**方法论亮点**（`benchmark/memory_organization/README.md:6-31`）：
- **两个正交指标**：`organization_action_success`（该合的合了/该拆的拆了）与 `information_integrity`（每条事实**恰好出现一次**）。README 明确解释为什么分开：「The action metric is deliberately structural. Missing, duplicated, or misclassified content is reflected only by information integrity, keeping the two metrics independent.」
- **自治（autonomous）测试集**：**期望的组织结构只存在于 grader 里，不暴露给模型**。`AutonomousProvider` 继承生产的 `SessionExtractContextProvider` 且 `instruction()` 不变，暴露完整的生产 YAML schema 注册表（`README.md:13-16`）。
- **不可变事实标记**：`[F01]` 这样的 marker 让 grader 能确定性检查「最终位置 / 保留 / 重复 / 删除 / 规范替换」（`README.md:44-46`）。
- **诚实披露旧结果作废**：`README.md:39-43` 明确说「older guided result artifacts explicitly disclosed target groupings and must not be used as evidence of autonomous planning quality」——**主动声明哪些历史结果不能用**，这是很好的科研纪律。

**它回答的是**：*「抽取出的记忆，模型能不能自己把它组织成合理的文件结构而不丢事实、不重复事实？」*

**它不回答**：*「记忆的擦除能不能被证明？保留期到了会不会真的消失？抽取规则换了旧记忆能不能追溯？」*

### 4.3 与 Thinkback 的 `tests/script/eval_engine_comparison.py` 能否共用方法论？

**能，但只能共用「外壳」，不能共用「被测对象」。**

**可共用的部分：**
1. **LLM-judge 提示词与评分口径。** **【源码事实】** `benchmark/locomo/vikingbot/judge.py:29-56` 的 `ACCURACY_PROMPT`：二元 CORRECT/WRONG + 「be generous with your grading」+ 时间类问题允许等价表述 + 只输出 JSON。**这是一套成熟的、跨系统复用的 judge**（vikingbot / openclaw / claudecode / hermes / mem0 / supermemory / longmemeval 各有一份 `judge.py`，`benchmark/locomo/` 下 5 个独立副本）。
2. **LoCoMo 1986 QA / 5 类别的题目分类**（`benchmark/locomo/mem0/README.md:22-27`）：single-hop / multi-hop / temporal / world-knowledge / adversarial。
3. **"导入 → 召回 → 回答 → judge → 统计" 的五段式管线**（`benchmark/README.md:31-40` 的 VikingBot 一键脚本）。

**不能共用的部分：**
- **Thinkback 的 `eval_engine_comparison` 比的是「引擎能力」（召回质量），OpenViking 的 `memory_organization` 比的是「文件组织质量」。** 两者测的是不同层。
- **OpenViking 的组织评测有一个 Thinkback 必须自己做的关键前提**：它用**不可变 `[Fnn]` marker**让 grader 确定性判定「事实没丢没重复」。**Thinkback 若要评测「记忆治理」，必须建立等价的可判定标记体系**——因为「擦除后还在不在」「保留期到了删没删」这类问题，**LLM judge 是判不准的**（判"某条记忆是否已被擦除"需要的是**确定性检查**，不是语义判断）。
- **反过来，OpenViking 的评测体系里完全没有 Thinkback 最关心的那类实验**：没有一个 benchmark 测「擦除后可证明性」「保留期到期」「策略版本可追溯」「幂等重放不重复」「degraded 语义」。

**结论**：**方法论可共用（judge 提示词 + 五段式管线 + LoCoMo 题目分类），评测对象不可共用。Thinkback 需要自己建一套「治理能力」的确定性评测**（这恰好是 Thinkback 相对 OpenViking 的差异化空间）。

---

## 5. 成熟度与风险

### 5.1 仓库元数据（`gh api repos/volcengine/OpenViking`，实测）

```
43675 stars | created 2026-01-05 | pushed 2026-12-15 | Python
open_issues 1905 | license AGPL-3.0 | archived false | fork false
desc: Self-evolving Context Database for AI Agents. Unify Agent Memory, Knowledge RAG and Skills.
```

**修正一个常见误解**：1905 是 **open issues + open PRs 的合计**，不是纯 issue 数。实测拆分：
- **open issues = 586**
- **open PRs = 1319**
- **closed issues = 1543**

**这不是"七个里第二多"，而是"PR 队列极长"**——1319 个未合并 PR 说明 review 吞吐是瓶颈，也说明贡献者极多。

### 5.2 Release 节奏（实测 `gh api repos/.../releases`）

**非常密集，但仍是 pre-1.0**：

| Tag | 发布日 |
|---|---|
| `v0.5.9` | 2026-12-14 |
| `v0.5.8` | 2026-12-07 |
| `v0.5.7` | 2026-12-01 |
| `v0.5.6` | 2026-11-24 |
| `v0.5.5` | 2026-11-13 |

**约 6-8 天一个 minor**。同时并行发布 `python-sdk@0.1.x`（每天）、`cli@0.5.x`、`react@0.5.0`、`openviking-superagent@0.5.8-final-preview`（**带 `-final-preview` 后缀的预发布版**）。

**判断**：**发布节奏健康，但版本号 `0.5.x` + `-preview` 标签说明 API 仍在变。** 依赖它做生产集成需要 pin 版本。

### 5.3 Contributor 分布（实测）

```
qin-ctx|392  ZaynJarvis|280  t0saki|258  zhoujh01|189  r266-tech|170
yufeng201|151  MaojiaSheng|133  ehz0ah|112  yeshion23333|110  baojun-zhang|108
```

**前 10 人贡献 1900+，第一名 392。** 头部集中但不是单点（ByteDance 官方 + 社区混合）。

### 5.4 Issue 严重项（实测 `gh api search/issues`）

**没有任何 security 标签的 open issue**（`label:security` → 0）。`label:urgency:fatal` → 1 条（#2351 多实例身份不可见）。`label:urgency:bug` → 1 条。

**但 586 个 open issue 里有实质性的**（我逐条读了标题与正文）：

| # | 状态 | 日期 | 内容 | 与 Thinkback 的相关性 |
|---|---|---|---|---|
| **#5745** | open | 2026-10-08 | **确定性来源溯源缺失**：`archive→extract→merge→apply` 全链路无 provenance，多次合并后记忆变成 **"rootless facts"** | **直接对应 Thinkback 的"事实归属校验"**。OpenViking 侧是 feature request |
| **#2560** | open | 2026-06-11 | **资源上传无幂等保证** | 直接对应 Thinkback 的 `event_id` |
| **#5667** | open | 2026-11-08 | **Session message append 不幂等**：丢失响应后重试会**存两遍** | 同上 |
| **#7488** | open | 2026-11-12 | 多输出合并回执中，别名源消失 | 合并回执可靠性 |
| **#7686** | open | 2026-11-14 | 含 `#` 的 Experience URI **永远无法获得血缘归属** | 溯源 |
| **#9284** | open | 2026-12-11 | **[Feature] 多 Agent 宿主的记忆溯源**：哪个 actor 写了这条记忆 | 溯源 |
| **#8775** | open | 2026-12-02 | **[Feature] `peer_scope` 白名单**：命名信任组而非全有或全无 | 隔离粒度 |
| **#2351** | open | 2026-06-01 | **多实例部署下账号/用户跨实例不可见** | **生产部署风险** |
| **#9320** | open | 2026-12-14 | **OpenCode 对新消息复用陈旧召回** | 记忆新鲜度 |
| **#6320/#9273** 等 | open | 2026-12 | SuperAgent 交付缺内容、worker 交接不校验本机可用性 | 可靠性 |

**判断**：**#5745 + #2560 + #5667 三条合起来，正好是 Thinkback 三项核心承诺在 OpenViking 的镜像缺口。** 社区已经用 issue 投票承认了这些缺口存在。

### 5.5 `SECURITY.md` 说了什么

**【源码事实】** 全文很短（1691 字节），核心是：

> "If you discover potential security issues in the project, or believe you may have found a security issue, please notify the **ByteDance security team** through our [security center](https://security.bytedance.com/src) or [vulnerability reporting email](mailto:src@bytedance.com). **Please do not create public GitHub Issues.**"

- 评估标准：**CVSS 3.1**
- 流程：ByteDance 安全响应中心处理，官方 bug bounty 政策
- 承诺：修复前不公开细节；漏洞研究员在自己网站发布前会被联系

**判断**：**这是标准的、合格的企业级安全响应流程。** 比 Thinkback 可能有的水平更高（有大厂 SRC 与 bug bounty）。

**但注意**：漏洞私报渠道 ≠ 有安全审计。有 `security` 标签（0 条 open）说明他们用标签分类过安全 issue。

### 5.6 `CONTRIBUTING.md` 的安全要求（**这块质量很高，值得 Thinkback 抄**）

**【源码事实】** `CONTRIBUTING.md:175-206` "Security Requirements"，开头就诚实地声明：

> "These requirements define the security boundaries that OpenViking changes must preserve. They are **review and remediation requirements, not a claim that every existing feature or released version already satisfies them**."

**这个自我限定极其诚实——明确承认现存版本可能不满足。**

三条边界：
1. **不可信输入不得变成可执行命令**（`:177-190`）：要求用服务端控制的可执行文件 + 结构化参数、选项终止符、隔离环境，"A working directory, prompt instruction, or command denylist is not a sandbox."
2. **远程操作不得访问任意服务端文件**（`:192-205`）：要求在**实际执行层**强制包含性检查，"Checking only the original path string or a caller's initial directory is insufficient."
3. **验证与报告**（`:207-214`）："a successful normal request alone does not establish isolation."

**这条"不宣称现存版本已满足"的措辞，是 Thinkback 的"诚实失败契约"最值得学的表达方式。**

### 5.7 是否适合作为生产依赖

| 维度 | 判断 |
|---|---|
| 维护活跃度 | ✅ **极好**。日级 push，周级 release，10 个核心贡献者，1319 个 open PR |
| 代码规模 | ⚠️ **2401 个 .py**，加上 Rust crates（`crates/ragfs`、`crates/ov_cli`、`crates/ov_svr`）、TS 前端（`frontend/`、`web-studio/`）、Go SDK、bot。**依赖面巨大** |
| 测试 | ✅ 有 `.github/workflows/_test_full.yml` / `_test_lite.yml` / `api_test.yml` / `gateway-e2e.yml` 等；`tests/` 下 53 个子目录；CONTRIBUTING 有明确测试纪律（"Do not add a new unit test or test file by default"——**这条纪律是好的，说明测试不膨胀**） |
| 文档 | ✅ **异常完整**：`docs/en/` + `docs/zh/` 双语，`docs/en/api/` 22 个文件，`docs/en/guides/` 30 个文件，**每个 API 都有完整参考**。质量明显高于一般开源项目 |
| 版本稳定 | ⚠️ **0.5.x + preview 标签**，API 仍在变。集成需 pin 版本 |
| 已知严重 bug | ⚠️ **#2351 多实例身份不可见**未修——多实例生产部署前必须验证 |
| AGPL 约束 | ⚠️ 见 §3。**SDK 是 Apache-2.0，是干净的集成点** |
| 生产依赖结论 | **可以，但只应通过 `openviking-sdk`（Apache-2.0）或 HTTP API 集成；不要 vendor 核心代码；单实例部署为主，多实例需先验证 #2351** |

---

## 6. 明确裁决

### 6.1 竞争关系还是互补关系？

> **表面竞争，实质互补——但竞争面在「可见性叙事」这一块，且 Thinkback 目前在这块是输的。**

**【源码事实】** 两者打的都是同一个靶子：
- Thinkback：「记忆系统不可见、不可控」→「记忆治理控制平面」
- OpenViking（`README.md:49`）：「Most agent memory is a black box… nobody can see what was actually stored」

**但实现路径完全相反**：
- OpenViking 的答案是「**把记忆变成文件**」——可见性靠**数据模型的透明**（记忆就是 Markdown 文件，就在 `viking://` 下，Studio 能点开）
- Thinkback 的答案是「**把记忆变成受控对象**」——可见性靠**契约的显式**（每条记忆带策略版本、每个操作带幂等锚点、每次擦除带回执）

**这两个答案可以叠加，而且叠加起来才是完整的。** 但**在今天这个时间点上，一个企业团队要选一个**，结论是：

### 6.2 如果一个企业团队今天要做「可治理的 Agent 记忆基础设施」，他们会选谁？

**【推断，基于 §1-§5 的源码证据】**

**大概率选 OpenViking —— 如果他们的核心诉求是「让 Agent 记得住、看得见、多租户不串」。**
理由：OpenViking 有 43675 stars、ByteDance 出品、DolphinBench 475/600（79.2%）的公开成绩（`README.md:120-126`）、完整的 Studio + 文档 + 多后端（SQLite/PG/Redis/MySQL）、真正可用的 ACL 和多租户。**这是能直接上生产的。**

**但如果这份 RFP 里写着「必须能证明已删除」「必须能追溯抽取规则版本」「必须能证明保留期到期」「必须能审计每条记忆的策略变更」，OpenViking 会被刷掉。** 因为那四件事它**一件都没有**：
- 擦除回执：只有 `estimated_deleted_count`（自称估算）
- 物理擦除：无 VACUUM、向量 tombstone、git 历史留原文、OVPack 备份留原文且擦除流程不碰
- 策略版本：记忆上只有 `last_update_trace_id`
- 保留期：只有 events/sessions 有 TTL，全部语义记忆没有

**这不是 OpenViking 做坏了——是它压根没往这个方向设计。** 它是个**记忆数据库**，Thinkback 想做的是**记忆治理平面**。

### 6.3 Thinkback 的护城河还剩什么（具体到能力项）

**先说清楚：护城河在 §2 的四个维度上已经全面失守。** 多租户（OpenViking 路径级隔离 + OAuth/OTP）、审计基础设施（多后端 + 删除栅栏 + advisory lock）、敏感信息过滤（脱敏-占位符-还原-版本-审计全链路）、产品叙事 + Studio 可视化——**这四项 Thinkback 都不如 OpenViking。**

**但有一组能力项，OpenViking 确实没有，而 Thinkback 有。这才是护城河：**

| # | 能力项 | OpenViking 的状态 | Thinkback 的护城河强度 |
|---|---|---|---|
| **1** | **可证明的分档擦除** | 无分档声明；单档 "irreversible"；git 历史 + OVPack 备份留原文；无 VACUUM | **强**。ADR-0001 的四档是**可被审计方逐条核对**的承诺，OpenViking 连一档都承诺不了 |
| **2** | **擦除回执** | 只有 `estimated_deleted_count`（自述"不等待索引可见性"） | **强**。回执（范围/数量/时间/操作人/档位）是**合规交付物** |
| **3** | **记忆级策略版本** | 记忆上无版本；只有 `last_update_trace_id`；issue #5745 公开承认 provenance 缺失 | **强**。#5745 开了 2 个多月没动静，这是社区认可的真实缺口 |
| **4** | **记忆级保留期** | TTL 只覆盖 events/sessions；profile/preferences/entities/tools/skills **全无 TTL** | **强**。而且 OpenViking 的 TTL 是"软"的（过期内容照读照搜），保留期语义本身也不严谨 |
| **5** | **写入幂等锚点** | 记忆写入路径无幂等键；文档自认 "at least once"；#2560/#5667 open | **中强**。有 `event_id` 锚点意味着重放可识别、可去重、可审计 |
| **6** | **degraded 语义（API 级）** | `degraded` 只出现在日志 `extra` 里；HTTP 响应无 degraded 字段；写后不回读校验；**隐私净化失败开放**（`sanitizer.py:371`） | **强**。这是最容易被竞品追平的一项，但也最难——需要贯穿所有写路径 |
| **7** | **类型 ↔ 策略绑定** | `MemoryTypeSchema` 无 TTL/保留期/分类字段；`MemoryPolicy` 键集合封闭为 4 个 | **中强**。OpenViking 的类型注册表做得好，但类型拿不到策略 |
| **8** | **项目级治理审计账本** | `request_audit` 记 HTTP 请求，不记记忆变更（无内容摘要/diff/URI/策略版本/档位） | **中**。OpenViking 的审计基建更成熟，但**记的是另一件事** |

**护城河的可持续性评估**：

**强（短期守得住）**：#1 分档擦除、#2 回执、#3 策略版本、#4 保留期、#6 degraded 契约。
这五项的共同点是：**它们都是「承诺 + 证明」的二元结构，需要跨所有写/删路径的持续工程投入**。OpenViking 的架构（记忆即文件、删文件即删记忆、git 快照保留历史）**与"可证明擦除"在结构上就是不兼容的**——它的 git 历史特性（`_snapshot.py`）恰恰是它的可审计性优势（版本历史可查），也是它的擦除性弱点（历史留原文）。**这个矛盾 OpenViking 自己还没解决。**

**中（需要加速）**：#5 幂等锚点、#7 类型↔策略绑定、#8 治理审计账本。
这三项 OpenViking 随时可能补——尤其 #8，它的 `usage_audit` 基建太好，加一个「记忆变更」投影类型并不难。**Thinkback 要在 6-12 个月内把 #8 做到 OpenViking 的工程质量水平。**

**已经失守（应放弃防守、转为差异化）**：多租户、ACL 粒度、敏感信息过滤机制、审计基建、产品叙事/可视化。
**Thinkback 不应在这些维度上与 OpenViking 正面竞争。** 但 Thinkback **应该补一个 Studio**——因为「让人看见记忆」是 OpenViking 赢下的战场，而 Thinkback 目前的可视化能力是明显短板。**最合理的形态不是「另一个 Studio」，而是「一个能显示策略版本、保留期倒计时、擦除档位与回执的记忆检查器」——这正好是 OpenViking 没有的那块。**

### 6.4 一句话结论

> **OpenViking 抢走了 Thinkback 的「可见性」和「多租户」两块地，但 Thinkback 的核心承诺——可分档、可证明、可回执的擦除，加上记忆级策略版本、保留期、幂等锚点、degraded 契约——OpenViking 一项都没有实现，且其中三项已被上游 issue 公开承认为缺口。**
>
> **二者当前是竞争关系（叙事正面撞车），但能力上是互补的：OpenViking 提供「让记忆存在且看得见」的底座，Thinkback 提供「让记忆可被治理和证明」的控制层。Thinkback 的护城河必须从「治理层」这种空话，收敛到上面那八条具体能力项上——其中第 1、2、3、4、6 条是真正的护城河，第 5、7、8 条需要加速，第 3 条之外的所有「可见性/多租户/审计基建」战场已经失守。**

---

## 附：本次审计未核实事项（明确标注「未核」）

| 事项 | 状态 | 原因 |
|---|---|---|
| OpenViking 运行时实际行为（pytest 结果、真实擦除后残留字节实测） | **未核** | 未搭建环境、未安装依赖（Rust crates + Python 依赖链过重）。§1.2 的"残留"结论基于源码与文档的静态证据（VACUUM 零命中、index.py docstring、deletion.py 调用清单、pack.py 报错），非运行时实测 |
| `sanitize_for_write` 的 fail-open 在真实场景的触发概率 | **未核** | 未实测 `match_limit_exceeded` 与 `privacy_structure_changed` 的实际触发条件 |
| DolphinBench 475/600 的真实性 | **未核** | 官方成绩在 `mem0ai/dolphinbench` 的待合并 PR（`README.md:126`），未独立复核 |
| 商用版（BYOC / license key）的额外治理能力 | **未核** | 商用版不开源，源码不可见。`openviking/ttl/README.md:120` 提到 "Commercial Server configures the writer and forwards internal repair requests" —— **暗示商用版有开源版没有的路径**，具体能力未核 |
| AGPL-3.0 的法律适用（具体司法辖区、具体条款解释） | **未核** | 本文对 AGPL §13/§10 的引用基于许可证原文与通行理解，**不是法律意见**。实际采用前应咨询法务 |
| `openviking_gateway/`（31 个文件）的治理语义 | **未核** | 只读了 `app.py:471-476 delete_data` 一处；gateway 是独立进程网关，其 TTL/保留/幂等语义未深入 |
| `crates/ragfs/`（Rust 内核）的 git 快照存储物理布局 | **未核** | 只读了 Python 侧 `_snapshot.py` 的接口与 `docs/en/api/11-snapshot.md:5` 的文档声明，未读 Rust 侧实现 |
]<]minimax[>[</content>]<]minimax[>[</invoke>