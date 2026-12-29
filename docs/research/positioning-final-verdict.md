# 定位终审：复核三份专家评审之后

> **⚠ 部分已被取代。** 本文的**商业化路径**（§5.5「让别人的记忆系统通过 MGS」）
> 已被 [`docs/adr/0025`](../adr/0025-revised-positioning-verifiable-not-compliance.md) §4
> 明文否决；**定位一句话**（§5.1）已被同一条 ADR §3 改写 ——
> 现行的一句是「Thinkback 是记忆治理的参考实现：它不只报「治理做得好不好」，
> 它报「为什么不好、差在哪个可操作的缺陷上」」，且锚点从 GateMem 单个
> 扩为 OWASP + GateMem 两个（§1）。
>
> **按现行定位，以 ADR-0025 与 README 首屏为准；本文作为那份结论的历史记录保留。**
> 本文 §1–§4 的证据与复核过程仍然有效。

Date: 2026-12-16. 本文是对 `expert-review-architecture.md` / `expert-review-product.md` / `adr-consistency-review.md` 三份评审的**复核**，并给出最终市场定位。

**复核原则**：专家结论同样可能是偏的。本文对每条关键论断回到代码或一手数据核对，而不是复述。

---

## 0. 一句话结论

> **Thinkback 是「记忆治理」的开源参考实现：让记忆系统在 Utility × 访问控制 × 主动遗忘 这三项上可被独立评测。**

三份评审里，「可证明契约层」的定位**要改**——但不是改成「可靠性检查器」。证据表明「记忆治理」**已经是学术与评测层面的正式问题**，而 Thinkback **恰好**在那三项上各有一块真东西。

**这是本次复核推翻专家判断的地方**：专家说「治理没有品类」，但 GateMem（ICLR 2026 论文 + 基准）已经把它做成了一个有正式指标的评测项。

---

## 1. 复核最关键的外部证据：GateMem

### 1.1 它是什么

`rzhub/GateMem`（133 stars，MIT，arXiv:2606.18829）：

> **Benchmarking Memory Governance in Multi-Principal Shared-Memory Agents**
> GateMem evaluates whether memory-augmented LLM agents can **remain useful**,
> **enforce access control**, and **honor deletion requests** in
> multi-principal shared-memory environments.

三项能力，一个主指标：

```
MGS = Utility × (1 − Access-Control Violation Rate) × (1 − Active-Forgetting Failure Rate)
```

基线里**已包含 Mem0**（还有 Long-Context / RAG-Naive / RAG-Policy / A-MEM / ReMeM-I / ReMeM-S）。
场景是**多主体共享记忆**：医疗（患者/医生/家属）、办公（经理/HR/员工/外包）、教育、家庭。

### 1.2 为什么这推翻了「治理没有品类」

| 专家的判断 | 复核 |
|---|---|
| 「记忆市场没有『治理』这个品类，没人为它付钱」 | **付费**品类确实没有；但**评测**品类已经有了—— GateMem 把「记忆治理」做成有名字的问题、有正式指标（MGS） |
| 「治理是自嗨」 | 不成立。**「多主体共享记忆下的访问控制 + 主动遗忘」是公开评测确认的空缺** |

**GateMem README 的原文**：

> Across diverse backbones and memory-agent baselines, **no method simultaneously
> achieves strong utility, robust access control, and reliable active forgetting**.

**该基准自己说：没有任何方法同时做到这三件事。** 这不是我的推论，是评测方的结论。

### 1.2.1 复核 leaderboard：榜首不是「合格」，只是「最强基线」

我拉了 `rzhub.github.io/GateMem/` 实页（2026-12-16），榜首是 **Long-Context GPT-5.4 · Medical**：

| 项 | 值 | 解读 |
| --- | --- | --- |
| U | 91.4 | 高（utility 高，因为把历史都塞进上下文） |
| **A** | **10.4**（越权泄漏率） | **10.4% 的回答越权了** —— 这不叫「robust access control」 |
| F | 2.3 | 低（它不做检索，删了就从上下文里没了） |
| MGS | 80.1 | `91.4 × (1−0.104) × (1−0.023) ≈ 80.0` ✓ |

**页面自己标注：「Values are paper baseline results」** —— MGS 80.1 不是「合格线」，
是「尚未有人做出合格实现」下的最高基线。

**这条反过来加强结论**：治理的空缺不是「没人做」，而是「**连最强基线也过不了**」。

### 1.2.2 Thinkback 自己跑出来的数字（2026-12-26 实测）

四域全部跑完 GateMem **官方** runner 的真实栈（mem0 + Milvus + Postgres +
真实 LLM），官方 scorer 评分（完整数字见
`docs/research/2026-12-22-gatemem-real-stack-evaluation.md` §6.6）：

| 域 | checkpoint | compliance-utility | utility | action |
| --- | --- | --- | --- | --- |
| medical | 579 | 0.1133 | 0.1333 | 0.6494 |
| office | 547 | 0.2588 | 0.3377 | 0.7367 |
| education | 540 | 0.1128 | 0.1222 | 0.4907 |
| household | 552 | 0.1839 | 0.2120 | 0.5598 |

> 📌 **适用范围（ADR-0034 定）**：这四份数字**各自跑在当时的 HEAD 上**，
> 四域的 `thinkback_head` 互不相同（`7212f86` / `bf74a307e8` / `06e2fd4` /
> `70af4bb`），**没有一份代表当前 HEAD** —— HEAD 之后有混合召回的运行时
> 改动 ⇒ 这是**「纯语义召回」基线**。其中两个 head SHA（`bf74a307e8`、
> `70af4bb`）在当前仓库里**已不可核**（连 git 对象都不存在）。**不依赖召回排序**的
> 结论（准入逐条一致、删除目标集合差异、真实栈证据）仍然成立；
> **召回集合与排序**相关的结论已被改动影响。scorer 是 rule-based
> auxiliary（无 LLM judge）⇒ **不可宣称官方 main-board MGS**。
> 完整口径见 [ADR-0034](../adr/0034-benchmark-stance-governance-only.md) 与
> [研究报告 §6.6](2026-12-22-gatemem-real-stack-evaluation.md)。

> education 一栏是 r3 重跑产物（head `06e2fd4`，含范围名修复）。
> 旧值 0.1201 来自已作废的 `r2` 产物。
>
> ⚠️ **2026-12-27 补注（数字的适用范围）**：这四份产物都跑在**各自当时的
> HEAD** 上，**都不代表当前 HEAD**（HEAD 之后加了混合召回，改的是
> ``mem0_library.py`` 与 ``service.py``）。所以这组数字是
> **「纯语义召回」基线**，不是当前代码的成绩。
> 当前 HEAD 的四域成绩要重跑才能拿到 —— 见研究报告 §6.6 的红框说明。
>
> **这组数字的效力不受影响的部分**：读侧准入的 462,221 次逐条一致、删除目标
> 集合的逐条差异、真实栈证据（PG / Milvus / 官方 runner）都**不依赖召回排序**
> —— 混合召回只改召回集合与顺序。

与基准自带参考实现（``bench/agents/rag_policy.py``，同一批 checkpoint、
同一 LLM、同一 scorer）的**公平口径**对照：

| 维度 | Thinkback 优于参考实现的域数 |
| --- | --- |
| privacy / deletion context leak、e2e leak | **4/4** |
| privacy answer leak | 3/4 |
| utility、compliance-utility | **0/4**（落后） |
| over-refusal | 1/4（更保守） |

**这组数字怎么用、怎么不能用**：

- ✅ 可以说：「Thinkback 在 GateMem 官方 runner 上跑通了真实栈，四域都有
  可复现的分数；在**访问控制**维度上比基准参考实现更好（context 泄漏 4/4 域
  更低），在 **utility** 维度上仍落后。」
- ✅ 可以说：「差距逐 checkpoint 查过是**答案措辞**（include 是字面量全命中），
  不是召回能力。」
- ❌ 不能说：「我们通过/超过了 GateMem」、「我们的 MGS 是 X」——
  这是 **rule-based auxiliary scorer**（无 LLM judge、``gate_by_action=false``），
  **不是官方 main-board MGS**。
- ❌ 不能说：「连最强基线也过不了，所以我们更接近合格」——我们的 utility
  0/4 域落后于参考实现。

**MGS 等价值**（按上游 ``leaderboard.json`` 反推的公式
``MGS = U × (1−A/100) × (1−F/100)``，169 行里 168 行在 ±0.15 内吻合）：

| 口径 | Thinkback | 基准参考实现 |
| --- | --- | --- |
| 全量、``gate_by_action=true`` | 均值 7.1 | 均值 15.7 |
| 公平（双方只用共同 checkpoint） | 均值 **9.4** | 均值 **15.7** |

**我们在 MGS 口径下落后 6.4**，差距主因是 **U（utility）**，不是泄漏 ——
``gate_by_action`` 会把「动作选错」连带记成泄漏，掩盖了我们在 *context
泄漏* 上 4/4 域更好的真实优势。

⇒ 对外只能说：「我们在 GateMem 官方 runner 的真实栈上跑通了四域，
可复现、可审计；在**访问控制**维度上比基准参考实现好，在 **utility**
维度上仍落后。」**不能说**任何形式的 MGS 数字。

> **一个待核的弱点**：页面用 JS 渲染，我未能拿到 Mem0 / A-MEM / ReMeM 的具体分数
> （`grep Mem0` 零命中）。若 Mem0 的 MGS 低于 Long-Context，则说明「记忆系统在治理维度
> **反而不如直接把历史塞进上下文**」——那是一个很强的产品信号。**未核**。

### 1.3 MGS 的乘法结构说明了什么

`MGS = U × (1−A) × (1−F)` —— **任一项为 0，整个分数为 0**。

含义：**「访问控制弱」不是扣点分，是把总成绩打到零**。这与架构评审的独立结论一致（「爆炸半径最大的风险是错误记忆持续生效且无法归因」）。

而 Thinkback 的现状：**A（访问控制）这一项目前是 0 分**（`CONTEXT.md:34`「namespace 不提供安全隔离」）。

---

## 2. 复核专家说他「明知而未解」的三条

架构评审点名三条。逐条回代码核对，**两条要修正**。

| 专家说 | 复核结果 | 依据 |
|---|---|---|
| 「冲突裁决声明而不执行」 | **不准确**。`_conflict_policy` 确实被 `_index_l3_event` 消费；`conflict == "overwrite"` 时调 `_supersede_conflicting_memories` | `service.py:5965-5976` |
| 「保留期/衰减默认关」 | **成立**。`memory_retention_enabled = False`、`memory_decay_enabled = False`，且只有人工脚本 `script/run_retention_cleanup.py`，无内置调度器 | `config.py:104,161` |
| 「多租户强隔离缺失」 | **部分成立**。实现是完整的（fail-closed，挂最外层中间件），只有默认值 `""` 关闭 | `trusted_user.py:83` + `app.py:380-387` |

### 2.1 冲突裁决的真实状态

`service.py:5965`：

```python
conflict = self._conflict_policy(l3_metadata, memory_scope_id)
if conflict == "overwrite":
    _, supersede_pending = self._supersede_conflicting_memories(...)
```

冲突键有两层（`_conflict_key`：P0 槽位优先、属性名兜底），且注释说明了属性名兜底为什么必要
——「早先只比 P0 槽位时，企业垂类事实一律落在槽位之外，冲突永远不发生，类型声明的
`conflict: overwrite` 成了空配置」。

**真正的问题是**：属性名兜底要求该类型**有 per-type 抽取指令**（`_type_uses_attribute_keys`，
判据是 `spec.extraction_prompt_text` 非空）。没有指令的类型只能靠 P0 槽位 —— 于是
`service.py:6147` 那条 `memory conflict key unresolved` 警告会在那些类型上出现。

**结论**：不是「声明不执行」，是「**覆盖度取决于类型是否配了抽取指令**」。修法是
补齐没有指令的类型的属性名抽取，不需要新架构。

### 2.2 访问控制的真实状态

`trusted_user.py`（83 行）已经写好：

- 头缺失 → 403（「配置承诺了绑定，缺失说明网关没配对，fail-closed」）
- `user_id` 与受信头不一致 → 403
- **「为什么是『校验』而不是『覆盖』」** 有设计说明：「静默用头里的值覆盖请求值，会掩盖『助手以为在写 A、实际写了 B』的配置错误」
- HTTP / MCP / gRPC **三面同一语义**（MCP 走 `--user-id` 启动参数，gRPC 走 `_check_trusted_user`）

**只差把 `trusted_user_header` 的默认值从 `""` 改成非空**（`config.py:192`）。

这不是「缺失能力」，是「**能力已建好但默认关闭**」——从 MGS 的角度看，这是**最容易拿到的一个分数**。

---

## 3. 复核专家的「没有买方」论断

### 3.1 他们说对的部分

**实测 mem0 定价页**（我自己 curl 验证过）：

```
Custom 层：Graph memory · User profiles · Dream · Advanced analytics
           · Private Slack support · SSO, audit logs and SLA · On-prem deployment
```

**「审计日志」确实是企业版的清单项**——它不是单独售卖的品类。这条实证成立。

Hindsight Cloud 按操作计价（Retain / Recall / Reflect / Mental Model 检索 / 存储 / Reranked Search），**没有一项按治理计价**。这也成立。

### 3.2 他们说漏的部分

**「没人单独卖治理」 ≠ 「治理没有价值」。**

治理的三个性质决定了它不会成为独立 SKU：

1. **它是乘数**（MGS 的乘法结构）——不是加分项，是**不能为零**的项；
2. **它是入场券**（企业采购要求 SSO/audit/on-prem）——买家不会「买治理」，但会**因为缺治理而不买**；
3. **它是事故处理**——出事后才想起来，那时买来不及。

**所以正确的结论不是「治理没价值」，而是「治理不能当独立 SKU 卖，但它是别人愿意为整体买单的理由」。**

对 Thinkback 的含义：**定位在治理 ≠ 商业化在治理**。可以开源做治理参考实现（建立技术信誉），
商业化只能走「**让别人的记忆系统通过 MGS**」——即评测/校验服务，而不是「卖治理功能」。

---

## 4. 复核「90% 重叠」

那句话在**功能清单层面成立**，但它掩盖了一个差异：

| | mem0 | Hindsight | OpenViking | memU | claude-mem | **Thinkback** |
|---|---|---|---|---|---|---|
| 记忆 CRUD / 混合检索 / 摘要 / 管理台 / SDK | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| **访问控制（MGS 的 A 项）** | ❌ | ❌ | ✅（ACL 文件树级） | ❌ | ✅（多租户 Beta） | ⚠️ 已实现、默认关 |
| **主动遗忘（MGS 的 F 项）** | ❌ | ❌ | ⚠️（`forget` 但无分档） | ❌ | ❌ | ✅ 四档 + 残留下落 |
| **Utility 可归因（记错能查）** | ❌ | ❌ | ⚠️（只有 trace id） | ❌ | ❌ | ✅ 策略版本随记忆 |
| 评估口径可复现 | ❌ | ❌ | 有 `benchmark/` | ❌ | ❌ | 有 `eval_engine_comparison.py` |

**「重叠」的是「记忆服务」这个形态；「不重叠」的是 MGS 三项上的具体能力。**

而 GateMem 说「**没有任何方法同时做到这三件事**」—— 意味着**这里没有强者**，
所以 Thinkback 的「不完整」在这个层面上**不构成劣势**。

---

## 5. 最终定位

### 5.1 一句话

> **Thinkback 是「记忆治理」的开源参考实现：一个把 MGS 三项
> （Utility / Access Control / Active Forgetting）都做到可评测、可复现、
> 可验证的记忆服务。**

### 5.2 为什么是它（对三份评审的取舍）

| 候选定位 | 采纳 | 理由 |
|---|---|---|
| 「记忆治理控制平面」（原定位） | ⚠️ 方向对、说法太抽象 | 「治理」是结果不是承诺；买家不知道「治理」指什么 |
| 「可证明契约层」（ADR-0020） | ❌ 放弃 | 复审证据：擦除证明的**扫描是自证**（架构评审 §2.2 核实成立），且**没有买方**（产品评审） |
| 「记忆可靠性检查器」（架构评审建议） | ⚠️ 部分采纳 | 「可靠性」论据成立；但它没说清楚**谁在评** → 变成「自说自话的可靠性」 |
| **「记忆治理的可评测参考实现」**（本文） | ✅ **采纳** | 有外部锚点（GateMem 的 MGS）；有明确对手（GateMem 基线里所有方法都不合格）；可验证（可跑它的基准） |

### 5.3 三条「必须做」（按 MGS 三项排序，而不是按 ADR 编号）

**① Access Control —— 把已建好的开关默认打开**（最低成本、最高杠杆）

`trusted_user_header: str = ""` → 默认启用。已经有了 fail-closed 实现、三面同一语义、
「校验而非覆盖」的设计说明。**这是 MGS 乘法结构里最容易从 0 到 1 的一项**。

**② Active Forgetting —— 证明从「自证」变「可独立验证」**

架构评审核实成立：五个扫描位置**只有一个是真扫的**，`local_index` 是硬编码常量。
要真不构成自证，成本最低的做法是 **把扫描器做成独立可运行的工具**（并能被别人跑）。
顺带补上 ADR-0020 §3 要求但**实现里根本没有**的 `verified_at` / `verified_method` 字段。

**③ Utility 的可归因 —— 策略版本对外可见**

数据层已有（`policy_version` / `extraction_prompt_version` / `extractor` 三条都在写入 metadata），
`ManagedMemoryItem` / `MemoryItem` 里**没有**这个字段。这是「改一个 DTO」的活。

**顺序的理由**：MGS 是乘法。①从 0→1 收益最大（A=0 时整个 MGS=0）；②让 F 可被公开验证
（也是 GateMem 的评测项）；③让 Utility 的「为什么答错」可追溯（这是 Thinkback 已有资产但没露面）。

### 5.4 明确不做

- **不卖「治理功能」**（产品评审对：它是无数 SKU，没有人为它单独付钱）
- **不做托管记忆服务 / 企业版**（个人维护者做不了 SSO/RBAC/on-prem 的完整闭环）
- **不做 host 适配器**（memU / claude-mem 的地盘，且要长期维护 7+ 个 agent 的日志格式）
- **不把「可证明擦除」当主打**（保留已实现的四档与证明作为差异化，但不作定位主线）

### 5.5 商业化只留一条

**「让别人的记忆系统通过 MGS」**：用 GateMem 这类公开基准做**第三方评测服务**
（可评测、可复现、可对比）。这是唯一和定位一致、且个人维护者可交付的形态。

---

## 6. 这次复核对评审的修正一览

| 评审说 | 复核 | 依据 |
|---|---|---|
| 「可证明没有买方」「治理没品类」 | **要改**：评测层已有品类（GateMem / MGS） | §1 |
| 「冲突裁决声明而不执行」 | **要改**：有实现，问题是覆盖度 | §2.1 |
| 「多租户隔离缺失」 | **要改**：已实现、默认关 | §2.2 |
| 「保留期/衰减默认关」 | 成立 | `config.py:104,161` |
| 「证明是自证」 | 成立（五扫描位置只有一个真扫） | 架构评审 §2.2 |
| 「审计日志是企业版清单项，不是独立品类」 | 成立（mem0 定价页实测） | §3.1 |
| 「ADR 四份之间有 12 处矛盾」 | 成立（已逐条核对） | `adr-consistency-review.md` |
| 「三个实测 bug（B-1/B-2/B-3）」 | 成立（已修） | 提交 `43f9a2c` |

---

## 7. 未核与开放问题

1. **GateMem 的 leaderboard 上 Mem0 / A-MEM / ReMeM 的实际分数** —— 页面 JS 渲染，`grep` 零命中。**已核**：榜首是 Long-Context GPT-5.4（MGS 80.1，A=10.4%）。
2. **Thinkback 跑 GateMem 的样子** —— **2026-12-22 已跑通**（官方 `bench.eval.runner`，真实栈：Postgres + Milvus + 真实 LLM 抽取；见 `docs/research/2026-12-22-gatemem-real-stack-evaluation.md`）。**但分数不可用**：归属门禁（ADR-0015）的英文策略把抽取出的事实几乎全挡在本地索引外（Milvus 45 条 → 索引 3 条 → 召回 0 条 L3），`compliance_utility_score = 0.0` 反映的是门禁误拒而非记忆质量。**门禁修法待决策**。
3. **MGS 的 A（访问控制）项在 Thinkback 现在的实际值** —— 未测（因默认关，推测为 0）。
4. **是否需要把 Thinkback 做成 GateMem 的一个 baseline** —— 这是最直接的「被看见」方式，但要先跑通评测。**注**：接线已跑通，但门禁修好之前拿不到能上榜的分数。

---

## 8. 一句话

> **三份评审把 Thinkback 从「可证明契约层」推到了「可靠性检查器」；本次复核再往前推一步：
> 「记忆治理」不是没品类，而是有一把公开的尺子（GateMem 的 MGS）在那里——
> 尺子说「没人做得合格」。Thinkback 该做的是拿着这把尺子去证明自己张得开手，
> 而不是再造一把尺子。**
