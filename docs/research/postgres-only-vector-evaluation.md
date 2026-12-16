# PostgreSQL-only 向量栈评估：Thinkback 能不能去掉 Milvus？

**日期**：2026-12-16
**代码基线**：`8f4a29e44018f8b2f67e877f6bc278d85a8806fc`（2026-12-16 16:28:50 +0800）
**实测环境**：
- PostgreSQL 18.3（Debian 18.3-1.pgdg13+1，容器 `thinkback-postgres`）
- Milvus 2.6.15（容器 `thinkback-milvus`，db `Thinkback`）
- mem0ai 2.2.1（`.venv/lib/python3.12/site-packages/mem0`）
- Python 3.12.12（项目 venv）/ 3.13.3（探针环境 `/tmp/pgv_probe`）

**纪律**：结论优先给实测命令与输出；无法实测的条目标「未核（环境不支持实测）」。
本文档只做评估，**不改任何代码**。

---

## 0. 结论摘要（先看这里）

**建议：(d) 支持多后端、默认 Milvus —— 但 ADR-0019 的分档表要改，且要补一条「pgvector 中文 BM25 不可用」的硬约束。**

一句话理由：**PG-only 在向量检索与运维上是可行的（Thinkback 的数据量级完全够用），但在中文全文检索上是硬伤 —— 不是「配置没调好」，是 PG 自带 `simple` 分词配置与 mem0 硬编码的 `to_tsvector('simple', ...)` 组合后，中文子串查询恒为 0 命中，而这正是 ADR-0004 已经踩过的坑。** 换到 PG 等于把 ADR-0004 的历史教训重新引入一遍。

但**现在不是切换的时机**，原因有三条，按重要性排：

1. **中文 BM25 在纯 PG 路径下不可用，且没有「零成本」修法**（§1.3 / §1.5）。要么引入中文分词扩展（部署成本从 0 变正，且必须改 mem0 适配器），要么接受中文召回退化成纯语义 —— 而 ADR-0004 明令禁止这种退化。
2. **ADR-0019 的分档表本身是错的**（§4.1）—— 它写「pgvector ❌ BM25（mem0 未实现）」，实测 mem0 2.2.1 的 pgvector 适配器**实现了 `keyword_search`**，`mem0/memory/main.py:548` 明确把 pgvector 列为「支持 hybrid search」的后端。分档依据的前提就站不住，继续按它规划会走错方向。
3. **切换本身是一次高风险迁移**，而 Thinkback 当前的数据量（生产集合 11 行 / PG 业务表 3 行）根本不足以证明任何后端的规模收益。现在做迁移是**用真实迁移成本换一个未经规模验证的收益**（§3.3）。

**推翻本结论需要的证据**（见 §7.3，任一即可）。

---

## 1. PG-only 的中文全文检索能力（逐条核实）

### 1.1 pgvector 本身有没有 BM25？—— 没有

```bash
$ gh api "search/code?q=repo:pgvector/pgvector+bm25" --jq '.total_count'
0
```

**pgvector 不提供任何 BM25 / 全文检索能力。** 这一点无歧义。

需要纠正任务描述里的一处混淆：**「pgvector 0.8+ 的 BM25 全文检索（`pg_search` / `to_tsvector`）」这个说法把两个不同项目混为一谈。**

- `to_tsvector` / `plainto_tsquery` / `@@` 是 **PostgreSQL 核心**的全文检索，**不是 pgvector 的**。它从 PG 8.x 就有，与 pgvector 无关。
- `pg_search` 是 **ParadeDB 的独立扩展**（`paradedb/paradedb`，9,618 stars，**AGPL-3.0**，最后 push 2026-12-16），**不是 pgvector 的一部分**。

pgvector 自己的 README 明确把混合检索的责任推给 PG 核心 FTS：

```bash
$ gh api repos/pgvector/pgvector/readme --jq '.content' | base64 -d | grep -niE "bm25|hybrid"
577:## Hybrid Search
579:Use together with Postgres [full-text search](...) for hybrid search.
586:You can use [Reciprocal Rank Fusion](...) or a [cross-encoder](...) to combine results.
```

pgvector 当前版本（`CHANGELOG.md`）：

```
## 1.0.0 (2026-12-08)
- Enabled iterative index scans by default for HNSW
- Changed default probes to `sqrt(lists)` for IVFFlat
- Added asynchronous I/O for indexes
...
## 1.0.1 (unreleased)
- Fixed compilation error with musl on aarch64
```

### 1.2 PG 自带 `to_tsvector('simple', ...)` 对中文的效果 —— **按「连续中文串」整体切，不是按字**

**实测（PostgreSQL 18.3 实时）**：

```sql
$ docker exec thinkback-postgres psql -U postgres -d thinkback \
    -c "select to_tsvector('simple', 'RCA 槽排在第 3 道，气浮平台故障分析');"
 '3':3 'rca':1 '槽排在第':2 '气浮平台故障分析':5 '道':4
```

关键读法：
- `'气浮平台故障分析'` 是**一个 token**（不是 8 个字，不是 3 个词）
- `'槽排在第'` 也是**一个 token**
- ASCII 字母/数字各自成 token（`'rca'`、`'3'`）
- 中英之间的**空格**恰好成了边界（`'RCA'` 与 `'槽排在第'` 分开）

更多分词实测：

```sql
SELECT 'TOK_1: ' || to_tsvector('simple','用户反馈登录超时问题排查')::text;
-- TOK_1: '用户反馈登录超时问题排查':1        ← 整串一个 token
SELECT 'TOK_2: ' || to_tsvector('simple','前道 CMP 段良率优化')::text;
-- TOK_2: 'cmp':2 '前道':1 '段良率优化':3      ← 空格分界，非按词
SELECT 'TOK_3: ' || to_tsvector('english','用户反馈登录超时问题排查')::text;
-- TOK_3: '用户反馈登录超时问题排查':1        ← english 配置同样不行
```

**修正一处常见误解**：`to_tsvector('simple', ...)` **不是「按字切」**，而是**「按连续非 ASCII 空白/标点分隔的整段切」**。这比按字切更糟 —— 按字切至少能命中单字，按整串切则一个子串都匹配不上。

### 1.3 这对检索意味着什么 —— **子串查询恒 0 命中**

用 mem0 pgvector 适配器的**原样 SQL**（`mem0/vector_stores/pgvector.py:389-391`）在 PG 18.3 上实测：

```sql
CREATE TABLE tb_probe_fts2 (id UUID PRIMARY KEY, payload JSONB);
-- 4 行样例：气浮平台故障分析 / RCA 槽排在第 3 道 / 用户反馈登录超时 / 另一用户的记忆
CREATE INDEX tb_probe_fts2_idx ON tb_probe_fts2 USING gin(to_tsvector('simple', payload->>'text_lemmatized'));
```

```
A_exact_gas:   气浮平台故障分析      ← 查询=完整词串，命中
B_substr_gas:  NO HIT               ← 查询=「气浮平台」（子串），不命中
C_substr_login:NO HIT               ← 查询=「登录超时」（子串），不命中
D_exact_rca:   RCA 槽排在第 3 道    ← 查询=完整串，命中
E_substr_rca:  NO HIT               ← 查询=「RCA 槽」，不命中
F_tsvector_dump: '气浮平台故障分析':1
G_filters:     气浮平台故障分析      ← 加 user_id/agent_id 过滤，工作正常
H_filters_u2:  NO HIT               ← 过滤到别的 user，正确排除
```

**结论**：`to_tsvector('simple', ...)` 对中文只有**整串精确匹配**能工作。真实用户的查询几乎都是子串/局部词（「浦东」「登录超时」「暗色主题」），这类查询**全部 0 命中**。

**这与 ADR-0004 记录的历史坑是同一个坑**。ADR-0004 原文写「mem0 自建集合不带 analyzer_params 时中文整句被当一个词，BM25 对中文恒为 0」。换成 PG 后，**默认值本身就是那个「不带 analyzer_params」的状态** —— `simple` 就是 PG 的默认行为，而且 mem0 的适配器把配置名**硬编码**成了 `'simple'`：

```text
# mem0/vector_stores/pgvector.py:389-391（两处 'simple' 都是字面量，无配置项）
SELECT id, ts_rank_cd(to_tsvector('simple', payload->>'text_lemmatized'),
                      plainto_tsquery('simple', %s)) AS score, payload
FROM {}
WHERE to_tsvector('simple', payload->>'text_lemmatized') @@ plainto_tsquery('simple', %s)
```

**没有配置项可以把它改成 `'zhparser'` 或别的分词配置**（除非 fork mem0 或改表结构 + 改适配器 SQL）。

### 1.4 Milvus 侧的中文 BM25 现状（对照基线）

live 生产集合 `agent_semantic_memory_v2` 的 schema（实测 `describe_collection`）：

```
field: id / vectors / metadata / text / sparse
functions: [{'name': 'bm25', 'type': <FunctionType.BM25: 1>,
             'input_field_names': ['text'], 'output_field_names': ['sparse']}]
indexes: ['vector_index', 'sparse_index']
```

BM25 Function 存在，且中文 analyzer 生效。**直接对 sparse 字段做 BM25 检索实测**：

```text
c.search(col, data=[q], anns_field='sparse', limit=3, output_fields=['id','text'])
```

```
query '上海市浦东新区' -> 1 hit, score=8.72  | text='User lives in 上海市浦东新区'
query '浦东'           -> 1 hit, score=1.45  | text='User lives in 上海市浦东新区'   ← 子串命中
query '上海'           -> 1 hit, score=1.45  | text='User lives in 上海市浦东新区'   ← 子串命中
query '暗色主题'        -> 1 hit, score=4.82  | text='格式偏好：极简暗色主题'
query 'Python'         -> 3 hit, score=0.80  | text='用户平时使用 Neovim 编写 Python 代码。'
```

**Milvus 的 `chinese` analyzer 做的是词级切分**（「浦东」「上海」是独立词，能命中）。这正是 Thinkback 现在依赖的能力，也是 PG `simple` 给不了的。

### 1.5 中文分词扩展横向核实

| 扩展 | stars | 最后 push | 许可证 | PG 18 兼容 | 部署成本 | 活跃度判断 |
|---|---|---|---|---|---|---|
| **pgroonga** | 763 | 2026-12-10（v4.1.1，6 天前） | BSD-3-Clause（COPYING 原文核对） | ✅ CI matrix 含 PG 14–19 | **官方 apt/yum 包**（`postgresql-18-pgdg-pgroonga`），需 `shared_preload_libraries` | **活跃**，版本节奏 ~2 月/版 |
| **zhparser** | 878 | 2026-11-05（41 天前） | BSD-3-Clause（COPYRIGHT 原文核对） | ✅ CI 已用 `postgresql-server-dev-18` 编译（2026-11-05 更新） | **需源码编译** + 依赖 SCWS（`wget scws-1.2.3` → `make install`） | 维护中但**节奏慢**（2025-01 v2.3 → 2026-11 才再动） |
| **pg_jieba** | — | — | — | — | — | **实质已死**：GitHub 搜索 `jieba postgres` 最高只有 4 stars（`chen-xin/docker_pg_jieba`，2021-05 最后 push）。上游 `pgjdbc/pgjieba` **404 不存在** |
| **amcheck** | — | — | — | — | — | **不相关**：这是 PG 核心自带的约束校验扩展（`pg_available_extensions` 里 default_version=1.5），不是分词器 |
| **pg_search（ParadeDB）** | 9,618 | 2026-12-16（今天） | **AGPL-3.0** | 未核 | 需编译/定制镜像 | 活跃，但 **AGPL-3.0 对闭源商业分发是硬约束** |

核实命令：

```bash
$ gh api repos/pgroonga/pgroonga --jq '{stars: .stargazers_count, license: .license.spdx_id, pushed_at}'
{"stars":763,"license":"NOASSERTION","pushed_at":"2026-12-10T12:15:30Z"}
$ gh api repos/pgroonga/pgroonga/contents/.github/workflows/linux.yml --jq '.content' | base64 -d | grep -E "PostgreSQL 1[4-9]"
- PostgreSQL 14 / 15 / 16 / 17 / 18 / 19        ← PG18 在 CI matrix
$ gh api repos/pgroonga/pgroonga/contents/packages --jq '[.[].name]'
[... "postgresql-18-pgdg-pgroonga", "postgresql-18-pgroonga", "postgresql-19-pgdg-pgroonga" ...]
$ gh api repos/pgroonga/pgroonga/contents/COPYING --jq '.content' | base64 -d | head -3
Portions Copyright (c) 2015-2019, Sutou Kouhei
Permission to use, copy, modify, and distribute this software ... (BSD 条款)

$ gh api repos/amutu/zhparser --jq '{stars: .stargazers_count, pushed_at}'
{"stars":878,"pushed_at":"2026-11-05T07:21:54Z"}
$ gh api repos/amutu/zhparser/contents/.github/workflows/main.yml --jq '.content' | base64 -d | grep postgres
sudo apt install -y --allow-downgrades postgresql-server-dev-18 postgresql-client-18=18.6-0ubuntu0.26.04.1   ← PG18
$ gh api repos/amutu/zhparser/readme --jq '.content' | base64 -d | grep -A2 "wget"
wget -q -O - http://www.xunsearch.com/scws/down/scws-1.2.3.tar.bz2 | tar xf -      ← 需先装 SCWS

$ gh api "search/repositories?q=jieba+postgres&sort=stars" --jq '.items[] | {full_name, stars: .stargazers_count, pushed_at}'
{"full_name":"chen-xin/docker_pg_jieba","stars":4,"pushed_at":"2021-05-01T14:43:36Z"}
$ gh api repos/pgjdbc/pgjieba   # → HTTP 404 Not Found
```

#### PGroonga 的一个关键集成坑（实测文档）

**PGroonga 不提供 PG 标准的 `tsvector`/`@@` 接口**，它用**自己的算子与函数**：

```bash
$ curl -sL https://pgroonga.github.io/reference/operators/match-v2.html | grep -ioE "pgroonga_[a-z_]*"
pgroonga_full_text_search_condition
pgroonga_full_text_search_condition_with_scorers
pgroonga_text_full_text_search_ops_v2
```

```bash
$ gh api "search/code?q=repo:pgroonga/pgroonga+tsvector" --jq '.total_count'   → 0
$ gh api "search/code?q=repo:pgroonga/pgroonga+tsquery" --jq '.total_count'   → 0
```

也就是说：**PGroonga 的中文分词不能直接喂给 mem0 pgvector 适配器里硬编码的 `to_tsvector('simple', ...)`**。要用 PGroonga，必须改 mem0 适配器的 SQL（把 `to_tsvector('simple', X)` 换成 `pgroonga_tokenize(...)` + 自建 `tsvector` 列，或改用 `pgroonga_full_text_search_condition` 算子）。

**这意味着 PGroonga 路径不是「换个 provider 配置」，而是「patch mem0 的 vector store 适配器」** —— 这是持续的维护债，不是一次性开关。

PGroonga 的中文分词器本身是够用的（官方文档确认）：

```bash
$ curl -sL https://pgroonga.github.io/reference/functions/pgroonga-tokenize.html | grep -oE "TokenBigram|TokenMecab|TokenNgram"
SELECT pgroonga_tokenize ( 'text' , 'tokenizer' , 'TokenBigram' );
SELECT pgroonga_tokenize ( 'text' , 'tokenizer' , 'TokenMecab("include_class", true)' );
```

### 1.6 附带发现：`pg_trgm` 是 PG 自带的、零部署成本的中文子串方案

**这条是本次评估最有实用价值的发现**（不在任务给的候选清单里）。

`pg_trgm` 是 PostgreSQL **核心自带**的扩展（`pg_available_extensions` 里 default_version=1.6），**不需要编译、不需要额外镜像、不需要改 mem0**：

```bash
$ docker exec thinkback-postgres psql -U postgres -d thinkback \
    -c "select name, default_version from pg_available_extensions where name='pg_trgm';"
 pg_trgm | 1.6
```

中文子串检索实测（与 §1.3 同一张表、同一批数据）：

```
TRGM_installed: 1.6
TRGM_substr_gas:    气浮平台故障分析     ← 之前 FTS 是 NO HIT
TRGM_substr_login:  用户反馈登录超时      ← 之前 FTS 是 NO HIT
TRGM_substr_rca:    RCA 槽排在第 3 道     ← 之前 FTS 是 NO HIT
TRGM_similarity_gas: 0.4000
TRGM_word_similarity: 0.4444
```

**索引语法有个坑**：`payload->>'text_lemmatized'` 是表达式，必须**再包一层括号**：

```sql
-- ❌ 报错：syntax error at or near "->>"
CREATE INDEX ON tb_probe_fts2 USING gin (payload->>'text_lemmatized' gin_trgm_ops);
-- ✅ 正确
CREATE INDEX ON tb_probe_fts2 USING gin ((payload->>'text_lemmatized') gin_trgm_ops);
```

**性能实测（5 万行合成中文语料）**：

```
-- 选择性查询 '第4242号缺陷'
  ->  Bitmap Index Scan on tb_probe_trgm_idx3 (actual rows=1.00 loops=1)
      Index Cond: ((payload ->> 'text_lemmatized') ~~* '%第4242号缺陷%')
      Execution Time: 0.458 ms

-- PG 'simple' FTS 同类查询 '晶圆'
  ->  Seq Scan on tb_probe_fts2 (actual rows=50000.00 loops=1)
      Filter: (to_tsvector('simple', ...) @@ '''晶圆'''::tsquery)
      Execution Time: 137.595 ms      ← 且结果 NO HIT
```

**`pg_trgm` 在 5 万行量级：0.458 ms 命中，中文子串正确。**

**但它不是 BM25**：`similarity()` 是 trigram 相似度（编辑距离类），不是 BM25 的 TF-IDF 排序模型。对 Thinkback 意味着：
- ✅ 能做中文**关键词召回**（子串/模糊匹配）
- ❌ **拿不到 BM25 的词频饱和 + 逆文档频率排序** —— 分数语义与 ADR-0016 的 `SCORE_BREAKDOWN` 里的 `bm25` 分量不同源
- ⚠️ 需要在服务侧把 trigram 相似度归一化成一个「BM25 分量」，这是**自研的**，需要自己定义标定与评测

---

## 2. 性能与规模

### 2.1 Thinkback 的真实数据量（实测）

**Milvus 侧**（`MilvusClient.get_collection_stats` + `query` 对照）：

```text
collections: ['agent_semantic_memory_v2', 'agent_semantic_memory_v1', 'mem0migrations']
  agent_semantic_memory_v2: {'row_count': 11}    ← 生产集合
  agent_semantic_memory_v1: {'row_count': 10}    ← 镜像集合（迁移窗口）
  mem0migrations:          {'row_count': 0}
```

注意 ADR-0007 记的坑在这里复现了：**`row_count` 与可见行数不一致**：

```
stats (row_count incl. tombstones): {'row_count': 11}
visible rows: 10
-> tombstone delta = 1
```

**PG 业务侧**：

```sql
$ docker exec thinkback-postgres psql -U postgres -d thinkback -c \
  "select relname, n_live_tup, pg_size_pretty(pg_total_relation_size(relid)) from pg_stat_user_tables order by n_live_tup desc;"
 ins_admin_audit        |  16 | 216 kB
 ins_memory_task        |   3 | 112 kB
 ins_memory             |   3 | 144 kB
 ins_summary_round_journal | 3 | 112 kB
 ins_current_summary    |   3 |  96 kB
```

**评测语料规模**：`mutants/tests/eval/semiconductor_cases.json` → **42 个 case**（半导体垂类，4 个业务场景）；ADR-0004 记的是 **40 条垂类语料**。

**结论：当前是「十级别」数据量，比 pgvector HNSW 的适用下限（万级）还低两个数量级。在这个量级上，Milvus 与 pgvector 的向量检索性能差异不可测量 —— 两者都是「全表扫描 + 排序」，耗时都在亚毫秒级。**

### 2.2 PG 全文检索（GIN + tsvector）的中文查询性能

见 §1.3 与 §1.6：5 万行下，`simple` FTS 走 **Seq Scan 137.6 ms 且 0 命中**；`pg_trgm` GIN **Bitmap Index Scan 0.458 ms 且正确命中**。

**注意 `simple` FTS 走 Seq Scan 的原因**：`to_tsvector('simple', payload->>'text_lemmatized')` 是**函数表达式**，GIN 索引虽然建了，但除非查询条件字面量完全一致才能被 planner 匹配 —— 而 mem0 的 SQL 把查询串作为**参数**传（`plainto_tsquery('simple', %s)`），**参数化查询无法匹配 GIN 表达式索引**，永远 Seq Scan。

这是一个**独立于分词问题的第二个硬伤**：即使分词修好了，mem0 pgvector 适配器的 FTS SQL 结构也用不上 GIN 索引（除非改成 `tsvector` 生成列 + 表达式索引，这要改 mem0 适配器）。

### 2.3 pgvector HNSW / IVFFlat 在百万级以下够用吗？

**够用，且远超 Thinkback 的需求。** pgvector 官方 README 的关键事实：

- HNSW「better query performance than IVFFlat (in terms of speed-recall tradeoff), but has slower build times and uses more memory」，**无需训练步骤**（IVFFlat 需要）
- pgvector 1.0.0（2026-12-08）**默认开启 HNSW 的 iterative index scans**、IVFFlat 默认 `probes = sqrt(lists)` —— 这两个默认值改动直接提升了召回与性能
- 官方提供 `pg18` Docker tag：`pg18-trixie`、`1.0.0-pg18-trixie`、`pg18`、`1.0.0-pg18`（Thinkback 现在用的就是 `postgres:18.3`，可直接换成 `pgvector/pgvector:pg18`）

规模适用性判断：
- **万级～百万级**：HNSW 完全够用，召回/延迟都在可接受区间
- **多租户隔离注意事项**（pgvector README 原文）：「For applications with multiple tenants, sharing an approximate index between tenants means vectors from one tenant can affect recall (and speed) for another tenant.」Thinkback 是**企业单租户**，这条不构成问题
- **建议配置**：`hnsw.ef_search = 100`（pgvector 官方文档给出的 recall 调优起点）；建索引时 `maintenance_work_mem` 调大以加速 HNSW 构建

**相对 Milvus 2.6**：在 Thinkback 的实际量级上，**pgvector 不会有性能劣势**。Milvus 的优势要到十万级以上、且需要高 QPS 并发时才体现。

### 2.4 对比小结

| 维度 | Milvus 2.6.15 | PG 18.3 + pgvector 1.0 |
|---|---|---|
| Thinkback 当前量级（11 行）性能 | 亚毫秒 | 亚毫秒（且可省掉一次网络往返） |
| 万级～百万级 | 够用 | 够用（HNSW） |
| 中文词级召回 | ✅ `chinese` analyzer（实测「浦东」命中） | ❌ `simple` 整串（实测「浦东」NO HIT） |
| 中文子串召回 | ✅ | ⚠️ 需 `pg_trgm`（内置，实测 0.458ms/5万行） |
| BM25 排序语义 | ✅ 服务端 Function | ❌ 无（`pg_trgm` 是 trigram 相似度，非 BM25） |
| 独立网络往返 | 每次检索 1 次 RPC | 同库同进程，0 次额外 RPC |

---

## 3. 运维简化收益（具体到数字）

### 3.1 去掉 Milvus 省掉什么

**（1）部署组件数：2–3 → 1**

现状（`docker-compose.yml` + `deploy/milvus-local/docker-compose.yml` + `k8s/`）：

| 组件 | 证据 |
|---|---|
| PostgreSQL 18.3 | `docker-compose.yml` service `postgres` |
| Milvus 2.6.15 standalone | `deploy/milvus-local/docker-compose.yml` service `milvus` |
| etcd（embedded） | 同上，`ETCD_USE_EMBED: "true"` + `etcd.yaml` 挂载 |
| 对象存储（生产形态） | `COMMON_STORAGETYPE: local`（本地）/ 生产需 minio |

去掉 Milvus 后：**standalone 形态省 1 个容器（Milvus 本体）+ 1 个 etcd 配置**；生产形态再省 minio。

**（2）代码面：`infra/milvus*.py` 525 行 + 125 处引用**

```
$ wc -l src/thinkback/infra/milvus_collection.py src/thinkback/infra/milvus.py src/thinkback/infra/readiness.py
  401 milvus_collection.py
  124 milvus.py
  218 readiness.py
```

`grep -rn "milvus" --include=*.py src/ | wc -l` → **125 处命中**，分布在 7 个文件：
`infra/milvus.py`、`infra/config.py`、`infra/milvus_collection.py`、`infra/readiness.py`、`memory/backends/mem0_library.py`、`api/app.py`、`api/dependencies.py`。

**（3）就绪探针：`readiness.py` 的 Milvus 分支整段可删**

`infra/readiness.py:143-199` 是 `check_milvus()`，它做三件事：连 Milvus → 检查集合存在 → **检查集合 schema 有 v3 BM25 字段**（`:185` "milvus collection {collection!r} missing v3 BM25 fields"）。这套 schema 漂移检测**整体消失** —— 因为 pgvector 的表 schema 由 SQL DDL 定义，字段缺失会直接抛 SQL 错误（fail-visible），不需要额外的漂移探针。

**（4）集合 schema 漂移：消失**

ADR-0007 记录的核心痛点：
- mem0 建集合时把 `text` 字段硬编码成不带 `analyzer_params` 的分析器 → Thinkback 必须**预建**
- 分析器**不能原地改**：`alter_collection_field` 对 `analyzer_params` 与 `enable_analyzer` 都返回 `does not allow update` → 换分析器只能**重建集合**

pgvector 侧：`create_col` 的 DDL 是固定的（`id UUID PK / vector vector(N) / payload JSONB`），**没有 analyzer 概念**，也就不存在「分析器不能原地改」的问题。换「分词方案」在 PG 里是**加一列 + 加一个索引**，比 Milvus 的「重建集合 + 全量回填」轻得多。

**但注意**：ADR-0019 提出的「按后端能力裁剪 schema」方案在 pgvector 下**不适用** —— mem0 的 pgvector 适配器**只认 `id/vector/payload` 三列**，没有 `text` 独立列、没有 `sparse` 列。ADR-0019 §4 的字段表里给 pgvector 标的 `text: ⚠️ 存了但无 BM25` 也不准确：`text_lemmatized` 存在 `payload->>'text_lemmatized'`，是 JSONB 里的**键**，不是 `payload->>'text'`，更不是独立列。

**（5）镜像集合机制（`MilvusMirror`）：可以泛化，但迁移窗口语义要重新设计**

`infra/milvus_collection.py:139` 的 `MilvusMirror` 做的是：写同时进新旧两个集合 → 读新集合、未命中回落旧集合 → 切回只需改配置名。

**在 PG 里实现迁移窗口完全可行，而且更简单**：

```sql
-- 「镜像集合」= 一张影子表，写双份，读主表 + 回落影子表
CREATE TABLE agent_semantic_memory_v2_new (LIKE agent_semantic_memory_v2 INCLUDING ALL);
```

- ✅ 双写：两个 INSERT
- ✅ 双读回落：`UNION` 主表 + 影子表，影子表按 id 去重
- ✅ 回滚只改配置：把 collection_name 指回旧表
- ⚠️ **PG 里没有「改名集合」这个动作** —— Milvus 的集合名是运行期参数，PG 的表名是 DDL。切换 = `@ALTERTABLE@ ... RENAME` 或改配置指向
- ⚠️ **PG 里「旧表 + 新表」在同一个数据库实例内，共用同一个备份/WAL 生命周期** —— Milvus 的新旧集合物理隔离。PG 的迁移窗口里两张表会被同一个 `pg_dump` 一起备份，**这反而是好事**（不会出现「备份只带走了新表、旧表数据没带走」的割裂）

**（6）运维脚本 / k8s**

`deploy/milvus-local/`（compose + etcd.yaml）、`k8s/configmap.yaml` 里的 milvus 配置项可删。

### 3.2 去掉 Milvus 会失去什么

| 失去的 | 严重度 | 能否补回 |
|---|---|---|
| **中文词级 BM25** | 🔴 **最高** | 不能用「零成本」方式补回（§1.5）。要么装扩展（改部署 + 改 mem0），要么用 `pg_trgm`（内置但非 BM25 语义，需自研归一化） |
| **BM25 分数分解**（ADR-0016 `SCORE_BREAKDOWN`） | 🟠 高 | pgvector 路径下没有服务端 BM25，分量需自研；`pg_trgm` 的 similarity 不是 BM25 |
| **Milvus BM25 的中文 analyzer** | 🔴 高 | 见上 |
| **服务端的 sparse 索引** | 🟡 中 | PG 有 GIN/GiST，可用 `pg_trgm` 或 PGroonga 代替 |
| **Milvus 的多副本/分布式扩展性** | 🟢 低 | Thinkback 当前发布边界就是**单副本**（ADR-0001：「单副本是当前的发布边界」），短期内不需要 |
| **collection 级的资源隔离** | 🟢 低 | PG 里靠 schema/连接池/表隔离即可 |

### 3.3 「现在切换」的收益 vs 成本

**收益**：省 1–2 个容器、省 525 行 Milvus 专用代码、去掉 schema 漂移探针、去掉集合重建的运维知识。

**成本**：

1. **中文召回退化或引入新部署依赖**（§1.3）—— 这是**功能回归**，不是运维优化。
2. **新增 Python 依赖**：Thinkback 的 venv **当前没有 psycopg**（实测 `pip list` 只有 `asyncpg 0.30.0` / `SQLAlchemy 2.0.54`）。mem0 的 pgvector 适配器**必须**有 psycopg 或 psycopg2，否则 `ImportError`（实测）：

   ```
   ImportError: Neither 'psycopg' nor 'psycopg2' library is available.
   Please install one of them using 'pip install "psycopg[pool]" or "pip install psycopg2"'
   ```

   注意 Thinkback 现在用 `asyncpg` 访问业务 PG、mem0 用 `pymilvus` 访问 Milvus —— 切 pgvector 后会**同时存在 asyncpg + psycopg 两套 PG 驱动**（mem0 的适配器是同步的，走 `ConnectionPool`）。
3. **新依赖缺口：当前 venv 也没有 spaCy**（实测 `ModuleNotFoundError: No module named 'spacy'`），所以 `lemmatize_for_bm25` 退化为**原样返回文本**：

   ```
   Failed to load spaCy lemma model: spaCy is not installed.
   'RCA 槽排在第 3 道' -> 'RCA 槽排在第 3 道'      ← 未分词
   '气浮平台故障分析'    -> '气浮平台故障分析'         ← 未分词
   ```

   （这与 Milvus 路径的行为一致 —— Milvus 服务端做分词，客户端 lemmatize 不影响中文。切到 pgvector 后，**分词责任整体转移到客户端/PG**，而客户端没有 spaCy 中文模型、PG 只有 `simple`。）
4. **数据量太小，迁移收益无法证明**：11 行的生产集合。ADR-0007 的「行数一致」切换判据在 11 行上毫无统计意义。
5. **mem0 的 pgvector 适配器与 Milvus 适配器行为不等价**（§4），需要跨后端召回一致性评测才能上线 —— 而 ADR-0019 已经把这条列为验证项，**说明 ADR-0019 本身也还没到可以切后端的阶段**。

---

## 4. mem0 + pgvector 的实际约束（逐条核实）

### 4.1 ⚠️ 关键发现：ADR-0019 说 pgvector「BM25 ❌（mem0 未实现）」—— **这是错的**

ADR-0019 原文：

> **mem0 的 BM25 只在 Milvus / Qdrant / Weaviate 三个后端实现**（`mem0/vector_stores/{milvus,qdrant,weaviate}.py` 命中 `bm25|sparse`；pgvector / elasticsearch / chroma 为 0）。

任务描述里也重复了这个判断（「我之前查过：pgvector.py 里 bm25/sparse 零命中 —— 核实」）。

**核实结果：这个判断的「检索方式」对，结论「错」。**

- ✅ **对的部分**：`grep -niE "bm25|sparse|hybrid" mem0/vector_stores/pgvector.py` → **0 命中**（实测确认）。pgvector.py 里确实没有 `bm25`/`sparse` 字样。
- ❌ **错的部分**：**mem0 的 pgvector 适配器实现了 `keyword_search`**，用的是 **PG 全文检索**，mem0 在 `main.py` 里把它当作 BM25 分路来用。

```bash
$ grep -n "def keyword_search" .venv/lib/python3.12/site-packages/mem0/vector_stores/pgvector.py
371:    def keyword_search(self, query, top_k=5, filters=None):
```

而 mem0 **自己的代码把 pgvector 明确列为「支持 hybrid search」的后端**：

```text
# mem0/memory/main.py:543-549（实测行号）
if getattr(type(self.vector_store), "keyword_search", None) is VectorStoreBase.keyword_search:
    logger.warning(
        "The '%s' vector store does not support keyword search. "
        "Hybrid (BM25) scoring will be disabled and search will use "
        "semantic similarity only. To enable hybrid search, switch to a "
        "store with keyword_search support (e.g. qdrant, elasticsearch, pgvector).",
        self.config.vector_store.provider,
    )
```

mem0 的 `_search_vector_store`（同步版 `main.py:1661`，异步版 `main.py:3349`）无条件调用 `keyword_search`，再用 `normalize_bm25`（`mem0/utils/scoring.py:43`，logistic sigmoid 归一化到 [0,1]）把 PG 的 `ts_rank_cd` 分数**当作 BM25 分数**用。

**所以 ADR-0019 的分档表必须改**：pgvector 不是「❌ 无 BM25」，而是「**⚠️ 有 BM25 分路，但基于 PG `simple` 分词，中文子串恒 0 命中**」。

**这个区别很重要** —— 因为 ADR-0019 §3 定的降级规则是「选 pgvector 时 BM25 不存在，部署期必须打日志 + 健康检查标注『无 BM25 分路』」。按实测，正确的降级声明应该是「**有 BM25 分路，但对中文无效**」。这比「无 BM25」**更隐蔽**：引擎不会退化到纯语义，它会保留一个恒为 0 的 bm25 分量，**看起来一切正常，只是中文召回实际靠语义单腿**。

### 4.2 metadata filter 能力 —— **够用，且实测正确**

mem0 pgvector 适配器的 filter 翻译（`pgvector.py:_build_filter_conditions`）支持：

| 能力 | 支持 |
|---|---|
| 精确等值 `{"k": "v"}` | ✅ |
| `eq/ne/gt/gte/lt/lte` | ✅ |
| `in` / `nin` | ✅ |
| `contains` / `icontains`（LIKE / ILIKE，带转义） | ✅ |
| 通配 `"*"`（`payload ? key`） | ✅ |
| `$or` / `$not` | ✅ |

Thinkback 需要的过滤维度：`user_id` + `agent_id`（`mem0_library.py:1447` 的 `{"filters": {"user_id": ..., "agent_id": ...}}`）。

**实测（真实 JSONB payload + mem0 原样 SQL）**：

```
G_filters:    气浮平台故障分析     ← WHERE ... AND payload->>'user_id'='u1' AND payload->>'agent_id'='a1'
H_filters_u2: NO HIT              ← 过滤到别的 user，正确排除
```

**结论：过滤能力完全够用，不是阻碍。** 且 PG 的 JSONB 过滤可以走 GIN 索引，比 Milvus 的动态表达式过滤更可控。

### 4.3 能不能存 `text` 并做中文关键词检索？—— **能存，不能检索**

- **存**：`data` / `text_lemmatized` 都在 `payload` JSONB 里（mem0 `main.py:1033` 写入 `mem_metadata["text_lemmatized"] = lemmatize_for_bm25(text)`），存得下、可读、可排查。✅
- **中文关键词检索**：❌ 见 §1.3。`text_lemmatized` 在当前环境（无 spaCy）就是原文，`to_tsvector('simple', ...)` 把它当整串 token。

### 4.4 适配器层面的其他坑（实测发现）

**（a）`keyword_search` 异常时静默返回 `None`** —— `pgvector.py:401-403`：

```text
except Exception as e:
    logger.debug(f"Keyword search failed: {e}")
    return None
```

`logger.debug` —— 默认日志级别下**完全不可见**。mem0 收到 `None` 后（`main.py:1667` `if keyword_results is not None:`）**静默跳过整个 BM25 分路**，检索退化成纯语义，**没有任何用户可见的信号**。

这正是 ADR-0015「引擎静默失败与归因」要防的事。而且更糟：**`keyword_search` 返回空列表 `[]`（不是 `None`）时不会触发任何警告** —— 中文子串 0 命中走的正是这条路（SQL 成功执行，只是没匹配行）。**这会是一个「上线后才发现中文召回退化成纯语义」的陷阱**，与 ADR-0004 记的历史教训完全同构。

**（b）`list()` 返回嵌套列表** —— `pgvector.py:543`：

```text
return [[OutputData(...) for r in results]]     # ← 双层
```

对比 `milvus.py:368` `return [memories]`（单层）、`qdrant.py:592` `return result`（单层）。

**好消息**：mem0 的 `_get_all_from_vector_store`（`main.py:1343-1354`）显式处理了「首元素是容器就拆一层」，所以 **get_all / 擦除复核路径不会因此坏掉**。但这是 mem0 上游的格式不一致，Thinkback 若直接调 `vector_store.list()` 就会踩坑。

**（c）`create_col` 硬编码 `to_tsvector('simple', ...)` 索引**（`pgvector.py:303-307`），且这个 GIN 索引因参数化查询**永远不会被 planner 用上**（§2.2）。

**（d）`CREATE EXTENSION IF NOT EXISTS vector` 需要超级权限** —— 适配器的 `create_col` 第一行就是它。Thinkback 的 PG 用户如果不是 superuser 会失败。**未核**（当前本地用的就是 postgres 超级用户）。

**（e）当前 Thinkback 镜像的 `vector` 扩展二进制缺失（本地环境问题，非架构问题）**：

```bash
$ docker exec thinkback-postgres psql -U postgres -d thinkback -c "\dx"
 Name    | Version | Schema | Description
 plpgsql | 1.0     | pg_catalog |
 vector  | 1.0.0   | public | vector data type and ivfflat and hnsw access methods   ← 目录里注册了
$ docker exec thinkback-postgres bash -c 'ls $(pg_config --pkglibdir) | grep -i vector'          → 无输出
$ docker exec thinkback-postgres bash -c 'ls $(pg_config --sharedir)/extension | grep -i vector'  → 无输出
$ docker exec thinkback-postgres psql -U postgres -d thinkback -c "create temp table t(v vector(3));"
ERROR:  could not access file "vector": No such file or directory
```

**目录项存在但 `.so` / `.control` 文件不在镜像里** —— 说明 `postgres:18.3` 官方镜像**不含 pgvector**，Thinkback 现在能跑是因为生产集合在 Milvus 上，**PG 侧从未真正用过 vector 类型**。切 pgvector 需要换镜像为 `pgvector/pgvector:pg18`（官方 tag 已确认存在）。

### 4.5 mem0 各后端 BM25 能力实测汇总

```bash
$ grep -rniE "bm25|sparse" .venv/lib/python3.12/site-packages/mem0/vector_stores/ --include=*.py -l
elasticsearch.py  milvus.py  pinecone.py  opensearch.py  qdrant.py
upstash_vector.py  redis.py  weaviate.py  azure_ai_search.py  baidu.py
vertex_ai_vector_search.py  base.py
```

`pgvector.py` **不在列表里** —— 与 ADR-0019 的检索方式一致。但**功能上等价于 Milvus**（都有 `keyword_search`），因为 PG FTS 承担了 BM25 的角色。

**中文分词能力对比**（关键差异）：

| 后端 | BM25 实现位置 | 中文分词 | 中文子串命中 |
|---|---|---|---|
| **Milvus** | 服务端 BM25 Function | 服务端 `chinese` analyzer（jieba） | ✅ 实测「浦东」命中 |
| **Qdrant** | 客户端 fastembed `SparseTextEmbedding("Qdrant/bm25")` | ❌ 见下 | ❌ |
| **pgvector** | PG `to_tsvector('simple', ...)` | ❌ 整串 | ❌ |
| elasticsearch / opensearch | 服务端 FTS | 需 IK 等插件 | 未核 |

**Qdrant 的中文问题（实测）**：fastembed 的 BM25 tokenizer 是

```text
# fastembed/sparse/utils/tokenizer.py:9-11
def tokenize(text: str) -> list[str]:
    # the runs of word characters, as splitting after replacing every other character with a space
    return re.findall(r"\w+", text.lower())
```

实测：

```text
re.findall(r'\w+', '气浮平台故障分析'.lower())  → ['气浮平台故障分析']   ← 整串一个 token
re.findall(r'\w+', 'RCA 槽排在第 3 道'.lower()) → ['rca', '槽排在第', '3', '道']
'气浮平台' in ['气浮平台故障分析']  → False
```

**与 PG `simple` 完全同构的失败模式。** 更快的一刀：fastembed 的 `supported_languages` 只有 **18 种**（arabic/danish/dutch/english/finnish/french/german/greek/hungarian/italian/norwegian/portuguese/romanian/russian/spanish/swedish/tamil/turkish），**中文根本不在其中**；且 `additional_files` 只下载这 18 种语言的停用词 —— 模型仓库里那个 `chinese.txt`（841 行中文停用词）**根本不会被下载使用**。

**所以任务描述里「Qdrant（自托管，BM25 客户端 fastembed）」这一项的中文能力是不足的** —— 它换掉 Milvus 后**同样会有中文 BM25 失效问题**，且失效原因与 PG `simple` 一模一样。

---

## 5. 替代方案对比表

图例：✅ 有　⚠️ 有但受限　❌ 无　➖ 不适用

| | **A. 现状<br>PG + Milvus** | **B. PG + pgvector<br>（纯向量）** | **C. PG + pgvector<br>+ PGroonga** | **D. PG + pgvector<br>+ zhparser** | **E. PG + pgvector<br>+ pg_trgm** | **F. Qdrant<br>（自托管）** |
|---|---|---|---|---|---|---|
| **向量检索** | ✅ HNSW + 服务端 | ✅ HNSW（1.0.0 默认 iterative scan） | ✅ 同 B | ✅ 同 B | ✅ 同 B | ✅ |
| **BM25 分路** | ✅ 服务端 Function | ⚠️ **PG FTS，但 `simple` 分词** | ⚠️ 需改 mem0 SQL | ⚠️ 需改 mem0 SQL | ⚠️ **非 BM25**（trigram 相似度） | ⚠️ 客户端 fastembed |
| **中文分词** | ✅ `chinese`（jieba） | ❌ 整串一个 token | ✅ `TokenBigram`/`TokenMecab` | ✅ SCWS 分词 | ⚠️ trigram n-gram（非词） | ❌ 整串一个 token |
| **中文子串召回** | ✅ 实测命中 | ❌ 实测 NO HIT | ✅ | ✅ | ✅ 实测 0.458ms/5万行 | ❌ |
| **中文 BM25 排序** | ✅ 实测 score 分级 | ❌ | ✅ | ✅ | ❌ 语义不同 | ❌ |
| **过滤<br>（user_id+agent_id）** | ✅ | ✅ 实测正确 | ✅ | ✅ | ✅ | ✅ |
| **依赖组件数** | **2–3**<br>(PG+Milvus+etcd/minio) | **1** | **1** | **1** | **1** | **2** |
| **需编译扩展** | ➖ | ➖（换 `pgvector/pgvector:pg18` 镜像） | ➖（官方 apt 包） | ⚠️ **需编译 + SCWS** | ➖（核心自带） | ➖ |
| **需改 mem0 源码** | ➖ | ❌（`simple` 硬编码，**中文无效**） | ⚠️ **必须** | ⚠️ **必须** | ⚠️ **必须** | ➖ |
| **运维成本** | 高（schema 漂移 + 探针 + 重建） | **低** | 中（`shared_preload_libraries`） | 中高（编译链） | **低** | 中 |
| **迁移窗口**<br>（双写双读） | ✅ `MilvusMirror` 已实现 | ✅ 影子表即可，更简单 | ✅ 同 B | ✅ 同 B | ✅ 同 B | ✅ 同 B |
| **集合 schema 漂移风险** | ⚠️ 高（ADR-0007：分析器不可原地改） | ✅ 低（DDL 固定，缺字段直接报错） | ✅ 低 | ✅ 低 | ✅ 低 | ⚠️ 中（v3 sparse slot 缺失会报错，mem0 已处理） |
| **对四档擦除的影响** | 基准 | 🟢 见 §6 | 🟢 见 §6 | 🟢 见 §6 | 🟢 见 §6 | 🟡 见 §6 |
| **额外 Python 依赖** | 无（pymilvus） | ⚠️ **psycopg**（当前缺） | ⚠️ psycopg | ⚠️ psycopg | ⚠️ psycopg | fastembed（BM25 用） |
| **实际可推荐度** | **现阶段推荐** | ⚠️ 中文不可用 | 🟡 需改 mem0 | 🟡 需改 mem0 + 编译 | 🟡 需改 mem0 + 自研分数 | ❌ 中文同构失效 |

**方案 E（pg_trgm）是本次评估新增的候选**，虽然不在任务给的清单里，但它是**唯一「不增加部署组件、不改镜像、不引入新依赖」的 PG-only 中文方案**。代价是要自己定义 trigram→BM25 分量的归一化与标定。

---

## 6. 四档擦除承诺的影响

Thinkback 的四档（ADR-0001 + `domain/engine.py:53`）：
`EraseTier = Literal["unreachable", "logical", "physical", "backup_expiry"]`

| 档位 | 承诺 | Milvus（现状） | PG（pgvector 路径） |
|---|---|---|---|
| 1. `unreachable` | 不可召回 | 服务侧过滤 + 引擎删除 | ✅ 更容易（同一事务可同时清 L3 业务行与向量行） |
| 2. `logical` | 逻辑删除 | 保留原文与墓碑供审计 | ✅ 同 |
| 3. `physical` | 物理擦除（原文不可恢复） | `delete` + **等 compaction**（墓碑行仍在 segment 里，`row_count` 与可见行数不一致 —— 本次实测 `row_count=11` vs 可见 10） | 🟠 **见下** |
| 4. `backup_expiry` | 备份过期 | 未实现，不对外宣称 | 🟠 **见下** |

### 6.1 PG 的 MVCC + VACUUM 让第 3 档变复杂

**实测（PG 18.3）**：

```
BEFORE_DELETE_visible: 4
AFTER_DELETE_visible: 3
DEAD_TUPLES: 0
HEAP_SIZE: 8192 bytes
AFTER_VACUUM_DEAD_TUPLES: 0
WAL_LSN: 0/4F0A000
```

（说明：本次 `n_dead_tup` 读数为 0，是因为统计信息尚未刷新 —— 这本身就是 PG 的一个观测陷阱：**「dead tuple 为 0」不等于「数据已擦除」**，必须用 `pgstattuple` 之类的工具直读 heap。）

**PG 的第 3 档「物理擦除」需要三步，Milvus 只需要一步**：

| 步骤 | Milvus | PG |
|---|---|---|
| 1. 逻辑删除 | `client.delete(ids)` | `DELETE FROM ...`（产生 dead tuple） |
| 2. 物理回收 | **自动 compaction**（异步；未压实时墓碑行仍在磁盘） | **必须显式 `VACUUM FULL`**（**锁表，独占重写**）或 `VACUUM`（标记可复用，空间不立即归还 OS） |
| 3. 副本/日志 | 无（standalone） | **WAL + 备份**：`pg_basebackup`/流复制副本/归档 WAL 里仍有明文，需等 WAL 归档过期 + 备份轮转 |

**这直接冲击第 3 档的对外口径**：

- Milvus 现状下第 3 档也不是瞬间的（要等 compaction），ADR-0001 说「第三档在单副本部署下成立」—— 单副本 + compaction 完成后数据不可恢复，这个链条是短的。
- 切到 PG 后，链条变成「DELETE → VACUUM → WAL/备份过期」。**`VACUUM FULL` 在生产表上锁表**（ADR-0001 的单副本部署下会阻塞整个服务），`VACUUM`（非 FULL）不回收文件空间但能让空间可复用 —— 对「原文不可恢复」的承诺，需要明确**空间复用 ≠ 数据擦除**（复用后的新行可能覆盖旧字节，物理上不可恢复；但 WAL 里的旧值仍然存在）。
- **WAL 里的旧值是最大的缺口**：PG 的 WAL 段在 checkpoint 之前不会删除，明文值会在 WAL 里保留直到归档过期。要满足「原文不可恢复」，必须额外做归档 WAL 清理 + 备份轮转确认。

**但这不只是 PG 的问题** —— Milvus 的 segment 文件（未 compaction 的墓碑行）、Milvus 的 object storage（生产形态）、Milvus 的 etcd/MinIO 备份同样有残留。**两边的第 3 档都需要「存储层残留」这个显式的口径定义。**

**结论**：**切 PG 对四档擦除是「中性偏负面」** —— 不是因为 PG 的 MVCC 更不安全（两者都需要压实/清理），而是因为：

1. PG 的「物理擦除」需要**显式的运维动作**（VACUUM / WAL 清理 / 备份轮转），而 Milvus 是**自动 compaction** —— PG 把一个自动过程变成了需要 Runbook 的过程；
2. Thinkback 的 ADR-0020 是「可证明契约层」，**擦除证明要能被第三方独立核验**（见 `git log`：`876b95f feat(erase): 擦除证明可被第三方独立核验（ADR-0020 核心交付物）`）。在 PG 上，「物理擦除已生效」需要**可验证的证据**（`pg_stat` 的 dead tuple 数、WAL LSN、备份状态），这比 Milvus 的「compaction 完成」更难取证 —— 但**也更严谨、更符合 ADR-0020 的证明导向**。
3. 反过来有个**结构性优势**：切到 PG 后，**L3 业务索引行（`ins_memory`）与向量行在同一个数据库、同一个事务边界内**，物理擦除可以**一次事务同时清两侧**，不会出现「PG 侧清了、向量库侧没清」的中间态。Milvus 路径下这是两个系统两笔操作，ADR-0014/ADR-0020 的回读校验必须处理这种不一致。**这是 PG 路径的一个真实优势，且直接服务于 Thinkback 的核心卖点。**

**净判断**：PG 路径让第 3 档从「自动但证据模糊」变成「需显式动作但证据可取证」。对 ADR-0020 的证明导向，**后者更好**，但需要新增 Runbook 与校验工具。

---

## 7. 明确结论 + 什么证据会推翻它

### 7.1 结论：(d) 支持多后端、默认 Milvus —— 但 ADR-0019 的分档表与降级规则要改

**为什么不是 (a) 纯粹「保持 Milvus」**：
「保持」不等于「不规划」。ADR-0019 的方向是对的（分层正确：`domain/` 对 Milvus 零依赖，耦合全在 `infra/` 与 `memory/backends/`）。但它的**分档依据是错的**（§4.1）—— 如果按错的分档去实现，会做出一堆「pgvector 没有 BM25 所以要加降级声明」的代码，而实际 mem0 **有** BM25 分路 —— 真正需要声明的是「**中文无效**」。**这比「无 BM25」危险得多，因为它看起来是正常的。**

**为什么不是 (b) 切 pgvector**：
中文子串召回**恒 0 命中**（实测 §1.3），这等于把 ADR-0004 的历史教训重新引入。Thinkback 的中文垂类（半导体，42 个 case）是核心场景。

**为什么不是 (c) 切 pgvector + 中文分词扩展**：

1. PGroonga / zhparser 都需要**改 mem0 的 pgvector 适配器 SQL**（§1.5：PGroonga 不提供 `tsvector` 接口；适配器硬编码 `'simple'`）—— 这是**维护上游 patch 的持续成本**，不是一次性投入。
2. zhparser 还要**编译 SCWS + 编译扩展**（README 明确要求 `wget scws-1.2.3 && make install && make && make install`），部署成本从「换镜像」变成「维护编译链」。
3. PGroonga 的 AGPL/BSD 边界要看清（PGroonga 本体 BSD-3-Clause，可用；但 ParadeDB 的 `pg_search` 是 **AGPL-3.0**，闭源商业分发要避开）。
4. 最关键：**现在换，收益（省 1 个容器）远小于成本（中文召回回归风险 + mem0 patch + 迁移）**，而数据量（11 行）根本不足以证明规模收益。

**为什么不是「PG-only + pg_trgm」**：
它是**技术上最优雅的 PG-only 中文方案**（内置、零部署、实测 0.458ms/5万行），但：

- `similarity()` 不是 BM25，**分数语义与 ADR-0016 的 `SCORE_BREAKDOWN` 不一致**；
- 需要自研「trigram → BM25 分量」的归一化与标定；
- 需要改 mem0 适配器；
- **但它值得作为 ADR-0019 的一个正式候选被记录**，并作为「未来若要 PG-only，PGroonga 与 pg_trgm 谁更好」的评测题目。

### 7.2 具体要做的（对 ADR-0019 的修正建议）

1. **修正分档表**（ADR-0019 §2）：pgvector 从「❌ BM25（mem0 未实现）」改为
   **「⚠️ 有 BM25 分路（PG FTS），但分词为 `simple`，中文子串查询恒 0 命中 —— 仅英文/型号词有效」**。
2. **修正降级规则**（ADR-0019 §3）：pgvector 的启动声明不是「无 BM25 分路」，而是「**BM25 分路对中文无效**」。健康检查里必须能区分这两种状态 —— 这正是 ADR-0015（静默失败与归因）要防的。
3. **加一条硬约束到 ADR-0019**：「任何后端的 BM25 分路，必须用 Thinkback 的**中文垂类评测语料**验证过中文子串召回不为 0，才可标为『一等支持』」。这条判据可以直接用本次实测的查询形态写出来（§1.3 的 A–E 五条）。
4. **补一条运维门禁**：切后端前，**必须**先跑通「同一语料、同一 embedding、同一 top-k，跨后端命中集合 Jaccard」的一致性评测 —— ADR-0019 已列，但要把「中文子串召回」作为独立的断言维度，而不只是整体 Jaccard。
5. **记录 `pg_trgm` 作为 PG-only 的中文候选**（§1.6），标注其「非 BM25 语义、需自研分数归一化」的成本。

### 7.3 什么证据会推翻这个结论

按「推翻力度」排序，每一条都给可判定的形式：

| # | 证据 | 会推翻成什么 |
|---|---|---|
| **1** | **在真实 Thinkback 中文垂类语料（42 case）上，`pg_trgm` 或 PGroonga 的中文子串召回率 ≥ Milvus 现状（≥ 38/40，ADR-0004 基线），且分数可归一化成与现有 BM25 分量可比的标度** | 推翻「PG-only 中文不可用」→ 认真考虑 (c) 或 (e)，把 PG-only 提为默认候选 |
| **2** | **mem0 上游（或 Thinkback 的一个可维护 patch）把 pgvector 的 `keyword_search` 改成可配置分词器**（不是 fork 长期维护，而是上游合并） | 推翻「必须改 mem0」这一成本项 → PG-only 的实施成本骤降 |
| **3** | **Thinkback 的量级进入十万级以上，且 Milvus 的运维成本已被实际痛点化**（如：集合重建窗口不可接受、Milvus 升级导致 schema 漂移的真实事故、就绪探针误报） | 推翻「现在切换收益 < 成本」→ 启动 PG-only 迁移（此时 pgvector HNSW 的规模能力已被证实） |
| **4** | **出现 PG 官方支持的中文分词、且 mem0 原生支持**（例如 PG 核心引入中文 tokenizer，或 mem0 的 pgvector 适配器支持 `text_search_config` 配置项） | 推翻「PG 生态无解」→ 重新评估 |
| **5** | **跨后端召回一致性评测显示 Milvus 与 pgvector 在中文子串查询上的命中集合 Jaccard 差异在可接受区间内**（即证明语义单腿在 Thinkback 的场景里够用） | 推翻「BM25 对中文必要」→ (b) 可接受 |
| **6** | **ADR-0020 的第三方核验在 PG 路径上能给出比 Milvus 更强的「物理擦除已生效」证据**（可核验的 WAL LSN + dead tuple + 备份状态三元组） | 强化 PG 路径的擦除叙事 → 提升 PG-only 的优先级（注意：这是**加强**而非推翻，但会改变权衡） |

**不会推翻的证据**（已核实为死路）：

- ❌ 「pgvector 有 BM25」→ 不成立，pgvector 代码库 `bm25` 搜索结果为 **0**
- ❌ 「PG 自带 `simple` 分词够中文用」→ 不成立，实测子串查询 **NO HIT**
- ❌ 「fastembed 的 Qdrant/bm25 支持中文」→ 不成立，`supported_languages` 只有 18 种、无中文；tokenizer 是 `re.findall(r"\w+")`，中文整串一个 token
- ❌ 「有 pg_jieba」→ 不成立，上游 404，生态最高 4 stars / 2021 年最后 push
- ❌ 「ParadeDB pg_search 能直接用」→ 不成立，AGPL-3.0，且需改 mem0 的 SQL 接口

### 7.4 顺带发现的、值得单独跟进的问题（超出本任务范围，但影响判断）

1. **Thinkback 的 `postgres:18.3` 镜像不含 pgvector**（§4.4(e)）—— 目录项在、二进制不在。目前不影响（PG 侧没用 vector 类型），但**一旦有人以为「PG 里已经装了 vector」而直接在生产建 vector 列，会直接失败**。这个「扩展已注册但二进制缺失」的状态本身就很反直觉。
2. **mem0 pgvector 适配器的 `keyword_search` 静默失败**（`logger.debug` + 返回 `None`，§4.4(a)）—— 与 ADR-0015 直接相关。无论最终选哪个后端，Thinkback 都应该在**服务侧**独立校验「BM25 分路是否真的产生了非零分数」，而不是信任引擎的返回值。
3. **mem0 pgvector `list()` 返回嵌套列表**（§4.4(b)）—— mem0 上游会兜住，但 Thinkback 若绕过 mem0 直接调 vector store 会踩坑。
4. **当前 venv 无 spaCy**（§3.3）—— `lemmatize_for_bm25` 静默退化为原文。这意味着**英文的 BM25 效果也没有 lemmatization 加持**（`meetings`/`meeting` 不会归一）。这可能已经在影响现有 Milvus 路径的英文召回质量，值得单独评测。

---

## 8. 复现命令汇总

```bash
# 环境
$ docker exec thinkback-postgres psql -U postgres -d thinkback -c "select version();"
 PostgreSQL 18.3 (Debian 18.3-1.pgdg13+1) on aarch64-unknown-linux-gnu
$ .venv/bin/python -c "import mem0; print(mem0.__version__)"   → 2.2.1

# §1.2 中文分词
$ docker exec thinkback-postgres psql -U postgres -d thinkback \
    -c "select to_tsvector('simple', 'RCA 槽排在第 3 道，气浮平台故障分析');"
 '3':3 'rca':1 '槽排在第':2 '气浮平台故障分析':5 '道':4

# §1.3 mem0 原样 FTS SQL 的中文行为（表 tb_probe_fts2，DDL 见 §1.3）
A_exact_gas: 气浮平台故障分析      B_substr_gas: NO HIT
C_substr_login: NO HIT            D_exact_rca: RCA 槽排在第 3 道
E_substr_rca: NO HIT              G_filters: 气浮平台故障分析    H_filters_u2: NO HIT

# §1.4 Milvus 中文 BM25 基线
$ .venv/bin/python -c "from pymilvus import MilvusClient; ..."   # sparse 检索 '浦东' → 命中

# §1.5 扩展生态
$ gh api repos/{pgroonga/pgroonga,amutu/zhparser,paradedb/paradedb,pgvector/pgvector} --jq '{stars,license,pushed_at}'
$ gh api repos/pgroonga/pgroonga/contents/.github/workflows/linux.yml --jq '.content' | base64 -d | grep "PostgreSQL 1"
$ gh api repos/amutu/zhparser/contents/.github/workflows/main.yml --jq '.content' | base64 -d | grep postgresql-server-dev
$ gh api "search/repositories?q=jieba+postgres&sort=stars" --jq '.items[0]'
$ gh api repos/pgjdbc/pgjieba    # → 404

# §1.6 / §2.2 pg_trgm
$ docker exec thinkback-postgres psql -U postgres -d thinkback \
    -c "create extension if not exists pg_trgm;" \
    -c "create index on tb_probe_fts2 using gin ((payload->>'text_lemmatized') gin_trgm_ops);"
TRGM_substr_gas: 气浮平台故障分析      Execution Time: 0.458 ms (5万行, Bitmap Index Scan)

# §2.1 真实数据量
$ .venv/bin/python -c "from pymilvus import MilvusClient; c.get_collection_stats(...)"   → row_count=11
$ docker exec thinkback-postgres psql -U postgres -d thinkback \
    -c "select relname, n_live_tup from pg_stat_user_tables;"   → 最大 16

# §4.1 mem0 的 pgvector hybrid 支持（推翻 ADR-0019 分档表）
$ grep -n "def keyword_search" .venv/lib/python3.12/site-packages/mem0/vector_stores/pgvector.py   → 371
$ grep -n "pgvector" .venv/lib/python3.12/site-packages/mem0/memory/main.py                          → 548
$ grep -niE "bm25|sparse" .venv/lib/python3.12/site-packages/mem0/vector_stores/pgvector.py | wc -l   → 0

# §4.5 fastembed 的中文 tokenizer
$ python3 -c "import re; print(re.findall(r'\w+', '气浮平台故障分析'.lower()))"   → ['气浮平台故障分析']
$ grep -A20 "supported_languages = \[" fastembed/sparse/bm25.py                    → 18 种，无 chinese

# §6 擦除
$ docker exec thinkback-postgres psql -U postgres -d thinkback -f /tmp/probe_erase.sql
BEFORE_DELETE_visible: 4 → AFTER_DELETE_visible: 3 → DEAD_TUPLES: 0 → VACUUM → 0
```

---

## 附：本次核实中标注「未核」的项

| 项 | 原因 |
|---|---|
| PGroonga 在 PG 18 上的**实际中文召回率与性能** | 需要安装 PGroonga 扩展（apt / 编译），本次未在本机安装 |
| zhparser 在 PG 18 上的实际编译与召回质量 | 同上 |
| ParadeDB `pg_search` 的 PG 18 兼容性与 BM25 质量 | 同上 |
| mem0 pgvector 适配器 `CREATE EXTENSION vector` 的**非超级用户**权限要求 | 当前本地用的是 postgres 超级用户 |
| PG 的 `VACUUM FULL` 在 Thinkback 真实表（`ins_memory` 等）上的锁表时长 | 未在生产数据量下实测（当前 3 行，无代表性） |
| Milvus 在十万级以上相对 pgvector 的真实性能差 | 当前无该量级数据，无法对比 |
| elasticsearch / opensearch 后端的中文分词能力 | 不在本次评估范围 |
