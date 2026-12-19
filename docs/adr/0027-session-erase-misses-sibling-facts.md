# 按会话/按条擦除会漏掉同一轮次的「兄弟事实」

**Status:** implemented
**验收测试:** `tests/unit/test_erase_sibling_facts.py`; `tests/script/real_mem0_erase_verification.py`

## 背景

真实栈擦除契约（`tests/script/real_mem0_erase_verification.py`）在 Milvus + mem0
本地 SQLite + PostgreSQL 上跑，验证一次 SESSION 范围擦除之后：

- PG 索引行消失 ✅
- PG 轮次原文消失 ✅
- PG 摘要正文清空 ✅
- Milvus **目标 ID** 已删除 ✅
- Milvus **向量不可见** ❌ —— 仍能查到含密文的向量行
- mem0 history **不含对应 memory_id** ✅
- mem0 history **不含密文** ❌ —— history 仍含密文

**⇒ 擦除「删了目标，但留下了同源兄弟」。**

## 机制

一轮对话进 mem0 后，引擎抽取会产出**多条事实**，但 Thinkback 只把其中一条
写进 PG 索引：

| | 内容 | PG 索引行 | Milvus 向量 | mem0 history |
| --- | --- | --- | --- | --- |
| 事实 A | 「用户负责的项目代号是 X」 | ✅ 有 | ✅ 有 | ✅ 有 |
| 事实 B | 「用户负责的项目项目 X 的交付时间是 2027 年 Q1」 | ❌ 无 | ✅ 有 | ✅ 有 |

事实 B 是**暗数据**（抽取成功、索引失败或未入选），引擎侧有它、本地索引没有它。

擦除按 `backend_ids` 走，而 `backend_ids` 来自 PG 索引行
（`src/thinkback/memory/service.py:2576`）：

```
backend_ids = [memory.backend_memory_id for memory in targets ...]
```

⇒ 事实 B **不在删除目标里** → Milvus 向量没删、mem0 history 没删。

更糟的是**复核也查不出来**：`erase backend` 阶段的残留复核
（`_residual_backend_ids`）只按「这次要删的那些 ID」点查，暗数据不在其中，
于是擦除**谎报完成**。

实测证据（本机真实栈，多轮累积）：

```
残留 erase-verify-* 向量行数: 7
  066e4943-... | 用户负责的项目夜莺计划-28919c001e的交付时间是2027年第一季度。
  47488b0f-... | 用户负责的项目夜莺计划-c77f283378的交付时间是2027年第一季度。
  ...
  d3237f19-... | 用户负责的项目夜莺计划-8b3cbcf541的交付时间是2027年第一季度。
```

每跑一次契约脚本，就多留一行含密文的向量 + 一行含密文的 history。

## 为什么现有代码没覆盖

`src/thinkback/memory/service.py:2775` 与 `:2821` 两处注释都写明
「ALL 范围必须覆盖暗数据」，**SESSION / 按条范围明确不覆盖**。

⇒ 这不是实现 bug，是**没有被写进任何 ADR 的设计缺口**：ADR-0001（擦除四档）
没有定义 SESSION 范围的行为，ADR-0020（证明契约）也没有「同源兄弟」的概念。

## 决策

**SESSION / 按条范围也必须删掉同源兄弟事实。**

理由：用户删除一轮对话的语义是「这轮说过的话，从系统里消失」。
留下同源兄弟 = 留下原文。用户看到「已删除」，而密文还在 Milvus 和
mem0 的 SQLite 里 —— 这既违反 ADR-0025 的「可验证」定位，也是一个真实的
隐私缺陷（用户已明确要求删除，内容仍在）。

**实现路径（不在本条落地）**：

引擎侧记录带着完整 `source_refs`（已实测，见残留行的 `metadata`）：

```json
{"source_refs": [{"session_id": "erase-verify-session-8b3cbcf541",
                  "round_id": "erase-verify-round-8b3cbcf541"}], ...}
```

⇒ 端口需要新增一个「按来源引用列出引擎侧记录」的能力
（如 `list_by_source_refs`），擦除时用它把同轮次的全部引擎侧记录找出来，
一起删、一起清 history、一起计入证明。

**不做的事**：不在应用层靠「删完再全表扫一遍」兜底 —— 那既是 O(全量)，
也拿不到「这行属于哪一轮」的判据。

## 代价

- 端口加一个能力（`SOURCE_REF_LOOKUP`），两个适配器都要实现。
- SESSION 范围擦除的**耗时变长**（多一次按来源引用的检索）。
- 现有断言「Milvus 目标 ID 已删除」不足以发现这类问题 —— 契约脚本要补
  「同源兄弟也必须消失」的断言（含向量行与 history 两层）。

## 实现（本条已落地）

- **端口**：``MemoryEngine.list_by_source_refs(scope, round_ids)``。
- **能力位**：``EngineCapabilities.SOURCE_REF_LOOKUP``。缺它 ⇒ 按条/按会话
  擦除**不得宣称物理擦除**，残留声明里加 ``engine_sibling_facts``。
- **mem0 适配器**：mem0 的 ``_create_filter`` 只支持顶层标量等值，**表达不了**
  ``metadata.source_refs`` 这个数组成员 —— 所以走「列出该 scope 的记录后在
  适配器层按 ``source_refs`` 匹配」。撞到单页上限（``MEMORY_LIST_PAGE_LIMIT``）
  就抛异常，不返回截断子集：调用方会当成「无法证明已删」而让擦除失败重试。
- **legacy 桥接件**：同样口径。旧后端不声明能力时按「缺能力」降级。
- **服务层**：``_sibling_backend_ids`` 找出同源兄弟，与索引里的 ID 合并后
  一起删、一起进引擎侧历史清理名单、一起进残留复核目标。

**顺带修的一致性问题**：``MemoryService.engine_capabilities`` 原本在构造时
固化，而 ``self.engine`` 是属性（构造后 ``self.backend`` 仍可被替换）。两者
会各说各话 —— 降级判定用错能力位。已把能力声明也改成属性，跟着当前引擎走。

**验证**：真实栈契约脚本（Milvus + mem0 本地 SQLite + PostgreSQL）从
「向量仍可见 + history 仍含密文」变成 **19/19 全绿**；本次 run 的三处残留
（Milvus 向量 / history 表 / messages 表）实测均为 0 行。

## 状态

已实现。单元测试见 ``tests/unit/test_erase_sibling_facts.py``（4 条）。

## 关系

- 与 ADR-0001（擦除四档）互补：本条收紧「删干净」的**范围定义**，
  不改四档本身。
- 与 ADR-0020（证明契约）互补：擦除证明的对象要覆盖同源兄弟，
  否则证明只能证明「目标被删」，证不了「这轮内容已消失」。
- 与 ADR-0025（可验证定位）一致：证不了「已消失」的记忆不可验证。
