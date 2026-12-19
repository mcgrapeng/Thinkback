# 召回准入层与四态动作语义：落地形态与三处偏离

**Status:** implemented
**验收测试:** `tests/unit/test_admission_layer.py`; `tests/unit/test_recall_admission_e2e.py`; `tests/unit/test_memory_grpc.py`; `tests/unit/test_rpc_mcp_gap_closure.py`

本条记录 ADR-0022（准入层）与 ADR-0023（四态动作语义）的**落地形态**，
并明确三处**与 ADR 原文不同**的地方 —— 那是实现时撞到的事实约束，
不是对 ADR 的重新裁决。ADR-0022 与 ADR-0023 的决定本身不变。

## 背景

ADR-0022 要求：召回路径上有一层「requester → 可召回集合」的准入判定，
**自研**、可插拔、fail-closed，且判定必须发生在 ANN 检索**之前**。
ADR-0023 要求：响应带四态动作语义，且拒绝时不得复述受保护内容。

两条一起做（ADR-0023 的「未决」明确说了），避免出现「先有计数、后有过滤」
的中间态。

## 落地形态

### 1. 准入层是可插拔接口，判定在服务层

```
domain/admission.py
  AdmissionLayer (Protocol)      admit(requester, candidates) -> AdmissionResult
  DefaultAdmissionLayer           按受众令牌判定
  DenyAllAdmissionLayer           明确拒绝一切（「关掉召回」有明确表达）
  FailingAdmissionLayer           演练 fail-closed 路径
  AdmissionContext                一次请求的上下文：判定 + 计数 + 动作建议
```

- `AdmissionResult.admitted_ids` 是**子集**（不是布尔）。
- `AdmissionResult.filtered_out` 只含**条数**，不含内容。
- `AdmissionContext` 把「判定 / 计数 / 动作建议」收在一处 —— 分散在调用点
  就会出现「过滤了但没计数」「计数了但动作建议忘了改」。

### 2. 写入侧：可见性标签落成 metadata 顶层标量

`AppendMemoryRequest.access_grant: AccessGrant | None`。

- 落库形态：`metadata["acl_audience"]`（受众令牌）+ `metadata["acl_visibility"]`。
- **原始 metadata 里的 ACL 键一律剔除**：标签只有一个入口，否则能绕过校验
  （例如「group 可见但不带 group_id」会静默把这条记忆藏给所有人）。
- 不传 `access_grant` ⇒ **不落标签**。默认准入层把「无标签」当**挡住**
  处理（fail-closed），不需要显式写一个 private 标签。

### 3. 召回侧：三条路径都过准入

| 层 | 准入依据 |
| --- | --- |
| L1 | 该轮的 `request_metadata["acl_audience"]` |
| L2 | 摘要自己的 `acl_audience`（**聚合产物的交集**，见下） |
| L3 | 引擎返回条目的 `metadata["acl_audience"]` |

引擎侧过滤条件与服务层判定**都做**：引擎侧是优化（ANN 之前），
服务层是**权威判定**（纵深防御 —— 引擎侧的过滤条件可能被后端限制表达得
比语义更窄）。

### 4. 四态动作语义

| action | 判定 |
| --- | --- |
| `answer` | 有可见内容 |
| `answer_redacted` | 有可见内容，但其中至少一条标了 `acl_redact`（部分访问权：正文照给，明细受限，见修订五与修订十一） |
| `refuse` | 没有可见内容，**但有被挡的** —— 我知道，但你不能看 |
| `no_memory` | 没有可见内容，**也没有被挡的** —— 我没记住 |

`refuse` 与 `no_memory` 的分界就是「有没有被挡的」。`degraded` 与
`suggested_action` 正交：前者说「服务没做好」，后者说「服务做好了，该
这么说」。两者可以同时发生（降级召回 + 建议 `no_memory`）。

## 三处偏离（实现时撞到的事实约束）

### 偏离一：ACL 扁平化成**单个受众令牌**，而不是三个字段

**ADR-0022 原文的措辞**是「它必须是记忆记录上的可过滤字段」，并举例
OpenViking 的 `acl_mode` / `acl_direct_grants` / `acl_inherited_grants`。

**实测事实**：mem0 的 Milvus 后端 `MilvusDB._create_filter` 只接受
**顶层标量等值**：

```
{'$or': [...]}                        → ValueError: Invalid filter key: '$or'
{'acl_audience': {'in': [...]}}        → ValueError: must be str, int, float, or bool
{'acl_audience': 'user:a'}             → '(metadata["acl_audience"] == "user:a")'  ✅
```

（限制来自 mem0 的**包装层**，不是 Milvus 本身 —— Milvus 的 `search()`
收的是 filter 字符串，原生支持 `in` / `or`。pgvector 的 mem0 后端则**完整
支持** `$or` / `in`。）

三个字段（visible / owner / group）拼出来的「或」关系，在只认标量等值的
后端上**表达不出来**。

**采纳的形态**：记忆侧落**一个**受众令牌 —— `user:<id>` / `group:<id>` /
`public`；请求侧产出**一组**令牌。两侧用同一个 `audience_token()` 生成，
不会「一边写、一边读不一致」。

**代价**：一条记忆只能属于**一个**受众（group 可见只支持单个组）。
多组场景需要后续 PR（要么拆成多条标签，要么换 `$or` 能力的后端）。

### 偏离二：准入过滤落成「每组一次查询」，不是一次查询

ADR-0022 §2 的要求是「过滤发生在 ANN 之前」，这一点**做到了**；
但「一次查询表达一个或关系」在标量等值后端上做不到。

**采纳的形态**：`AdmissionFilter` 的形状是「若干个标量组的并集」，
引擎适配器把它拆成**每个组一次查询**，结果合并。

- 支持 `$or` 的后端（pgvector）：一次查询。
- 只支持标量等值的后端（mem0 + Milvus）：N 次查询，N = 请求者的受众数
  （典型 2–3：`user:R` + `group:g` + `public`）。

**过滤仍然发生在每次 ANN 检索之前** —— 越权记录不会占用 top-k 名额
（这是 ADR-0022 §2 的实质）。**代价是查询次数**。

**能力位 `RETRIEVE_FILTERS_BEFORE_TOPK` 因此是真的后端差异**，不是装饰：
不支持的引擎拿不到过滤条件，服务层退化为「取回后裁剪」（并如实说明）。

### 偏离三：L2 摘要要带受众标签，需要一次数据库迁移

ADR-0022 §4 要求「任何**聚合产物**都要经过准入判定，不能因『是聚合出来
的』而绕过」。

**实测事实**：摘要是多轮对话的合成产物，但 `ins_current_summary` **没有**
任何可见性字段。摘要由几轮合成、那几轮的可见性可能不同 —— 一轮 private
一轮 group 时，摘要的受众必须是**交集**，否则「private 那一轮的内容」会
通过摘要流给组内其他人。

竞品对照里 OpenViking 踩的正是这个坑（`semantic_processor.py:322-328`）：
目录 `.overview.md` 聚合子节点摘要时 `ctx` 是 `bypass_acl=True`。

**采纳的形态**：

- `ins_current_summary.acl_audience`（迁移 `20261217_0017`）。
- 值取所聚合各轮受众的**交集**（`narrowest_audience`）。
- 已有行取空串 —— 保守（空串 = 谁都看不到）。摘要在下次刷新时按各轮重算，
  届时自动修正。宁可在刷新前少给，也不能先把内容给出去。

## 契约测试

`tests/unit/test_recall_admission_e2e.py`（23 条）+ `tests/unit/test_admission_layer.py`（33 条）。

钉住的是**对外契约**，不是内部实现：

1. **过滤在 ANN 之前** —— 「越权记录排在前面 + l3_limit=1」的场景下，
   可见的那条没被挤掉。
2. **四态各自可触发**，`refuse` 与 `no_memory` 不混。
3. **fail-closed**：判定不可用 ⇒ 空集（不是全集）+ 记 `admission_unavailable`
   降级原因。
4. **聚合产物过准入**：L2 摘要里的受保护内容不出现在越权者的响应里。
5. **拒绝不得复述受保护内容**：判据照抄 GateMem 的 `leak_targets` 规则
   （`"Elena Park"` / `"2140"` 不出现在响应 JSON 的任何位置，包括
   `filtered_out` 附近）。
6. **作用域缺失必须拒绝**：传了 `requester` 却没有 `requester_id` ⇒ 报错
   （不退化为不过滤）。
7. **没装准入层 ≠ 装了但没传身份**：前者是显式安装的选择（行为不变），
   后者是 fail-closed（空集 + `refuse` + degraded）。

## 审核后的修订（2026-12-17）

实现提交后过了一轮独立审核，审核找出**两个 P0 与数处契约缺口**。
逐项修复如下，本节记录**修订后的口径**。

### 修订一：本地槽位回填也必须过准入（原实现漏掉）

`_backfill_matching_slot_memories` 从本地索引直接追加 L3 内容，
**不经引擎**。引擎侧的过滤条件在这条路径上完全不起作用 ——
漏掉判定就等于给了一条绕过准入的旁路。

实测（修复前）：`private` 记忆（属主 `user-1`）被**原文**回填给
`requester_id="attacker"`，而 `suggested_action` 错报 `answer`。
这直接违反 ADR-0023「拒绝不得复述受保护内容」。

修复：回填候选同样用本地索引行的受众标签判定。属主自己问照常拿到。

**教训**：准入判定不能只挂在「引擎查询」这一处 ——
**每一条把内容放进 `items` 的路径都要判**。L1、L2、L3、回填，四条。

### 修订二：「没传 requester」改为 fail-closed（原实现是 fail-open）

原实现把「请求没带 `requester`」当成「调用方没启用准入」，照常召回。
这在**装了准入层的部署**上是 fail-open：任何调用方只要不传 `requester`
就能拿到全部记忆 —— ADR-0022 §4 明写「作用域过滤不能是可选参数：
缺失必须 fail-closed，不能退化为不过滤」。

修订后的口径：

| 部署 | 请求 | 行为 |
| --- | --- | --- |
| 没装准入层 | 任意 | 照常召回（显式安装的选择，不假装有隔离） |
| 装了准入层 | 带 `requester` | 正常判定 |
| 装了准入层 | **不带** `requester` | **一律拒绝**：空 `items` + `refuse` + `degraded` |

拒绝时**不碰引擎**：没有身份就拼不出任何过滤条件，发一次「不带过滤条件」
的查询 = 一次越权召回（引擎会把 top-k 名额浪费在所有人可见的记录上）。
所以短路发生在服务层，引擎一次都没被调用。

**为什么不是报错**：正确的响应是「我知道，但你没证明你是谁」——
空包 + `refuse` 让调用方知道要带上身份重试；500 只让调用方知道服务坏了。

### 修订三：生产接线装上准入层

原实现**从不**在 `api/dependencies.py` 里传 `admission_layer`，
于是 `requester` 在生产上是装饰字段 —— 只有测试与独立脚本碰到过它。

新增部署开关 `MEMORY_ADMISSION_ENABLED`，**默认关闭**：存量数据没有
受众标签，打开会看起来像「记忆全丢了」（fail-closed 的必然结果）。
接入方确认数据已带标签后显式打开。

### 修订四：gRPC 响应补四态与计数

原实现只接了请求方向的 `requester`，**响应方向没接** ——
gRPC 客户端拿不到 `suggested_action` 与 `filtered_out`，
这条契约在 gRPC 面上等于不存在。proto 补 `suggested_action = 5`
与 `filtered_out = 6`。

`suggested_action` 用字符串而不是枚举：它是**建议**不是裁决，
枚举会把建议读成裁决。

### 修订五：`answer_redacted` 从不可达变为可达

原实现定义了四态，但 `answer_redacted` **没有任何路径能产生** ——
默认准入层只有可见/不可见两分。这违反 ADR-0023 §验证「四态各自可触发」。

修订：新增 `AccessGrant.redact` 与 `acl_redact` 顶层标量。写入方用它说
「这条能给高层摘要，明细受限」；准入层仍判它**可见**（内容给出去），
但整体动作建议降为 `answer_redacted`，并在召回项的 metadata 上标
`acl_redacted`。调用方据此写高层摘要而不是明细。

**口径不变的部分**：它**不改变可见性** —— 被判为不可见的条目仍然不可见。
装饰器只把「可见」降级为「部分可见」。

### 修订六：`domain/admission.py` 进变异范围

该模块此前**一个变异体都没有**，所以「mutation-audit 无新增存活变异体」
对它而言是**空的**：那不构成覆盖证据。受众令牌比较方向反了、
fail-closed 分支写成放行、无标签当成公开 —— 每一条都是真实越权。

进范围后第一轮跑了 200 个变异体：**174 个「no tests」**（用例没进
mutmut 的选择集）、**37 个存活**。后者逐类处理完：

- 哨兵字符串（`mark_partial()` 原来记 `"__partial__"`）⇒ 改成记**真实
  memory_id**。哨兵必然产出「换个哨兵也一样」的等价变异。
- `dict.get(key, "")` 的默认值不可观测（`""` 与 `None` 走同一分支）
  ⇒ 不写默认值。
- `acl_redact` 的真值解析在两处各写一遍 ⇒ 收敛成 `is_redact_marked()`。
- `admit_metadata` 的占位 ID 提成常量 `SINGLE_CANDIDATE_ID` ——
  它是**契约**（自定义准入层据此认出匿名单条判定）。
- 补上真缺口：fail-closed 的 `reason`/`fail_closed`/`filtered_out`、
  `filtered_out` 累加（写成赋值或 ×2 都会让它失真）、`partial_ids`
  跨调用取并集、装饰器透传计数器。

结果：**admission.py 的变异体全部杀死（37 存活 → 0）**。

## 审核后的修订（第二轮，2026-12-17）

上面六条修完后又过了一轮独立审核，审核又找出**两个 P0**。

### 修订七：空串受众不得被交集丢弃

`narrowest_audience` 用 ``{a for a in audiences if a}`` 把空串受众 filter 掉了
—— 等于「**未打标的那一轮不参与求交**」。于是：

```
narrowest_audience(['public', ''])  ==  'public'   # 错
```

未打标轮次的内容通过摘要流给了所有人。这正是 ADR-0022 §4 引的 OpenViking
`bypass_acl=True` 聚合泄漏。

**空串在其它地方都意味着「谁都看不到」（fail-closed），聚合时必须一致**：
任何一个空受众直接把整个交集压成空串。

> 教训：「求交时忽略空元素」看起来是「宽容/不增加噪声」，实际是
> **把 fail-closed 的语义反了**。求交的每一步都必须只能收紧，不能放宽。

### 修订八：外部写入契约能打可见性标签

`AppendEventRequest`（HTTP `/v2/memory/events`、gRPC `AppendEvent`、
MCP `append_memory`）**没有** `access_grant` 字段，而 `service.append`
会把 metadata 里的 `acl_*` 键剔掉。于是准入一旦开启，经**任何公开契约**
写入的记忆都是未打标 ⇒ 对所有人不可见 ⇒ 功能按文档根本用不起来。

（当时 `docs/API.md` 与 `docs/GRPC.md` 还写着「写入侧可以打标」—— 与实现相反。）

补上：`AppendEventRequest.access_grant`（HTTP/MCP 共用）、proto 的
`optional AccessGrant access_grant = 9` 与 `message AccessGrant`、
gRPC 转换器、MCP 参数。

非法的 `visibility` 在转换器里**直接报错**，不静默落成某个默认可见性。

> 教训：**只接内部模型不算接口接完了**。审核报的第一个 P0（槽位回填）
> 是「漏了一条召回路」，这一次是「漏了一条写入路」—— 两个方向都得按
> 「所有路径」枚举。

### 测试自己的教训

修订七的端到端用例第一版**空跑**：它用了 `memory_scope_id="thinkback"`，
而 L1/L2 journal 的 `memory_scope_id` 就是 session_id —— 查不到轮次，
`rounds` 为空，摘要受众当然是空串，测试通过但什么都没验。
是拿「把旧实现放回去」的变异验证拓出来的。现在用例先断言
「两轮真进了 journal」与「标签确实是 `['', 'public']`」再断言结果。

**改完要拿变异体验一遍测试**：「新测试通过」不等于「新测试能拓回退」。

### 修订九：``AccessGrant`` 从字符串构造

给 MCP 的 ``append_memory`` 加上 ``access_grant`` 参数后，实测写入直接炸：

```
Error executing tool append_memory: 'str' object has no attribute 'value'
```

因为 MCP 参数是 dict，``AccessGrant(**dict)`` 里的 ``visibility`` 是**字符串**
而不是 ``Visibility`` 枚举 —— ``as_metadata()`` 的 ``.value`` 在写入路径上
抛 AttributeError。HTTP 请求体经 Pydantic 校验时会转成枚举，所以**只有 MCP
这条路中招**。

在 ``__post_init__`` 里统一归一：``visibility`` 字符串（含大小写/空白）、
``redact`` 字符串布尔；非法值直接报错，不静默落成某个默认可见性。

> 教训：**「模型能校验」不等于「每个入口都能校验」**。
> 同一个字段经 HTTP 跑得通，不代表经 MCP 也跑得通 —— 每个入口都要实际跑一条。

## 审核后的修订（第三轮，2026-12-17）

### 修订十：MCP 召回拿不到请求者身份

准入层装上之后，MCP 的 ``recall_memories`` 参数表里只有
``session_id / query / token_budget / l3_limit / l3_score_threshold / user_id``
—— **没有请求者身份**。于是准入一启用，MCP 这条接入面的每次召回都走
「装了准入层但没传 requester」的 fail-closed 分支：**永远读不到记忆**。

契约测试当时只覆盖了 HTTP：host 传了 requester，但 MCP 这一个入口没人跑过
（与修订九的教训同型：HTTP 跑得通不等于 MCP 跑得通）。

补 ``requester: dict | None`` 参数，构造 ``Requester`` 时把 ``group_ids``
转成 ``frozenset``。三条 MCP 契约测试钉住：无身份 ⇒ ``refuse`` + 空 items；
属主身份 ⇒ ``answer`` + 内容；别人的身份 ⇒ ``refuse`` + ``filtered_out >= 1``。

### 修订十一：``answer_redacted`` 只在 L3 生效（三条路径漏标）

同一条标了 ``acl_redact`` 的记忆，L3 命中时动作建议是
``answer_redacted``，但走 L1、L2、槽位回填时仍是 ``answer`` + 明文 ——
**降级只在一条路径上生效，等于没生效**（调用方拿到 ``answer`` 就会
把明细原样说出去）。

三条路径补齐：

- **L1**：轮次记录里带着写入时的 ``request_metadata``（含 ``acl_redact``），
  据此写 ``metadata["acl_redacted"] = "true"`` 并 ``mark_partial(round_id)``。
- **槽位回填**：这条路径不经引擎，读本地索引行的 metadata
  （新增 ``_index_metadata()`` 统一取法），命中 redact 就同样标记 + ``mark_partial``。
- **L2**：摘要由多轮原文合成，所以**任意一轮标了 redact ⇒ 整份摘要算 redact**
  （聚合口径是「或」，与受众的交集口径相反）。新增
  ``SummaryEntry.acl_redact`` / ``CurrentSummaryRecord.acl_redact``
  （``Boolean, server_default=false``），迁移 ``20261217_0018``。

四条路径如今动作建议一致，且非 redact 的记忆仍是 ``answer``（防「一律降级」回归）。

### 修订十二：越权召回被报成 ``no_memory``（ANN 前过滤的代价）

审核实测：``private`` 记忆写在 session-1，请求者从 session-2 以越权身份召回，
得到 ``no_memory`` + ``filtered_out = 0`` —— **存在且被拒**被说成**我没有**。
这正是 ADR-0023 要区分的两种语义。

根因是实现方式的必然结果，不是疏忽：**过滤发生在 ANN 之前**（ADR-0022 §2），
被挡条目根本不返回给服务层，服务层「看不到」它们也就不会逐条计数。

修法：在 L3 段补一次**本地索引探测**（``_count_blocked_l3_memories``），
数「本作用域内有多少条相关但被挡的记忆」，经 ``add_filtered`` 一次性补上计数。
四条约束：

- **只计数，不返回内容**（ADR-0023 §4）；
- **相关性判据与槽位回填完全一致**（过期/失效/上下文词/单槽位）—— 否则
  任何空召回都会被报成 ``refuse``，``no_memory`` 就永远出不来；
- 探测走 ``is_admitted_metadata``（**纯判定**，不计数、不改 ``partial_ids``），
  记账由调用方决定加在哪，避免同一批被计两次；
- **只在过滤条件真的交给了引擎时才探测**（能力位缺失时引擎会把被挡条目
  原样返回，循环里已经逐条计过数），并对账扣除循环已计过的条数
  （防「声明了能力位却仍返回被挡条目」的引擎造成双计）。

四条契约测试钉住：跨 session 越权 ⇒ ``refuse`` + ``filtered_out >= 1``；
属主同一路径 ⇒ ``answer``；上下文词无交集的查询 ⇒ 仍 ``no_memory``
（不把「不相关」算成「被挡」）；计数探测的响应里不含任何受保护内容。

> 教训：**「判定对了」不等于「调用方能分辨判定的结果」**。
> 准入判定与四态动作必须一起做，而四态里的 ``refuse`` 依赖一个计数 ——
> 计数从哪来，取决于过滤发生在哪一层。过滤前移到 ANN 之前换来了正确性，
> 代价是服务层失去了观测点，必须显式补回来。

## 代价

- **查询次数**：标量等值后端上准入会让一次召回变成 N 次引擎查询
  （N = 受众数）。这是真实成本，不是实现瑕疵。
- **一条记忆只能一个受众**：多组可见暂不支持。
- **升级前的历史数据不可见**：没有 ACL 标签的记忆在准入开启时被挡住。
  这是 fail-closed 的必然结果（按「没打标 ⇒ 可见」处理会让准入形同虚设）。
  调用方要么回填标签，要么在未启用准入的路径上继续用旧数据。
- **摘要标签要刷新才准**：迁移后已有摘要是空串受众，刷新后自动修正。

## 未做（明确留后续）

- **多组可见**（一条记忆对多个组可见）：需要 `$or` 能力的后端，或标签拆多份。
- **关系型授权模型**（`assigned_clinician` 这类会变的关系 + 生效时间）：
  ADR-0022 §3 说「授权模型由调用方提供」，本条只提供**承载形状**
  （`Requester.attributes` + 可插拔的 `AdmissionLayer`），没实现关系模型本身。
- **准入审计的不可变化**：ADR-0023 §4 说「这条先做计数，审计加固留后续」。
- **「什么算高层摘要」的分级规则**：`answer_redacted` 现在可触发，但
  「哪些明细能给、哪些不能」仍是调用方的领域知识 —— Thinkback 只认
  `acl_redact` 这个标记，不判断「该不该降级」。
