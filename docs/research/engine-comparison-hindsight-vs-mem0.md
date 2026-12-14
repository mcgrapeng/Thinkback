# 引擎对比评测：Hindsight vs mem0（中文半导体语料）

Date: 2026-12-14. 目的：验证「Hindsight 在引擎层比 mem0 强」这个判断 —— 它此前只来自读源码和读 README，没有实测。

**结论：中文场景下 Hindsight 不比 mem0 强，且有明显短板。接 Hindsight 的理由需要重估。**

评测脚本：`tests/script/eval_engine_comparison.py`
原始数据：`docs/research/engine-comparison-hindsight-vs-mem0.json`

---

## 1. 结果

| 指标 | mem0 2.2.1 | Hindsight v1.3.2 | 谁赢 |
| --- | --- | --- | --- |
| 期望词命中率 | **1.000**（50/50） | 0.980（49/50） | mem0 |
| 整条 case 命中率 | **0.946**（35/37） | 0.919（34/37） | mem0 |
| 误召回率 | 0.500 | 0.500 | 平 |
| **中文保留率** | **1.000** | **0.898** | **mem0** |
| 总耗时 | **28.3s** | 267.1s | mem0（快 9.4 倍） |

语料：`tests/eval/semiconductor_cases.json` 的 37 条 recall case，50 个期望词。同一批 LLM（<chat-model>）与 embedding（<embedding-model>, 1024 维）。

## 2. 三个失分点，逐个查清

### 2.1 唯一失分：抽取粒度（Hindsight 已修）

`case_semi_interconnect_stack` 的原话：「我们的 IO 层用铜互连，厚度 200nm。」——一条消息含两个事实。

- mem0 抽成 **2 条**：`用户的 IO 层铜互连厚度为 200nm。` + `用户的 IO 层使用铜互连。`
- Hindsight 默认（`concise`）抽成 **1 条**：`User says their IO layer uses copper interconnects with a thickness of 200nm.`

**根因是抽取策略，不是能力缺陷**。Hindsight 的 `chunks`/`concise` 模式不做「一事一记忆」拆分，而这正是 Thinkback 抽取指令第 5、8 条要管的事。

**已验证可修**：切到 `custom` 模式并传入转写后的指令（保留第 5、8 条语义，适配 Hindsight 的 `{"facts":[...]}` schema）后，该 case 恢复 2 条抽取，全量词命中从 **0.960 → 0.980**。

### 2.2 中文保留率：Hindsight 的系统性缺陷（**未修**）

中文保留率 0.898 —— 约 10% 的召回文本是英文。定位到具体规律：

| 输入 | Hindsight 输出 | mem0 输出 |
| --- | --- | --- |
| 我们用 SPC 控制关键尺寸，套刻精度要求是正负 1 纳米。 | 中文 ✓ | 中文 ✓ |
| 我负责 28nm 逻辑工艺的整合，主要做前道 CMP 段的优化。 | 中文 ✓ | 中文 ✓ |
| **我们的 IO 层用铜互连，厚度 200nm。** | **英文** ✗ | 中文 ✓ |
| 我养的猫叫麻薯，今年 3 岁。 | 中文 ✓ | 中文 ✓ |

**规律**：输入里若**中文实体**（铜互连、SPC、麻薯）够显著，输出就是中文；若句子主体是**纯英文技术术语**（IO 层 / copper interconnects），整句被翻成英文。

**排除了两个可能原因**：
- 不是 custom 模式导致 —— `concise` 模式同样如此（实测 `concise` 下 IO 层那条也是英文）。
- 不是 `LLM_OUTPUT_LANGUAGE` 配置导致 —— 反而**设了更糟**：Hindsight 的 `default_language_section`（`engine/retain/prompt_utils.py:56`）让「输出语言」与「保持源语言」规则**互斥**，设了 `LLM_OUTPUT_LANGUAGE=Chinese` 就把强制的「保持输入语言」规则整段删掉，改由较弱的 custom 指令承担，对纯英文术语句失效。

**这是 mem0 的真实优势**：Thinkback 抽取指令第 1 条（同语种）与第 3 条（实体逐字保留）是为治这个问题写的，实测 mem0 中文保留率 1.000。**Hindsight 在这个维度上不满足 Thinkback 的要求，且这不是配置能修的。**

### 2.3 性能：Hindsight 慢 9.4 倍

总耗时 267.1s vs 28.3s，单条最慢 11.16s。原因是 Hindsight 每次 retain 都跑完整流水线（抽取 → 实体解析 → 嵌入 → 建链 → 合并），mem0 的单轮抽取路径更短。

**[INF]** 这不一定是引擎本身慢 —— 本评测中 Hindsight 是**独立服务 + HTTP 往返**，mem0 是**进程内库调用**。跨进程网络往返与各自的 pipeline 深度混在一起，无法分离。但对 Thinkback 而言，引擎若走独立服务，这个开销是真实存在的。

## 3. 评测口径

- **两个引擎各自用自己的抽取** —— 不统一抽取。统一抽取会抹掉「谁抽得更准」这个差异，而那正是要测的。
- **不设召回阈值** —— mem0 的分数在不同查询间不可比（ADR-0003），Hindsight 的 `MinScores` 是另一套语义。跨引擎比分数没有意义，只比固定 top-k（10）下的命中率。
- **每个 case 独立 bank / scope** —— 避免上一个 case 的记忆影响下一个。
- **期望词用子串判定** —— 中文无词边界，与 `eval_prompt_ab.py` 同口径。
- **误召回** 用 `forbidden_terms`（4 条 case 有）—— 两边都是 0.500（各命中 2 例），无差异。

## 4. 这个结果怎么用

### 4.1 它推翻了什么

推翻了 `docs/research/positioning-proposal.md` §2.1 的前提：

> ~~「Hindsight 在引擎层确实比 mem0 强」（4 路检索 / 时间感知 / 证据链 / 中文保留）~~

其中「中文保留」这一条**实测为假**。其余三项（4 路检索、时间感知、证据链）本语料**测不到** —— 这份语料是「问已知的具体事实」，不涉及时间推理、多跳关系或证据链验证。**所以本次评测既没有验证 Hindsight 的优势，也没有推翻它的优势；它只推翻了一项。**

### 4.2 它确立了什么

1. **抽取粒度**：Hindsight 默认不做「一事一记忆」，需要用 custom 模式 + 转写指令驱动。可修。
2. **中文保持**：Hindsight 对纯英文技术术语句会整句翻英文，**配置改不动**（`LLM_OUTPUT_LANGUAGE` 与源语言规则互斥）。**这是接 Hindsight 必须先解决的阻塞项。**
3. **性能**：独立服务形态下开销明显更大，需要压测确认是否可接受。

### 4.3 接 Hindsight 之前要做的事

按优先级：

| # | 事项 | 为什么 |
| --- | --- | --- |
| 1 | **修中文保持** | 阻塞项。三个候选：(a) 自建抽取（Thinkback 的 `extraction_mode=own` 逃生舱，指令已调优，直接接管抽取权）；(b) Hindsight `chunks` 模式 + Thinkback 侧切分（不调 LLM，但原子性由引擎分块器决定）；(c) 后处理翻译回中文（不可取，破坏证据链） |
| 2 | **建时间感知 / 多跳 / 证据链语料** | 本次语料测不到 Hindsight 的核心优势。要证明它值得接，得测它真正强的地方 |
| 3 | **压测吞吐与 p95** | 独立服务的开销是否可接受 |

**若第 1 项走 (a) 自建抽取**：Thinkback 已经在 `memory/own_extraction.py`（141 行）实现了带「同语种 + 实体逐字保留 + 一事一记忆」的自建抽取器，ADR-0015 里它被设计成逃生舱且默认关闭（真实栈 A/B 打平，切默认应由明确收益驱动）。这种情况下 Hindsight 只剩「存储 + 检索 + 图 + 时间」的能力，而抽取归 Thinkback —— **这恰好是「引擎可插拔」架构的预期形态**，但也意味着 Hindsight 的抽取优势（如果存在）用不上。

## 5. 复现

```bash
# 前置：PostgreSQL（+pgvector）、Milvus、LLM/embedding endpoint、Hindsight 服务
MILVUS_URL=http://localhost:19531 \
DATABASE_URL=postgres://postgres:pwd@localhost:5432/thinkback \
THINKBACK_EVAL_HINDSIGHT_URL=http://localhost:8888 \
.venv/bin/python tests/script/eval_engine_comparison.py
```

退出码 0 = Hindsight 不劣于 mem0；非 0 = 有回归（当前状态）。

Hindsight 侧用 `custom` 抽取模式 + 转写指令（`HINDSIGHT_API_RETAIN_EXTRACTION_MODE=custom`），转写内容见 `/tmp/research/hs-custom-instructions.txt`（13 行，从 Thinkback `domain/prompts.py` 的 8 条约束转写到 Hindsight 的字段语义）。

## 6. 未核清单

1. **时间感知 / 多跳 / 证据链未测** —— 本语料不覆盖。需要另建语料。
2. **性能差距未拆解** —— 跨进程网络开销与 pipeline 深度混在一起，未分离。
3. **矛盾处理未测** —— `forbidden_terms` 只有 4 条 case，且两边表现一致（都是 0.500），不足以区分 mem0 的 ADD-only 与 Hindsight 的 Observations 精化。
4. **Hindsight 的 consolidation 未充分生效** —— Observations 合并是后台异步的，本评测写完即查，可能没等到合并完成。这对 Hindsight 不利，对 mem0 有利。
5. **embedding 维度** —— 两者都用 1024 维，但 Hindsight 自己探测得到、mem0 由 Thinkback 配置，embedding 模型相同但归一化/前缀处理未核实是否一致。
