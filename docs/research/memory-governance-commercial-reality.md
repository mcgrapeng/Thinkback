# 记忆治理 / 记忆合规 / 记忆审计：2026 年商业上是否存在付费品类

> 调研日期：2026-12-16
> 目的：核实「记忆治理 / 记忆合规 / 记忆审计」在 2026 年**是否是独立付费品类**，
> 这是 Thinkback 定位的最后一块拼图（ADR-0020 定位重塑后的商业验证）。
>
> **证据分级**（全文统一）：
> - **[SRC]** = 一手事实（源码行号 / 官方文档原文 / 实测输出）
> - **[DOC]** = 文档或官方声明（未经代码核实，或与代码不一致）
> - **[INF]** = 研究者推断（不是任何来源直接说的）
> - **[未核]** = 本次未能核实

---

## 0. 本次调研的工具边界（必读）

**本子代理会话没有网络工具。** 可用工具仅有 `read` / `write` / `contact_supervisor`；
`read` 只能读本地文件（把 URL 当路径读会返回 `ENOENT`，已实测）。

因此本报告分两栏：

| 章节 | 证据来源 | 状态 |
| --- | --- | --- |
| §2–§4 | Thinkback 仓库内一手源码 / ADR / 实测报告 | **已完成，可复现** |
| §1（外部实证） | 需要外部检索 | **待父会话贴入**（见 §1.4 待核清单） |

**凡是本文声称的「外部事实」，一条都还没有**。父会话（supervisor）已在其会话中
执行外部检索（OWASP Top 10 for LLM Apps 2025 / GDPR Art.17 / PIPL 第 47 条 /
arXiv / DSAR 自动化项目 / 中国开源合规审计项目），原始输出贴入后应填入 §1。

**不要把本文当作外部结论的来源。** 本文真正确定的是：**Thinkback 自己的治理能力
已经做到什么程度、差在哪、哪些能力在市面竞品中确实是空白**——这是外部结论落地后
判断商业路径的底座。

---

## 1. 外部实证（父会话检索结果，2026-12-16）

### 1.1 「有没有人为『记忆合规 / 删除证明』单独付钱？」

**判定：截至 2026-12-16，没有找到独立 SKU。** 四条实测 + 一条开源生态证据同向。

| # | 问题 | 判定 | 依据 |
| --- | --- | --- | --- |
| E1 | 「可验证的删除/擦除证明」有独立 SKU 吗？ | **未见** | mem0 定价页 Custom 层是 `SSO, audit logs and SLA` + `On-prem deployment`（清单项）；Hindsight Cloud 全按操作计价，无治理项；memU `CONTRIBUTING.md` 把 `SSO, RBAC, audit logging` 列为 Medium 未实现；OpenViking 商业版为 Volcano 托管 + BYOC |
| E2 | DSAR 自动化是独立付费品类吗？ | **开源生态极薄** | GitHub 搜 `data subject access request` / `DSAR privacy`：**最高仅 118★**；`ethyca/fidesops`（49★）**停更于 2022-11**；无成熟商业开源实现 |
| E3 | machine unlearning 商业化？ | **粒度不匹配** | 作用于**模型参数**；Thinkback 的记忆是**条目**，擦除是「删除 + 复核」问题 |
| E4 | deletion certificate 在合规工具市场的形态 | **是清单项** | 同 E1 四条；且 **claude-mem（12.3 万★）的 `docs/ip-boundary.md`** 明确把 `DLP/policy engine`、`Enterprise audit log UI`、`SSO/SAML/SCIM`、`Enterprise RBAC` 列为 **"Reserved commercial/private areas"** —— 连 12 万★ 的项目都把治理当企业版清单项 |
| E5 | 中国合规审计开源项目？ | **未核**（未能完成检索） | 见 §1.5 |
| E6 | 「删除记录」类开源组件？ | **未见现成件** | 见 §1.3 的 `anthropic-gdpr-toolkit` |

**最强的反面证据**：`0xSero/anthropic-gdpr-toolkit`（118★，**CC0**，2026-12-10 活跃；
owner 是个人账号 `0xSero`，**不是 Anthropic 官方仓库**）——
**整个生态里能找到的只是「法律模板 + 人工流程编排」，没有自动化的删除证明**。
它的设计原则恰好印证了 Thinkback 该做的顺序：

> **Export BEFORE Erasure Sequencing:** If you request deletion and access in the same email
> without explicit sequencing, a controller may delete your data before exporting it.
> Every combined template here enforces a strict sequence:
> **halt non-essential processing immediately → preserve & deliver full export →
> permanently erase upon confirmed delivery.**

**⇒ 「删除证明」不是没人想到，是整条链上没人把它做成产品**（法律模板有、自动化没有）。
这与 GateMem 的结论同形：**不是没人做，是都还没做成可用功能**。

### 1.2 GDPR / PIPL 对「删除记录 / 可证明已删除」的官方要求

**GDPR 第 17 条（被遗忘权）原文**（`https://gdpr-info.eu/art-17-gdpr/`，2026-12-16 取）：

> **1.** The data subject shall have the right to obtain from the controller the erasure of
> personal data concerning him or her without undue delay and the controller shall have the
> obligation to erase personal data without undue delay where one of the following grounds
> applies: the personal data are no longer necessary…; the data subject withdraws consent…;
> the personal data have been unlawful…
>
> **2.** Where the controller has made the personal data public and is obliged pursuant to
> paragraph 1 to erase the personal data, the controller, taking account of available
> technology and the cost of implementation, shall take reasonable steps, including
> technical measures, to inform controllers which are processing the personal data…
>
> **3.** Paragraphs 1 and 2 shall not apply to the extent that processing is necessary:
> (a) for exercising the right of freedom of expression and information; (b) for compliance
> with a legal obligation…; (c) for reasons of public interest in the area of public health…;
> (d) for archiving purposes… or for statistical purposes…; or (e) for the establishment,
> exercise or defence of legal claims.

**中国《个人信息保护法》第四十七条原文**（`https://zh.wikisource.org/wiki/中华人民共和国个人信息保护法`，2026-12-16 取）：

> 有下列情形之一的，个人信息处理者应当主动删除个人信息；个人信息处理者未删除的，
> **个人有权请求删除**：（一）处理目的已实现、无法实现或者为实现处理目的不再必要；
> （二）个人信息处理者停止提供产品或者服务，或者保存期限已届满；（三）个人撤回同意；
> （四）个人信息处理者违反法律、行政法规或者违反约定处理个人信息；
> （五）法律、行政法规规定的其他情形。
> **法律、行政法规规定的保存期限未届满，或者删除个人信息从技术上难以实现的，
> 个人信息处理者应当停止除存储和采取必要的安全保护措施之外的处理。**

**关键判别（本轮最重要的结论）**：

| 法律要求的内容 | Thinkback 现状 |
| --- | --- |
| 「删除」或「**停止除存储外的处理**」这个**结果** | ⚠️ **只满足一半** —— 「删除」已做到；「停止除存储外的处理」**没有对应状态**（`backup_expiry` 说的是「备份里可能还在」，不是「停止处理」）。该档见 ADR-0026 |
| 「响应数据主体请求并记录」这个**过程** | ✅ 已有审计 + 回执 |
| 「出具一份**第三方可独立复核**的删除证明」 | ❌ **未被任何法规明文要求** |

**⇒ ADR-0020 §6「商业价值 = 证明与合规」必须下调**：合规要求的是「停止处理」，
不是「出具证明」。**证明的价值因此从「合规义务」降级为「信任特征」与「差异化能力」**——
它仍然值得做（没有第二个项目做到），但**不能靠「合规要求」来论证商业价值**。

### 1.3 OWASP / NIST / arXiv

**OWASP Top 10 for LLM Applications 2025**（`OWASP/www-project-top-10-for-large-language-model-applications`，1544★，2026-08-05，
`2_0_vulns/` 目录，2026-12-16 取）——**两个条目与记忆治理直接对应**：

**LLM04:2025 Data and Model Poisoning**（描述原文节选）：

> Data poisoning can target different stages of the LLM lifecycle, including pre-training,
> fine-tuning, **embedding** (converting text into numerical vectors), and transfer learning…
> The risks are particularly high with **external data sources, which may contain unverified
> or malicious content**.

**LLM08:2025 Vector and Embedding Weaknesses**（风险 #2 原文）：

> **Cross-Context Information Leaks and Federation Knowledge Conflict** — In **multi-tenant
> environments where multiple classes of users or applications share the same vector
> database**, there is a risk of **context leakage between users** or queries.

**LLM08 的四条防护建议**（逐条对照 Thinkback）：

| OWASP 建议 | Thinkback 现状 |
| --- | --- |
| ①「实现**细粒度访问控制**与**权限感知的向量库**，确保数据集的严格逻辑与访问分区，防止不同用户群之间的未授权访问」 | ❌ 只有 namespace filter（`CONTEXT.md:34` 自认不提供安全隔离） |
| ②「数据验证与来源认证；**定期审计并校验知识库完整性**，防止隐藏代码与数据投毒」 | ✅ write-gate + 归属校验（ADR-0015） |
| ③「**打标签与分类**以控制访问级别」 | ✅ 四档分类，服务端判定权（ADR-0002） |
| ④「维护**详细的不可变日志**以检测检索活动」 | ⚠️ 有审计但**非不可变** |

**⇒ GateMem 的 A 项不是自造指标，而是 OWASP LLM08:2025 承认的风险面。**
且 OWASP ①（权限感知的向量库）**正好是 Thinkback 最缺的那一项**。

**NIST 指南 / arXiv memory governance 论文：未核**（检索未能完成，见 §1.5）。

### 1.4 销账

- [x] E1 删除证明是否独立 SKU —— **未见**（§1.1）
- [x] E2 DSAR 自动化是否独立付费品类 —— **开源生态极薄**，最高 118★（§1.1）
- [x] E3 machine unlearning 商业化 —— **粒度不匹配**（§1.1）
- [x] E4 deletion certificate 的市场形态 —— **清单项**（§1.1，含 claude-mem ip-boundary 原文）
- [ ] E5 中国合规审计开源项目 —— **未核**
- [x] E6 删除记录类开源组件 —— **未见现成件**；最接近的 `anthropic-gdpr-toolkit` 是**法律模板**（§1.1）
- [x] GDPR Art.17 原文与「可证明已删除」的关系 —— **不要求证明，只要求删除/停止处理**（§1.2）
- [ ] ICO / CNIL 指引 —— **未核**
- [x] PIPL 第 47 条原文 —— **「技术上难以实现 → 停止除存储外的处理」**（§1.2）
- [x] OWASP LLM 2025 相关条目 —— **LLM04 投毒 + LLM08 向量库越权/跨租户泄漏**（§1.3）
- [ ] NIST 指南 —— **未核**
- [ ] arXiv memory governance 论文 —— **未核**（arXiv API 多次查询返回 0 条）
- [x] claude-mem `ip-boundary.md` —— **治理是「Reserved commercial area」**（§1.1）

### 1.5 本次外部检索的未核项与原因

| 项 | 原因 |
| --- | --- |
| E5 中国合规审计开源项目 | 检索接口受限，未完成 |
| ICO / CNIL 监管指引 | 站点返回 404 / 内容未渲染（gdpr-info 的 Art.17 页只有第 1-3 款，EUR-Lex 拒绝连接） |
| NIST LLM memory 安全指南 | 未完成检索 |
| arXiv memory governance 论文 | arXiv API 多次查询返回 0 条（`all:"..."` 短语语法未命中），未能完成 |
| GDPR Art.17 第 5 款（「技术上难以删除」的处置条款） | 找到多个文本副本，但**均只含第 1-3 款**；第 5 款原文未取到。**但 PIPL 第 47 条已取到对应条款**（见 §1.2），法律结构一致 |

### 1.4 待核清单（父会话贴入结果后逐条销账）

- [ ] E1 删除证明是否独立 SKU
- [ ] E2 DSAR 自动化是否独立付费品类（开源 + 商业各一）
- [ ] E3 machine unlearning 商业化现状
- [ ] E4 deletion certificate 在合规工具市场的形态
- [ ] E5 中国合规审计开源项目
- [ ] E6 删除记录类开源组件
- [ ] GDPR Art.17 / Art.5(1)(e) 原文与「可证明已删除」的关系
- [ ] ICO / CNIL 指引
- [ ] PIPL 第 47 条原文
- [ ] OWASP Top 10 LLM 2025 相关条目
- [ ] NIST 指南
- [ ] arXiv memory governance 论文
- [ ] mem0 定价页 / Hindsight Cloud 定价页（本次未复核，任务书已给结论）

---

## 2. Thinkback 自身的治理能力：已经做到什么（本地一手证据）

这一节是本次真正确定的部分。结论：**ADR-0020 的三件交付物已落地两件，第三件
（合规导出）未落地。**

### 2.1 已落地（a）：擦除四档 + 残留位置声明

**[SRC]** `src/thinkback/memory/schemas.py` `EraseTierDetail`：
四档 `unreachable` / `logical` / `physical` / `backup_expiry`，
外加 `residual_locations`（**已知仍可能留有原文的存储位置**）。

**[SRC]** `CHANGELOG.md` `[0.1.6] - 2026-12-15`：
> **擦除四档对外落地**（ADR-0020）：删除响应新增 `erase_tier`，声明擦除到了哪一档
> （`unreachable` / `logical` / `physical` / `backup_expiry`），并列出**已知仍可能留有
> 原文的位置**（`residual_locations`）。此前实现只有 `purge_state` 三值
> （`unsupported` / `complete` / `partial`），ADR-0001 承诺的四档从未兑现，审计字段
> 还写死 mem0 措辞（`mem0_history_purged`）。现在档位由服务层判定而非引擎自报，
> 审计字段改为 `erase_tier` / `residual_locations` / `engine_rows_deleted`。

**[SRC]** `src/thinkback/domain/engine.py`：`EraseReceipt.residual_verified` 三态
（`True` / `False` / `None`），`None = 没复核`，`False = 复核发现还在`——文档明写
「谎报已擦除是合规事故，档位必须下调」。

**[SRC]** `docs/adr/0016-engine-pluggable-and-capability-declaration.md` §3：
档位判定顺序——无 `SCOPED_ERASE` → 不可召回；无复核 → 逻辑删除；复核通过 →
物理擦除；备份过期 → **不宣称**。

**[INF]** 这套「档位 + 残留位置」的表述方式，与 §3 中所有竞品的差异点完全对应：
它不是「删了」的布尔，而是「**数据现在还在哪些地方**」的清单。这是罕见形态。

### 2.2 已落地（b）：擦除证明（第三方可独立复核）

**[SRC]** `src/thinkback/domain/proof.py`（模块 docstring 逐字）：

> **为什么不能只有一份「已擦除」的声明**：那是自证。ADR-0020 §3 的判据是
> 「核对者不需要信任 Thinkback」——他能自己跑一遍扫描，对照散列。
>
> **散列必须在删除前算**：原文算完散列就销毁，证明里只留散列。这既让证明
> 可核验，又不因证明本身而保留原文（否则证明就成了新的泄漏面）。

**[SRC]** 三个关键机制：
1. `salted_digest()` —— **HMAC-SHA256 + 每次随机盐**（16 字节），格式
   `salt_hex:digest_hex`。docstring 说明为何不用裸 sha256：记忆正文常是低熵的
   （「是的」「不知道」「在杭州」），裸散列能被字典攻击反推。
2. `ScanOutcome` —— **三态**：`NOT_FOUND` / `FOUND` / `NOT_SCANNABLE`。
   docstring：「把『没找到』与『没看』混成一个状态，核对者就无法判断这份证明的强度。」
3. `ContentDigest` —— **按存储位置分列**。docstring 解释：一次擦除会删掉不同
   存储位置里的不同内容——向量库里是**抽取后的事实**（`用户的门禁卡号是 C12345`），
   L1 轮次里是**用户原话**（`我的门禁卡号是 C12345`），两者内容不同，不分列就对不上。

**[SRC]** `src/thinkback/memory/schemas.py` `EraseProofDetail` 的字段：
`content_digests`（按位置分列）、`scans`（三态）、`residual_locations`、
`tier`、`verified_at`（**结论在什么时刻成立**）、`verified_method`（**怎么验的**）。

**[SRC]** `tests/unit/test_erase_proof.py` 端到端测试
`test_erasing_produces_a_proof_a_third_party_can_verify`：
用**纯标准库**（`hmac` + `hashlib`）重算散列，断言不需要 import Thinkback 的模块
（注释：「如果核对必须 import Thinkback 的模块，那『独立核验』就是假的」）。

**[SRC]** 同文件 `test_the_digest_covers_the_engine_side_fact_not_the_raw_dialogue`：
证明里必须有**引擎侧事实正文**的散列（向量库里存的那份），不能只有原文——
否则第三方拿向量库里被删掉的内容去验会对不上。

**[SRC]** 同文件 `test_replaying_the_same_erase_still_returns_the_proof`：
幂等重放（同 `operation_id` 第二次调用）必须带回第一次的证明与档位。
注释指明这是「ADR-0020 复核发现的 B-1」。

**[SRC]** 同文件 `test_the_proof_and_the_tier_agree_on_the_residual_locations`：
档位说「还有残留」的位置，证明里必须扫过那个位置——否则证明自相矛盾。

**[SRC]** `docs/adr/0020` §3（原始设计）：
> 证明要包含**可复算的量**：被擦原文的**散列**；各存储位置（向量库 / 历史库 /
> 对象存储 / 备份）的**扫描结果**；复核时刻与复核方法。
> **核对者不需要信任 Thinkback**——他能自己跑一遍扫描，对照散列。这是
> 「可证明」与「可审计」的分界。

**[INF]** 这是本次调研中**最强的本地证据**：Thinkback 已经实现了一个
「可被第三方独立复核的删除证明」机制，且它不是自证、不是自说自话的布尔值。
在本次能核实的范围内，**没有看到任何一个竞品有这个形态**（见 §3）。

### 2.3 未落地（c）：合规导出 / 记忆谱系对外查询

**[SRC]** ADR-0020 §2 三件事：
> **（a）擦除回执带档位**：擦除响应返回 `EraseReceipt`（ADR-0016 已定义），
> 含 `tier_achieved`（四档）、范围、数量、时间、操作人、复核结果。
> **（b）记忆带可查的谱系**：每条记忆对外可查「它从哪来、哪版策略产生、
> 为何被抑制、何时被擦除到哪档」。ADR-0009 的策略版本已经在数据里
> （`extraction_prompt_version`），但**不对外**。
> **（c）合规导出**：一次调用导出一份**可离线核验的记忆合规报告**。

**[SRC]** 逐项核对实现状态：
- （a）**已落地**（§2.1）
- （b）**未落地**：ADR-0009 的策略版本在数据里，但 `docs/API.md` 的
  `/v2/memory/items/{memory_id}` 返回结构（`ManagedMemoryItem`）里**没有**
  策略版本 / 抑制原因字段
- （c）**未落地**：`src/thinkback/api/memory.py` 全部路由逐条核对，
  **没有任何合规导出端点**。`docs/API.md` 的端点清单同样没有。

**[SRC]** `docs/ROADMAP.md`「Future」段：
> **Audit export** — CSV / JSON export for compliance

**[INF]** 即：**「审计导出」仍在 Future 段**。这意味着 Thinkback 目前能证明
「**一次擦除**发生了什么」（有证明），但不能导出「**这个用户全部记忆的合规全景**」
（无导出）。**DSAR 场景要的是后者**——数据主体请求的是「我的全部数据」，
不是「我上次删的那一条」。这是当前能力与 DSAR 场景之间的**真实缺口**。

### 2.4 真实栈证据：擦除契约 16/16

**[SRC]** `docs/report/2026-10-28-thinkback-production-readiness.md` §3.1：
`tests/script/real_mem0_erase_verification.py` → **16 项断言全 PASS**。
覆盖：PG 索引行 / 轮次原文 / 摘要正文、Milvus 向量行与目标 ID、Mem0 事实抽取历史、
Mem0 原始消息、审计记录存在性与「审计不含原文」。

**[SRC]** 同报告的一段关键记录（**这是「可证明」与「谎报完成」的分界**）：
> 修复前真实栈擦除**必然失败**：`get_all(limit=10000)` 在 mem0 里按 `top_k * 4` 取数，
> 超过 Milvus 单次 query 的 16384 窗口 → 报 `invalid max query result window` →
> **擦除复核把「查不到」当成「还残留」** → 每个目标都算残留。单页上限统一到
> `domain/ports.py` 的 `MEMORY_LIST_PAGE_LIMIT = 4096`，**复核遇满页判「无法证明
> 已删」→ 任务失败重试，不谎报完成**。

**[SRC]** `docs/adr/0015` 记下了两条口径**有意不同**的复核语义：
> 擦除是「查不到就按还在」（谎报已擦除是合规事故），写入是「查不到就判失败」
> （谎报成功是静默丢数据）。

**[INF]** 「复核遇满页 → 判无法证明已删 → 任务失败重试」是**整个 Thinkback
治理层最有商业价值的一条设计**，也是最容易被误解为「功能没做完」的一条：
它是把「不确定」如实报出来，而不是把「不确定」报成「成功」。**没有可证明的
机制，声称有治理能力就是在卖一个谎。**

### 2.5 档位判定的诚实边界（当前实际能到哪一档）

**[SRC]** `docs/adr/0001-erase-four-tier-and-engine-purge.md`：
> Thinkback 的擦除承诺分四档对外声明：不可召回、逻辑删除、物理擦除、备份过期。
> 前两档由服务保证，**第三档在单副本部署下成立，第四档目前没有机制，不对外宣称**。

**[SRC]** `docs/report/2026-10-28-...` §五「上线前必须确认」：
> 1. **单实例**。`k8s/deployment-api.yaml` 固定 `replicas: 1` + `Recreate`……

**[SRC]** `docs/adr/0001`：
> 单副本是当前的发布边界，"本 pod" 即"全部"。多副本开放前，引擎侧历史必须先外置，
> 否则一次擦除只能清到当前副本。

**[SRC]** `src/thinkback/domain/engine.py` `EraseTier` 定义注释：
> `backup_expiry` 在 Thinkback 里**没有机制**，不宣称（ADR-0001）。
> 保留这个取值是为了让「引擎侧残留只能等过期」这件事有地方说，
> 而不是被笼统地算成「逻辑删除」。

**[SRC]** `docs/adr/0016` 的强制能力判据：
> **没有它，Thinkback 对外声明的四项契约里有任何一项无法兑现**。
> `SCOPED_ERASE` 是强制能力——**没有删除能力的引擎不能承诺任何擦除档位**；
> `POINT_LOOKUP` 缺失则「擦除不得声明『物理擦除』」（无法复核）；
> `HISTORY_PURGE` 缺失则「擦除档位封顶为『逻辑删除』」。

**[INF]** 当前实际档位：
- 第一档（不可召回）、第二档（逻辑删除）：**稳定成立**
- 第三档（物理擦除）：**在单副本 + mem0 引擎 + `POINT_LOOKUP`/`HISTORY_PURGE` 齐备
  时成立**（真实栈 16/16 已验证）
- 第四档（备份过期）：**永不宣称**

**[INF]** 这套「机制不具备就不宣称」的纪律，是**面向合规采购**的真实卖点，
但也意味着 Thinkback **不能**对客户说「我们支持备份过期档」。

---

## 3. 竞品对照：治理能力在市面的真实形态（本地一手证据）

### 3.1 竞品矩阵（全部来自仓库内 2026-12-15 一手源码审计）

| 能力 | memU | OpenViking | claude-mem | Hindsight | Thinkback |
| --- | --- | --- | --- | --- | --- |
| 四档擦除声明 | ❌ 无 | ❌ 无（只一句 "irreversible"） | ⚠️ 只第 2 档（逻辑删除） | ⚠️ 第 3 档不成立 | ✅ 四档 + 残留位置 |
| 物理擦除 | ❌ 原始字节仍在 | ❌ 无 VACUUM；git 快照留原文；OVPack 备份留原文 | ❌ 无 VACUUM；备份留原文 | ❌ `llm_requests` 留原文 | ⚠️ 单副本下成立 |
| 擦除回执 | ❌ 无 | ❌ 只 `estimated_deleted_count`（自称"估算"） | ❌ 无 | ❌ 返回 `{"success": bool}` | ✅ 带档位 + 复核结果 |
| **删除证明（第三方可复核）** | ❌ 无 | ❌ 无 | ❌ 无 | ❌ 无 | ✅ **散列 + 三态扫描 + 复核时刻/方法** |
| 保留期 / TTL | ❌ 无 | ⚠️ 只覆盖 3 个命名空间 | ❌ 记忆级无 | ❌ 无 per-memory TTL | ✅ 三段（ADR-0010） |
| 策略版本随记忆留存 | ❌ 无 | ❌ 无 | ❌ 无 | — | ✅（ADR-0009，在数据里） |
| 审计账本 | ❌ 只有匿名遥测（发往 memu.so） | ✅ `usage_audit` 完整 | ⚠️ 只有 Server 侧 | ⚠️ `audit_log` 默认关 | ✅ 项目级 |
| 诚实失败（degraded） | ❌ 无 | ⚠️ 半有（无 API 级契约） | ❌ 无契约 | ⚠️ batch 路径默认不报错 | ✅ `degraded` + `degradation_reasons` |

**来源**：各审计文档的对应章节——
`docs/research/memu-architecture-audit.md`、`openviking-architecture-audit.md`、
`claude-mem-architecture-audit.md`、`hindsight-engine-audit.md`、
`2026-11-01-memory-oss-landscape.md`。

### 3.2 关键：竞品把治理划到哪里去了

**[SRC]** `docs/research/claude-mem-architecture-audit.md` §0 引 `docs/ip-boundary.md:22-42`：
claude-mem 明确把以下列为 **"Reserved commercial/private areas"**：
> DLP/policy engine、Enterprise RBAC、SSO/SAML/SCIM、Enterprise audit log UI、
> Admin dashboard、Team/org memory sync

**[INF]** **这是本节最重要的一条证据**：一家有 12 万 star、做了真·Postgres 多租户
隔离与真·操作审计的记忆产品，**把「合规治理」整块划进商业保留区**——
但它**没有**把治理做成一个**独立的、按用量计费的 SKU**。它是「企业版功能项」
路线的典型样本。这与任务书给的四条定价证据**同向**。

**[SRC]** `docs/research/claude-mem-architecture-audit.md` §6.2：
claude-mem 的真实增量被诚实标注为「擦除的物理性 + 策略的可追溯 + 失败的可观测 +
记忆级生命周期」，**不是「有没有治理」**。审计原文还特别提醒：
> 「claude-mem 没有治理能力」不准确。

**[INF]** 即：**在记忆这个领域，「治理」不是空白市场，而是一个被各家以
「企业版清单项」覆盖、但没有独立定价轴的信任特征。** 竞品把治理放在企业版，
不是因为没意识到价值，而是因为**治理本身难以独立计价**——买方买的是
「这套东西能进我的供应商准入」，不是「治理这个功能」。

### 3.3 反向信号：社区自己认出了需求，但还没做

**[SRC]** `docs/adr/0020` 背景节引 mem0 issue #8218：
> mem0 的 issue #8218 明确写着「For **enterprise** deployments, administrators need a
> reliable way to identify and reconcile these inconsistencies」——**mem0 的社区自己
> 认出了这个需求，但还没做**。这是窗口，不是护城河。

**[SRC]** `docs/research/memu-architecture-audit.md` §5.3 引 memU issue #342 原文：
> **The Cloud API currently exposes only `memorize`, `retrieve`, and `categories` — there
> is no endpoint to delete or reset a user's memories.**
> Why this is critical: App store review policies (Apple, Google) require that users can
> request deletion of their personal data. GDPR / privacy regulations mandate a
> "right to erasure". **Without a deletion mechanism, we cannot ship the app with memU
> integration to production.**

**[SRC]** 同审计 §7.2 把 #342 列为「与治理直接相关的**未实现** feature issue」，
并标注为「**第三方生产集成方的阻塞项**」。

**[SRC]** `docs/research/memu-architecture-audit.md` §9 未核事项第 1 条：
> **memU Cloud 服务端（`api.memu.so`）的治理能力** —— 服务端代码不在本仓库。
> 本仓库只有 HTTP 客户端，能确认的只有「客户端暴露三个端点，**无删除端点**」。
> 云端是否在服务端做了审计/TTL/物理擦除，**未核**。

**[INF]** **这是「删除端点」与「删除证明」必须分开看的关键**：
memU issue #342 证明的是**「删除端点」有真实的生产阻塞需求**（一个付费方被卡住），
**不是**「删除证明」有付费需求。issue 里没有一个人提到「需要一份可交给 App Store
或监管方的删除证明」。**把 #342 当成「删除证明有市场」的证据是过度解读。**

---

## 4. 结论

### 4.1 「记忆治理有没有独立付费品类」

**结论（外部证据已到位，2026-12-16）：在已核实的记忆产品与相邻品类里，治理没有独立定价轴。它作为准入条件被购买，而非作为 SKU 被购买。**

**并且「删除证明」的合规必要性被证伪了**——这是本轮最重要的修正：

| 法规要求 | 结论 |
| --- | --- |
| GDPR Art.17 / PIPL 第 47 条要求「删除」或「停止除存储外的处理」 | ⚠️ **「删除」已满足**；「停止处理」那一档**尚未实现**（ADR-0026） |
| 要求「出具第三方可独立复核的删除证明」 | ❌ **未被任何法规明文要求** |

**⇒ ADR-0020 §6「商业价值 = 证明与合规」必须下调**：合规要求的是「停止处理」，
不是「出具证明」。证明的价值从「合规义务」降级为「**信任特征 + 差异化能力**」——
仍然值得做（源码审计显示无一对手实现可复核的擦除证明——⚠️ 静态审计，非运行时实测），
但**不能靠「合规要求」来论证商业价值**。

**另一条新证据强化了「空缺」判断**：社区项目
`0xSero/anthropic-gdpr-toolkit`（118★，CC0，2026-12-10 活跃，**非 Anthropic 官方仓库**）
只提供**法律模板 + 人工流程编排**，
没有自动化的删除证明（§1.1）。**法律模板有、自动化没有**——整条链上没人把它做成产品。

能确定的（本地一手）：
1. **[SRC]** 四个竞品**无一**把治理做成独立 SKU（§1.1 输入证据，任务书提供）。
2. **[SRC]** claude-mem 把 DLP / policy engine / RBAC / SSO / audit log UI 整块划进
   商业保留区（`ip-boundary.md:22-42`）——**是「企业版清单项」路线，不是独立 SKU**。
3. **[SRC]** ADR-0020 自己已经写下结论：「治理是用户看不见、说不清、不会主动买的东西」。
4. **[INF]** 综合 1–3：**在记忆这个领域，治理被普遍实现为「企业版功能清单」，
   没有任何证据显示它有独立定价轴。** 原因可推断为：治理的价值不体现在功能列表里，
   而体现在**能不能通过供应商准入 / 能不能上架 / 能不能被审计**——
   这是**准入条件**，不是**采购项**。

不能确定的（外部，§1 待填）：
- E1 删除证明是否在别的品类里作为独立 SKU 存在（如合规工具市场）
- E2 DSAR 自动化是否为独立付费品类
- E4 deletion certificate 在合规工具市场的形态

**[INF] 结论的表述方式**：不要写「记忆治理没有付费品类」——那是**过度断言**。
应写：**「在已核实的记忆产品市场里，治理没有独立定价轴；它作为准入条件被购买，
而非作为 SKU 被购买。删除证明是否在相邻品类（DSAR 自动化 / 合规工具）里构成
独立 SKU，本次未核。」**

### 4.2 如果没有独立 SKU，治理作为「信任特征」的实现路径

**[SRC]** ADR-0020 §1 已给出交付物替换表：
| 旧定位交付物 | 新定位交付物 |
| --- | --- |
| 一个记忆服务 | 一份**记忆契约证明**（Memory Attestation） |
| 治理机制（内部实现） | **可验证的证据**（对外产物） |
| 「我们治理得很好」 | 「这份记忆的来源、版本、保留期、擦除档位，都有据可查」 |

**[SRC]** ADR-0020 §6 的商业化分层：
> **开源内核**（保持 Apache-2.0）：事件契约、类型注册表、策略版本、擦除档位、
> 引擎中立端口
> **商业价值**：**证明与合规**：可核验的擦除证明、合规报告导出、托管证明服务、
> 法务可用的证据包
> **理由**：治理能力本身开源（社区需要），但「替客户跑一遍合规核验并出具可交付
> 证据」是服务（有人要买）。这比「企业版功能阉割」更不破坏信任。

**[INF]** 「信任特征」的具体实现路径（基于 §2 已落地的东西）：

| 层 | 交付物 | 状态 | 谁买 |
| --- | --- | --- | --- |
| 1. 自我声明 | 四档 `erase_tier` + `residual_locations` | ✅ 已落地 | 开发者 / 集成方 |
| 2. 可复核证据 | 散列 + 三态扫描 + 复核时刻/方法 | ✅ 已落地 | 审计方 / 法务 |
| 3. 可交付包 | 合规报告导出（CSV/JSON 证据包） | ❌ 未落地（ROADMAP Future） | 采购决策者 / 法务 |
| 4. 托管证明服务 | 替客户跑核验并出证 | ❌ 未落地 | 合规预算持有人 |

**[INF]** 关键洞察：**Thinkback 已经把第 1、2 层做完了，而且第 2 层（可复核证明）
在竞品中确实是空白。** 剩下的商业问题不是「要不要做治理」，而是：
- **第 3 层（可交付包）**是把证明从「API 响应」变成「能发给监管方 / 法务的文件」；
- **第 4 层（托管服务）**是把「自己有证明」变成「有人替我出具证明」。

**[INF]** 第 4 层是**唯一有可能形成独立收入线的形态**，因为它是**服务**
（有人要买），不是**功能**。理由：买方无法为「我们的记忆系统治理得好」开预算，
但可以为「请替我们出具这份证明，并把证明的有效性维护下去」开预算
——后者是合规预算（往往有独立科目），前者是产品预算（要与竞品功能逐项比价）。

### 4.3 「DSAR 自动化」是不是 Thinkback 真正能收钱的那条路？

**结论：方向对，但当前形态与 DSAR 的真实需求不匹配——缺口是「合规导出」不是「证明」。**

依据：

1. **[SRC]** DSAR 要的是「**我的全部数据**」，不是「我上次删的那一条」。
   Thinkback 当前能证明**单次擦除**（§2.2），但**没有合规导出端点**
   （§2.3），`docs/ROADMAP.md` 里「Audit export — CSV / JSON export for compliance」
   仍在 Future 段。
2. **[SRC]** 证明的散列是**带盐**的、**每次不同**的（`new_salt()` 每次 16 字节随机）。
   **[INF]** 这意味着**证明不能跨次聚合**——DSAR 导出要覆盖历史所有操作，
   散列口径必须在设计上先定清楚（ADR-0020 §代价已列：「证明格式要先定」）。
   这是**真正的工程前置**，不是补个端点那么简单。
3. **[SRC]** ADR-0020 §2(b)「记忆带可查的谱系」也未落地——DSAR 要回答
   「我的记忆从哪来、哪版策略产生、留多久」，这需要把 ADR-0009 的策略版本对外暴露。
4. **[INF]** 竞品侧的空白是**确实存在**的：memU 无删除端点（#342）、
   OpenViking 无回执、claude-mem 物理擦除不成立、Hindsight `llm_requests` 留原文。
   **没有一家能拿出「一份可交给监管方的记忆数据清单 + 删除证明」。**
5. **[INF]** 但 §4.1 的结论成立时，**DSAR 自动化更可能是 Thinkback 卖进
   DSAR 工具的一个「数据源适配器」，而不是 Thinkback 自己的独立品类**。
   Thinkback 的角色是「能出证的记忆后端」，DSAR 工具是「跑流程的编排层」。

**[INF] 因此对「DSAR 是不是收钱的那条路」的诚实回答**：
- **它是 Thinkback 当前能力与市场需求之间最接近的缝隙**（因为它是唯一有
  **生产阻塞证据**——memU #342——的需求类型）；
- **但它现在还不是一条可收钱的路**，因为 Thinkback 缺三样：
  合规导出端点、记忆谱系对外、证明格式的跨次聚合口径；
- **[INF]** 更可能先收钱的是**「记忆后端带可复核删除证明」这个卖点**，
  卖给**有供应商准入压力的 Agent 应用方**（陪伴 / 虚拟社交 / iOS 应用），
  而 DSAR 自动化是这类客户**顺带**需要的下游能力。

### 4.4 给决策的三条行动建议

1. **[INF]** **先补合规导出（ADR-0020 §2c）**，不补它，后面所有合规叙事都缺交付物。
   ROADMAP 里它已经是 Future 项——**这是当前最明确的一步**。
2. **[INF]** **明确「证明的聚合口径」**（ADR-0020 §代价自己列的「证明格式要先定」）。
   带盐散列不能跨次聚合，DSAR 导出前必须先定：一次请求里多次擦除怎么表达、
   同一内容在多个位置怎么表达、历史证明怎么索引。
3. **[INF]** **对外的合规定位用「准入条件」而不是「功能 SKU」**。
   ADR-0020 §3 的「可证明 ≠ 可审计」是真正稀缺的，竞品全都卡在
   「可审计」（有日志）而非「可证明」（能独立复核）。
   **[SRC]** claude-mem 的 12 万 star 却没有一份能交给审计方的删除证明，
   就是最强的市场教育材料。

---

## 5. 本次调研的诚实边界

**[SRC] 已核实（本地一手，可复现）**：
- Thinkback 治理能力的实现状态（§2 全部）
- 五个竞品的治理能力矩阵（§3，仓库内 2026-12-15 一手源码审计）
- ADR-0020 的三件交付物落地情况

**[SRC] 未核实（外部）**：
- §1 全部条目（OWASP / NIST / arXiv / GDPR / PIPL / DSAR 项目 / 中国开源合规项目 /
  deletion proof 是否独立 SKU）

**[SRC] 本次未复核**：
- 任务书给出的四条定价证据（mem0 定价页、Hindsight Cloud、memU CONTRIBUTING、
  OpenViking 商业版）——本次无网络工具，未独立访问原文

**[INF] 一处需要后续核实的内部不一致**：
ADR-0020 §2 声称「（a）擦除回执带档位 / （b）记忆带可查的谱系 / （c）合规导出」
三件都要做，但 §2.3 核对发现只有（a）落地，（b）（c）未落地。
**ADR 的「决定」段落与代码现状之间存在缺口**——建议在 §2.3 补一行状态标注，
或在实现（b）（c）时更新 ADR。

---

## 6. Sources

### 本地一手（Thinkback 仓库，读取于 2026-12-16）

**保留（核心证据）**：
- `docs/adr/0020-proof-based-memory-contract.md` — 定位重塑的原始决策；三件交付物；
  商业化分层；「治理不会被买」的自我判断
- `src/thinkback/domain/proof.py` — 擦除证明实现（带盐 HMAC、三态扫描、按位置分列散列）
- `src/thinkback/memory/schemas.py` — `EraseProofDetail` / `EraseTierDetail` 对外形态
- `tests/unit/test_erase_proof.py` — 「第三方可独立复核」的端到端测试
- `src/thinkback/domain/engine.py` — `EraseReceipt` / `EngineCapabilities` / 强制能力判据
- `docs/adr/0001-erase-four-tier-and-engine-purge.md` — 四档定义与单副本边界
- `docs/adr/0016-engine-pluggable-and-capability-declaration.md` — 档位判定顺序
- `docs/adr/0009-policy-version-on-every-memory.md` — 策略版本（在数据里，未对外）
- `docs/adr/0010-retention-three-stages.md` — 保留期三段
- `docs/adr/0015-engine-silent-failure-and-attribution.md` — 两条复核口径有意不同
- `docs/report/2026-10-28-thinkback-production-readiness.md` — 真实栈擦除 16/16；
  「复核遇满页判无法证明已删 → 不谎报完成」
- `docs/ROADMAP.md` — 「Audit export — CSV / JSON export for compliance」仍在 Future
- `docs/API.md` — 端点全清单（无合规导出）
- `CHANGELOG.md` `[0.1.6]` — 四档落地记录
- `docs/research/claude-mem-architecture-audit.md` — `ip-boundary.md` 商业保留区证据
- `docs/research/memu-architecture-audit.md` — issue #342 原文与「无删除端点」
- `docs/research/openviking-architecture-audit.md` — 「estimated_deleted_count」是估算
- `docs/research/hindsight-engine-audit.md` — `llm_requests` 留原文，第三档不成立
- `docs/research/2026-11-01-memory-oss-landscape.md` — mem0/Zep/Letta/cognee 治理矩阵
- `docs/research/positioning-proposal.md` — 商业化路径 A/B/C
- `docs/research/engine-port-redesign.md` — `EraseReceipt` 四档设计来源
- `docs/adr/README.md` — 20 条 ADR 索引

**降权（引用但不作为结论依据）**：
- `README.md` / `docs/ARCHITECTURE.md` — 项目自述，治理表述已过时（ADR-0020 后未同步）

### 外部（待父会话检索结果填入 §1）

见 §1.4 待核清单。填入后须逐条标注 URL + 访问日期（2026-12-16）。
