# Hindsight 接入准入过滤：item-level tags 与 tag_groups（对齐两个引擎的治理强度）

**Status:** accepted
**验收测试:** `tests/unit/test_hindsight_admission_tags.py`; `tests/unit/test_hindsight_adapter.py`

本条是执行规格 §2.1 A2 的落定：把 `acl_audience` 映射到 Hindsight 的
item-level `tags`，在 `recall` 时用 `tag_groups` 让过滤发生在 **ANN 之前**，
并**真的打开** `RETRIEVE_FILTERS_BEFORE_TOPK` 能力位。

## 背景

B1/B2 落地后，治理层的两个引擎在**准入强度**上不对等：

| 能力位 | mem0（默认） | hindsight（B3 之前） |
| --- | --- | --- |
| `RETRIEVE_FILTERS_BEFORE_TOPK` | 有 | **没有** |
| `HISTORY_PURGE` | 有 | 没有 |
| `CALLER_EXTRACTION` | 有 | 没有 |

`RETRIEVE_FILTERS_BEFORE_TOPK` 缺失的代价是**实打实的**：准入条件进不了检索
查询 ⇒ 越权记录会占掉 top-k 名额 ⇒ 裁剪后可用条目变少，响应带
`degraded` + `engine_admission_filter_unsupported`。这不是理论风险，是每次
召回都发生的事。

**当时的判断（ADR-0033 §3.1）是「端口做不到」** —— 说的是「改 metadata」
做不到。但**准入过滤**是另一件事：Hindsight 的过滤条件认 **tags**
（顶层标量数组），不认 metadata 里的键值对。

## 上游事实（v1.4.1，已核源码）

`hindsight-api-slim/hindsight_api/engine/search/tags.py` 与
`engine/memories/pg/recall.py`：

1. **过滤进 SQL `WHERE`，位置在 `ORDER BY ... LIMIT` 之前** ⇒ 确实 pre-top-k。
   `recall.py` 里 `tags_clause = build_tags_where_clause_simple(...)`、
   `built = build_tag_groups_where_clause(tag_groups, ...)`，两者都被拼进
   `WHERE`；`engine/memories/pg/recall.py:180` 把它传进检索语句。
2. **`tag_groups` 顶层列表是 AND**：`build_tag_groups_where_clause` 的实现是
   `" AND ".join(all_clauses)`，docstring 明写「Top-level groups are AND-ed
   together」。每个 group 内部是递归布尔表达式（`and` / `or` / `not`）。
3. **叶节点**：`{"tags": [...], "match": ..., "resolve": ...}`；
   `match` 取值 `any` / `all` / `any_strict` / `all_strict` / `exact`。
   `any_strict` 的语义是「命中任一 tag **且记忆必须有 tag**」
   （`TagMatchSemantics(operator="&&", include_untagged=False)`）。
4. **`resolve` 默认可能模糊匹配**：`TagResolution = "exact" | "fuzzy"`，
   fuzzy 是 trigram 相似度匹配（`typsecript` 也能命中 `typescript`）。
5. **recall 响应项带 `metadata` 与 `tags` 两个字段**（`api/http.py` 的
   `RecallResult`）。

## 决定

### 1. 映射：`acl_audience` → `tags`（值原样）

`retain` 时把 `metadata['acl_audience']` 的值原样写成 item-level `tags`。

**值原样、不加前缀、不重写** —— 因为服务层准入令牌由
`domain/admission.py::audience_token` 生成（`user:<id>` / `group:<id>` /
`public`），两侧必须用同一个函数生成的同一串，否则「写进去的标签读不出来」
⇒ 记忆对本人也不可见。

### 2. `acl_redact` **不映射**进 tags

tags 是集合语义，没有「可见但脱敏」第三态。映射错了要么泄露要么漏召。
`acl_redact` 的判定**仍由服务层做**（`is_redacted_marked`），它本来就不
参与过滤条件。

### 3. `metadata['acl_audience']` 同时保留

服务层的逐条兜底判定（`AdmissionContext.admit_metadata`）读的是
**metadata**，不是 tags。所以 metadata 里必须照常保留 `acl_audience` ——
两边都有，兜底判定才有效。

读取侧还有一层兜底：若引擎返回的项 **metadata 里没有** `acl_audience`
但 **tags 里有**合法受众令牌，回填到 `RecallHit.metadata`（只认
`user:` / `group:` / `public` 前缀 —— 普通业务标签不是权限令牌）。

### 4. 过滤条件：`tag_groups` + `any_strict` + `resolve=exact`

**用上游源码实证过生成的 SQL**（直接调用上游
`build_tag_groups_where_clause`，v1.4.1）：

```
我的映射（单元素 or）：
  AND ((tags IS NOT NULL AND tags != '{}' AND tags && $3)
    OR (tags IS NOT NULL AND tags != '{}' AND tags && $4))
错误写法（顶层两个元素）：
  AND (tags IS NOT NULL AND tags != '{}' AND tags && $3)
    AND (tags IS NOT NULL AND tags != '{}' AND tags && $4)
```

**并集 vs 交集** —— 这就是「顶层列表是 AND」的现实后果：写错会让只属某一组的
记忆**漏召**（用户看到「记忆丢了」）。每个叶子都带
`tags IS NOT NULL AND tags != '{}'` ⇒ **排除 untagged**，fail-closed 生效。

| Thinkback | Hindsight | 理由 |
| --- | --- | --- |
| 一个受众组（`acl_audience=token`） | 叶节点 `{"tags": [token], "match": "any_strict", "resolve": "exact"}` | `any_strict` 排除 untagged，与 Thinkback「无标签即 fail-closed」一致（默认的 `any` 会把无标签记录放进来 = 越权） |
| 多个受众组（**并集 / OR**） | **一个** `{"or": [叶, 叶, ...]}` | 上游顶层列表是 **AND**：直接写 `tag_groups=[g1, g2]` 会把组间关系变成交集 ⇒ 只属某一组的记忆漏召（看起来像「记忆丢了」） |
| 非空条件但一个都翻译不出来 | 收窄到空集（哨兵 tag） | **fail-closed**：绝不因为「翻译不了」就放大成「无限制」 |

`resolve: "exact"` 是**权限场景的硬要求**：上游默认可能用 trigram 模糊匹配，
那会让 `user:alice` 命中 `user:alicia` —— 模糊匹配在授权路径上是越权后门。

### 5. 真的打开 `RETRIEVE_FILTERS_BEFORE_TOPK`

能力位在**映射落地之后**才声明。声明顺序不能反：先声明能力位再补映射，
中间任何时刻都会出现「声明了但过滤没生效」的窗口 —— 那正是「骗端口契约」。

服务层仍然会对每条返回结果再判一次 `admit_metadata`（纵深防御）：引擎侧过滤
可能被后端限制表达得更窄，服务层这一遍才是最终判定。

## 代价

- **存量 hindsight 数据没有 tags**：升级前写入的单元没有 item-level tags ⇒
  在 `any_strict` 下**不可见**（fail-closed）。这是 B2 那条 CLI 要报告的
  「引擎侧未标注行数」；**对存量 hindsight 部署，切准入前必须先回填引擎侧
  tags** —— 而引擎侧回填仍受 ADR-0033 §3.1 的端口缺口限制（没有
  「只改 metadata / 只改 tags」的入口）。**所以这条路径实际上要求重建 bank
  或逐条删后重写**（Hindsight 的 `retain` 会重新抽取，副作用明显）。
  **这是本条最重要的落地约束**：对已有 hindsight 部署，**先别开准入**。
- **多了一个必须保持同步的约定**：token 生成在 `domain/admission.py`，
  tag 映射在 `memory/backends/hindsight_adapter.py`。两边不同步 ⇒ 记忆对本人
  不可见（fail-closed 方向，不会越权，但体验上像「记忆全丢了」）。
- **上游语义依赖**：`any_strict` 排除 untagged、`tag_groups` 顶层 AND、
  `resolve` 默认可能 fuzzy —— 这三条都是**上游行为**。升级上游若改语义，
  本条要重新核对（故把上游源码位置写进本 ADR）。

## 验收测试

- `acl_audience` 映射成 tag；`acl_redact` 不映射；多值展开并去重。
  → `tests/unit/test_hindsight_admission_tags.py`
- 单组 → 单叶节点（`any_strict` + `resolve=exact`）；多组 → **单个**
  `{"or": [...]}`（不是顶层多个元素）。
  → 同上
- 非空条件翻译不出来 ⇒ 收窄到空集（不是「无限制」）。
  → 同上
- `retain` 的 payload 同时带 `tags` 与 `metadata['acl_audience']`。
  → 同上
- `recall` 的 payload 带 `tag_groups`；返回项 metadata 缺 audience 时从 tags 回填。
  → 同上
- 能力位：声明了 `RETRIEVE_FILTERS_BEFORE_TOPK`，仍未声明 `HISTORY_PURGE`
  与 `CALLER_EXTRACTION`。→ `tests/unit/test_hindsight_adapter.py` + 同上

## 与其它 ADR 的关系

- **ADR-0022**（准入层与 pre-top-k）：本条是它在 Hindsight 上的落地。
- **ADR-0016**（引擎中立端口与能力声明）：本条按「先实现后声明」的顺序恢复
  能力位，不违反「声明了就是骗契约」。
- **ADR-0033**（准入默认策略）：本条让 hindsight 在准入强度上与 mem0 对齐，
  是 ADR-0037「新部署默认开准入」的前提之一（两个引擎都得能开）。
- **ADR-0037**（准入默认策略的持久化）：本条的存量约束（引擎侧无 tags ⇒
  不可见）直接落在那条 CLI 的报告项上。
