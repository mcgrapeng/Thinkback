# Graphiti 适配器可行性验证：更新 ADR-0015 的否决理由（结论不变）

**Status:** implemented
**验收测试:** `tests/unit/test_graphiti_feasibility_contract.py`

本条是执行规格 §2.2 A6 / B8 的落定：**可行性验证 + 修订 ADR-0015 的否决理由**。

**验证结论**：**不接 Graphiti 为适配器**。降级为「**只借鉴图算法，不接为适配器**」
（执行规格 §B8 预设的降级选项）。

## 为什么「修订理由」而不是「重开决定」

ADR-0015 否决 Graphiti 时给了**两条理由**。其中一条已过期，另一条仍然成立，
而且我们找到了**更硬的新理由**：

| ADR-0015 的原理由 | 今天的状态 |
| --- | --- |
| 「范畴错误：换的是图模型 + 存储，不修 #7997」 | **仍然成立** —— Graphiti 解决的是图结构，与 mem0 的静默写入失败无关 |
| 「`group_id` 可选、默认跨全部 group 读（#2254，等 1.0）」 | **已过期** —— #2254 已于 **2026-12-08** 关闭，1.0 起 `group_id` **必填** |

**执行规格的判断是对的**：「等 1.0」这个理由确实过期了。所以**重开它是应该的**。

但重开之后要诚实：**过期理由被推翻 ≠ 结论被推翻**。重查之后，否决的理由
变了 —— 不是「group_id 不安全」，而是下面四条**与 group_id 无关**的结构性
不匹配。

## 实测事实（2027-01-01 核查，全部来自上游一手来源）

### 1. 版本与分组隔离

- `graphiti-core` 最新发布 **1.0.1**（约两周前，PyPI）。
- issue [#2254](https://github.com/getzep/graphiti/issues/2254)
  （「Make group_id required for ingestion, lookups, and deletes in Graphiti 1.0」）
  **状态：CLOSED，关闭时间 2026-12-08T17:16:35Z**（`gh issue view` 实测）。
- 1.0 迁移说明：**每次读、写、删都必须带非空 `group_id`**（单条读/改/删要
  `group_id: str`，列表检索要非空 `group_ids: list[str]`）。

⇒ **隔离问题确实解决了**。原否决理由里「会把 fail-closed 退化成 fail-open」
这条不再成立，应当从 ADR-0015 的论证中划掉。

### 2. 结构性不匹配（否决的新理由）

**（a）强制图数据库** —— Graphiti 1.0 要求 Neo4j 5.26 / FalkorDB 1.1.2 /
Amazon Neptune（或 Neptune + OpenSearch）/ Relate（嵌入式）之一。

这与 Thinkback「**不引图数据库**」的既定决定冲突（执行规格 §4、ADR-0042
§2 均明确）。引入图数据库会把「可核验、可删除、可溯源」变成**依赖另一个
系统的承诺** —— 擦除证明与审计链都要重新做一遍跨系统核验。

**（b）没有「改单条」API** —— `graphiti.py` 的公开方法里只有
`add_episode` / `add_episode_bulk` / `add_triplet` / `remove_episode` /
`search`；**没有 `update`**。`EntityEdge` 模型（Pydantic `BaseModel` 子类）
本身也**没有 `save` / `update` 方法** —— 数据只通过整集（episode）写入与
消解（边随 episode 写入而推断、失效、关联）。

Thinkback 端口的 `update(memory_id, data, scope)` 是**人工编辑单条记忆**
的契约（ADR-0011 的 `UPDATE_MEMORY` 操作）。「删掉重写」在扁平模型里是
可接受的降级，但在图模型里「改一条边」会牵动它的端点节点与关系消解 ——
不是「语义一样」的降级。

**（c）擦除的粒度与边界对不上** —— `remove_episode(episode_uuid, group_id)`
按 **episode** 删除（连带删它引用的节点与边，重算其余节点的 summary）。

Thinkback 的 `SCOPED_ERASE`（**强制能力位**）要求「删掉某个作用域下的全部
记录，**返回被删的记录 ID**」，`delete_scope` 的 docstring 明说「必须覆盖
本地索引里没有对应行的暗数据」。图模型里：

- 一条**边**可能被**多个 episode** 引用（`episodes: list[str]`）—— 删掉
  一个 episode 不会删掉那条边，它还在；
- 所以「按 memory ID 擦除」与「按 episode 擦除」**不是同一件事**，会把
  残留留在图里 —— 而 Thinkback 的差异化正是「擦除可被独立核验」。

**（d）图结构在扁平端口下无法无损表达** —— `MemoryEngine` 的 `retain` /
`recall` 形状是「消息进、事实出」（`WriteEvent(text, kind, source_refs)` /
`RecallHit(memory_id, text, score, breakdown, source_refs)`）。

`EntityEdge` 有 `fact`（文本，可映射）与 `episodes`（溯源，可映射），
但**关系两端实体与关系名**（`name` + 两个节点）在 `RecallHit` 里**没有位置**。
`RecallHit.breakdown` 预留了 `graph` / `temporal` 各路分数位 —— **分数能承载，
结构不能**。

## 决定

1. **接为适配器：不接**。四条结构性不匹配中的任何一条都足以否决；四条一起
   否决得很干净。
2. **撤回 spec §15 的「明确不做：接入第三个引擎」这条笼统表述** —— 改为
   「第三个引擎的接入按**端口契约逐项验证**决定，不靠「几个引擎」这个数字
   一刀切」。理由：原表述把「不接 Graphiti 的原因」写成了「不接第三个引擎」，
   而这两者不是一回事 —— 如果哪天出现一个**扁平**的新引擎（满足端口契约），
   它不该被这个数字拦住。
3. **只借鉴图算法**：图侧真正值得借鉴的是**多路检索与重排**（Graphiti 的
   `search` 用 semantic + BM25 + RRF 融合，再加图上的时间维度），以及
   **双时态失效**（`valid_at` / `invalid_at` / `expired_at` 分离）。这两点
   Thinkback **不需要图数据库也能做**（ADR-0042 的 PG 实体边 + 已有的双时态
   字段）。

## 代价

- **承认了一次判断的修正**：ADR-0015 的 group_id 理由当时基于未发布的 1.0，
  现在过期了。把它写明，比让它悄悄留在 ADR 里更好。
- **如果将来要接**：需要先做一个「图模型 → 扁平端口」的**有损适配说明**，
  并明确 `update` 与 `SCOPED_ERASE` 的降级口径 —— 那是**新决策**，不是本条。

## 与 ADR-0015 的关系

本条**修订** ADR-0015 中「换 graphiti」那一行的论证理由（去掉已过期的
group_id 论据，替换为上述四条），**不改变 ADR-0015 的主结论**（不修 #7997
的路径仍是「写后回读校验 + 归属门禁」，Graphiti 替代方案继续否决）。
