# 抽取权收回为默认路径：own 抽取默认、mem0 降为嵌入与检索

**Status:** partially implemented
**验收测试:** `tests/unit/test_rerank_wiring.py`; `tests/unit/test_recall_policy.py`; `tests/unit/test_extraction_regression.py`; `tests/script/eval/check_extraction_floor.py`

本条是执行规格 §2.3 的落定。**第 1、2 步已实现（B5），第 3 步（切 own 为默认）
未实现（B6）** —— 所以状态是 `partially implemented`。

**进度**

| 步 | 状态 | 落地物 |
| --- | --- | --- |
| 1 · 补 rerank | ✅ 已落地 | 引擎重排分进 L3 排序键（`domain/recall_policy.py` + `memory/schemas.py` 的 `rerank_score`）；开关 `MEMORY_RERANK_ENABLED`（**默认关**） |
| 2 · 确定性回归集与硬地板 | ✅ 已落地 | `tests/eval/extraction_cases.json`（10 个用例）+ `tests/eval/extraction_floor.json`（地板）+ `tests/script/eval/check_extraction_floor.py`（接进 `make eval`） |
| 3 · own 抽取切默认 | ⏳ 未实现 | B6 |

**顺序的修正**：规格原写「1 → 2 → 3」，实际依赖是 **2 → 1 → 3** ——
第 1 步的门槛（「rerank 后排序质量不得低于当前排序」）**需要第 2 步的测量**才能判。
先做第 2 步（回归集与地板），再在它的测量下做第 1 步，最后切第 3 步。

**第 1 步的一个实测结论**：候选列表重排**无效** —— 服务层在
`domain/recall_policy.py::_order_items` 里有一层自己的 L3 排序（按引擎综合分
`score`），会把候选列表的重排**覆盖掉**。所以重排必须作用在**排序键**上：
`MemoryItem.rerank_score`（引擎自己的重排分）作为 L3 排序的**第一键**，
没有它时保持原口径（引擎综合分），缺失重排分排在**最后**（「没有这个判断」
不等于「判断为零」）。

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

## 验收测试（待落地）

- 回归集上的抽取覆盖率 / 空抽率 / 中文合规：own ≥ mem0，否则红。
- 切换后四态语义、准入过滤、擦除证明、溯源链路的行为不变（既有测试全绿）。
- `MEMORY_ENGINE=mem0` 可退回，且退回后行为与切换前一致。

## 与其它 ADR 的关系

- **ADR-0015**（抽取归属）：本条采用它的「可归因」口径。
- **ADR-0034**（不竞争能力榜）：本条据此**不承诺**公开榜分数。
- **ADR-0019 / 0021**（引擎中立与后端可插拔）：本条要求切默认后仍可退回 mem0，
  两者不冲突。
