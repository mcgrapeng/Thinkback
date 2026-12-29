# 基准立场：不竞争代理记忆能力基准，只在治理维度评测

**Status:** implemented
**验收测试:** `tests/unit/test_benchmark_stance_contract.py`; `docs/research/2026-12-22-gatemem-real-stack-evaluation.md` §6.6.1.1（适用范围记录）

本条裁决 spec §15 任务 4 的 **A / B 两条路**：**A**（在 LongMemEval /
MemoryAgentBench 选最小可复现子集跑真实栈，公开 harness、judge、subset、
predictions 与 manifest）还是 **B**（明确声明不竞争代理记忆能力基准，只在
治理三要素评测）。结论是 **B**。

同时处理 GateMem 现状：四域数字是各自当时 HEAD 的纯语义基线，**永久标注
适用范围**，不重跑。

## 背景

### 1. 任务 4 的两个选项

| | A：参与主流能力基准 | B：只在治理维度评测 |
| --- | --- | --- |
| 做什么 | 选 LongMemEval / MemoryAgentBench 的最小可复现子集，跑真实栈，公开 harness / judge / subset / predictions / manifest | 声明不竞争代理记忆能力基准，只在治理三要素上评测 |
| 对外能说什么 | 「在 X 基准上拿了 Y 分」 | 「治理维度可验证、可归因」 |
| 成本 | 新增一套 judge 依赖 + 一套预测产物格式 + 持续跟上游 | 维护现有治理评测 |

### 2. 已经有三份证据指向 B

**证据一：ADR-0025 §3 已经定了同一件事。**

> ### 3. 不以「在 GateMem 上赢」为定位目标
>
> **GateMem 数据显示：赢 Long-Context 不现实**（MGS 49.0 vs Mem0 18.0，
> 且差距主体在 U）。

ADR-0025 §3 还把现实目标写成三条：①「在『外部记忆』类别里做到最好」；
②「在榜单没印的 context 级指标上给出可验证的差异」；③「做『失分归因』」。
**这三条都在 B 的范围内**。任务 4 的 A/B 择一，本质是问「要不要推翻
ADR-0025 §3」—— 而推翻它需要新的、推翻当时判断的证据。

**证据二：当前 HEAD 的四域实测已经在 utility 上落后于基准自带参考实现。**

`docs/research/positioning-final-verdict.md` §1.2.2 的公平口径对照：

| 维度 | Thinkback 优于参考实现的域数 |
| --- | --- |
| privacy / deletion context leak、e2e leak | **4/4** |
| privacy answer leak | 3/4 |
| utility、compliance-utility | **0/4**（落后） |
| over-refusal | 1/4（更保守） |

**我们在访问控制维度更好，在 utility 维度落后。** A 要做的事（再报一个
能力基准的分数）落在**落后**的那一维上 —— 那会得到一个更差的数字，且与
ADR-0025 §3 的判断一致：赢不了。

**证据三：路径 A 的成本与它要证明的东西不匹配。**

实测两个基准的现状（2026-12-29 取数）：

| 基准 | 现状 | 对 Thinkback 的适配成本 |
| --- | --- | --- |
| LongMemEval | 原数据集 `xiaowu0162/longmemeval` **已废弃**（HF 描述明写「replaced by longmemeval-cleaned」）；`longmemeval_m_cleaned.json` 单文件 **2.74 GB**（2,737,100,077 字节），`s_cleaned` **277 MB** | 需要新写一套数据装载 + 会话重放 + LLM-judge（`gpt-4o` 等价物）+ 答案解析；上游 dataset 还在动（`longmemeval` 最后更新 2025-09，cleaned 版另行维护） |
| MemoryAgentBench | 仓库 `HUST-AI-HYZ/MemoryAgentBench` 存在（论文 arXiv:2507.05257，作者含 Julian McAuley） | 其四项核心能力是 **Accurate Retrieval / Test-Time Learning / Long-Range Understanding / Conflict Resolution** —— 每项都要为 Thinkback 单独做一套判定口径（**CR 那一项正好撞上 Thinkback 的冲突解决语义**，但 GateMem 的角色/关系规则与 Thinkback 的归属模型不是一回事，要重写判定） |

关键问题不是「跑起来要多久」，而是：**A 产出的分数要能对外说，就必须
与上游其它系统的同口径分数可比**。那要求：同一 reader、同一 judge、同一
prompt、同一 checkpoint 集。而 LongMemEval 的 QA accuracy 口径依赖
**特定 LLM 的答案措辞**（`docs/research/positioning-final-verdict.md` 已
记录 Thinkback 在 GateMem 上的差距主因是「答案措辞（include 是字面量
全命中），不是召回能力」）—— 换一个 judge，utility 分数就不可比。

⇒ **A 的数字要么不可比，要么需要持续维护一套跟上游同步的评测栈。** 而
 Thinkback 要证明的东西（治理可验证、失效可归因）**不需要**这个。

### 3. 但 GateMem 现状不能不管

四域数字（`docs/research/2026-12-22-gatemem-real-stack-evaluation.md`
§6.6）是 Thinkback 目前**唯一**跑过真实栈的第三方基准结果。它们有两个
必须处理的问题：

1. **都不代表当前 HEAD**。四份产物的 `thinkback_head` 各不相同
   （`7212f86` / `bf74a307e8` / `06e2fd4` / `70af4bb`），HEAD 之后有实质
   运行时改动（混合召回改的是 `mem0_library.py` + `service.py`）⇒ 这组
   数字是**「纯语义召回」基线**，不是当前代码的成绩。
2. **其中两个 head SHA 已不可核**。`bf74a307e8` 与 `70af4bb` 在当前仓库里
   **连 git 对象都不存在**（`git cat-file` 报 `could not get object info`）——
   历史重写 + 对象回收之后彻底没了。

spec 任务 4 给的两个处置是「明确重跑当前 HEAD」或「**永久标注适用
范围**」。选后者，理由是：

- **重跑的成本与它买到的東西不成比例**：四域真实栈跑一遍要 mem0 + Milvus +
  Postgres + 真实 LLM 跑 500+ checkpoint × 4 域，而产出的是**一组
  基准辅助分数** —— 不是 Thinkback 的决策依据。
- **重跑还会引入新问题**：跑完又是一个新 HEAD，等下次改代码又要重跑。
  「永久标注适用范围」才是能长期成立的处置。
- **已有的标注已经接近完整**：研究文档 §6.6 / §6.6.1.1 已记录四域 head
  不同、哪些 SHA 不可核、哪些结论不依赖召回排序、哪些依赖。**缺的只是
  把它提升成一条显式的、面向读者的口径。**

## 决定

### 1. 取路径 B：声明不竞争代理记忆能力基准

**对外口径**（中英 README 一致）：

> Thinkback 不参与代理记忆能力的排行榜竞争。它评的是**治理维度**：
> 记忆能不能被验证、被删除、被归因。能力基准（LongMemEval /
> MemoryAgentBench / GateMem MGS）上的分数不是我们的定位依据。

**并且明确说出不做什么**，避免读者自己补脑：

- 不宣称在 LongMemEval / MemoryAgentBench / GateMem 上领先或排名；
- 不把 GateMem 的 MGS 换算值写进任何对外材料（ADR-0025 §3 已否决）；
- **不否认**自己跑过 GateMem 官方 runner 的真实栈四域 —— 那是既有资产，
  它证明的是「治理维度可复现、可审计」，不是「能力领先」。

**治理维度已经有的评测**（本条的「只在治理三要素评测」的落点）：

| 要素 | 落在哪 | 现状 |
| --- | --- | --- |
| 准入与隔离 | `tests/eval/baseline.json` 的「隔离」「安全」类 | 11 个类别全部 `min_pass_rate = 1.0` |
| 擦除与失效 | 同上的「删除」类 + GateMem 真实栈四域（context / e2e leak） | 已有逐 checkpoint 证据 |
| 归因 | GateMem 失分归因（每条 A/F/U 失分归到可操作缺陷） | 已在 `docs/research/2026-12-22-gatemem-real-stack-evaluation.md` |

### 2. GateMem 四域数字：永久标注适用范围

`docs/research/2026-12-22-gatemem-real-stack-evaluation.md` §6.6 已是
四域数字的**唯一权威出处**，本条在该处补一个**面向读者**的适用范围框，
并把「两个 SHA 不可核」这件事从脚注提到台面上：

- 这组数字跑在**各自当时的 HEAD** 上，**都不是当前 HEAD 的成绩**；
- 四域的 head 分别是 `7212f86` / `bf74a307e8` / `06e2fd4` / `70af4bb`，
  其中**后两个在当前仓库里已不可核**（`git cat-file` 查不到对象）；
- 它们的**效力范围**：读侧准入的 462,221 次逐条一致、删除目标集合的逐条
  差异、真实栈证据（PG / Milvus / 官方 runner）**不依赖召回排序**，仍然
  成立；而**召回集合与排序相关的结论已被 HEAD 之后的混合召回改动影响**，
  要拿当前 HEAD 的数字得重跑；
- scorer 是 **rule-based auxiliary**（无 LLM judge、`gate_by_action=false`），
  **不可宣称官方 main-board MGS**。

同时在 `docs/research/positioning-final-verdict.md` §1.2.2 的表格旁加同一
个适用范围注记 —— 那是研究文档里最容易被单独摘出来的那份数字。

### 3. 加一条防漂移的门禁：对外文档里不得出现可被读成「能力领先」的表述

本条要防的是**将来**有人往 README 里加一句「我们的召回准确率超过 X」。
所以加一条契约测试，扫描**对外文档**（README 中英 + docs/ 顶层 + CONTEXT）
里的基准表述，命中以下任一模式即失败：

- 把 Thinkback 与具体基准系统的**能力分数**并列比较（且读起来是领先）；
- 出现 `MGS` 数字；
- 出现「第一 / 领先 / 领先于 / 超过」与基准名的组合。

**明确放行**的（不是能力领先表述）：

- `docs/API.md` 里「GateMem 的遗忘轴（F）测的是…」—— 那是**方法论引用**
  （为什么 `refuse` 与 `no_memory` 不能混同），不是分数宣称；
- `docs/research/` 下的研究记录 —— 那里本来就保存四域数字与其边界，
  标注适用范围即可，不必删数字；
- ADR-0025 §3 的「不以在 GateMem 上赢为定位目标」—— 那是**否决**表述。

### 4. 验证前不引用未落定分数

本条不引用任何新的分数。四域数字**全部**来自既有产物（manifest 的
`summary` 与 summary.md），本条只是给它们加适用范围标注 —— 不重跑、
不改数。

## 代价

- **放弃一个看起来「更有说服力」的对外数字**。能力基准分数在传播上比
  「治理维度可验证」好讲。这是真实代价。
- **门禁会误伤一部分合法表述**。所以模式必须窄：只拦「分数并列比较」
  与「MGS 数字」，不拦「我们跑过 GateMem 官方 runner」这类事实陈述
  （这是资产，不能因为怕被读成排名就藏起来）。
- **四域数字会越来越旧**。永久标注适用范围意味着它们**不更新**。读者
  可能问「现在是多少」—— 答案只能是「需要重跑，本条决定不做」。这是
  自觉接受的：数字陈旧比数字可比性错误更安全。
- **不重跑意味着 HEAD 的召回改动没有被基准验证过**。混合召回改的是
  `mem0_library.py` + `service.py`，它进不了四域数字。风险由治理评测的
  现有门禁（`tests/eval/baseline.json` 11 类全 1.0）承担，但那是**自证**，
  不是外部基准 —— **本条接受这个缺口并明说**。

## 验收测试

- 对外文档里没有可被读成「主流能力领先」的表述（新增契约测试扫描）。
- 对外文档里没有 MGS 数字。
- 四域数字所在处有面向读者的适用范围标注（含「不代表当前 HEAD」与
  「两个 SHA 不可核」）。
- README 中英的基准立场表述一致，且都是「不竞争能力基准」的口径。
- **验证前不引用未落定分数**：本条与本条引入的文档改动不引入任何新分数；
  四域数字与既有 manifest 逐字一致。

## 与其它 ADR 的关系

- **ADR-0025 §3**（不以在 GateMem 上赢为定位目标）：本条是它的**执行**
  —— 把「不以…为目标」变成对外文档的一致口径 + 一条防漂移门禁。
- **ADR-0020 §6**（评测服务路径）：已被 ADR-0025 §4 否决，本条不复活它。
- **ADR-0001 / ADR-0033**：无关（擦除与准入，不涉基准）。

## 未决

- **混合召回的外部基准验证**：HEAD 之后的召回改动没有进过四域。若将来
  要对外报「当前召回水平」，需要重跑四域 —— 本条决定不主动做，由需求
  触发。
- **治理维度的外部可复核性**：~~现有治理评测是**自证**（自建用例 + 自建
  基线）。要让它可被第三方复核，需要像 A 那样的公开 harness + 原始
  产物~~ —— **已由 [ADR-0035](0035-governance-benchmark-external-reproducibility.md)
  解决**：规范形态（剥掉 run_id / 生成时间 / 耗时）+ 入库的参考产物 +
  第三方入口（`--canonical-out` / `--compare-canonical`）。零第三方依赖
  即可复核。
