# MemoryBackend 端口重设计：从 mem0 形状到引擎中立

Date: 2026-12-14. 目标：让 Thinkback 的 L3 引擎可插拔（Hindsight / mem0 / Graphiti / 自研），**治理层不动**——事件契约、类型注册表、策略版本、审计与擦除账本全部保持。

本文只做设计，不改代码。落地顺序见 §6。

## 证据纪律

- **[SRC]** = 代码事实（`文件:行号`）。
- **[INF]** = 推断（不是代码说的）。

行号对应 2026-12-14 的 `master`（`132ea0b`）。

---

## 0. 结论

**现有端口是 mem0 形状，不是引擎中立形状。** 10 个方法里 4 个的语义直接来自 mem0 的实现细节，2 个返回值的类型完全没有约束（`list[dict[str, Any]]`）。

但**重写的成本比预期低**：mem0 泄漏集中在**返回值形状**和**一个方法**（`purge_history`），服务层的耦合点虽然多（`local-p0:` 前缀、`ADD` 事件、`by_backend_id`、`explain`）但都是**显式且有注释说明原因的**，不是隐式假设。

**核心判断**：这不是「重写端口」，是「给端口加一层类型化契约 + 能力声明，mem0 适配器保留原样」。改动面约 800–1200 行（含测试），可分 4 步落地，每步 `make check` 可绿。

---

## 1. 端口的 mem0 泄漏清单

`MemoryBackend` 定义在 `src/thinkback/domain/ports.py:399-525`（127 行，10 个方法）。

| 方法 | 行 | 判定 | 泄漏点 |
|---|---|---|---|
| `_call(operation, *args, **kwargs)` | 413 | **mem0 特有但可抽象** | 统一异常包装入口，服务层的锁外回调（`_BackendUpdate`）依赖它拿到 `RuntimeError("mem0 library <op> failed")` 的一致语义 **[SRC]**。引擎中立化后应改为 `EngineError` 子类，但保留「统一入口」这个设计。 |
| `add(messages, *, user_id, memory_scope_id, metadata, infer, expiration_date, prompt) -> list[dict[str, Any]]` | 417 | **mem0 特有** | ① 返回 `list[dict]` **无类型约束**，docstring 自己写「通常形如 `{"id":..., "memory":..., "event": "ADD\|UPDATE"}`」**[SRC]**（ports.py:440）——Hindsight 返回 `memory_ids: list[list[str]]`，无 event 语义。② `infer` 是 mem0 的开关名（Hindsight 的近似物是 `chunks` 模式）。③ `expiration_date` 是 **date-only 字符串**（YYYY-MM-DD），docstring 说「交给引擎做 TTL：过期记忆由 Mem0 在检索时隐藏」——这是 mem0 特有语义。④ `prompt` 覆盖配置级默认（ADR-0014 的拼接结果）。 |
| `search(query, *, user_id, memory_scope_id, limit, threshold, explain) -> list[dict[str, Any]]` | 444 | **mem0 特有** | ① `explain=True` 拿的是 mem0 的三路分解（semantic / bm25 / entity），ADR-0003 依赖它做可观测 **[SRC]**。Hindsight 的最接近物是 `enable_trace`，且它只给 4 项分数（graph / temporal 无分，只有 rank）。② `threshold` 在 mem0 是单一阈值；Hindsight 的 `MinScores` 明确区分 retrieval-level 与 post-query 两类 **[SRC]**（见 `hindsight-engine-audit.md` §9.2）。 |
| `update(memory_id, data) -> None` | 461 | 引擎中立 | 返回 `None` 无回执。 |
| `delete(memory_id) -> None` | 465 | 引擎中立 | 「缺失 ID 必须视为幂等成功」——这个约定是好的，保留。 |
| `delete_many(memory_ids) -> int` | 469 | 引擎中立 | 返回「实际尝试删除的条数」，不是成功条数——语义偏弱但中立。 |
| `get_all(*, user_id, memory_scope_id, limit=200) -> list[dict[str, Any]]` | 473 | **半中立** | 重试对账用。`MEMORY_LIST_PAGE_LIMIT = 4096` 是 **mem0/Milvus 特有约束**（Milvus 单次 query 结果窗口上限 16384，top_k > 4096 报错）**[SRC]**（ports.py:27-33）。Hindsight 的 `list_memory_units` 是 offset 分页、默认 100。 |
| `get(memory_id) -> dict[str, Any] \| None` | 483 | **半中立** | ADR-0015 回读校验的基础。但 **Hindsight 的点查需要 `bank_id`**（`WHERE id = $1 AND bank_id = $2`），且 miss 时会 fall back 到 `invalidated_memory_units` 并把 `state` 标为 `"invalidated"`——「点查得到」不等于「可召回」**[SRC]**。当前签名没有 scope 维度，也没有 state 概念。 |
| `delete_all(*, user_id, memory_scope_id) -> list[str]` | 492 | 引擎中立 | 返回被删 ID 列表（用于清理引擎侧历史）。设计得好，保留。 |
| `purge_history(*, user_id, memory_ids, namespace, message_texts, purge_all_messages) -> dict[str, int]` | 502 | **mem0 特有（最严重）** | 直接操作 mem0 的 SQLite 内部表（`messages` 表 + `history` 表）。ADR-0001 的代价明确写着「绑定 mem0 内部表结构，因此固定 mem0 版本为 2.2.1；表结构对不上必须 fail-visible」**[SRC]**。返回 `{"history": n, "messages": n, "supported": bool}`——`supported` 已经承认「有的后端不支持」，这是好的起点。 |

### 小结

**4 个 mem0 特有**：`add`（返回形状 + `infer` + `expiration_date`）、`search`（`explain` + `threshold`）、`purge_history`（内部表）、`get_all`（Milvus 分页上限）。
**2 个半中立**：`get`（缺 scope 与 state）、`get_all`（分页语义）。
**4 个中立**：`_call`、`update`、`delete`、`delete_many`、`delete_all`。

---

## 2. 服务层的耦合点

### 2.1 显式耦合（有注释，改造时不会踩坑）

| 位置 | 耦合内容 | 说明 |
|---|---|---|
| `service.py:4775` | `if str(event.get("event", "")).upper() != "ADD": continue` | ADR-0015 的回读校验只校验 `ADD` 事件。注释详细解释了为什么不能校验 `DELETE`/`UPDATE`（会把正常的矛盾消解判成写入失败）**[SRC]** |
| `service.py:3292`, `4755`, `5244` | `local-p0:` 前缀合成 ID | Thinkback 自己合成的 ID，后端没有对应行。`_is_backend_managed_memory_id` 统一判定 **[SRC]** |
| `service.py:1813`, `1932`, `1975`, `4827`, `5065` | `by_backend_id` 白名单 | 召回时用后端 ID 过滤引擎输出。`5065` 的注释点明了它的盲区：「recall 的 by_backend_id 白名单会放行一条后端不存在的记忆」**[SRC]** |
| `service.py:1959` | `explain=True` | 拿 mem0 分数分解（ADR-0003：引擎分只在同一次查询内可比） |
| `service.py:1459`, `5334` | `event.get("event", "ADD")` / `event not in {"ADD","UPDATE","DELETE"}` | 解析引擎返回的事件流 |
| `service.py:1459` | `row.get("event", "ADD")` | 默认值是 `ADD`——隐含「引擎不说就是 ADD」的假设 **[INF]** |

### 2.2 一个关键发现

**[SRC]** `service.py:4770-4776` 的注释：

> **backend 没有 `get`** ⇒ 跳过校验。协议未强制它，现有测试里有 **17 处 mock 只实现 `add`**（实测），用 `getattr` 防御而不是让整片测试基线崩掉。

**[INF]** 这说明端口**已经在实践中被当作「能力可选」处理**——`get` 用 `getattr` 防御、`purge_history` 的返回带 `supported: bool`。**能力声明不是新发明，是把已经存在的隐式约定显式化。** 这大幅降低了改造风险。

---

## 3. 测试替身的暴露面

**[SRC]** 计数：

| 项 | 数量 |
|---|---|
| `class .*Backend`（tests/ 下） | **102** |
| 断言含 `"event"` | **205** 处 |
| 断言含 `local-p0` | **62** 处 |
| 断言含 `purge_history` | **54** 处 |
| `src/thinkback/memory/backends/fake.py` | 165 行 |
| `src/thinkback/memory/backends/mem0_library.py` | 1554 行 |

`tests/unit/test_memory_service.py:70-133` 有一组 `FakeMemoryBackend` 的子类（`FailingAddBackend` / `FailingDeleteBackend` / `FailsOnceDeleteBackend` / `FailsOnceThenRejectsLocalIndexDeleteBackend` / `FailsOnceThenRejectsStaleDeleteBackend` / `_CountingDeleteBackend`），它们对齐的是**服务层的失败语义**，不是 mem0 本身——**这批测试在换引擎后仍然有效**。

**[INF]** 205 处 `"event"` 断言是最大暴露面。但其中大部分应该是通过 `FakeMemoryBackend` 构造数据，改成类型化契约后要逐个适配——这是改造的主要工作量，不是风险。

---

## 4. 重写方案

### 4.1 设计原则

1. **保留四项差异化能力**：诚实失败、写入后回读校验、归属校验、四档擦除。
2. **能力声明显式化**：把 `getattr` 防御和 `supported: bool` 变成正式契约。
3. **原生能力不被抹平**：Hindsight 的 `reflect`、Graphiti 的时间关系查询通过扩展接口可达，不被统一接口吃掉。
4. **端口强制 vs 能力可选**：强制项缺失 = 构造期 fail-visible；可选项缺失 = 服务层诚实降级。

### 4.2 新端口形状

```python
# domain/engine.py（新增，从 ports.py 拆出）


class EngineCapabilities(Flag):  # 能力声明
    RETAIN = auto()  # 写入并抽取
    RECALL = auto()  # 语义检索
    POINT_LOOKUP = auto()  # 按 id 点查（回读校验的前提）
    BULK_LIST = auto()  # 范围列举（重试对账）
    SCOPED_ERASE = auto()  # 单条/范围删除
    HISTORY_PURGE = auto()  # 引擎侧历史物理清理
    NATIVE_REFLECT = auto()  # 原生反思（Hindsight reflect）
    TEMPORAL_QUERY = auto()  # 原生时间查询（Graphiti）
    SCORE_BREAKDOWN = auto()  # 分数分解可观测
    CALLER_EXTRACTION = auto()  # 调用方接管抽取


class WriteEvent(NamedTuple):  # 类型化返回，取代 dict
    memory_id: str
    text: str
    kind: Literal["created", "updated", "removed"]  # 中立化 ADD/UPDATE/DELETE
    state: Literal["active", "invalidated"] = "active"  # Hindsight 的 state 语义


class RecallHit(NamedTuple):
    memory_id: str
    text: str
    score: float | None  # None = 引擎不给绝对分（ADR-0003）
    breakdown: Mapping[str, float] | None  # 有则可观测，无则 None
    source_refs: tuple[str, ...] = ()


class EraseReceipt(NamedTuple):  # 擦除回执，取代 {"history":n,...}
    scope: Literal["MEMORY", "SESSION", "ALL"]
    memory_ids: tuple[str, ...]
    engine_rows_purged: int
    residual_verified: bool  # 擦除后复核（查不到 = 已清）
    tier_achieved: Literal["unreachable", "logical", "physical", "backup_expiry"]


class MemoryEngine(Protocol):
    @property
    def capabilities(self) -> EngineCapabilities: ...
    @property
    def engine_id(self) -> str: ...  # "mem0" / "hindsight" / ...

    def retain(self, events, *, scope) -> list[WriteEvent]: ...
    def recall(self, query, *, scope, limit) -> list[RecallHit]: ...
    def point_lookup(self, memory_id, *, scope) -> WriteEvent | None: ...
    def erase(self, memory_ids, *, scope) -> EraseReceipt: ...
    def purge_residue(self, *, scope, message_texts, purge_all) -> EraseReceipt: ...
    def native(self, capability, **kwargs) -> Any: ...  # 原生能力逃生舱
```

### 4.3 新旧映射表

| 旧方法 | 新方法 | 能力位 | 备注 |
|---|---|---|---|
| `add(messages, infer=, expiration_date=, prompt=)` | `retain(events)` | `RETAIN` | `infer=False` → `CALLER_EXTRACTION` 能力 + 适配器参数；`expiration_date` 降级为**服务层保留策略**（引擎不再管 TTL，见 §4.4） |
| `search(query, threshold=, explain=)` | `recall(query, limit)` | `RECALL` | `threshold` 移除（ADR-0003：引擎分不当阈值用）；`explain` → `SCORE_BREAKDOWN` 能力 |
| `get(memory_id)` | `point_lookup(memory_id, *, scope)` | `POINT_LOOKUP` | **补 scope 维度**（Hindsight 需要 bank_id）+ **state 字段** |
| `get_all(user_id, scope, limit)` | `bulk_list(scope, limit)` | `BULK_LIST` | 分页上限由适配器声明，不再是端口常量 |
| `update(memory_id, data)` | 保留（或并入 `retain` 的 update 语义） | — | |
| `delete` / `delete_many` / `delete_all` | `erase(memory_ids, *, scope)` | `SCOPED_ERASE` | 返回 `EraseReceipt` 而非 int / list[str] |
| `purge_history(...)` | `purge_residue(...)` | `HISTORY_PURGE` | **缺失时诚实降级**，见 §5 |
| `_call(operation, ...)` | `EngineError` 异常层级 | 强制 | 保留「统一入口」设计，异常类型中立化 |
| — | `native(capability, **kwargs)` | 各原生位 | Hindsight `reflect` / Graphiti 时间查询 |

### 4.4 关键取舍：`expiration_date` 从端口移除

**[SRC]** 现在 `add` 把 `expiration_date` 交给 mem0 做 TTL（「过期记忆由 Mem0 在检索时隐藏，Thinkback 不自己实现过期」，ports.py:433-435）。

**建议改为服务层实现**。理由：
- Hindsight 没有 per-memory TTL；mem0 的 `expiration_date` 只 hide 不 delete（landscape §1.3）；
- Thinkback 已有 `MemoryDecaySweeper`（`memory/decay.py`，169 行，默认关）+ 保留期三段（ADR-0010）；
- 「到期先不可达，宽限期满后物理删除」是**治理语义**，不该委托给引擎——引擎的 TTL 语义各不相同，委托等于把治理承诺外包。

**[INF]** 这一条会改变现有行为（mem0 的 hide 变成 Thinkback 的 SUPPRESSED），需要单独验证，不属于「加层不改行为」的安全改动。

---

## 5. 擦除：最难的部分

### 5.1 问题

**[SRC]** ADR-0001 的代价：「绑定 mem0 内部表结构，因此固定 mem0 版本为 2.2.1；表结构对不上必须 fail-visible」。

`purge_history` 现在做的三件事：
1. 删 mem0 `history` 表里被擦除记忆的原文（`old_memory` / `new_memory`）；
2. 删 mem0 `messages` 表里被擦除轮次的原文；
3. 返回 `supported: bool` 表明是否真的支持。

**换引擎后**：Hindsight 的原文在 `llm_requests.input`（默认开，单条删除不清理，见 `hindsight-engine-audit.md` §4.3）；MemOS 的 `tree.py:410` 把删除失败吞成 warning。

### 5.2 降级语义设计

**核心原则：擦除档位由服务层根据引擎能力 + 复核结果判定，不由引擎自报。**

```python
def erase_tier(engine_caps, receipt) -> EraseTier:
    if not (engine_caps & SCOPED_ERASE):
        return UNREACHABLE  # 引擎删不了 → 只能抑制
    if receipt.residual_verified and (engine_caps & HISTORY_PURGE):
        return PHYSICAL  # 引擎侧残留已清 + 复核通过
    if receipt.residual_verified:
        return LOGICAL  # 记录删了，但引擎侧可能有残留
    return UNREACHABLE  # 复核发现还在 → 谎报已擦除是合规事故
```

**四档映射到诚实声明**：

| 档位 | 何时达成 | 对外声明 |
|---|---|---|
| 不可召回 | 引擎无 `SCOPED_ERASE`，只能服务层 SUPPRESSED | 「不再被召回，记录与墓碑保留」 |
| 逻辑删除 | 引擎删了记录，但无 `HISTORY_PURGE`（如 Hindsight 的 `llm_requests`） | 「记忆记录已删；引擎侧 trace 将在保留期内自然过期」——**必须写明残留位置与期限** |
| 物理擦除 | `HISTORY_PURGE` + 复核通过 | 「原文已从所有存储位置清除」 |
| 备份过期 | 无机制 | **不宣称**（沿用 ADR-0001 现状） |

**关键约束**：**没有 `HISTORY_PURGE` 能力时，绝不能报「物理擦除」**。Hindsight 默认配置下就是「逻辑删除 + trace 残留 1 天」，这必须如实声明——这正是 Thinkback 差异化能力的体现（对比 Hindsight README 完全不提这一档）。

### 5.3 `EraseReceipt.residual_verified` 怎么算

沿用现有口径（`service.py` 的 `_present_backend_ids`，「查不到就按还在」）：
- 引擎有 `POINT_LOOKUP` → 逐条点查，全部 miss 才算 verified；
- 引擎无 `POINT_LOOKUP` → **不能声明 verified**，只能按 `SCOPED_ERASE` 成功推断为 `LOGICAL`；
- 引擎 `erase()` 抛异常 → 整条 receipt 失败，**不写审计成功**（对比 MemOS 的静默 warning）。

---

## 6. 落地顺序（4 步，每步 `make check` 可绿）

### 第 1 步：类型化契约 + mem0 适配器（不改行为）

- 新建 `domain/engine.py`：`EngineCapabilities` / `WriteEvent` / `RecallHit` / `EraseReceipt` / `MemoryEngine` Protocol；
- `memory/backends/mem0_library.py` 加一层 `Mem0EngineAdapter`，把现有 dict 形状转成类型化返回（**内部逻辑不动**）；
- `domain/ports.py` 的 `MemoryBackend` 保留为 deprecated 别名，服务层仍用旧端口；
- **验证**：新增适配器契约测试（`WriteEvent` 形状、`EraseReceipt` 档位），`make check` 全绿。
- **风险**：低。纯加层。

### 第 2 步：能力声明 + 构造期校验

- `MemoryEngine.capabilities` 落地；服务层启动期校验强制位（`RETAIN` / `RECALL` / `SCOPED_ERASE`），缺失则 fail-visible；
- `getattr(backend, "get", None)` 的防御式调用改成能力位判定（`POINT_LOOKUP in caps`）；
- `purge_history` 的 `supported: bool` 改成 `HISTORY_PURGE` 能力位。
- **验证**：新增「引擎缺能力时启动失败」与「缺可选能力时诚实降级」两组测试。
- **风险**：中低。17 处只实现 `add` 的 mock 要补能力声明或标为 legacy。

### 第 3 步：服务层切到新端口 + 擦除档位

- `service.py` 的 `local-p0:` / `ADD` 事件 / `by_backend_id` / `explain` 四个耦合点切到类型化契约；
- 205 处 `"event"` 断言分批适配（先改 `FakeMemoryBackend`，再改各测试的构造数据）；
- 擦除路径接 `EraseReceipt` + 档位判定，审计记录档位；
- **验证**：真实栈擦除契约（`real_mem0_erase_verification` 16/16）必须保持全绿；新增「无 `HISTORY_PURGE` 引擎只能报逻辑删除」的契约测试。
- **风险**：**最高**。这一步动擦除语义，建议单独 PR + 独立 review。

### 第 4 步：可选——`expiration_date` 收归服务层

- 见 §4.4。**独立 PR**，因为它改变现有行为（mem0 的 hide → Thinkback 的 SUPPRESSED）。
- **验证**：`MemoryDecaySweeper` 开启后的召回行为 + 保留期三段（ADR-0010）端到端测试。
- **风险**：中。行为变更，需要产品侧确认。

---

## 7. 改动面估算

| 项 | 行数 | 依据 |
|---|---|---|
| `domain/engine.py`（新） | 150–200 | 5 个类型 + Protocol，对照 `ports.py:399-525` 的 127 行 |
| mem0 适配器 | 200–300 | `mem0_library.py` 1554 行里只改返回形状转换，不动调用逻辑 |
| `service.py` 耦合点 | 150–250 | 4 个耦合点 × 各自调用处（`grep` 命中约 15 处） |
| 测试适配 | 400–600 | 205 处 `"event"` 断言 + 62 处 `local-p0` + 102 个 Backend 类中的多数只需改构造 |
| **合计** | **900–1350** | — |

**[INF]** 估算依据是 grep 计数而非拍脑袋，但实际分布可能集中在少数几个大测试文件；第 3 步落地时应先跑一次 dry-run 统计。

---

## 8. 什么会推翻本方案

- **如果 `MemoryBackend` 实际已经足够抽象**：不成立。`purge_history` 的 `message_texts` / `purge_all_messages` 参数直接对应 mem0 的 `messages` 表结构，`add` 的返回形状 docstring 明写 mem0 事件格式 **[SRC]**。
- **如果服务层耦合是隐式的、散落难改**：不成立。`local-p0:` / `ADD` / `by_backend_id` 都有详细注释说明为什么这么写 **[SRC]**，改造时不会误删必要逻辑。
- **如果改动会破坏真实栈门禁**：擦除契约（16/16）与真实栈门禁（10/10）必须在第 3 步保持全绿——这是验收硬条件，不接受「先改后补」。

---

## 9. Sources

### Thinkback 侧（`master` @ `132ea0b`）

- `src/thinkback/domain/ports.py:399-525` — `MemoryBackend` Protocol（10 方法）
- `src/thinkback/domain/ports.py:27-33` — `MEMORY_LIST_PAGE_LIMIT = 4096` 的 Milvus 约束
- `src/thinkback/domain/ports.py:417-442` — `add` 的 `infer` / `expiration_date` / `prompt` 语义
- `src/thinkback/domain/ports.py:444-459` — `search` 的 `explain`（ADR-0003）
- `src/thinkback/domain/ports.py:483-490` — `get` 的点查语义（无 scope 维度）
- `src/thinkback/domain/ports.py:502-525` — `purge_history` 绑定 mem0 内部表
- `src/thinkback/memory/service.py:1459, 3292, 4755, 4770-4790, 5244, 5334` — 耦合点
- `src/thinkback/memory/service.py:4770-4776` — 「17 处 mock 只实现 add」的实测注释
- `src/thinkback/memory/backends/fake.py`（165 行）/ `mem0_library.py`（1554 行）
- `src/thinkback/memory/l3.py`（235 行）/ `task_state.py`（39 行）/ `decay.py`（169 行）
- `src/thinkback/infra/replica_guard.py`（97 行）— 多副本五项前置
- `docs/adr/0001-erase-four-tier-and-engine-purge.md` — 四档擦除 + 版本绑定代价
- `docs/adr/0003-engine-score-is-relative.md` — 引擎分不当阈值
- `docs/adr/0008-one-event-per-append.md` — event_id 幂等锚点
- `docs/adr/0010-retention-three-stages.md` — 保留期三段
- `docs/adr/0014-merge-extraction-prompts-service-side.md` — 抽取指令服务侧拼接
- `docs/adr/0015-engine-silent-failure-and-attribution.md` — 回读校验与归属校验

### 交叉引用

- `docs/research/hindsight-engine-audit.md` — Hindsight 的点查 state 语义、llm_requests 擦除缺口、chunks 模式
- `docs/research/memos-fork-audit.md` — MemOS 的删除静默失败（`tree.py:410`）
- `docs/research/2026-11-01-memory-oss-landscape.md` — mem0 的 `expiration_date` 只 hide 不 delete
