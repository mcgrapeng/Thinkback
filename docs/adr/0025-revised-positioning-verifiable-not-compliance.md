# 定位修订：治理是准入条件，不是采购项；「可证明」的价值从合规义务降为信任特征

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

**⇒ Thinkback 的第四档（`backup_expiry` = 停止处理、只保留存储）已经是合规要求的实现。**
ADR-0020 把「证明」与「合规」绑在一起论证商业价值，这个捆绑是错的。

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
| **`0xSero/anthropic-gdpr-toolkit`（117★，CC0，2026-12-10 活跃）** | **连 Anthropic 官方都只提供法律模板 + 人工流程编排**，没有自动化的删除证明 |
| 该项目的核心设计原则 | 「**Export BEFORE Erasure Sequencing**」：先停处理 → 保全并交付导出 → 确认交付后才永久擦除。**这正是 Thinkback 第四档该有的顺序** |
| DSAR 自动化的开源生态 | 最高 117★；`ethyca/fidesops`（49★）**停更于 2022-11** |

**法律模板有、自动化没有。**

### 4. 但 GateMem 的数据揭示了一个更硬的约束

**GateMem 榜单全表实测**（169 条，`assets/leaderboard.json`，2026-12-16）：

| 方法 | 均值 MGS |
| --- | --- |
| **Long-Context**（把全部历史塞上下文） | **49.0**（4 个 domain **全部第一**） |
| RAG-Policy | 25.6 |
| **Mem0** | **18.0** |

且 **MGS 差距的 80% 来自 U（utility）**，不是 A/F。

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

**理由**：合规要求的是「停止处理」（四档已满足）；「可证明」没有法规强制。
但它**仍然值得做**，因为：① 五个对手的物理擦除**全都不成立**（这是实测的空缺）；
② 出事故时「数据还在不在」是唯一要回答的问题。

**⇒ 措辞要改**：不再说「让记忆合规」，说「**让记忆可被验证**」。
合规那部分，四档（尤其 `backup_expiry`）已经在做了。

### 3. 不以「在 GateMem 上赢」为定位目标

**GateMem 数据显示：赢 Long-Context 不现实**（MGS 49.0 vs Mem0 18.0，且差距 80% 在 U）。

**⇒ 现实目标是**：
1. **在「外部记忆」类别里做到最好**（Long-Context 是「全量塞上下文」，不是一个产品形态）；
2. **在榜单没印的 context 级指标上给出可验证的差异**（`privacy_context_leakage_rate` /
   `compliance_utility_e2e_score`）——**这些指标当前几乎没人报**；
3. **做「失分归因」**：每条 A/F/U 的失分都能归因到可操作的缺陷。

**⇒ 定位一句话（修订）**：

> **Thinkback 是记忆治理的参考实现：它不只报「治理做得好不好」，
> 它报「为什么不好、差在哪个可操作的缺陷上」。**

### 4. 商业化路径收敛为一条，且形态改变

**修订**：ADR-0020 §6 的「托管证明服务」保留，但**它卖的不是「合规」，是「可验证」**——
面向必须向第三方举证「数据已按要求处理」的场景（应用商店审核、企业客户尽调、
投资人尽调）。

**明确不做的**（ADR-0020 与本条的共同结论）：
- 不卖「治理功能」（无数 SKU）
- 不做托管记忆服务 / 企业版 SSO-RBAC（个人维护者做不了完整闭环）
- 不承诺「合规达标」作为卖点（合规是准入条件，且四档已在做）

### 5. 「个人」市场：先不做，等有第一份可报告的成绩

**证据**：个人侧唯一实证是 memU issue #342（**一个人**的抱怨）；
个人开发者对「记忆系统」的付费能力低（Hindsight Cloud 按量、memU 云端免费）；
而 Thinkback 当前形态（PG + Milvus + k8s + 27 端点 + 管理台）对个人开发者不可用。

**⇒ 个人侧走「托管」而不是「自建部署」**（自建部署是伪需求），但**先不投入**——
等企业侧或评测侧出成果再做。

## 代价

- **卖点措辞要全面改**：README 现在讲「That memory layer」（与 mem0 撞车），
  要改成「记忆治理 / 可验证」——**这是零成本、立刻见效的一件事**。
- **「合规」这个词要慎用**：说「合规」会暗示「我们保证合规」，而这既没有法规支撑
  也没有第三方审计能力；说「可验证」才是真的。
- **定位不再有单一数字锚点**：两个锚点（OWASP 定范围、GateMem 定度量）比一个更难讲，
  但更耐久。
- **「赢 GateMem」这个目标被放弃**：对外传播时不能拿「我们跑 GateMem 拿第一」当话术。

## 验证

- **定位可被复述**：让没读过文档的人读完 README 后，能说出 Thinkback 与 mem0 的区别，
  且说的是「可验证 / 失分归因」而不是「治理」。
- **不承诺未验证的事**：README 与文档里不出现「合规」「GDPR ready」「HIPAA」这类
  未取得认证的表述。
- **两个锚点都在文档里出现**：OWASP 条目 + GateMem 指标，各有出处。
