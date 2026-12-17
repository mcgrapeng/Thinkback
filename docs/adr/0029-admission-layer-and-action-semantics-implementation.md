# 召回准入层与四态动作语义：落地形态与三处偏离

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
| `answer_redacted` | （预留：部分访问权，由调用方决定是否使用） |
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
7. **没启用准入 ≠ 作用域缺失**：不传 `requester` 是调用方的显式选择，
   准入不生效，且响应里 `filtered_out == 0`。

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
- **`answer_redacted` 的具体语义**：四态里它已定义，但「给高层摘要」的
  判定规则没定 —— 那需要「摘要分级」这个领域概念。
