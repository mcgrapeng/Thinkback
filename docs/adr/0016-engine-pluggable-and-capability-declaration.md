# 引擎可插拔与能力声明

**Status:** implemented
**验收测试:** `tests/unit/test_engine_capabilities.py`; `tests/unit/test_mem0_engine_adapter.py`; `tests/unit/test_retention_three_stages_e2e.py`

Thinkback 的 L3 引擎从「mem0 单绑定」改为「引擎中立端口 + 能力声明」：服务只依赖一个引擎中立的端口，每个引擎实现时声明自己支持哪些能力；服务按能力决定行为，缺失的可选能力走诚实降级，缺失的强制能力在启动期硬失败。

> **2026-12-27 更正**：本节原写「引擎注册表 + 能力声明」。当时代码里**没有注册表**——
> `domain/engine.py` 与 `memory/backends/__init__.py` 都不含 registry，实现是
> 1 个真适配器（`mem0_adapter.py`）+ 1 个过渡桥（`legacy_bridge.py`）+ 1 个测试
> 替身（`fake.py`）。
>
> **2026-12-28 已落地注册表**：`src/thinkback/memory/backends/registry.py` 提供服务
> （`register_engine` / `available_engines` / `resolve_engine_factory`），
> `dependencies.py` 与 `readiness.py` 按 `Settings.memory_engine` 取引擎工厂；
> `MEMORY_ENGINE` 默认 `mem0`，未注册名字抛 `UnknownEngineError` 不回落。
> 验收测试：`tests/unit/test_engine_registry.py`、
> `tests/unit/test_engine_selection_wiring.py`。
>
> **2026-12-28 第二个随包适配器落地**（spec §15 任务 1）：随包注册 `mem0`
> （默认）与 `hindsight`（`memory/backends/hindsight_adapter.py` +
> `hindsight_client.py` + `hindsight_erase.py`，走 Hindsight HTTP API）两个适配器；`hindsight` 缺 `HISTORY_PURGE` / `CALLER_EXTRACTION` /
> `RETRIEVE_FILTERS_BEFORE_TOPK` 三项可选能力，按本 ADR §2 诚实降级
> （擦除档位封顶 `logical`、拒绝 `extraction_mode=own`、准入取回后裁剪并
> 在 `degradation_reasons` 标注）。验收测试：`tests/unit/test_hindsight_adapter.py`、
> `test_hindsight_archive.py`、`test_hindsight_readiness.py`。

## 为什么现在做

三条证据来自 `docs/research/` 下的三份审计：

- **mem0 引擎能力不足**：v3 是 ADD-only（矛盾事实并存，issue #5867 / #4956），时间感知检索是 Platform-only，来源血缘是 open issue #7047。
- **Hindsight 在引擎层明显更强**：4 路检索（语义 / BM25 / 图 / 时间）、RRF 或 interleave 可配、`source_fact_ids` + `proof_count` 证据链、抽取 prompt 强制同语种保留。
- **但三家引擎都有治理缺口**：Hindsight 默认把原文写进 `llm_requests` 且单条删除不清理；MemOS 的 `tree.py:410` 把删除失败吞成 `logger.warning`；mem0 的 `add()` 会静默失败（issue #7997）。

结论是：**治理层（事件契约、类型注册表、策略版本、审计账本、擦除档位）留在 Thinkback，引擎层可替换**。但现有 `MemoryBackend` 端口是 mem0 形状——`add` 的返回 dict 依赖 `{"id","memory","event"}` 形状，`search` 的 `explain` 依赖 mem0 的三路分数分解，`purge_history` 直接操作 mem0 的 SQLite 内部表（ADR-0001 当时的代价是「固定 mem0 版本为 2.2.1」，2026-12-28 起改写为 mem0 适配器的实现级约束）。换引擎不是「加个 Adapter」。

## 决定

### 1. 端口按引擎中立重写，mem0 保留为适配器

新端口（`domain/engine.py`）的核心类型：

| 类型 | 作用 | 取代什么 |
| --- | --- | --- |
| `EngineCapabilities`（Flag） | 能力声明：`RETAIN` / `RECALL` / `POINT_LOOKUP` / `BULK_LIST` / `SCOPED_ERASE` / `HISTORY_PURGE` / `CALLER_EXTRACTION` / `SCORE_BREAKDOWN` / `HYBRID_KEYWORD_SEARCH` / `NATIVE_REFLECT` / `TEMPORAL_QUERY` / `SOURCE_REF_LOOKUP` / `RETRIEVE_FILTERS_BEFORE_TOPK` | `getattr(backend, "get", None)` 这类隐式探测 |
| `WriteEvent` | 类型化的写入结果：`memory_id` / `text` / `kind`（`created`/`updated`/`removed`）/ `state`（`active`/`invalidated`） | `{"id","memory","event":"ADD"}` |
| `RecallHit` | 类型化的召回结果：`score`（可为 `None`）/ `breakdown`（可为 `None`）/ `source_refs` | mem0 的 `explain` 字典 |
| `EraseReceipt` | 擦除回执：`scope` / `memory_ids` / `engine_rows_purged` / `residual_verified` / `tier_achieved` | `purge_history` 的 `{"history":n,"messages":n,"supported":bool}` |

`kind` 用中性词而非 `ADD`/`UPDATE`/`DELETE`——后者是 mem0 的事件词汇；Hindsight 只有 id 列表没有事件类型，Graphiti 的语义又是另一套。

`score` 允许为 `None`：ADR-0003 定了「引擎分数只在同一次查询内可比」，引擎不给绝对分时不能伪造一个。

### 2. 端口强制 vs 能力可选

| 能力 | 分类 | 缺失时的行为 |
| --- | --- | --- |
| `RETAIN` | **强制** | 启动期硬失败 |
| `RECALL` | **强制** | 启动期硬失败 |
| `SCOPED_ERASE` | **强制** | 启动期硬失败——没有删除能力的引擎不能承诺任何擦除档位 |
| `POINT_LOOKUP` | 可选 | 回读校验跳过，但**擦除不得声明「物理擦除」**（无法复核） |
| `BULK_LIST` | 可选 | 重试对账退化为逐条点查 |
| `HISTORY_PURGE` | 可选 | 擦除档位封顶为「逻辑删除」，且必须声明残留位置与期限 |
| `CALLER_EXTRACTION` | 可选 | 归属校验降级为「不可用」，并在 `degradation_reasons` 说明 |
| `SCORE_BREAKDOWN` | 可选 | 不暴露分数分解（ADR-0003 的可观测性前提） |
| `HYBRID_KEYWORD_SEARCH` | 可选 | 只有语义单路；中文垂类召回落回纯向量（ADR-0004 / ADR-0019） |
| `SOURCE_REF_LOOKUP` | 可选 | 按条/按会话擦除找不到同源兄弟事实；`engine_sibling_facts` 记 `not_scannable`（ADR-0027） |
| `RETRIEVE_FILTERS_BEFORE_TOPK` | 可选 | 准入退化为取回后裁剪；召回响应 `degraded` + `degradation_reasons` 标 `engine_admission_filter_unsupported`（ADR-0022） |
| `NATIVE_REFLECT` / `TEMPORAL_QUERY` | 可选 | 通过 `native(capability, **kwargs)` 逃生舱调用，不被统一接口抹平 |

强制项的判据是：**没有它，Thinkback 对外声明的四项契约里有任何一项无法兑现**。

### 3. 擦除档位由服务层判定，不由引擎自报

档位判定顺序：

```
无 SCOPED_ERASE          → 不可召回（只能抑制）
SCOPED_ERASE + 无复核     → 逻辑删除（必须写明残留位置与期限）
SCOPED_ERASE + 复核通过   → 物理擦除
HISTORY_PURGE + 复核通过  → 物理擦除（引擎侧残留已清）
备份过期                  → 不宣称（沿用 ADR-0001）
```

复核口径沿用现有做法：逐条点查，全部查不到才算通过。**查不到就按还在**——谎报已擦除是合规事故。

引擎自己报告的「我删干净了」不采信。MemOS 的 `tree.py:410` 证明了为什么：删除失败只 `logger.warning`，函数照常返回。

### 4. 保留期收归服务层

`add` 的 `expiration_date` 从端口移除。理由：mem0 的 TTL 只 hide 不 delete，Hindsight 没有 per-memory TTL，引擎的 TTL 语义各不相同——「到期先不可达，宽限期满后物理删除」是治理语义（ADR-0010），委托给引擎等于把治理承诺外包。

### 5. 落地顺序

四步，每步 `make check` 可绿：

| 步 | 内容 | 验收 |
| --- | --- | --- |
| 1 | `domain/engine.py` + mem0 适配器（内部逻辑不动） | 适配器契约测试通过 |
| 2 | 能力声明 + 启动期校验 | 「缺强制能力启动失败」与「缺可选能力诚实降级」两组测试 |
| 3 | 服务层切到新端口 + 擦除档位 | 真实栈擦除契约（16/16）与真实栈门禁（10/10）保持全绿 |
| 4 | `expiration_date` 收归服务层（**独立 PR**） | 衰减清扫 + 保留期三段端到端测试 |

第 3 步动擦除语义，单独 PR 单独评审。第 4 步改变现有行为（mem0 的 hide 变 Thinkback 的抑制），不与其他步骤混在一起。

### 落地记录

- **第 1–3 步**：已完成（`6c33759`、`52e91ab`、`8e6873c`）。
- **第 4 步**：已完成。端口 `retain` 不再接受 `expiration_date`；到期日落在
  `metadata["expires_at"]`，由本地索引挡掉过期事实、保留期作业做物理清理。
  顺带消掉一个语义不一致 —— mem0 的 TTL 判定是「到期日当天仍可见」，
  Thinkback 是「当天结束即过期」，两边差一天；移除引擎 TTL 后对外行为由
  更严的本地索引决定，**不变**。
  落地时发现并修掉一个交互缺陷：decay 会抑制已到期的记忆，而保留期作业
  只查 ACTIVE 行 ⇒ 数据无限期留存（ADR-0028）。

## 代价

- 改动面约 900–1350 行（含测试），其中测试适配占 400–600 行（205 处 `"event"` 断言、62 处 `local-p0`、102 个 Backend 测试类）。
- `MemoryBackend` 的 `dict[str, Any]` 返回类型被换成具体类型后，所有构造测试数据的地方要改——这是最琐碎的部分，但也是把隐式约定钉死的过程。
- 引擎从 1 个变 2 个（mem0 + Hindsight）后，**擦除降级语义有两套路径要测**。这是多引擎的真实成本，也是「不同时接第三个引擎」的理由。

  > **2026-12-28 更新**：第二个适配器 `hindsight_adapter.py` 已落地（见上文落地
  > 记录），上面这条代价已经发生；`HISTORY_PURGE` / `CALLER_EXTRACTION` /
  > `RETRIEVE_FILTERS_BEFORE_TOPK` 缺能力的降级路径有独立测试覆盖。
- 第 4 步改变保留期行为，需要产品侧确认。
- `expiration_date` 移除后，引擎侧不再有 TTL 兜底——若服务层保留期作业被误关，到期记忆会一直可召回。这依赖 ADR-0010 的作业默认开启或明确的运维承诺。
