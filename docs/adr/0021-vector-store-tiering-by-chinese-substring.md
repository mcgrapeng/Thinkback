# 向量库分档的判据是「中文子串能否命中」，不是「有没有 BM25」

**取代 ADR-0019 的分档表**（其「pgvector ❌ BM25（mem0 未实现）」一栏是事实错误），
并保留 ADR-0019 的其余决定：向量库可插拔、不绑定 Milvus、支持多后端默认 Milvus。

## 背景

ADR-0019 §3 的分档表把「BM25 有无」当主要判据，据此写：

> | **pgvector** | ✅ | ❌（mem0 未实现） | ❌ | **部分支持**：纯向量检索，BM25 降级为语义单路 |

**这一栏是错的。** 实测 mem0 2.2.1 的 `pgvector.py:369` 实现了 `keyword_search`，
上游 `mem0/memory/main.py:548` 明确把 pgvector 列为
「switch to a store with keyword_search support (e.g. **qdrant, elasticsearch, pgvector**)」。

**错误的来源**：核对时只 grep 了字面量 `bm25|sparse`。而 PG 用的是 FTS
（`to_tsvector`）、ES/OS 用的是 `match` —— 实现存在，只是**不叫那个名字**。
实测各后端 `def keyword_search` 计数：

```
pgvector: 1   elasticsearch: 1   opensearch: 1   qdrant: 1   milvus: 1   weaviate: 1   chroma: 0   faiss: 0
```

**但修正之后，「保持 Milvus」的结论不变 —— 理由换了，而且更硬。**

## 决定

### 1. 分档的主判据改为「中文子串能否命中」

「有没有 BM25」是**实现细节**，「中文子串能不能检索到」才是**Thinkback 的真实需求**
（ADR-0004 的原始诉求：中文垂类召回不能退化成纯语义）。

主判据按此排序：

| 判据 | 为什么它是主判据 |
| --- | --- |
| **① 中文子串能否命中** | ADR-0004 的原始诉求；分词器决定 |
| ② 词法分路是否存在（`keyword_search`） | 决定有没有第二路信号 |
| ③ 分数分解是否可观测 | ADR-0003 的可观测性前提 |
| ④ 过滤能力 | `user_id + agent_id` 的隔离 |

### 2. 三个后端的中文子串能力（实测）

| 后端 | 词法通道 | 中文分词 | 中文子串召回 |
| --- | --- | --- | --- |
| **Milvus** | 服务端 BM25 Function | ✅ `analyzer_type="chinese"`（jieba） | ✅ **实测命中** |
| **pgvector** | ✅ PG FTS | ❌ `to_tsvector('simple', ...)` | ❌ **实测 NO HIT** |
| **Qdrant** | ✅ 客户端 fastembed | ❌（fastembed 无中文分词器） | ❌ 同构失效 |

**pgvector 的实测**（真实 PG 18.3）：

```sql
SELECT to_tsvector('simple', '用户负责 28nm 逻辑工艺的整合')
       @@ plainto_tsquery('simple', '28nm')        AS 命中数字词;   -- t
SELECT to_tsvector('simple', '用户负责 28nm 逻辑工艺的整合')
       @@ plainto_tsquery('simple', '逻辑工艺')    AS 命中中文词;   -- f
SELECT to_tsvector('simple', '用户负责 28nm 逻辑工艺的整合')
       @@ plainto_tsquery('simple', '整合')        AS 命中中文词2;  -- f
```

原因：PG 的 `simple` 配置**按空白切词**，中文无空白 → 整句成一个 token → 子串查询恒不命中。
而 mem0 的 pgvector 适配器**硬编码**了 `'simple'`（`pgvector.py:389-391`），改不动，除非改 mem0 源码。

**这正是 ADR-0004 已经踩过的坑**（当时是 mem0 自建集合不带 `analyzer_params`，中文整句被当成一个词，
BM25 对中文恒为 0）。**切到 pgvector 等于把同一个历史教训重新引入一遍。**

### 3. 现阶段保持 Milvus，但理由改为「中文分词」

**决定不变，实现依据变了**：

| 原 ADR-0019 的理由 | 修正后的理由 |
| --- | --- |
| 「pgvector 没实现 BM25」 | 「pgvector 的词法通道用 `simple` 分词，中文子串恒不命中」 |

**分档表更新为**：

| 向量库 | 检索 | 词法通道 | 中文分词 | 中文子串 | 分档 |
| --- | --- | --- | --- | --- | --- |
| **Milvus** | ✅ | ✅ 服务端 Function | ✅ `chinese` | ✅ | **默认** |
| **Qdrant** | ✅ | ✅ 客户端 fastembed | ❌ | ❌ | 部分（需配中文分词器） |
| **pgvector** | ✅ | ✅ PG FTS | ❌ `simple` | ❌ | 部分（中文不可用） |
| **Weaviate** | ✅ | ⚠️ 弱 | ⚠️ | ⚠️ | 部分 |

### 4. 若将来要切 pgvector，必须先解决中文分词

三条路（按成本排序）：

| 方案 | 成本 | 说明 |
| --- | --- | --- |
| **PGroonga** | 中 | PG 16+ 正式扩展，763★，2026-12-10 活跃，BSD 风格许可；需改 mem0 的 `'simple'` 硬编码 |
| **zhparser** | 中高 | 878★，2026-11-05 活跃，BSD 风格；需编译 + SCWS 词典 |
| **改 mem0 适配器** | 低但要维护 fork | 把 `'simple'` 换成可配置；一旦 fork mem0 就要跟上游版本 |

**但都不是现在的理由**：Thinkback 当前生产集合 **11 行**、PG 业务表 **3 行**（实测）。
在这个量级上 Milvus 与 pgvector 的向量检索性能差异**不可测量**（两者都是全表扫描 + 排序，亚毫秒级）。
现在切 = **用真实迁移成本换一个未经规模验证的收益**。

### 5. 「BM25 缺失」的部署期告警，改为按「中文词法通道」判定

ADR-0019 §3 要求「配置 pgvector 时启动期打日志 + 健康检查详情里标注『无 BM25 分路』」。
该要求**保留**，但判定条件从「后端没有 `keyword_search`」改为「**该后端的中文分词不可用**」——
因为 pgvector **有**词法通道，只是对中文无效。只看「有没有通道」会漏报。

## 代价

- **分档表要重新解释**：运维读 ADR-0019 会得到错误的 pgvector 认知；本条只在 README 索引里注明取代关系，不改 0019 正文（ADR 规则）。
- **pgvector 的部分支持要写清「中文不可用」**：否则接入者会以为它等价于 Milvus。
- **中文分词的方案选型悬置**：PGroonga / zhparser / 改 mem0 三条路都没定，等有规模数据时再定。
- **「不切 pgvector」的理由依赖当前数据量**：这个前提会变（数据量到万级后需要重新评估），
  所以这条 ADR 要显式写出前提，而不是把结论说成永久的。

## 验证

- **分词能力实测**：每个候选后端跑同一组中文查询（子串 / 词组 / 型号），记录命中率。
- **跨后端召回一致性**：同一语料、同一 embedding、同一 top-k，比对各后端命中集合的
  Jaccard —— 这是 ADR-0019 要求但至今没做的评测。
- **部署期告警**：选一个中文不可用的后端时，启动日志与健康检查详情必须出现该告警。
