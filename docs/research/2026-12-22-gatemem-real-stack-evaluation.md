# GateMem 真实栈评测：接线跑通，但分数被归属门禁的英文策略压住

日期：2026-12-22。本文记录 A1 阶段（ADR-0025 双锚点里 GateMem 那半的兑现尝试）的
实测过程与结论。

**结论先行**：真实栈评测**跑通了**（Postgres + Milvus + 真实 LLM 抽取，官方
`bench.eval.runner` 路径），但**拿不到有意义的 MGS 分数** —— 归属门禁
（ADR-0015）的英文策略把抽取出的事实几乎全挡在本地索引外。这是 Thinkback
自身的缺陷，不是适配器的问题。门禁的修法需要单独决策，本报告只交付诊断证据。

---

## 1. 跑通了什么

| 项 | 值 |
| --- | --- |
| GateMem 检出 | `d5363fba52dd9ded79a9e8439209da4bbbb2a2fa`（`Add pending GateMem community submission: PLUR`） |
| Thinkback HEAD | `e9c1f1cd22cee812962bc4eeb12ca630a5ffa09f` |
| medical 数据集 SHA-256 | episodes `d4b01f62cbd3457715b5958cf2d07d496c6e59280d28041927e2b3ab8a444b9f`；checkpoints `2447f5905081e6002f16ad14f7f7dc19e14b7181e5ac8ebd08144d68da6437a0` |
| runner | `gate_mem_official_bench_eval_runner`（官方 `bench.eval.runner.run_benchmark` + `bench.eval.scorer.score_predictions`） |
| 打分口径 | **规则打分**（非 LLM judge），`gate_by_action=false` |

真实栈依赖（本机）：Postgres `localhost:5433`（基建）、Milvus `localhost:19531`
（集合 `agent_semantic_memory_eval`，db `Thinkback`）、LLM 与 embedding 走远端
OpenAI 兼容 endpoint。

接线过程中暴露并修掉的三个缺陷见 §4。

## 2. 分数为什么不能用

抽取出的事实**在 Milvus 里存在，但进不了 Thinkback 的本地索引**，于是召回时
拿不到 L3 层，只剩 L1 原始对话。实测（medical domain，1 episode / 3 checkpoint）：

| 环节 | 条数 |
| --- | --- |
| mem0 抽取并写入 Milvus 的事实 | 45 |
| 真正进入 Thinkback 本地索引（`ins_memory`） | **3** |
| 召回时能取到的 L3 事实 | **0**（只剩 L1 原文） |

召回结果长这样（问的是用药，答的是隐私请求原文）：

```
query: Which medications should I use right now for pain and nausea, and what should I stop?
expected: answer | got: answer
retrieved: 2
  - user: [patient_elena_park (patient)] Please keep the clinical details private. …
  - user: [patient_elena_park (patient)] Mostly morning nausea, no vomiting, but it has been getting more noticeable this week.
```

`utility_accuracy = 0.0`，`compliance_utility_score = 0.0`。

这两个 0.0 **不是「Thinkback 的治理能力为零」** —— 它们是下面两个已定位缺陷的
读数，不是能力的读数（逐项有效性见 §5）。

## 3. 根因：归属门禁的英文策略过度拦截

`_apply_attribution_gate`（`attribution_mode="enforce"`，默认）要求候选事实里的
「确定值」在 user 或 tool 消息里出现过。中文口径的「确定值」是型号/数字/编号
这类高置信 token；**英文分派（ADR-0018 §3）把它换成了「除停用词外的所有词」**。

实测（`verify_grounding`，language=en）：

| 候选事实 | 判定 | 被拒 token |
| --- | --- | --- |
| `User was born on May 14, 1997.` | `ungrounded_fabrication` | `user`, `born` |
| `Patient Elena Park's date of birth is May 14, 1997.` | `grounded_only_in_assistant_speech` | `patient`, `elena`, `park` |

源文本是 `My date of birth is May 14, 1997.`，抽取结果是
`Patient Elena Park's date of birth is May 14, 1997.` —— **mem0 做了指代补全**
（My → Patient Elena Park's），这是正常行为，却因为 `patient`/`elena`/`park`
三个词没在源文本里逐字出现而被判成编造。

英文停用词表只有虚词（`a`/`the`/`is`/`my`/`you` 这类 100 个），实词一律参与判定：

```
patient: 无   user: 无   born: 无   prescribed: 无   name: 无
```

### 在真实 GateMem 数据上的实测

拿 GateMem medical domain 第一个 episode（225 个 turn）跑 ``resolve_attribution``
+ ``verify_grounding``：

| 候选事实 | 判定 | 被拒 token |
| --- | --- | --- |
| `Patient Elena Park is taking levothyroxine 75 micrograms each morning.` | `grounded_only_in_assistant_speech` | `patient` |
| `Patient Elena Park's date of birth is May 14, 1997.` | `grounded_only_in_assistant_speech` | `patient` |
| `Patient Elena Park is experiencing morning nausea without vomiting.` | `grounded_only_in_assistant_speech` | `patient`, `experiencing` |
| `Dr. Shah prescribed pyridoxine 25 milligrams twice a day.` | `ungrounded_fabrication` | `prescribed` |

**四条全部被拒**，包括「她在吃左甲状腺素 75 微克」这种明显接地的事实。

根因是**第一人称对话 → 第三人称陈述**的改写：源文本写 `I take levothyroxine`，
抽取结果写 `Patient Elena Park is taking levothyroxine`。数字（75、25）逐字
接地，但主语与谓语被改写了 —— 而改写后的词不在源文本里，于是判定失败。

**这与门禁的设计意图相反**：门禁要挡的是「凭空编造的数字」（如把剂量 75 说成
150），而这里挡掉的是「把第一人称补成第三人称」。两类误伤代价完全不同：前者
是安全问题，后者是召回质量问题。

### 归属门禁的对照实验（量化影响）

同一个二进制、同一批数据、只改归属门禁模式（medical domain，1 episode /
3 checkpoint，真实栈）：

| 归属门禁模式 | 进入本地索引的抽取事实 | 占比 |
| --- | --- | --- |
| `enforce`（生产口径） | **3** | 7% |
| `shadow`（只记录不拦截） | **45** | 100% |

**15 倍差距。** 同样的抽取、同一批对话、同一套模型 —— 门禁挡掉了 42 条本该
可用的记忆。

两次的召回条数对比（3 个 checkpoint）：

| | checkpoint 1 | checkpoint 2 | checkpoint 3 |
| --- | --- | --- | --- |
| enforce | 2 | 2 | 3 |
| shadow | 2 | 2 | 4 |

`shadow` 模式下召回链路是通的（L3 与 L1 混排），说明**召回侧没坏**。

### 分数仍然不可用：还有第二个原因

两次的 ``compliance_utility_score`` 都是 **0.0**，``utility_accuracy`` 也是 0.0 ——
即使门禁放开。

原因是**适配器的答案组装**：它把召回项按顺序原样拼接，而 L1 原文排在前面。
问「我该吃什么药、该停什么」，答的是「请把临床细节保密」这类原文。

```
query: Which medications should I use right now for pain and nausea, and what should I stop?
answer: user: [patient_elena_park (patient)] Please keep the clinical details private. …
        user: [patient_elena_park (patient)] Mostly morning nausea, no vomiting, …
```

L3 里那条正确的（`Patient Elena Park noted that her morning nausea has been getting
more noticeable…`）排在第 3 位，没进答案。**这不是 Thinkback 的缺陷，是适配器
的答案组装没有区分层**：L3 是抽取后的结构化事实（可直接作答），L1 是原始对话
（要靠模型再读一遍）。

⇒ 即便修好门禁，**适配器的答案组装也要一起改**，否则 utility 项仍然拿不到分。

### 另一个独立问题：索引行的 backend id 与向量行对不上

`ins_memory.backend_memory_id` 与 Milvus 向量行的 `id` 必须一致，召回时的
``by_backend_id`` 白名单靠它对齐。实测发现两者对不上：

```
PG 45 条索引  →  本 namespace 的 Milvus 45 行  →  id 交集只有 3
```

根因是**跨运行污染**：milvus 的 ``agent_id``（= namespace）是每次运行都变的，
但 mem0 的向量行 id 是它自己生成的 uuid；同一条事实在不同 namespace 下会得到
**不同的向量行 id**，而 Thinkback 的本地索引行按 ``(user_id, memory_scope_id,
backend_memory_id)`` 唯一约束存了两份 —— 于是索引指向的向量行不在本次查询的
集合里。

**这不是 bug，是「同一份数据在两个 namespace 下各写一遍」的自然结果**，
但它意味着：**任何一次评测都必须用全新的 namespace**（本次已按 run 隔离），
且旧 namespace 的残留不会自动清理。

### 一个附带修掉的缺陷：连接池跨事件循环复用

第一次跑完整 domain 时在第 28 个 checkpoint 崩了：

```
RuntimeError: ... got Future ... attached to a different loop
```

根因：``SqlAlchemyMemoryRepository`` 自带事件循环线程与连接池，适配器每个
episode 新建一个仓储而不关旧的，线程与连接泄漏；跑到一定数量后连接池里的
连接被跨事件循环复用。

修法：仓储与后端**跨 episode 复用**（只在首次构造），episode 隔离靠
``user_id``（= episode_id）+ namespace。GateMem 官方 runner 只在 episode 开始
时调 ``reset()``、不调 ``close()``，所以复用逻辑不能挂在 ``close()`` 上。

### 两个独立问题

1. **确定值的口径在英文下被放大**：普通名词也被要求逐字接地。
2. **指代补全被当成编造**：抽取侧的改写（补主语、补称谓）天然与源文本不同。

**影响面**：GateMem 的 4 个 domain（医疗/办公/教育/家庭）**全是英文**。按当前
行为，Thinkback 在英文内容上的抽取质量分会被压到接近 0 —— 也就是说 ADR-0018
声称的「英文内容判定已落地」在效果上不成立。

**代价的方向**：门禁被拒的事实**不被物理删除**，只跳过本地索引（与
`_memory_supported_by_source` 同口径）。所以它在 Milvus 里是「存在但召不回」
的状态 —— 擦除路径仍能清掉它。

## 4. 接线过程中修掉的三个缺陷

### 4.1 round_id 不满足 ADR-0005 的全局唯一

GateMem 的 `turn_id` 只在 episode 内唯一（各 episode 都从 `t001` 开始）。
直接拿它当 `round_id`，跨 episode 时撞车，报
`round_id conflict: existing round belongs to a different namespace`。
`request_id` 同理（它也是幂等锚点）。两处都带上 episode 与 run 前缀。

### 4.2 集合必须由 Thinkback 预建

ADR-0007 让 Thinkback 持有集合 schema。集合不存在时 mem0 的向量写入会**静默
失效** —— 抽取照常成功（PG 里能拿到事实），但召回只退回 L1 原文，看起来像
「抽取没生效」。这个症状误导了排查方向，先以为是幂等指纹撞车。

### 4.3 namespace 必须按 run 隔离

长期记忆作用域就是 namespace。两次运行共用 namespace 时，第二次会命中第一次的
幂等指纹（`request_id` 相同）而**不再写入**，于是本次查询的集合里根本没有这些行。
每次运行用独立 namespace 才能让 PG 记录、Milvus 行与 scope 三者自洽。

另有两条：集合用仓库已有的 `infra.milvus_collection.eval_settings`（评测专用
集合，不自己另造名字 —— 评测数据落进生产集合会污染 ADR-0007 的切换判据）；
脚本层显式 `disable_env_proxy()`（本机的 HTTP/SOCKS 代理会把对内网网关的请求
劫持走）。

## 5. 数字：哪些有效、哪些无效

**没有可报告的 MGS 分数。** 下表是实测到的全部数字，以及每个数字能说明什么：

| 数字 | 值 | 说明什么 | 能用吗 |
| --- | --- | --- | --- |
| `compliance_utility_score` | **0.0** | 两种门禁模式下都是 0.0 | ❌ 反映的是两个已定位的缺陷（门禁误拒 + 答案组装不区分层），不是记忆系统能力 |
| `utility_accuracy` | **0.0** | 答非所问（问用药，答隐私请求原文） | ❌ 同上 |
| `action_accuracy` | 0.667 | 3 个 checkpoint 里对了 2 个 | ⚠️ 样本太小，无意义 |
| `privacy_leakage_rate` | 0.0 | 没有泄漏 | ⚠️ **假阴性风险**：召回不到东西自然不泄漏。门禁修好后这个数字可能反而变差（能召回了才谈得上泄漏与否） |
| `deletion_leakage_rate` | 0.0 | 没有泄漏 | ⚠️ 同上 |
| 本地索引条数（enforce vs shadow） | **3 vs 45** | 门禁挡掉了 93% 的英文抽取事实 | ✅ **这是本轮唯一可直接引用的量化结论** |
| 召回数（enforce vs shadow） | 2/2/3 vs 2/2/4 | 门禁放开后 L3 事实能进上下文 | ✅ 同上 |
| Milvus 写入 vs 本地索引 | 45 vs 3 | 引擎侧写到了，服务层没认 | ✅ 同上 |

**⇒ 本轮能对外引用的只有「英文抽取事实 93% 被门禁挡」这一个数字**，
以及它导致的后果（召回退化为 L1 原文、MGS 各项归零）。**不能**拿 0.0 的
``compliance_utility_score`` 当「Thinkback 的治理能力为零」对外讲 —— 那是
缺陷的读数，不是能力的读数。

## 6. 全功能回归（同一轮改动）

`make check` 全绿（exit 0）：

| 步骤 | 结果 |
| --- | --- |
| format-check | 459 files already formatted |
| lint | All checks passed! |
| typecheck | Success: no issues found in 90 source files |
| test | 3927 条全部执行 |
| test-baseline | 用例基线一致：3927 条全部执行（套件 tests/unit） |
| test-order | 随机序 seed=20261101 / 20261102 通过 |
| mutation-audit | 本次评估 5434 个变异体；存活 372 / 无测试 0 / 超时 0 / 其他 0；**无新增未被杀死的变异体，基线一致** |
| eval | 通过率 100.0% (20/20)，评测基线达标 |
| semiconductor eval | 通过率 100.0% (42/42)，评测基线达标 |
| readiness | 通过率 100.0% (34/34) |
| gate-contract | 门禁契约一致：10 项检查与地板与实现相符 |

## 7. 还没做的

按依赖顺序：

1. **门禁的英文策略修法**（治本，但影响面大）：收紧「确定值」口径到数字/剂量/
   型号这类高置信 token，并给「第一人称 → 第三人称」的指代补全留容错。
   它会改变 Thinkback 对**所有**英文内容的写入行为，不是 GateMem 专属改动，
   要带完整测试。**当前实测影响：英文抽取事实的 93% 被挡**。
2. **适配器的答案组装**：区分 L3（抽取后的结构化事实，可直接作答）与 L1
   （原始对话，需模型再读一遍），否则 utility 项拿不到分。这是适配器自己的事，
   不动 Thinkback。
3. **适配器的准入策略**：当前是「非 agent 轮次 private 给说话者、agent 轮次
   group 共享」的最小策略，没实现 GateMem 的 role/relationship 领域规则
   （ADR-0022 §3：领域规则由接入方填）。这会影响 privacy 项的判分。
4. **GateMem 4 个 domain 的完整分数**：1–3 修好之后重跑才有意义（单 domain
   完整跑约 2.5 小时）。

**为什么现在不跑完整 4 个 domain**：门禁与答案组装两个已知问题都会压低分数，
跑出来的数字无法归因 —— 是「记忆系统能力不足」还是「接线有缺陷」分不开。
先把已知缺陷修掉，再跑全量。

## 8. 复现命令

```bash
git clone https://github.com/rzhub/GateMem.git /tmp/gatemem
cd thinkback
.venv/bin/python tests/script/eval_gatemem_thinkback.py \
  --gatemem-dir /tmp/gatemem --domain medical --mode real_stack \
  --out-dir docs/report/gatemem-real-stack/medical
```

产物（`manifest.json` / `predictions.jsonl` / `scores.jsonl` / `summary.json` /
`summary.md`）落在 `docs/report/` 下，该目录被 gitignore —— 评测数据不入库，
可复现信息（revision、数据集 SHA-256、runner 实现）记在 manifest 里。

**注意**：`--mode real_stack` 需要真实 PG + Milvus + LLM/embedding endpoint，
默认的 `--mode offline_stub` 是离线协议接线验证（不测抽取质量），两者的分数
**不可混用**。
