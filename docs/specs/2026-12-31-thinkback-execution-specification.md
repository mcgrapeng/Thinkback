# Thinkback 执行规格：定位收口 · 引擎可插拔落地 · 治理可核验 · 管理台视觉舞台

> 本文是 2026-12-30/31 一轮设计推演的**裁决汇总与执行规格**，不是新提案。
> 它把 26 轮问答里已拍板的决定写成可验收的条目，供实现者照着做。
>
> **本文不改代码，也不新增对外承诺**。凡与 `README.md` / `CONTEXT.md` /
> `DESIGN.md` / `docs/adr/` 冲突的地方，以那些文件为准 —— 本文的每个条目
> 在落地时会写进对应的事实来源文件。
>
> 依据的两份只读调研（2026-12-31）：
> - `docs/research/2026-12-31-competitive-positioning-engine-trends-audit.md`
> - `docs/research/2026-12-31-admin-console-ui-research.md`

---

## 0. 一句话

**Thinkback 继续做「企业 AI 助手的可插拔记忆服务」**（主语定死，不再改）；
把治理从「口号」变成「默认行为与可核验资产」；把引擎可插拔从「能换」变成
「换了不丢治理」；把管理台从「克制的仪器」升级为「**专业骨架 + 震撼舞台**」。

---

## 1. 定位（已裁决，不再反复）

| 项 | 裁决 |
| --- | --- |
| 主语 | **企业 AI 助手的可插拔记忆服务**（`A pluggable memory service for enterprise AI assistants`）。治理与可核验是**内置差异点**，写在第二句与能力边界表，**不做主语** |
| 差异点收敛 | 从「有治理」收敛到「**治理可被第三方独立核验**」—— 竞品（TencentDB Memory Hub、claude-mem Enterprise、Supermemory）短期内最难复制的一项 |
| 能力榜 | **不竞争**主流记忆能力榜排名（ADR-0034 保持有效，防漂移门禁保持）。但**新增一条工程立场**：记忆召回效果是产品工程底线，须单独评测与守门槛（见 §4 B5） |
| 治理定位的商业口径 | 治理是**准入条件**，不是独立采购项（ADR-0025 有效）。对外叙事不承诺合规，不把治理说成可单卖的 SKU |

**明确不做**：把主语改成「治理层 / 治理服务」；对外宣称能力榜领先或引用 MGS 数字。

---

## 2. 可插拔的真实化

### 2.1 底线分层（不可妥协）

| 层 | 承诺 |
| --- | --- |
| **安全底线** | 未授权内容**绝不**因引擎不支持 pre-top-k 而泄进 `items`；被 erase / suppress / retention 命中的记忆**保证 100% 不再被召回**（PG 状态 + tombstone + 服务层后滤兜底），即使引擎向量库残留也不复活 |
| **效果与物理指标** | 允许随引擎能力诚实降级，用 `degraded` / `degradation_reasons` 与受限 `EraseTier` 如实报告，**不伪造 `physical`** |

### 2.2 具体动作

| # | 动作 | 依据 |
| --- | --- | --- |
| A1 | **准入权威恒在服务层**：引擎侧 `acl_audience` 标签只作**检索期优化的辅助**，**不是**权限判定依据 | 端口加 `update_metadata` + 可选能力位 `METADATA_UPDATE`；mem0 / hindsight **如实声明不支持**（hindsight v1.4.1 的 `UpdateMemoryRequest` 无 `tags` 字段，已核上游 `hindsight-clients/python/hindsight_client_api/models/update_memory_request.py`） |
| A2 | **hindsight 接入 tags 准入**：`retain` 把 `acl_audience` 映射为 item-level `tags`；`recall` 用 `tags_match="any_strict"`（排除 untagged，语义与 fail-closed 一致）+ `tag_groups` 表达交集语义；然后**真的打开** `RETRIEVE_FILTERS_BEFORE_TOPK` | 上游 `engine/sql/postgresql.py:450-470` 的 `tags_clause` 进 `WHERE`，位置在 `ORDER BY embedding <=> ... LIMIT` **之前** ⇒ SQL 内 pre-top-k 成立 |
| A3 | **向量库解耦 = 端口边界，不是后端迁移**：落 ADR-0019 的 `VectorStoreAdmin`（`ensure_collection` / `health` / `begin_mirror` / `finish_mirror`），把 `mem0_library.py:157` 的硬编码 `"provider": "milvus"` 收进端口后；**默认仍 Milvus、行为零变化** | 既有实测评估 `docs/research/postgres-only-vector-evaluation.md` 结论：中文 BM25 在 PG-only 下是硬伤（mem0 硬编码 `to_tsvector('simple')`），**现在不是切换时机** |
| A4 | **核验器按引擎/后端分派**：`cli/verify_erase.py` 去掉写死的 `from pymilvus import MilvusClient`；`erase_scanner.py` 里复刻的 mem0 `mem0_session_scope` 拼法移回 mem0 适配器侧 | 换引擎后 `vector_store` 位置永远 `not_scannable` ⇒ 独立复核能力随引擎消失，正好打在唯一差异化上 |
| A5 | **「中文全文检索必须可用」写成后端能力声明要求**，不是硬编码 Milvus | 让任何未来后端在接入时就被这条卡住 |
| A6 | **解禁第三引擎**：撤回 spec §15「明确不做：接入第三个引擎」。只做**可行性验证 + 重开 ADR-0015 修订理由**，不接为人 | ADR-0015 否决 Graphiti 的理由「等 1.0」**已过期**：issue #2254 已于 2026-12-08 关闭，`group_id` 1.0 起必填 |

**明确不做**：现在迁 pgvector、引入 ParadeDB（AGPL-3.0）、改中文检索路径、接第三个引擎的实现。

### 2.3 抽取权（分三步，顺序不可颠倒）

| 步 | 动作 | 门槛 |
| --- | --- | --- |
| 1 | **补 rerank**：接上 mem0 的 5 种 reranker / hindsight 的 `reranker_score`（现在一个都没用，`service.py:6187` 只读 `breakdown["semantic_score"]`） | 同批真实召回落料上，rerank 后排序质量**不得低于**当前排序 |
| 2 | **建确定性回归集并设硬地板**（见 §4 B5） | 地板写进 `make check`，低于地板 = 失败（红），不是 warning |
| 3 | **own 抽取切默认**：mem0 降为嵌入与检索（`infer=False`），Thinkback 自己拥有抽取指令、归属校验、类型策略 | 回归集上 own **不低于** mem0（覆盖率 / 空抽率 / 中文合规），且四态语义、准入、擦除证明、溯源链路不受影响 |

**切默认的判据是「可归因」而不是「更强」**（ADR-0015 §2 口径）：own 模式下归属校验直接作用于抽取结果本身，而不是作用于引擎二次改写后的文本。

**保留 `MEMORY_ENGINE=mem0` 一键回退** —— 切默认是行为变更，必须留退路。

**明确不做**：拿「不卷能力榜」给低 utility 当挡箭牌；为追公开榜口径维护刷榜栈。

---

## 3. 治理的默认行为（落地「治理优先」）

| 项 | 裁决 |
| --- | --- |
| `MEMORY_ADMISSION_ENABLED` | **新部署默认 `true`**，并**强制成对配置** `TRUSTED_REQUESTER_HEADER` + `TRUSTED_GROUPS_HEADER`（`config.py:306-310` 已有校验），没配**启动失败**（延续 ADR-0033 的强制手段，只把默认从关改成开） |
| **存量部署** | 保持 `false`，由运维**显式**执行一次性切换后才生效。理由：ADR-0033 §代价明写「存量部署升级后必须显式决定」；强翻默认会让存量记忆在用户没准备时被 fail-closed（体验上像「记忆全丢」） |
| 显式切换流程 | 一条命令 + 一份报告：① 校验可信头已配；② 统计 DB 侧未回填行数（与 Alembic `20261228_0033` 结果**不一致就报错停下**）；③ 报告引擎侧未标注行数（明确告知「这些行在引擎侧无标签，召回时会被服务层过滤，但不影响正确性」）；④ 需确认参数（`--yes`）后才翻默认 |
| `retention` / `decay` | 默认**仍关闭**（策略决策不是安全底线，开默认会误删企业数据）。但 README 首屏必须写清「默认开什么、默认关什么」 |
| 定位措辞 | 「**默认即开检索前准入与无身份拒绝；保留与遗忘是可选策略**」 |

---

## 4. 记忆形态（三块，优先级固定）

| # | 事项 | 内容 | 明确不做 |
| --- | --- | --- | --- |
| **a** | **实体-事实边（最小形态）** | 把 mem0 的 entity linking 升格为 Thinkback 自己的实体-事实边，落在 PG。**先解决「中文垂类属性无冲突键」这个已知缺陷**（`_report_unresolvable_conflict_key` 现在只报 warning 不解决），顺带给图谱页提供**真实关系边** | 不引图数据库（pgvector + PG 边表够用） |
| **b** | **信任分层传播（最小闭环）** | `quarantined` 从**只读字段**变成**可写的降级状态**：untrusted 来源（如 `SourceType.IMPORT`）的记忆不参与二次抽取、不进槽位回填、召回时标注降级；`trust_level` 开始参与召回排序 | 不做投毒检测模型 |
| **c** | **L3 后台巩固（consolidation）** | 「多条原子事实 → 一条更高层观察」这一层（对齐 Hindsight `engine/consolidation/`、MemOS dreaming、Letta sleep-time） | 不做 agentic 主动记忆写入、不做多模态、不做参数化/潜空间记忆（与「可核验、可删除、可溯源」方向相反） |

**明确不做**（追了会伤害定位）：agentic 主动读写工具（被动事件管道是当前架构的确定性来源，改成 agent 自己决定写不写会引入不可归因的写入）、多模态、参数化记忆、GPU 图谱引擎、知识图谱数据库。

---

## 5. 审计与核验（把「可核验」做实）

| # | 事项 |
| --- | --- |
| **审计账本加哈希链** | `ins_admin_audit` 加 `prev_hash` / `entry_hash`（规范 JSON + `\x1f` 分隔，参考 cognee `integrity.py`）；锚头 HMAC 签名后写**库外 JSONL**（防「改库后重算链」）；`GET /v2/memory/audit` 加 `verify` 模式 + 独立 CLI 校验子命令 |
| **理由** | Thinkback 卖「可核验」，但审计本身是「应用级追加、无哈希链、无签名」—— 记忆擦除可被独立核验，**治理记录却可被改库重算**。这是叙事漏洞 |
| **召回质量地板** | 见 §6 B5：**确定性单元层**（进 `make check`，秒级，不依赖 Milvus/LLM，用 stub 抽取器与假引擎）+ **真实栈抽样层**（手动/夜间跑）。硬地板取值先**跑基线实测**再定：抽取覆盖率 ≥ 基线、中文合规 = 1.00、越权泄漏 = 0；召回有效率先观测再定回撤幅度 |
| **失败语义** | 低于地板 = 测试失败（红） |

---

## 6. 管理台：专业骨架 + 震撼舞台

### 6.1 宪法改写（`DESIGN.md` 逐节范围）

| 节 | 改什么 | 不改什么 |
| --- | --- | --- |
| §1 Visual Theme | 加「双面」定性：仪表舱 + 舞台层 | Density 6 / Variance 4 保留 |
| §2 Color | **+2 个装饰 token**（辉光 / 渐变端点），限定用途：不用于文字、不用于交互控件边界、不铺大面积底色 | 5 档前景 / 4 档边框 / 暖调中性底 / `--brand` 单值跨主题**全部不动** |
| §3 Typography | 不改 | 全部保留（`text-body` 15px、H1 纯中文、无字距） |
| §4 Component Stylings | 允许**克制的入场编排与共享元素转场**（含有限制 stagger） | **长列表仍不做逐行 stagger**；「静态卡片无 hover 反馈」保留 |
| §5 Layout | 不改 | 保留 |
| §6 Motion | 「不用弹簧物理」→ 弹簧**仅限**指针跟随 / 拖拽 / 展开回弹 / 图谱节点交互；解除「一屏一个 WebGL」→ **视口内重型 GPU 画布 ≤2 + 离屏暂停 + 帧预算**；新增「视觉回归双跑 0 抖动」门禁 | 四档时长 + 两条缓动 token 保留；reduced-motion 终态保留；只动 transform/opacity/background-position 保留 |
| §7 Anti-Patterns | 「霓虹 / 外发光 / 饱和度>80%」从**全局禁止**改为「**正文与交互控件禁用，装饰层受控可用**」；新增「饱和度与辉光预算」条目 | 纯黑 `#000000`、`Inter`、emoji、自定义鼠标、滚动引导文案、AI 陈词**全部保留禁止** |
| §8（新增）视觉高潮规格 | 三处 Signature Moment 各自的规定（视觉概念 / GPU 预算 / 动效预算 / reduce 终态 / 性能上限） | — |
| 回归护栏表 | 补新门禁的对应测试文件 | — |

**原则：动的是「装饰层与动效物理」，不动的是「文字、对比度、触达、密度、性能预算」。**

### 6.2 三处 Signature Moment

| 处 | 概念 | 技术 | 硬约束 |
| --- | --- | --- | --- |
| **总览 Hero** | **整舱化**：极光从「右半条」改成「整屏暗场里的单点光源」，`aurora-scrim` 的多档渐变简化为「中心光源 + 边缘压暗」；`GodRays` 画在 Hero 数字背后（**不铺全屏**） | `MeshGradient`（已在用）+ `GodRays`（已装未用）；shaders 包本地已导出 30+ 组件，**0 新依赖** | `aurora-scrim` 的多档渐变是**实测出来的对比度妥协**（1440px 实测：12–14px 灰字压极光只有 2.66–3.94:1，AA 要 4.5:1）⇒ **整舱化必须重做对比度实测**，不能凭感觉改 |
| **记忆图谱** | **会教人的图谱**：点击节点后不只列条目，而是显示「这条记忆为什么在这张图上」（属于谁 / 占哪个槽位 / 来自哪次会话 / 还有哪些记忆同源） | **保留 `d3-force` 固定种子**（这是 32 张像素基线能成立的唯一支点），只增强渲染层 + 加**搜索 + 问答面板** | 问答面板**不引入 LLM 依赖** —— 实现为**结构化查询 + 图内路径高亮**，「答案」是图的结构事实，不是生成文本 |
| **记忆溯源链路** | **证据链光路**：L3 事实 → L2 上下文 → L1 原始轮次的三级链路，一条有方向的流动光路表达「从哪来」，命中原文处高亮 | CSS/SVG + `motion`（已在用） | **不引入 GPU** |

### 6.3 依赖策略

| 优先级 | 做法 | 理由 |
| --- | --- | --- |
| 1 | **扩已装的 `@paper-design/shaders-react` 30+ 组件** | 0 KB 新依赖、不破坏任何门禁 |
| 2 | **拷 registry 源码**（cult-ui / magicui / motion-primitives 风格） | 0 运行时依赖 |
| 3 | 引新库 | 最后考虑 |

**已实测排除**：`@cosmograph/react`（**CC-BY-NC-4.0 非商用**，企业产品不可用）、`@tremor/react`（停滞于 2025-10-10）、`TanStack/react-charts`（仓库 archived）、`gsap`（Standard 'no charge' 非 MIT）、`@react-three/fiber`（v10 转 WebGPU-first + 18.7MB）、Origin UI（停更）、`react-bits`（GitHub license 字段非标准 SPDX，商用条款需逐条核对）。

### 6.4 视觉回归确定性（UI 线的前置门禁）

现状：基线是**静态 PNG 入库**（桌面 16 张 + 移动 16 张 = 32 张），CI 单跑比对，**无「同代码两次跑 0 抖动」自检**；总览页靠 `reducedMotion: "reduce"` + `--disable-gpu` 恰好稳定。

裁决：**确定性审计 + 抽样双跑**（不做纯双跑 —— CI 上是概率性门禁，会变成 flaky 检查）。

1. **确定性来源审计**（可断言的事实）：无未播种的 `Math.random()`、无 `Date.now()` 驱动的动画帧、WebGL 画布在 reduce 模式下 speed=0 且只画第 0 帧、`d3-force` 种子固定。
2. **抽样双跑**：3 页 × 亮/暗跑两遍逐字节比对，覆盖总览 / 图谱 / 记忆浏览器。
3. **新增 GPU 动效时，其所在页面自动进入抽样双跑集合**；**任何 shader 类动效必须提供「reduce 模式下冻结到确定帧」的实现**，否则不允许进主线。

---

## 7. 文档落地（哪些进 ADR）

| ADR | 主题 | 状态 | 理由 |
| --- | --- | --- | --- |
| **0036** | 治理审计账本加哈希链 + 库外 HMAC 锚定 | accepted | **已落地**（B1，commit `6038cdb`；真实 PG 的并发锁与迁移未实测） |
| **0037** | 准入默认策略：全新部署默认开、存量升级保持关（修订 ADR-0033 §2） | implemented | **已落地**（B2，`91a855d` / `f688d6b`；真实 PG 三条路径已实测） |
| **0038** | 抽取权收回为默认路径；判据是「可归因」不是「更强」；切默认前先补 rerank + 确定性回归集；保留 mem0 一键回退 | implemented | **已落地**（B5 `9089e75` 回归集 + rerank 排序键；B6 `a6de25d` 切默认）。回退旋钮是 `MEMORY_EXTRACTION_MODE=mem0`（**不是** `MEMORY_ENGINE=mem0`）；实际依赖顺序是 **2 → 1 → 3** |
| **0039** | 视觉宪法改为「专业骨架 + 震撼舞台」：双面治理台、装饰 token、弹簧受限解禁、GPU 画布预算制、三处 Signature Moment 规格、视觉回归双跑门禁 | accepted | **宪法已改，三处舞台全部落地**（U2 `dc3b436` 宪法；U3 `ac71c41` 总览 Hero；U4 `6a4c8f7` 会教人的图谱；U5 证据链光路） |
| **0040** | hindsight 准入过滤映射：ACL audience 落到 item 级 tag，召回用 `tag_groups` 合并 | accepted | **已落地**（B3，`c94adb0`；用上游 SQL builder 实证过并集 vs 交集） |
| **0041** | 向量库解耦：引擎后端与核验器共用自己的 scope 定义，核验器按后端分派 | accepted | **已落地**（B4，`3b3be5b` / `a242c86`；保留 `milvus_url=` 兼容参数） |
| **0042** | 实体-事实边：属性名升格为显式的边（落 PG 派生表），不做图数据库 | implemented | **已落地**（B7(a)，`2858ada`；真实 PG 验证过迁移 / 读写 / 幂等 / 删事实连带删边；图谱页第四类边 `attribute` 已接入） |
| **0043** | 信任分层传播：信任等级由服务端按来源推导，隔离态不进召回，信任作为排序分组 | implemented | **已落地**（B7(b)，`7bfaec0`；不降权改分 —— 降权会污染分数语义） |
| **0044** | L3 后台巩固：同类型 + 同冲突键达阈值触发，产出观察是普通 L3 记忆，构成关系复用边表 | implemented | **已落地**（B7(c)，`f1f9929`；**开关默认关** —— 巩固会在后台调 LLM 并产生新记忆，那是行为变更，与 decay 同一口径默认关；未做真实栈 A/B 前不默认开） |
| **0045** | Graphiti 可行性验证：原否决理由逐条复查，结论为「不接为适配器，只借鉴图算法」 | implemented | **已完成**（B8，`88dd973`）。group_id 必填这一条**已过期**（#2254 于 2026-12-08 关闭，1.0.1 起生效），但四条结构性否决理由成立。同时撤回 spec §15「明确不做：接入第三个引擎」 |

**不进 ADR**（进 `docs/ROADMAP.md` 任务表 + `DESIGN.md` 正文）：默认开的实施细节、切换 CLI 形态、地板数值、门禁实现、三处视觉概念、tag 命名（是「准入权威在服务层」那条 ADR 的实现细节）。

---

## 8. 执行顺序

### 后端线（独立合并，独立过 `make check`）

| # | 批次 | 验收 |
| --- | --- | --- |
| B1 | 审计账本加哈希链（§5） | 链可验；`verify` 模式 + CLI 子命令可用 |
| B2 | 准入默认开 + 显式切换流程（§3） | 新部署默认开且缺可信头启动失败；存量显式切换；DB 侧计数不一致则拒绝执行 |
| B3 | hindsight tags 准入对齐 + 打开 `RETRIEVE_FILTERS_BEFORE_TOPK`（A2） | ✅ 已落地（ADR-0040，`c94adb0`）：`acl_audience` → item-level `tags`，`recall` 用 `tag_groups`（`any_strict` + `resolve=exact`），多组包单个 `or` 节点（上游顶层是 AND）；上游源码实证过生成的 SQL。两个引擎治理强度首次可比 |
| B4 | `VectorStoreAdmin` 端口 + 核验器解耦（A3/A4/A5） | ✅ 已落地（ADR-0041，`3b3be5b`）：端口 + Milvus 实现（能力声明含中文全文检索）、核验器按后端分派不再写死 pymilvus、mem0 scope 收成一份定义；**默认后端未换**（沿用既有评估的「现在不是切换时机」） |
| B5 | rerank 接入 + 确定性回归集 + 硬地板（§5） | ✅ 已落地（后端分支 `9089e75` 起：`be0c6ee` 排序键 + 变异修复、`acaf60d` 评测脚本路径）：地板进 `make eval`，低于地板即红；**验收**：pytest 4294 passed、变异审计「无新增未被杀死的变异体，基线一致」、通用评测 20/20、半导体 42/42、抽取地板 PASS；**顺序修正为 2→1→3**（第 1 步的门槛要靠第 2 步测量才能判） |
| B6 | own 抽取切默认（保留 mem0 可退回）（§2.3） | ✅ 已落地：`MEMORY_EXTRACTION_MODE` 默认 `own`，回退 = `MEMORY_EXTRACTION_MODE=mem0`（**注意不是 `MEMORY_ENGINE=mem0`** —— 前者换「谁抽」，后者换「哪个引擎做存储」；own 模式下引擎仍是 mem0）。**验收**：真实栈 A/B 16 条半导体语料 own 与 mem0 的覆盖率 / 空抽率 / 中文合规**打平**（1.00 / 0.00 / 1.00），own 更快（29.7s vs 38.4s）；两种模式下本地索引元数据（状态机 / 来源类型 / 敏感等级 / 来源引用）逐项相同。**为什么默认开而 B7(c) 的巩固默认关**：抽取切默认**有 A/B 背书**（质量打平且更快），且切的是「谁抽」不是「要不要抽」—— 记忆照样落库；巩固是**新增**一层会凭空多出记忆与 LLM 调用的行为，没有同类证据，所以默认关 |
| B7 | 实体-事实边 + 信任传播 + L3 后台巩固（§4，按 a→b→c） | ✅ 三块全部落地：(a) 实体-事实边落 PG `ins_memory_entity_edge`（ADR-0042，属性名起步，派生数据），API `GET /admin/api/entity-edges` + 前端图谱第四类边 `attribute` 已接入（`a23a243`）；(b) 信任分层（ADR-0043）：信任作为排序分组（可信优先，不降权改分），隔离态不进召回，召回项带 `trust_level` 标注；(c) L3 后台巩固（ADR-0044）：同类型+同冲突键达阈值触发，观察是普通 L3 记忆且不再参与下一轮巩固，构成关系复用边表，**开关默认关**（`MEMORY_CONSOLIDATION_ENABLED=False`）—— **原因**：巩固会在后台调 LLM 并产生新的记忆，那是行为变更，与 decay 同一口径默认关；规格要求「巩固层落地」但没给它 A/B 验证，默认开等于让线上突然多一批 LLM 调用与记忆写入，要开的人显式开。关掉它不会让**已有的观察**消失（观察只是普通 L3 记忆） |
| B8 | Graphiti 可行性验证 + 重开 ADR-0015（A6） | ✅ 已完成（ADR-0045）：**结论 — 不接为适配器，降级为「只借鉴图算法」**。实测确认 ADR-0015 的 group_id 理由**已过期**（#2254 于 2026-12-08 关闭，1.0.1 起必填），但重查后的四条结构性否决理由成立：强制图数据库、无改单条 API、按 episode 删而非按 ID 擦除、图结构无法在扁平端口下无损表达。**同时撤回** spec §15「明确不做：接入第三个引擎」，改为按端口契约逐项验证 |

### UI 线（独立合并，独立过 vitest + Playwright）

| # | 批次 | 验收 |
| --- | --- | --- |
| **U1** | **视觉回归「确定性审计 + 抽样双跑」门禁** —— **UI 线的前置，不先做它，后面每个 GPU 动效都在赌运气** | 新门禁能红；`make check` 全程包含 |
| U2 | `DESIGN.md` 宪法重写 + 断言改造（§6.1） | 被焊死的断言（`overlay-motion.test.ts` 的 `AMBIENT_ANIMATIONS` 白名单等）同步改造并通过 |
| U3 | 总览 Hero 整舱化（扩 shaders 30+ 组件，0 新依赖） | ✅ 已落地（ADR-0039 §8.1，`ac71c41`）：径向单点光源 + `GodRays` 画在主数字背后；光源位置按逐字形像素实测校准，对比度实测 32/32 通过；reduce 终态静止（双跑门禁 32/32） |
| U4 | 记忆图谱：保留 `d3-force` 固定种子，增强渲染层 + 加搜索/问答面板 | ✅ 已落地（ADR-0039 §8.2，`6a4c8f7`）：搜索 / 结构化问答 / 最短路径三块面板，**不引入 LLM**，答案全是从图里算出的结构事实；路径高亮在画布上验证过 |
| U5 | 记忆溯源链路光路（Signature Moment 3） | ✅ 已落地（`7925de4` / `04eb10c` / `c4fcb94`，DESIGN.md §8.3 修正版）：**两级**有向光路（L3 事实 → L1 原文，L2 会话级聚合不进单记忆链）；reduce 下光点静止可见、方向箭头保留；**验收**：vitest 623/623、tsc 干净、确定性 36/36、视觉基线 36/36、a11y 52/52；实测修掉方向箭头暗色下 2.21:1 的不达标（→4.62:1），并补了非文本图形对比度回归 |
| U6 | 全站纸纹与装饰 token 落地 | 新增 2 个装饰 token 落地且用途受限 |

**跨线合流点**：**U4 的搜索/问答面板需要 B7(a) 的实体-事实边才有真实内容可搜** ⇒ U4 的渲染层与交互先做（用现有三类边），B7(a) 落地后接入真实实体边。**B2 与 U 线无耦合。**

### 交付策略

1. **分支**：从 `master`（`origin/master` = `c9d016c`）切两条长期分支：`feat/governance-verifiable`（B1–B8）与 `feat/console-visual-stage`（U1–U6）。不切 14 个小分支。
2. **提交粒度 = 一批一提交**，每个 commit 自带可验证的最小闭环（后端批次附测试文件；UI 批次附基线重生成）。
3. **验证门槛**：每个后端批次过 `make check` 全绿才提交；每个 UI 批次过 `cd web && npx vitest run` + `npm run test-behaviour` + `npm run test-behaviour:visual`（U1 之后必须含新门禁）+ `npm run test-behaviour:a11y`。
4. **合并顺序**：**U1 必须先合**；B 线与 U 线互不阻塞，可并行；B7(a) 与 U4 按上述约定合流。
5. **合入 `master` 的条件**：4 条 ADR 落地 + 两条分支各自全绿 + 视觉基线全部重生成并入库。

---

## 9. 验收边界（做完才算完）

**后端线**
- B1–B8 全部落地
- 4 条 ADR 状态为 `implemented`
- `make check` 全绿
- **至少一次真实栈验证**：mem0 路径 write → recall → erase → `thinkback-verify-erase` 全链路

**UI 线**
- U1–U6 全部落地
- 32 张视觉基线重生成并入库
- 双跑 0 抖动门禁生效
- a11y 全绿
- **在真实浏览器里看过三个 Signature Moment**（实际渲染，不是我描述的）

---

## 10. 明确不做清单（防止实施期范围膨胀）

- 不竞争主流记忆能力榜排名（LongMemEval / MemoryAgentBench / GateMem MGS）
- 不承诺合规达标、不把治理当独立 SKU
- 不迁 pgvector、不引入 ParadeDB、不改中文检索路径
- 不接第三个引擎的**实现**（只到「可行性验证 + 重开 ADR-0015」）
- 不做 agentic 主动记忆写入
- 不做多模态
- 不做参数化 / 潜空间记忆
- 不引入 GPU 图谱引擎、不引入知识图谱数据库
- 不引入 GSAP / R3F / cosmograph / tremor / TanStack Charts
- 不在管理台引入 LLM 依赖
- 不把视觉基线数量减少来换「跑得快」
