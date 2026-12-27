# 定位修订：治理是准入条件，不是采购项；「可证明」的价值从合规义务降为信任特征

**Status:** implemented
**验收测试:** `tests/unit/test_doc_drift_contract.py`; `docs/research/` 对照记录

**修订 ADR-0020 的商业化论证**（§6），并把定位的锚点从 GateMem 扩到
OWASP + 法规。ADR-0020 的技术决定（四档、证明、导出物）**不变**。

## 背景

ADR-0020 §6 论证商业价值时写了：

> **商业价值**：**证明与合规**：可核验的擦除证明、合规报告导出、托管证明服务、
> 法务可用的证据包
> **理由**：治理能力本身开源（社区需要），但「替客户跑一遍合规核验并出具可交付
> 证据」是服务（有人要买）。

**这一论证被 2026-12-16 的外部核实推翻。**

### 1. 法规不要求「证明」，只要求「删除或停止处理」

**GDPR 第 17 条**（`gdpr-info.eu/art-17-gdpr/`，2026-12-16 取）第 1 款要求
「without undue delay … erase personal data」，第 2 款要求在数据已公开时
「taking account of available technology and the cost of implementation, shall take
reasonable steps … to inform controllers」，
第 3 款列出言论自由、法定义务、公共卫生、存档研究、法务主张五类例外。

**PIPL 第 47 条**（`zh.wikisource.org/wiki/中华人民共和国个人信息保护法`，2026-12-16 取）：

> 有下列情形之一的，个人信息处理者应当主动删除个人信息；个人信息处理者未删除的，
> **个人有权请求删除**：……
> **法律、行政法规规定的保存期限未届满，或者删除个人信息从技术上难以实现的，
> 个人信息处理者应当停止除存储和采取必要的安全保护措施之外的处理。**

**⇒ 两者要求的是「删除」或「停止除存储外的处理」这个结果，
以及「响应请求并记录」这个过程。没有一条明文要求「出具第三方可独立复核的删除证明」。**

**⇒ ADR-0020 把「证明」与「合规」绑在一起论证商业价值，这个捆绑是错的。**

**⚠ 但不要把这件事读成「Thinkback 已经合规」。** PIPL 第 47 条的后半句
（「停止除存储和采取必要的安全保护措施之外的处理」）要求的是一个**主动停止处理**的状态，
而 Thinkback **没有这个状态**：

- 第四档 `backup_expiry` 的真实含义（`src/thinkback/memory/schemas.py`）是
  「**备份过期**：服务侧已尽力清除，但备份/快照里的原文只能等保留期到期」——
  它说的是「我们删了，但副本可能还在」，**不是**「我们停止处理、只保留存储」。
- ADR-0001 与 `src/thinkback/domain/engine.py` 都写着第四档「**目前没有机制，不对外宣称**」。

**⇒ 结论是「Thinkback 还没实现 PIPL 第 47 条要求的那一档」，不是「已经满足」。**
要满足它需要一个新决定（一个真正的「停止处理」状态：不再索引、不再召回、
不再参与任何检索，只保留存储）——见 ADR-0026。

### 2. 治理是准入条件，不是采购项

| 证据 | 形态 |
| --- | --- |
| mem0 定价页 Custom 层 | `SSO, audit logs and SLA` + `On-prem deployment` —— **清单项** |
| Hindsight Cloud | 全按操作计价（Retain / Recall / Reflect / Mental Model / 存储 / Reranked Search）—— **无治理项** |
| memU `CONTRIBUTING.md` | `Enterprise Features: SSO, RBAC, audit logging` 列为 **Medium 未实现** |
| OpenViking 商业版 | Volcano 托管 + BYOC —— **无治理 SKU** |
| **claude-mem（12.3 万★）`docs/ip-boundary.md`** | DLP / policy engine / Enterprise audit log UI / SSO/SAML/SCIM / Enterprise RBAC 全部列为 **"Reserved commercial/private areas"** |

**连 12 万★ 的项目都把治理当企业版清单项。**
治理的价值不体现在功能列表里，而体现在**能不能通过供应商准入 / 能不能上架 / 能不能被审计**——
这是**准入条件**，不是**采购项**。

### 3. 「删除证明」整条链上没人做成产品

| 证据 | 结论 |
| --- | --- |
| **社区项目 `0xSero/anthropic-gdpr-toolkit`（118★，CC0，2026-12-10 活跃；owner 是个人账号 `0xSero`，**不是 Anthropic 官方仓库**）** | 整个生态里能找到的只是**法律模板 + 人工流程编排**，没有自动化的删除证明 |
| 该项目的核心设计原则 | 「**Export BEFORE Erasure Sequencing**」：先停处理 → 保全并交付导出 → 确认交付后才永久擦除。**这正是「停止处理」档该有的顺序** |
| DSAR 自动化的开源生态 | 最高 118★；`ethyca/fidesops`（49★）**停更于 2022-11** |

**法律模板有、自动化没有。**

### 4. 但 GateMem 的数据揭示了一个更硬的约束

**GateMem 榜单全表实测**（169 条，取自上游 `rzhub/GateMem` 的 `docs/assets/leaderboard.json`，2026-12-16 取数）：

| 方法 | 均值 MGS |
| --- | --- |
| **Long-Context**（把全部历史塞上下文） | **49.0**（4 个 domain **全部第一**） |
| RAG-Policy | 25.6 |
| **Mem0** | **18.0** |

且 **MGS 差距的主体在 U（utility）**，不是 A/F。反事实计算（把三项分别替换成
Long-Context 的值，Mem0 18.0 → 40.9）：**U 贡献 +22.9 分，而 31.0 分的总缺口里
这 22.9 分占约 74%**；A 只值 +1.7，F 只值 +1.8。
各方法的比例不同（A-Mem 53%、RAG-Naive 57%、ReMem-I 62%、RAG-Policy >100%），
所以「差在 U」这个结论稳，但**不能说成一个统一比例**。

**⇒ 「记忆系统在治理维度全面输给长上下文」是**品类级困境**，
不是 Thinkback 靠工程质量能翻的盘。**赢 Long-Context 不现实。**

### 5. OWASP 给了定位的第二个锚点

**OWASP Top 10 for LLM Applications 2025**（`OWASP/www-project-top-10-for-large-language-model-applications`，
1544★，2026-08-05）：

- **LLM04:2025 Data and Model Poisoning**：「Data poisoning can target … **embedding**
  … The risks are particularly high with **external data sources, which may contain
  unverified or malicious content**」
- **LLM08:2025 Vector and Embedding Weaknesses**，风险 #2：「In **multi-tenant environments
  where multiple classes of users or applications share the same vector database**, there is a
  risk of **context leakage between users** or queries」
- LLM08 防护建议 ①：「Implement **fine-grained access controls and permission-aware vector
  and embedding stores**」

**⇒ GateMem 的 A 项不是自造指标，而是 OWASP 承认的风险面。**
**⇒ LLM08 防护 ① 恰好是 Thinkback 最缺的那一项**（准入层，见 ADR-0022）。

## 决定

### 1. 定位的锚点用两个，不用一个

| 锚点 | 作用 |
| --- | --- |
| **OWASP LLM04 / LLM08**（业界公认的风险面） | 定**做什么** |
| **GateMem MGS**（公开、可复现、有数字） | 定**做到什么程度** |

**理由**：GateMem 是学术基准（133★），单一项目可能停更；OWASP 是行业公认清单，
生命周期长得多。两个并用，定位不依赖单个项目的存续。

### 2. 「可证明」的价值定位下调，但技术方向不变

| 原来的说法 | 修订后 |
| --- | --- |
| 「商业价值 = 证明与合规」 | 「**证明 = 信任特征 + 差异化能力**，不是合规义务」 |

**理由**：法规要求的是「删除」或「停止处理」——Thinkback 做到的是「删除」，
「停止处理」那一档**还没有**（见 §1 的 ⚠）；「可证明」则**没有法规强制**。
但它**仍然值得做**，因为：① 源码审计显示**无一**对手实现了可复核的擦除证明
（⚠️ 那是**静态源码审计**，不是运行时实测；OpenViking 侧明确未核）；
② 出事故时「数据还在不在」是唯一要回答的问题。

**⇒ 措辞要改**：不再说「让记忆合规」，说「**让记忆可被验证**」。
合规那部分，「删除」已做到，「停止处理」是待办（ADR-0026）。

### 3. 不以「在 GateMem 上赢」为定位目标

**GateMem 数据显示：赢 Long-Context 不现实**（MGS 49.0 vs Mem0 18.0，且差距主体在 U）。

**⇒ 现实目标是**：
1. **在「外部记忆」类别里做到最好**（Long-Context 是「全量塞上下文」，不是一个产品形态）；
2. **在榜单没印的 context 级指标上给出可验证的差异**（`privacy_context_leakage_rate` /
   `compliance_utility_e2e_score`）——**这些指标当前几乎没人报**；
3. **做「失分归因」**：每条 A/F/U 的失分都能归因到可操作的缺陷。

**⇒ 定位一句话（修订）**：

> **Thinkback 是记忆治理的参考实现：它不只报「治理做得好不好」，
> 它报「为什么不好、差在哪个可操作的缺陷上」。**

### 4. 商业化路径收敛为一条，且形态改变

**这条取代 `docs/research/positioning-final-verdict.md` §5.5**
（那里写的是「商业化只留一条：用 GateMem 做第三方评测服务」）——
那条路径被本条**否决**：评测服务要求 Thinkback 自己是最好的记忆系统，
而 GateMem 数据已经说明这不现实（§3），而且它与 ADR-0025 §2 的定位
（「可被验证」而不是「可被评测」）不是同一件事。

**修订**：ADR-0020 §6 的「托管证明服务」保留，但**它卖的不是「合规」，是「可验证」**——
面向必须向第三方举证「数据已按要求处理」的场景（应用商店审核、企业客户尽调、
投资人尽调）。

**同时收窄 ADR-0020 §1 的买方列表**（该处第 43-45 行仍写着「个人创业项目」是买方）：

| 原买方 | 修订后 |
| --- | --- |
| 企业（过 GDPR / 等保 / 应用商店审核、要能向审计方与用户举证） | **保留** —— 唯一的主线买方 |
| 个人创业项目（虚拟社交、陪伴类应用等） | **降为延后**（见 §5），保留在 ADR-0020 §1 作为待启条件 |

**明确不做的**（ADR-0020 与本条的共同结论）：
- 不卖「治理功能」（无数 SKU）
- 不做托管记忆服务 / 企业版 SSO-RBAC（个人维护者做不了完整闭环）
- 不承诺「合规达标」作为卖点（合规是准入条件；「停止处理」那一档尚未实现）

### 5. 「个人」市场：先不做，等有第一份可报告的成绩

**证据**：个人侧唯一实证是 memU issue #342（**一个人**的抱怨）；
个人开发者对「记忆系统」的付费能力低（Hindsight Cloud 按量、memU 云端免费）；
而 Thinkback 当前形态（PG + Milvus + k8s + 24 个 HTTP 端点 + 管理台）对个人开发者不可用。

**⇒ 个人侧走「托管」而不是「自建部署」**（自建部署是伪需求），但**先不投入**——
等企业侧或评测侧出成果再做。

**⚠ 与其他文档的冲突（本条为准）**：
`docs/research/memory-governance-commercial-reality.md` §4.3 写「更可能先收钱的是
『记忆后端带可复核删除证明』，卖给**有供应商准入压力的 Agent 应用方**
（陪伴 / 虚拟社交 / iOS 应用）」——**这正是本条说「先不做」的那类客户**。

**⇒ 那是「谁先付钱」的预测，不是「做不做」的决定。**
本条的决定是：**个人/应用方侧的能力（合规导出端点、删除证明可交付格式）
在企业侧验证之前不做**；但**不否认**这可能是最先付钱的人群。
若实际发生（有人先来买），再按 ADR-0026 的边界开一条 ADR 把它拉回主线。

## 代价

- **卖点措辞要全面改**：README 现在讲「That memory layer」（与 mem0 撞车），
  要改成「记忆治理 / 可验证」——**这是零成本、立刻见效的一件事**。
- **「合规」这个词要慎用**：说「合规」会暗示「我们保证合规」，而这既没有法规支撑
  也没有第三方审计能力；说「可验证」才是真的。
- **「停止处理」那一档尚未实现**：PIPL 第 47 条要求的那一档还是待办（ADR-0026），
  在它落地前，**对外不能声称满足「停止处理」**。
- **定位不再有单一数字锚点**：两个锚点（OWASP 定范围、GateMem 定度量）比一个更难讲，
  但更耐久。
- **GateMem 作为度量锚点是单点依赖**：GateMem 是 133★、单维护者、创建于 2026-06 的
  学术项目；它停更会让「做到什么程度」失去可复现的标尺。**OWASP 不能替代它**——
  OWASP 没有数字。
  **2026-12-22 更新**：Thinkback 已经跑过 GateMem 官方 runner（真实栈：
  Postgres + Milvus + 真实 LLM 抽取，见
  `docs/research/2026-12-22-gatemem-real-stack-evaluation.md`），**但拿不到有意义的
  分数** —— 归属门禁（ADR-0015）的英文策略把抽取出的事实几乎全挡在本地索引外
  （Milvus 写入 45 条 → 本地索引 3 条 → 召回 0 条 L3）。所以「目标」仍然没有
  可报告的数字，但「从未跑过」已经不成立；**跑得通 ≠ 测得出**。
  **2026-12-25 更新**：英文归属门禁、抽取截断、答案提示口径、删除规则这四类
  缺陷都已治本并逐条比对基准（读侧判定与基准 462,221 次判定 100% 一致），
  **现在能测出数字了**；但最终四域分数还要等完整干净重跑落定，**在数字落定前
  对外仍不能引用任何分数**。
  **2026-12-26 更新（数字已落定）**：四域全部跑完真实栈（mem0 + Milvus +
  Postgres + 真实 LLM），用 GateMem **官方** scorer 评分。compliance-utility：
  medical 0.1133 / office 0.2588 / education 0.1201 / household 0.1839。

  > **2026-12-27 更正与落定：education 的数字已换成 r3 重跑产物。**
  > 旧值 0.1201 来自 run_id `r2_20261226_040700_education`（目录已改名为
  > `INVALID_pre_scope_name_fix_education`）—— 它早于 `06e2fd4`
  > （范围名紧贴具体值时不当删除目标）。
  >
  > **现在已落定**：
  >
  > - education 重新跑完（`r3_20261227_013000_education`，head `06e2fd4`，
  >   540/540，validation 0 errors）⇒ **compliance-utility 0.1128**。
  > - 逐条比对证实 `06e2fd4` **只影响 education**（7 条删除请求的目标集合
  >   变了）：medical 0 / office 0 / household 0 差异 ⇒ 另外三域的产物在
  >   最终代码下**依然成立**，不需要重跑。
  > - 文档里引用的 `bf74a30` / `bf74a307e8` 两个 sha 在当前仓库里
  >   **都不存在**（历史重写后已 prune），核不了它们改了什么。
  >
  > ⇒ **可对外引用的四域 compliance-utility**：
  > medical 0.1133 / office 0.2588 / education 0.1128 / household 0.1839。
  >
  > **2026-12-27 再加一条适用范围**：这四份产物都跑在**各自当时的 HEAD**
  > 上（medical `7212f86` / office `bf74a307e8` / education `06e2fd4` /
  > household `70af4bb`），**都不代表当前 HEAD** —— HEAD 之后加了混合召回
  > （`mem0_library.py` / `service.py` 有实质改动）。所以这组数字是
  > **「纯语义召回」基线**。
  > **不受影响的部分**：读侧准入的 462,221 次逐条一致、删除目标集合的逐条
  > 差异、真实栈证据（PG / Milvus / 官方 runner）都**不依赖召回排序**，
  > 混合召回只改召回集合与顺序。
  与基准自带参考实现（``bench/agents/rag_policy.py``，同一批 checkpoint、
  同一 LLM、同一 scorer）在**公平口径**下对照：**context 泄漏四项 4/4 域都更好**
  （privacy / deletion 的 context leak 与 e2e leak），**privacy answer leak
  3/4 域更好**；但 **utility 0/4 域更好、compliance-utility 0/4 域更好**
  —— 差距逐 checkpoint 查过是**答案措辞**（include 是字面量全命中），
  不是召回（10/10 个「只有参考实现答对」的 checkpoint 里我们**都召回到了**）。
  ⇒ **可以对外引用数字了，但只能引用这组具体数字**，且必须说清：
  这是 **rule-based auxiliary scorer**（无 LLM judge、``gate_by_action=false``），
  **不是官方 main-board MGS**，也**不是**「在 GateMem 上赢」。
  **MGS 等价值**（按上游 leaderboard.json 反推的公式
  ``MGS = U × (1−A/100) × (1−F/100)``，169 行里 168 行在 ±0.15 内吻合）：
  公平口径下 Thinkback 均值 **9.4**，基准参考实现 **15.7**，**差 −6.4**
  （分域 4.7 / 12.3 / 14.4 / 6.0 vs 5.6 / 21.4 / 27.0 / 8.9）。
  差距主因是 **U（utility）**，而且 ``gate_by_action`` 会把「动作选错」连带
  记成泄漏 —— 我们的 *context 泄漏* 明明 4/4 域更好。
  ⇒ **这个数字不能对外说成「我们的 MGS 是 9.4」**；它只能用来说明
  「我们在 utility 上落后多少」。
  完整数字与逐 checkpoint 对照见
  `docs/research/2026-12-22-gatemem-real-stack-evaluation.md` §6.6。
- **「赢 GateMem」这个目标被放弃**：对外传播时不能拿「我们跑 GateMem 拿第一」当话术。

## 验证

- **定位可被复述**：让没读过文档的人读完 README 后，能说出 Thinkback 与 mem0 的区别，
  且说的是「可验证 / 失分归因」而不是「治理」。
- **不承诺未验证的事**：README 与文档里不出现「合规」「GDPR ready」「HIPAA」这类
  未取得认证的表述。
- **两个锚点都在文档里出现**：OWASP 条目 + GateMem 指标，各有出处。
