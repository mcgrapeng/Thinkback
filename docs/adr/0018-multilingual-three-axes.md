# 多语言：语言不是配置项，是三条独立的轴

**Status:** partially implemented
**验收测试:** `tests/unit/test_language_capability_matrix.py`; `tests/unit/test_memory_contract_honesty.py`; `tests/unit/test_milvus_collection.py`; `tests/unit/test_language_judgment_dispatch.py`
**缺口:** 抽取保持源语言、分析器可配置、能力矩阵与英文内容判定（空白分词 + 小写化 + 停用词，按语言分派）已落地；日语判定保持声明的不支持（跳过判定）；多语言运行时评测未完成。

Thinkback 支持多语言。语言落在三条互相独立的轴上——**抽取语言**（记忆写成什么语言）、**检索分词**（BM25 按什么切词）、**内容判定**（槽位/来源校验按什么规则判）。三者当前都是**中文硬编码**，必须一起改；只改一处会得到「抽出来是英文、检索按中文切、校验按中文规则」的三方错位。

## 背景

现状是中文单语假设，不是「默认中文、可改」：

| 轴 | 现状 | 位置 |
| --- | --- | --- |
| 抽取语言 | 指令写死「Chinese conversations → Chinese memories」 | `domain/prompts.py:25` |
| 检索分词 | 集合 analyzer 硬编码 `"chinese"` | `infra/milvus_collection.py:41` `DEFAULT_ANALYZER_TYPE` |
| 内容判定 | 槽位词表与来源校验正则含中文专用规则 | `domain/slots/*`、`domain/attribution.py` |

三处都是**静默降级**而非报错：把英文语料喂给现网，抽取会按指令写成中文，检索按中文 analyzer 切词，槽位词表的英文模式只覆盖「preferred name」「改成/改为」这类固定措辞——不在词表里的英文表达**不报错，只是不命中**。

四个目标语言（**简体中文 / 英文 / 繁体中文 / 日语**）的差异不是「同一套规则换语言包」：

- **简体 vs 繁体**：同一语言的不同字形集。抽取侧只需「保持源字形、不要转换」（OpenViking 的教训是这条要写成硬约束，见 `docs/research/openviking-architecture-audit.md` §1.8 的跨语言改写）；检索侧分词器可同用 `chinese`（ICU 对两种字形都切），但**词表要同时收简体与繁体写法**。
- **英文**：与中文的差异在**形态**而非词表——英文没有「的/了/是」这类结构助词，中文那套「二字窗切词 + 虚词过滤」（`domain/attribution.py:130`）在英文上不成立。英文需要**空白分词 + 小写化 + 停用词**这条独立路径。
- **日语**：有助词与词尾变化，且**汉字/假名混写**（`日本語` 与 `日本語` 同词两种写法）。既不是中文（不能用 CJK 二字窗）也不是英文（不能用空格分词）。

## 决定

### 1. 语言在抽取侧是「保持源语言」，不是「转成目标语言」

抽取指令第 1 条改为**语言中立**：

> Write each memory text in the SAME language as the conversation. Never translate names, nicknames, places, or brands. Preserve the original script exactly — do not convert between simplified and traditional Chinese, and do not convert between kanji and kana.

**繁体与简体必须保持源字形**（不做归一），理由是记忆是「用户原话」的派生，归一化会丢掉「用户当时怎么写的」这个信息，而且归一化需要一张字形映射表——那是维护成本，且必然滞后。

**不做跨语言检索时的查询改写**：用户在日语会话里用中文提问「XX 的负责人是谁」，系统不负责翻译查询。按 ADR-0003「引擎分数只在同一次查询内可比」的同源精神，检索路径保持单一语义空间；跨语言检索属于引擎能力（多语 embedding 模型），不属于治理层。

### 2. 语言在检索侧是「集合级配置」，且与集合绑定

分词器是**集合 schema 的一部分**，不是运行时参数。`memory_milvus_analyzer` 改名为 `memory_text_analyzer`，取值集合由 Milvus analyzer 支持的集合决定：

| analyzer | 适用 | 说明 |
| --- | --- | --- |
| `chinese` | 简体 / 繁体中文 | ICU CJK 分词，对两种字形都切 |
| `japanese` | 日语 | ICU 日文分词，处理助词与假名 |
| `standard` | 英文 | Unicode 分词 + 空白 |

**变更 analyzer 必须重建集合**（这是 Milvus 的硬约束，BM25 Function 与 analyzer 绑在 schema 上）。因此 analyzer 是**部署期决策**，不是运行时切换。

**混语料的处理**：一个集合只能有一个 analyzer。若部署需要同时服务中文与英文会话，方案是**按语言分集合**（`collection` 名带语言后缀），服务层按记忆的抽取语言路由到对应集合。

> **[待定 — 需要产品决策]** 「按语言分集合」会改变 `MEMORY_LIST_PAGE_LIMIT` 与 `by_backend_id` 白名单的跨集合语义（ADR-0016 第 3 步要做的事）。本 ADR 只定「语言 → analyzer」的映射与「集合级绑定」这条原则，不定路由实现；路由设计随 ADR-0016 第 3 步一起做。

### 3. 语言在内容判定侧是「按语言分派的策略」

槽位与来源校验按语言分派**策略**，不是按语言分派词表：

- **中文策略**（现状）：CJK 二字窗切词 + 虚词过滤（`domain/attribution.py`）。
- **英文策略**：空白分词 + 小写化 + 英文停用词；实体按 ASCII token 识别（这条**已经存在**——`domain/attribution.py:64` 的 ASCII 串保留逻辑对英文天然正确）。
- **日文策略**：需要独立的切分规则（假名/汉字边界 + 助词剔除）。**本阶段不实现**——日语的槽位抽取准确率未知，凭空加规则会引入误杀。
- **繁体策略**：复用中文策略，词表补充繁体写法。

**分派依据是记忆的抽取语言，不是查询的语言**——记忆入库时确定语言，判定时用同一策略。语言标记存在记忆记录上（随策略版本一起留存，见 ADR-0009）。

**未命中语言时的行为是「跳过判定」而非「按中文判」**：一条英文记忆走不了中文槽位规则时，不能拿中文正则去判它（会产生大量误判）。跳过 = 该条不做槽位级来源校验，但**归属校验的 ASCII 兜底仍生效**（`domain/attribution.py` 的 ASCII token 路径与语言无关）。

### 4. 多语言是可声明的能力，不是隐式行为

ADR-0016 的能力声明加一位：`MULTILINGUAL`（引擎与分词侧支持多语言）。**声明的粒度是「支持哪些语言」**，不是布尔：

```python
class EngineCapabilities(Flag):
    ...
    # 引擎侧支持的语言集合需要单独表达（不是 Flag 的一位）
```

引擎侧的语言支持与分词侧的支持是**两件事**：Hindsight 的抽取 prompt 有强制的「保持源语言」规则（`docs/research/hindsight-engine-audit.md` §4），但它的 BM25 依赖 Milvus/Qdrant/Weaviate 的分词器——**分词器决定哪个语种能真正被检索到**。

Thinkback 侧维护一份**语言能力矩阵**：`{语言 → 抽取支持 / 分词支持 / 判定支持}`，三列独立。缺哪一列就声明哪一列不支持，不含糊。

## 代价

- **集合级绑定意味着换语言要重建集合**：这是 Milvus 的约束，不是设计选择。迁移窗口机制（`MilvusMirror` 双写双读、零风险回滚）在这里复用，但**镜像机制本身也是 Milvus 特有的**——见 ADR-0019。
- **英文策略要从零写**：现有 ASCII 兜底只覆盖「确定值」（型号/数字）的编造判定，**不等于**英文槽位抽取。英文的槽位词表（`preferred name` / `call me` / `my name is` 等）与中文那套不是同一套措辞。
- **日语本阶段不做**：意味着日语语料进系统后，槽位级来源校验对它不生效。这是**已知的、声明过的**缺口，不是静默失效——语言能力矩阵里日语的「判定支持」列会是「否」。
- **繁体词表要单独维护**：词表是数据不是逻辑（`domain/slots/_vocabulary.py` 的注释已说明这点），维护成本低；但要防止简体/繁体写法在 golden 用例里各写一遍时漂移。
- **抽取指令改动要重跑消融实验**：第 1 条是实测调优出来的 8 条约束之一（消融证明每条承重），改成语言中立版必须重跑 `tests/eval/ablation` 确认覆盖率不掉。

## 验证

- 多语言语料集：同一批事实在四种语言下各一份，断言抽取语言保持率（不改字形）、检索命中率（按语言 analyzer）、判定行为（该判的判、不该判的跳过）。
- 「不改字形」要单独断言：繁体输入的记忆不得被抽成简体，反之亦然。
- 日语的「判定支持=否」要有测试钉住——确保它是**声明过的缺口**而不是漏实现。
