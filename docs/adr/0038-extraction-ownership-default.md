# 抽取权收回为默认路径：own 抽取默认、mem0 降为嵌入与检索

**Status:** implemented
**验收测试:** `tests/unit/test_rerank_wiring.py`; `tests/unit/test_recall_policy.py`; `tests/unit/test_extraction_regression.py`; `tests/unit/test_own_extraction_wiring.py`; `tests/unit/test_api_dependency_wiring.py`; `tests/script/eval/check_extraction_floor.py`; `tests/script/eval_extraction_mode_ab.py`

本条是执行规格 §2.3 的落定。**三步全部实现**（第 1、2 步在 B5，第 3 步在 B6）
—— 所以状态是 `implemented`。

**进度**

| 步 | 状态 | 落地物 |
| --- | --- | --- |
| 1 · 补 rerank | ✅ 已落地 | 引擎重排分进 L3 排序键（`domain/recall_policy.py` + `memory/schemas.py` 的 `rerank_score`）；开关 `MEMORY_RERANK_ENABLED`（**默认关**） |
| 2 · 确定性回归集与硬地板 | ✅ 已落地 | `tests/eval/extraction_cases.json`（10 个用例）+ `tests/eval/extraction_floor.json`（地板）+ `tests/script/eval/check_extraction_floor.py`（接进 `make eval`） |
| 3 · own 抽取切默认 | ✅ 已落地 | 配置项 `MEMORY_EXTRACTION_MODE`（默认 `own`）；装配层注入抽取器；一键回退 `MEMORY_EXTRACTION_MODE=mem0` |

**顺序的修正**：规格原写「1 → 2 → 3」，实际依赖是 **2 → 1 → 3** ——
第 1 步的门槛（「rerank 后排序质量不得低于当前排序」）**需要第 2 步的测量**才能判。
先做第 2 步（回归集与地板），再在它的测量下做第 1 步，最后切第 3 步。

**第 1 步的一个实测结论**：候选列表重排**无效** —— 服务层在
`domain/recall_policy.py::_order_items` 里有一层自己的 L3 排序（按引擎综合分
`score`），会把候选列表的重排**覆盖掉**。所以重排必须作用在**排序键**上：
`MemoryItem.rerank_score`（引擎自己的重排分）作为 L3 排序的**第一键**，
没有它时保持原口径（引擎综合分），缺失重排分排在**最后**（「没有这个判断」
不等于「判断为零」）。

## 第 3 步的落地（B6）

**切默认的位置在装配层，不在库层**：

| 层 | 值 | 为什么 |
| --- | --- | --- |
| `Settings.memory_extraction_mode` | **`own`**（默认） | 生产装配按配置走 —— 切默认落在这一层，回退 = 改一个环境变量 |
| `MemoryService(extraction_mode=...)` 参数默认 | `mem0` | 库级默认不动，避免所有调用方（含测试替身）行为突变 |

回退旋钮是 `MEMORY_EXTRACTION_MODE=mem0`（**不是** `MEMORY_ENGINE=mem0`）：
前者换的是「谁抽」，后者换的是「哪个引擎做存储」。own 模式下引擎仍然是
mem0（退化为纯向量存储，`caller_extracted=True`）。这条区分写在
`.env.example` 的注释里 —— 两个旋钮名字相近，混用会回退错东西。

**真实栈 A/B（16 条半导体语料，2027-01-01）**：

| 模式 | 覆盖率 | 空抽率 | 中文合规 | 耗时 |
| --- | --- | --- | --- | --- |
| mem0 | 1.00（20/20） | 0.00 | 1.00 | 38.4s |
| own | 1.00（20/20） | 0.00 | 1.00 | 29.7s |

own 不低于 mem0（覆盖率打平、空抽率相同、中文合规相同），且**更快**
（少一次 mem0 内部 LLM 往返的叠加）。判据是「可归因」而不是「更强」——
这里两者都没变强，但 own 让归属校验直接作用于**抽出来的原文**。

**行为不变性**：切默认只换「谁抽」，不改「抽出来的东西怎么落」。
`tests/unit/test_own_extraction_wiring.py` 钉住两种模式下本地索引的
状态机 / 来源类型 / 敏感等级 / 来源引用**逐项相同**。

**单测不出网**：own 模式必须调 LLM，所以 `tests/conftest.py` 里
`memory_extraction_mode` 默认置 `mem0` —— 与 L2 LLM 完全同构的处理
（默认关，需要的用例自己开）。

## 背景

L3 抽取（从对话里抽出可召回的事实）的质量**等于**底层引擎的抽取质量。
Thinkback 自己那 8 条抽取指令（`domain/prompts.py`）补偿的是**格式与语言**，
不是**抽取能力**。

上游事实：mem0 v3 的能力提升（LoCoMo 92.5 / LongMemEval 94.4）是
**Platform-only** —— OSS 拿不到。仓库锁的是 mem0 2.2.1（PyPI 上的最新 OSS 版）。
所以「等引擎升级」这条路在 OSS 侧是封死的。

逃生舱存在：`extraction_mode=own`（`src/thinkback/memory/own_extraction.py`）。
但它默认关闭，真实栈 A/B 只证明「打平」，没有证明「更好」。

## 决定

### 1. 判据是「可归因」，不是「更强」

ADR-0015 §2 已经定过口径：抽取的价值在于**能把抽出来的事实归到正确的属主与类型**。
own 模式下归属校验**直接作用于抽取结果本身**，而不是作用于引擎二次改写后的文本 ——
这是 own 与 mem0 的**本质差异**，不是分数问题。

所以本条**不承诺** own 在任何公开榜上更强（ADR-0034：不竞争代理记忆能力基准）。
它承诺的是：抽取结果可归因。

### 2. 三步，顺序不可颠倒

| 步 | 动作 | 门槛 |
| --- | --- | --- |
| 1 | **补 rerank**：接上 mem0 的 5 种 reranker / hindsight 的 `reranker_score`（现在一个都没用，`service.py` 只读 `breakdown["semantic_score"]`） | 同批真实召回落料上，rerank 后排序质量**不得低于**当前排序 |
| 2 | **建确定性回归集并设硬地板** | 地板写进 `make check`，低于地板 = 失败（红），不是 warning |
| 3 | **切 own 为默认**（mem0 降为嵌入与检索，`infer=False`） | 回归集上 own **不低于** mem0（覆盖率 / 空抽率 / 中文合规）；四态语义、准入、擦除证明、溯源链路不受影响 |

**为什么不能跳到第 3 步**：语义 + BM25 已实测无收益（候选池见底，符号检验 p=1.00），
而 own 模式会**失去 mem0 的实体链接与 BM25 融合**（`infer=False` 时引擎只做嵌入）。
**候选池内的重排（rerank）才是同一问题的另一种解法** —— 既然扩池无效，
就只能在池内重排。跳到第 3 步等于同时换掉两个变量，召回质量下降时无法归因。

### 3. 保留一键回退

`MEMORY_ENGINE=mem0` 保留为可选路径，**不删代码**。切默认是一次行为变更，
必须留退路 —— 否则一旦线上召回质量下降，只能靠改代码救火。

## 代价

- **短期可能变慢**：own 抽取多一次 LLM 调用（mem0 内部抽 vs Thinkback 自己抽）。
- **失去 mem0 的实体链接**（若不回填）：这是第 1 步 rerank 与第 2 步回归集要
  覆盖的主要风险面。
- **多一套维护成本**：抽取指令、类型策略、归属校验都要自己维护，不能等上游。

## 验收测试（已落地）

- **回归集地板**：确定性回归集（`tests/eval/extraction_cases.json`，10 个用例）
  + 硬地板（`tests/eval/extraction_floor.json`），校验脚本接进 `make eval`；
  变异审计实测能抓住回归（去掉全角引号归一化会让检查变红）。
- **own ≥ mem0**：`tests/script/eval_extraction_mode_ab.py` 真实栈 A/B —— 16 条
  半导体语料，mem0 与 own 的覆盖率 / 空抽率 / 中文合规**打平**
  （1.00 / 0.00 / 1.00），own 更快（29.7s vs 38.4s）。
- **切换后行为不变**：两种模式下本地索引元数据（状态机 / 来源类型 / 敏感等级 /
  来源引用）逐项相同（`tests/unit/test_own_extraction_wiring.py`）；
  正文不同是切换的**目的**本身（mem0 模式存原文，own 模式存抽出的事实）。
- **可退回**：`MEMORY_EXTRACTION_MODE=mem0` 一处开关即回退（装配层测试覆盖
  两种模式的接线）。**注意旋钮名**：不是 `MEMORY_ENGINE=mem0`（后者换的是
  「哪个引擎做存储」，own 模式下引擎仍是 mem0）。

## 与其它 ADR 的关系

- **ADR-0015**（抽取归属）：本条采用它的「可归因」口径。
- **ADR-0034**（不竞争能力榜）：本条据此**不承诺**公开榜分数。
- **ADR-0019 / 0021**（引擎中立与后端可插拔）：本条要求切默认后仍可退回 mem0，
  两者不冲突。
