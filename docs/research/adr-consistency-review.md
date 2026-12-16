# ADR 一致性评审：0016 / 0018 / 0019 / 0020

> 评审日期：2026-12-16
> 评审范围：四份核心 ADR 之间的自洽性、所承诺能力是否可实现、与 `src/thinkback/` 实现的偏差
> 评审方式：**读代码 + 跑代码**。本文每条结论都有 `文件:行号` 引用；标「实测」的结论附了复现脚本与实际输出。
> 纪律：本轮只评审，不改代码、不改 ADR。

## 0. 结论摘要

四份 ADR 的**方向是自洽的**（引擎中立 → 存储中立 → 多语言 → 可证明契约，层层递进，ADR-0020 §5 甚至显式承认了这个依赖关系）。但它们在**具体条款上有 12 处冲突**，其中 **7 处严重**（会直接导致对外承诺无法兑现）。

最严重的三条（编号见 §1.7 冲突汇总表）：

| # | 问题 | 性质 | 证据 |
| --- | --- | --- | --- |
| **C-1**（§1.6 / §2-A） | ADR-0020 §3 要求证明含「复核时刻与复核方法」，`EraseProof` **没有这两个字段** | 条款不可实现 | `domain/proof.py:91-133`（字段实测：`operation_id / operator / scope / generated_at / affected_memories / memory_ids / content_digests / scans / residual_locations / tier / version / engine_rows_purged / notes`） |
| **C-2**（§1.3） | ADR-0016 §3 的五档阶梯与 ADR-0020 §2(a) 的四档**不是同一套判据**，代码里两套都没实现全 | 条款互相矛盾 | `memory/service.py:3070-3130`（实测只有 2 档可达） |
| **C-3**（§1.4） | ADR-0018 §2「换 analyzer 必须重建集合」与 ADR-0019 §5「镜像机制覆盖迁移窗口」在**运行时无法同时成立**（代码强制主/镜像集合同 analyzer） | 条款互相矛盾 | `memory/backends/mem0_library.py:1073-1080` |

另有**三个实现 bug（不是 ADR 条款冲突，但同样让承诺落不了地）**：

| # | 问题 | 证据 |
| --- | --- | --- |
| **B-1** | 擦除**幂等重放**（同一 `operation_id` 第二次调用）返回 `status="completed"` 但 `erase_tier` / `erase_proof` **全为 None** —— 证明丢了 | `memory/service.py:2915-2921`，实测复现见 §3.1 |
| **B-2** | 擦除**重试**时同一段原文被算出**两个不同盐的散列**，违反 `ProofBuilder.record_content`「同一份内容重复出现只记一次」的契约 | `memory/service.py:2704-2706` + `domain/proof.py:193-203`，实测复现见 §3.2 |
| **B-3** | 证明散列算的是 **L1 轮次原文**，但向量库里存的是**抽取后的事实** —— 第三方拿向量库里的内容对不上散列 | `memory/service.py:2703` vs `memory/service.py:5284`，实测复现见 §3.3 |

---

## 1. ADR 之间的矛盾（逐对检查）

### 1.1 0016 × 0018 —— 能力声明位没有同步

**冲突 1-A：0018 §4 说「ADR-0016 的能力声明加一位 `MULTILINGUAL`」，0016 §1 的能力位表里没有这一位。**

- 0018 §4：「ADR-0016 的能力声明加一位：`MULTILINGUAL`（引擎与分词侧支持多语言）。**声明的粒度是「支持哪些语言」**，不是布尔」
- 0016 §1 能力位表：`RETAIN / RECALL / POINT_LOOKUP / BULK_LIST / SCOPED_ERASE / HISTORY_PURGE / CALLER_EXTRACTION / SCORE_BREAKDOWN / NATIVE_REFLECT / TEMPORAL_QUERY`（`docs/adr/0016-...md:23`）

**这两条不能同时成立**：0018 自己已经指出「粒度不是布尔」，但 Flag 是布尔的。代码里确实没有 `MULTILINGUAL` 位——`grep -rn "MULTILINGUAL" src/` 零命中（只有 `.venv` 里 qdrant_client 的无关符号）。

代码给出的替代方案是**另一套东西**：`LANGUAGE_CAPABILITY_MATRIX`（`domain/engine.py:144-150`），它是 `语言 → (抽取, 分词, 判定)` 的三维表，**不是引擎能力位**。且 0018 §4 明说「引擎侧的语言支持与分词侧的支持是两件事」。

> **这不算致命冲突**，但 0018 的原文「加一位 `MULTILINGUAL`」是**已被实现推翻的条款**。ADR-0016 的定位（`docs/adr/README.md:4`：「记录按编号顺序追加，不修改已采纳的条目」）允许不改 0016，但 0018 自己的表述需要更正，否则后来者会去找一个不存在的 Flag 位。

**冲突 1-B：0018 §3「分派依据是记忆的抽取语言」——记忆记录上根本没有语言字段。**

- 0018 §3：「**分派依据是记忆的抽取语言**，不是查询的语言——记忆入库时确定语言，判定时用同一策略。语言标记存在记忆记录上（随策略版本一起留存，见 ADR-0009）。」
- 事实：`MemoryRecord`（`infra/database/models.py:102-146`）**没有语言列**；`MemoryIndexEntry`（`domain/entities.py`）也没有；`grep -rni "language" src/thinkback/infra/database/models.py src/thinkback/domain/entities.py` 零命中。
- 0018 §4 的矩阵在 `domain/engine.py:144` 硬编码成常量，但 `grep -rn "language_support\|Language\." src/thinkback/memory/ src/thinkback/api/` **零命中** —— 服务层、API 层完全没读它。

**这是不可实现的承诺**（详见 §2-C）：要么加列（要 Alembic 迁移 + 回填历史记忆的抽取语言——而历史记忆的抽取语言**不可知**，LLM 抽出来的文本没标语言），要么放弃「按语言分派判定策略」。

**冲突 1-C：0018 §2 的「按语言分集合」路由与 0016 第 3 步的跨集合语义冲突（0018 自己也标了「待定」）。**

- 0018 §2 引用块：「**[待定 — 需要产品决策]** 「按语言分集合」会改变 `MEMORY_LIST_PAGE_LIMIT` 与 `by_backend_id` 白名单的跨集合语义（ADR-0016 第 3 步要做的事）。本 ADR 只定…不定路由实现；路由设计随 ADR-0016 第 3 步一起做。」
- 0016 第 3 步（`docs/adr/0016-...md:60`）验收标准：「真实栈擦除契约（16/16）与真实栈门禁（10/10）保持全绿」——**没有提到跨集合**。

**这条被双方同时搁置**，结果是：0016 第 3 步会在「单集合」假设下完成，0018 的语言路由无法落地。这是**未决事项伪装成已决**，应显式记为「阻塞中」。

### 1.2 0016 × 0019 —— BM25 能力位与 `SCORE_BREAKDOWN` 语义冲突

**冲突 2-A：0019 §2 说「引擎的 `SCORE_BREAKDOWN` 能力要区分『有 BM25 分解』与『只有语义分』」，但 0016 §2 把 `SCORE_BREAKDOWN` 定义为单一的「分数分解可观测」，0019 §3 又另外说「`SCORE_BREAKDOWN` 能力**不含** bm25 分量」。**

- 0016 §2 表：`| SCORE_BREAKDOWN | 可选 | 不暴露分数分解（ADR-0003 的可观测性前提） |`
- 0019 §2：「这直接接上 ADR-0016 的能力位——引擎的 `SCORE_BREAKDOWN` 能力要区分『有 BM25 分解』与『只有语义分』」
- 0019 §3：「- 引擎的 `SCORE_BREAKDOWN` 能力**不含** bm25 分量；」

**0019 §3 与 §2 自相矛盾**：§2 要用 `SCORE_BREAKDOWN` 区分两种情况，§3 又说「不含 bm25 分量」——那 `SCORE_BREAKDOWN` 位就永远无法表达「有 BM25 分解」。

**代码给出了第四种做法**（比 ADR 更准确，但没写进任何 ADR）：`domain/engine.py:95-101` 新增了独立的一位 `HYBRID_KEYWORD_SEARCH`，注释明说：

> 「与 `SCORE_BREAKDOWN` 分开：后者是「能不能看到分解」，这一位是「有没有第二路信号」。」

**问题**：0016 §1 的能力位表没有 `HYBRID_KEYWORD_SEARCH`；0019 §3 的「`SCORE_BREAKDOWN` 不含 bm25 分量」写的是旧设计。

**更严重的是：`HYBRID_KEYWORD_SEARCH` 永远不会被声明。** 实测：

```
HYBRID_KEYWORD_SEARCH in adapter capabilities? False
```

`mem0_adapter.py:68-77` 的能力集里没有这一位。而 mem0 在 Milvus 上**确实有** BM25（`infra/milvus_collection.py:179` 建了 BM25 Function）。所以当前部署是「有 BM25 但不声明」——按 0019 §3「降级是声明不是静默」的逻辑，这是**静默**：后端有 BM25，但能力位说没有。

### 1.3 0016 × 0020 —— 擦除档位的两套判据

**冲突 3-A（最严重的条款冲突）：0016 §3 的五档阶梯与 0020 §2(a) 的四档，判据完全不同。**

- 0016 §3：

  ```
  无 SCOPED_ERASE          → 不可召回（只能抑制）
  SCOPED_ERASE + 无复核     → 逻辑删除（必须写明残留位置与期限）
  SCOPED_ERASE + 复核通过   → 物理擦除
  HISTORY_PURGE + 复核通过  → 物理擦除（引擎侧残留已清）
  备份过期                  → 不宣称（沿用 ADR-0001）
  ```

- 0020 §2(a)：「擦除响应返回 `EraseReceipt`（ADR-0016 已定义），含 `tier_achieved`（四档）、范围、数量、时间、操作人、复核结果。**四档必须真的分四档**——当前实现的三个值要改齐。」

**0016 的阶梯里没有「备份过期」这一档的独立位置**（它写的是「不宣称」），但 0020 要求四档之一就是 `backup_expiry`。而且 0016 的档位**由能力位驱动**（`SCOPED_ERASE` / `HISTORY_PURGE` / 复核结果），0020 的档位**由残留位置驱动**。

**代码实现了两者都不完全等于的第三套**（`memory/service.py:3075-3130`），其 docstring 写的是：

| 档 | 条件 |
| --- | --- |
| `physical` | 引擎侧历史被清理（`supported`）**且**残留位置为空 |
| `logical` | 记录已删且复核通过，但引擎侧历史未清（或有已知残留） |
| `backup_expiry` | 清理了可控位置，但备份/快照里的原文只能等保留期 |
| `unreachable` | 后端不支持清理（`supported=False`） |

**但实测下来这个表是错的** —— 穷举 `supported × history × messages × scope` 后：

```
REACHABLE TIERS: ['backup_expiry', 'unreachable']
'logical' reachable? False
'physical' reachable? False
```

原因在 `memory/service.py:3115-3128`：`residual` 列表**永远非空** —— 只要 `supported=True` 就 `residual.append("backups")`；只要 scope 不是 ALL 就 `residual.append("engine_messages_other_sessions")`。所以：

- `supported=False` → `unreachable`（且 `residual` 含 `engine_history`）
- `supported=True` → `residual` 非空 → 恒 `backup_expiry`

**`logical` 与 `physical` 是不可达分支**。而 ADR-0020 §2(a) 明写「**四档必须真的分四档**」——**没做到**。

**冲突 3-B：0016 §2 说「缺 `POINT_LOOKUP` → 擦除**不得**声明『物理擦除』」，但擦除路径根本不查能力位。**

- 0016 §2：「| `POINT_LOOKUP` | 可选 | 回读校验跳过，但**擦除不得声明「物理擦除」**（无法复核） |」
- 事实：`grep -n "self.engine_capabilities" src/thinkback/memory/service.py` 只有 **2 处命中**：`:378`（赋值）与 `:5009`（写回读校验）。**擦除路径（`:2340`-`:3200`）一次都没读**。

实测：把后端能力集改成只有 `RETAIN`（无 `POINT_LOOKUP`），擦除照样跑完并给出 `tier='unreachable'` —— 能力声明对擦除档位**零影响**。

**冲突 3-C：0016 §3 说「档位由服务层判定，不由引擎自报」，但 `EraseReceipt.tier_achieved` 是引擎端口的字段，且适配器填了值。**

- 0016 §1：`EraseReceipt` 表格里明确列出 `tier_achieved` 是端口类型的一部分。
- `domain/engine.py:275`：`tier_achieved: EraseTier = "logical"`（**有默认值**）。
- `mem0_adapter.py:211` 填 `"unreachable"`、`:219` 填 `"logical"`、`:248` 填 `"logical"` —— 适配器**在填档位**，尽管 `mem0_adapter.py:25` 的模块 docstring 说「适配器**不判定**档位」。

代码里引擎的档位**从不被读取**（`grep -rn "tier_achieved" src/` 只有 `engine.py` 定义 + `mem0_adapter.py` 填充），所以行为上无害，但**端口设计上留了一个「引擎自报档位」的字段**——这正是 0016 §3 禁止的模式（"引擎自己报告的『我删干净了』不采信"）。将来接第二个引擎时，有人照着 `mem0_adapter.py` 的样子填 `tier_achieved="physical"` 就会踩坑。

### 1.4 0018 × 0019 —— analyzer 绑定与镜像迁移窗口（题目点名检查）

**冲突 4-A（题目点名的核心问题）：「换 analyzer 必须重建集合」与「镜像迁移窗口覆盖换后端」在运行时无法同时成立。**

- 0018 §2：「**变更 analyzer 必须重建集合**（这是 Milvus 的硬约束，BM25 Function 与 analyzer 绑在 schema 上）。因此 analyzer 是**部署期决策**，不是运行时切换。」
- 0018 代价段：「集合级绑定意味着换语言要重建集合：这是 Milvus 的约束，不是设计选择。迁移窗口机制（`MilvusMirror` 双写双读、零风险回滚）在这里复用，但**镜像机制本身也是 Milvus 特有的**——见 ADR-0019。」
- 0019 §5：「`MilvusMirror` 的语义（双写双读、命中不足回落旧集合、回滚只需改配置）是**通用的迁移窗口机制**……抽象为 `VectorStoreAdmin.begin_mirror/finish_mirror`」
- 0019 §6：「集合 schema 与 BM25 实现位置都变了，**换后端必须重建集合并回填**。迁移窗口机制（双写双读）覆盖这件事。」

**镜像机制在换 analyzer 时怎么办？答案是：代码不允许。**

`mem0_library.py:1072-1080`：

```text
for name, url, database, token in targets:
    state = ensure_collection(
        milvus_url=url,
        milvus_database=database,
        collection_name=name,
        dim=dim,
        milvus_token=token,
        analyzer_type=self.collection_analyzer,   # ← 同一个 analyzer 传给主集合与镜像集合
    )
```

`targets` 同时包含主集合（`:1051-1057`）与镜像集合（`:1058-1068`）。**两者强制同一个 analyzer**。

于是 ADR-0018 的迁移场景在运行时**无法表达**：

| 想做的事 | 运行时可行性 |
| --- | --- |
| 主集合 = `japanese`（新语言），镜像集合 = `chinese`（旧集合，回滚目标） | ❌ `ensure_collection` 会把镜像集合也按 `japanese` 检查 → 返回 `STATE_DRIFTED` → `mem0_library.py:1081-1089` 打 warning「chinese bm25 is off until the collection is rebuilt」 |
| 迁移脚本建新集合 | ✅ `script/migrate_milvus_collection.py:107` + `:169` 有独立的 `--analyzer` 参数 |

**结论**：0018 §2 承诺的「换 analyzer 走迁移窗口（双写双读 + 零风险回滚）」在**服务运行时**不可用。`script/migrate_milvus_collection.py` 支持不同 analyzer 的 source→target，但一旦进入运行时的双写窗口（`MEMORY_MILVUS_MIRROR_COLLECTION` 被设上），强制同 analyzer 的检查就会把旧集合判为 drifted。

**更隐蔽的后果**：镜像集合的 BM25 Function 会用**它自己的 analyzer** 重新生成 sparse 向量（`milvus_collection.py:38-41`：`sparse` 是 Function 输出字段，不允许显式写入）。所以「双写」到 analyzer 不同的镜像集合时，两边的 BM25 分数**不可比**——而 ADR-0019 §代价 明确要求「**必须补一条跨后端的召回一致性评测**」，这个评测在换 analyzer 时**必然失败**（不是「有明确上限」，是语义不同）。

**冲突 4-B：0019 §2 的分档表里 Milvus 的分词器列写「✅ ICU（chinese/japanese/standard）」，但 0007 实测说 `multilingual` / `jieba` 会被服务端拒绝。** 0019 没提这个约束，也没提 0018 §2 的 analyzer 表和它一致（chinese/japanese/standard）——这一条其实一致，不算冲突。

**冲突 4-C：0018 §4 说「分词器决定哪个语种能真正被检索到」，0019 §2 说 Qdrant 分词器是「fastembed 分词」——两套 tokenizer，0018 的「语言 → analyzer」映射表对 Qdrant 不成立。**

- 0018 §2 的表：`chinese` / `japanese` / `standard` 是 **Milvus analyzer 名**。
- 0019 §2 的表：Qdrant 的分词器列写「✅ fastembed 分词」。

0018 §2 开头说「取值集合由 **Milvus analyzer** 支持的集合决定」——但 0019 要求 Thinkback 不绑定 Milvus。**0018 的映射表是 Milvus 专属的，没有给出后端中立的「分词档」抽象**。而 0019 §1 明确说「**不在 Thinkback 里做向量库适配器**」，所以这个映射表在 Qdrant 下无处安放。

### 1.5 0018 × 0020 —— 散列与「保持源字形」

**冲突 5-A：0020 §5 说「多语言 → 散列与原文必须逐字保真（所以 ADR-0018 定了『保持源字形不归一化』）」，但 ADR-0018 的「保持源字形」是**抽取侧 prompt 约束**，不是存储/散列侧的约束。**

- 0020 §5：「多语言 → 散列与原文必须逐字保真（所以 ADR-0018 定了「保持源字形不归一化」）。」
- 0018 §1：「抽取指令第 1 条改为**语言中立**：> Write each memory text in the SAME language as the conversation. … Preserve the original script exactly」

**这条依赖是**方向反了的**：散列的「逐字保真」要求是「**存进向量库的文本**必须与散列的输入逐字节一致」。ADR-0018 保证的是「LLM 不转换字形」，它**不保证**「向量库里的文本 == 散列的输入」。

而且 ADR-0018 §1 的那条 prompt **根本没落地**。`domain/prompts.py:25` 现在仍是：

```
1. Language: write each memory text in the SAME language as the conversation (Chinese conversations → Chinese memories). Never translate Chinese names, nicknames, places, or brands into English.
```

这正是 0018 §背景表里点名的「现状：指令写死『Chinese conversations → Chinese memories』」。0018 §1 要求「改为**语言中立**」并给出精确的新文本，**代码没改**。

**这条冲突的实际后果**：见 §3.3 的实测 B-3 —— 散列的输入（L1 轮次原文）与向量库里的内容（抽取后的事实）**不是同一段文本**，0020 §5 说的「散列与原文逐字保真」在**同一层存储内**都保证不了，更不用说跨语言。

### 1.6 0019 × 0020 —— 证明扫描的归属层

**冲突 6-A（题目点名的核心问题）：0020 §5 说「扫描是 `VectorStoreAdmin` 的能力」，但证明的扫描实际走的是**引擎**的点查，且 0019 的 `VectorStoreAdmin` 协议里**没有扫描方法**。**

- 0020 §5：「存储中立 → 扫描证明必须能在任意向量库上跑（所以扫描是 `VectorStoreAdmin` 的能力，不是 Milvus 专用逻辑）」
- 0019 §1 的 `VectorStoreAdmin` 协议（`docs/adr/0019-...md:48-57`）：

  ```text
  def ensure_collection(self, *, dim: int, analyzer: str) -> None: ...
  def health(self) -> dict[str, str]: ...
  def begin_mirror(self, *, source: str, target: str) -> None: ...
  def finish_mirror(self, *, target: str) -> None: ...
  ```

  **没有 `scan` / `verify_absent` 方法。**
- 实现：`memory/service.py:2993-2999` 的 `vector_store` 扫描走 `self._residual_backend_ids` → `self.backend.get_all` / `self.backend.get` → **引擎的 `MemoryBackend` 旧端口**。

**后果**：
1. `VectorStoreAdmin` **完全未实现**（`grep -rn "VectorStoreAdmin" src/` 零命中）——ADR-0019 §1 的端口不存在。
2. 证明的「vector_store」扫描**实际是引擎点查**，不是向量库扫描。引擎可能有自己的缓存/归档层（`domain/engine.py:52-55` 明确说 mem0 的 `invalidated` 记录「点查 miss 时会 fall back 到归档表，所以『查得到』不等于『可召回』」）。**这正好是 ADR-0020 §3 反对的「自证」**：扫描结论来自被证明对象自己。
3. 0019 §3 要求的「部署期可见」也未实现：`grep -rn "无 BM25\|no BM25" src/thinkback/infra/ src/thinkback/api/` 零命中；`infra/readiness.py:143-200` 的 `check_milvus` 直接调 Milvus 客户端，**没有走 `VectorStoreAdmin.health()`**（这正是 0019 代价段自己列出的待办）。

### 1.7 冲突汇总表

| ID | 冲突对 | 冲突条款 | 严重度 | 是否阻塞落地 |
| --- | --- | --- | --- | --- |
| 1-A | 0018×0016 | 0018 §4「加一位 MULTILINGUAL」 vs 0016 §1 能力位表 | 中（表述已过时） | 否 |
| 1-B | 0018×0016 | 0018 §3「语言标记存在记忆记录上」 vs `MemoryRecord` 无语言列 | **高** | **是** |
| 1-C | 0018×0016 | 0018 §2 待定块 vs 0016 第 3 步验收 | 中（未决伪装成已决） | 是 |
| 2-A | 0019×0016 | 0019 §2/§3 对 `SCORE_BREAKDOWN` 的两种互斥说法 | 中 | 否 |
| 2-B | 0019×0016 | 0019 §3 要求 BM25 缺失「声明可见」 vs `HYBRID_KEYWORD_SEARCH` 从不声明 | **高** | **是** |
| 3-A | 0016×0020 | 0016 §3 五档阶梯 vs 0020 §2(a) 四档，判据不同 | **高** | **是** |
| 3-B | 0016×0020 | 0016 §2「缺 POINT_LOOKUP 不得声明物理擦除」 vs 擦除路径不查能力位 | **高** | **是** |
| 3-C | 0016×0020 | 0016 §3「档位由服务层判定」 vs `EraseReceipt.tier_achieved` 是引擎端口字段且适配器在填 | 中 | 否 |
| 4-A | 0018×0019 | 0018 §2「换 analyzer 重建集合 + 迁移窗口复用」 vs 0019 §5「镜像机制通用化」 vs 代码强制同 analyzer | **高** | **是** |
| 4-C | 0018×0019 | 0018 §2 的 Milvus analyzer 映射表 vs 0019「不绑定 Milvus」 | 中 | 是 |
| 5-A | 0018×0020 | 0020 §5「散列与原文逐字保真（依赖 0018）」 vs 0018 §1 的 prompt 未落地 | **高** | **是** |
| 6-A | 0019×0020 | 0020 §5「扫描是 VectorStoreAdmin 的能力」 vs 0019 §1 协议无扫描方法 + 实现走引擎旧端口 | **高** | **是** |

---

## 2. 不可实现的承诺

> 判据：条款读起来成立，但按现有架构**做不到**，且没有前置条件。

### A. ADR-0020 §3「复核时刻与复核方法」—— 字段不存在

- 条款：「证明要包含**可复算的量**：… 复核时刻与复核方法（证明「这个结论在某个时刻成立」）。」（`docs/adr/0020-...md:64`）
- 事实：`EraseProof`（`domain/proof.py:91-133`）有 `generated_at`（生成时刻），**没有 `verified_at`（复核时刻），没有「复核方法」字段**。`EraseProofDetail`（`memory/schemas.py:623-659`）同样没有。
- 「复核方法」散落在 `ScanRecord.detail` 的自由文本里（`domain/proof.py:70`），不是结构化字段。

**为什么做不到**：不是难，是**没设计**。散列算法写死在 `salted_digest`（`domain/proof.py:154`），复核方法散在 `detail` 字符串里。

**需要什么前置**：给 `ScanRecord` 加 `checked_at: str` 与 `method: str` 两个结构化字段（或给 `EraseProof` 加 `verification_method` + `verified_at`），并让 `_build_erase_proof`（`memory/service.py:2968`）在 `record_scan` 时填入。**这是个 30 行的活，不需要任何前置依赖。**

### B. ADR-0020 §2(a)「四档必须真的分四档」—— 只落地 2 档

- 条款：「**四档必须真的分四档**——当前实现的三个值要改齐。」（`docs/adr/0020-...md:52`）
- 实测：`REACHABLE TIERS: ['backup_expiry', 'unreachable']`（穷举见 §1.3）。
- 根因：`memory/service.py:3115-3128` 里 `residual` 恒非空（`supported=True` 必 append `backups`；scope≠ALL 必 append `engine_messages_other_sessions`），导致 `elif residual: tier = "backup_expiry"` 恒成立。

**为什么做不到**：`physical` 要求「残留位置为空」，但**备份**这一项永远存在（服务管不到备份），`engine_messages_other_sessions` 在条目/会话级擦除时也永远存在（mem0 无 session 维度）。要可达 `physical`，必须改判据——比如「`residual` 里全是服务不可控的位置（`backups`）且无服务可控残留 → `backup_expiry`；服务可控残留也为空 → `physical`」。

**需要什么前置**：不需要外部依赖，但需要**先定清 `physical` 与 `backup_expiry` 的分界**（这依赖 ADR-0001 的口径——0001 说「第三档在单副本部署下成立，第四档目前没有机制，不对外宣称」）。**建议先出一条 ADR-0021 修判据**，或直接在 0020 §2(a) 后补一句判据定义。

### C. ADR-0018 §3「语言标记存在记忆记录上」—— 没有语言列，且历史数据不可回填

- 条款：「**分派依据是记忆的抽取语言**，不是查询的语言——记忆入库时确定语言，判定时用同一策略。语言标记存在记忆记录上（随策略版本一起留存，见 ADR-0009）。」（`docs/adr/0018-...md:57`）
- 事实：`MemoryRecord`（`infra/database/models.py:102-146`）无语言字段；`MemoryIndexEntry` 无；Alembic 无对应迁移。

**为什么做不到**：
1. 加列要 Alembic 迁移（`alembic/` 目录）——可行。
2. **但历史记忆的抽取语言不可知**：LLM 抽出来的中文事实可能含英文专名、英文事实可能被抽取成中文（0018 §背景自己说「三处都是**静默降级**而非报错」）。无法用检测器可靠回填。
3. 若不区分历史数据，则「按语言分派判定策略」对存量记忆要么全按中文判（**大量误杀**，0018 §3 明令禁止）、要么全跳过（**等价于没实现**）。

**需要什么前置**：
- 抽取侧必须**输出语言标签**（0018 §1 的 prompt 改造的自然延伸：让 LLM 同时返回 `{text, language}`）——但这会改 mem0 的输出契约（mem0 2.2.1 硬编码 `{"memory": [{"id","text"}]}`，`domain/prompts.py:27`），**需要自建抽取（`extraction_mode=own`）**。
- 或者：用**脚本探测**（langdetect 之类）离线回填，允许少量误判，但要写明。

### D. ADR-0018 §2「按语言分集合，服务层按记忆的抽取语言路由到对应集合」—— 路由依赖 C

- 条款：「若部署需要同时服务中文与英文会话，方案是**按语言分集合**（`collection` 名带语言后缀），服务层按记忆的抽取语言路由到对应集合。」（`docs/adr/0018-...md:47`）
- 障碍：路由需要「这条记忆是什么语言」→ 依赖 C。

**更硬的障碍**：路由到多集合后，擦除复核（`memory/service.py:2828` 的 `backend.get_all` + `:2867` 的 `_present_backend_ids` 逐条点查）要**跨所有语言集合**做，否则「已擦除」的结论只覆盖了主集合。

**需要什么前置**：C（语言标记）+ 一个「集合注册表」（语言 → collection 名）与「跨集合枚举」端口。

### E. ADR-0019 §1 的 `VectorStoreAdmin` —— 端口不存在，且抽象层次与 0020 冲突

- 条款：「抽象为 `VectorStoreAdmin` 端口：」（`docs/adr/0019-...md:45-57`），4 个方法。
- 事实：`grep -rn "VectorStoreAdmin" src/` **零命中**。`infra/readiness.py:143` 直接调 `MilvusClient`；`infra/milvus_collection.py` 直接 `from pymilvus import ...`。
- 0019 §1 自己也承认这是「例外」，并说「检索本身**不走这里** —— 那是引擎的事」。

**为什么做不到**：不难，但**抽象层次选错了**。见 §5 的依赖分析——如果 0020 的扫描要「能在任意向量库上跑」，扫描方法就得加进 `VectorStoreAdmin`（当前协议里没有），而这会让 0019 §1 的「检索不走这里」边界破功。

**需要什么前置**：见 §5 的 D-2 建议（把 `VectorStoreAdmin` 定位成「运维 + 证明扫描」两个职责，或者新增独立的 `VectorStoreScanner`）。

### F. ADR-0019 §3「配置 pgvector 时启动期打日志 + 健康检查详情里标注「无 BM25 分路」」—— pgvector 本身就没接

- 条款：「**这一条是硬要求**：配置 pgvector 时启动期打日志 + 健康检查详情里标注「无 BM25 分路」。」（`docs/adr/0019-...md:77`）
- 事实：`mem0_library.py:110` 硬编码 `"provider": "milvus"`（这正是 0019 §背景表第一行点名的耦合点）。**没有任何 provider 配置项**，所以「配置 pgvector」这个动作本身不存在。

**需要什么前置**：0019 §代价 说的「`Settings` 里的 `memory_milvus_*` 系列要泛化」+ `memory_vector_store_provider` 配置项。这是 ADR-0019 全部内容的前置。

### G. ADR-0020 §2(c)「合规导出」—— 没有这个接口

- 条款：「**（c）合规导出**：一次调用导出一份**可离线核验的记忆合规报告**（哪些记忆、什么策略版本、保留到什么时候、擦到什么档、哪些只是等过期）。」（`docs/adr/0020-...md:56`）
- 事实：`grep -rn "compliance\|attestation\|export" src/thinkback/api/` **零命中**。API 里没有导出端点。

**为什么做不到**：不难（数据都在 `MemoryRecord` + 审计表 + 任务结果里），但要动 API 契约（ADR-0011 定了 v2 直接替换旧契约）。

**需要什么前置**：ADR-0020 §代价 自己说了：「对外 API 要加字段：擦除响应、记忆详情、合规导出。契约变更（ADR-0011 定了 v2 直接替换旧契约）——需要评估是否值得再动一次契约。」**这一条应显式标注为「未启动」**，而不是列在 ADR 标题下让人以为已承诺。

### H. ADR-0020 §2(b)「记忆带可查的谱系」—— 谱系数据不对外

- 条款：「**（b）记忆带可查的谱系**：每条记忆对外可查『它从哪来、哪版策略产生、为何被抑制、何时被擦除到哪档』。ADR-0009 的策略版本已经在数据里（`extraction_prompt_version`），但**不对外**。」（`docs/adr/0020-...md:54`）
- 事实：`ManagedMemoryItem`（`memory/schemas.py:569-593`）的字段是：`memory_id, content, status, source_type, data_classification, memory_type, memory_type_name, backend_categories` —— **没有 `extraction_prompt_version` / `policy_version`**。
- `extraction_prompt_version` / `policy_version` 只出现在 `MemoryTypeInfo`（`memory/schemas.py:842`、`:850`），那是**类型注册表**的版本，不是**单条记忆**的版本。
- `MemoryRecord`（`infra/database/models.py:126-129`）有 `memory_metadata`（JSON）—— 策略版本可能塞在里面，但**没有结构化字段**，也没有对外暴露。

**为什么做不到**：要做「每条记忆对外可查谱系」，需要单条记忆上有 `extraction_prompt_version` / `policy_version` / `suppressed_reason` / `erased_tier` 四个**结构化**字段。目前 `memory_metadata` JSON 里塞的字段名不确定，且 `ManagedMemoryItem` 一个都没暴露。

**需要什么前置**：Alembic 迁移 + `MemoryIndexEntry` 扩字段 + `ManagedMemoryItem` 扩字段。

### I. ADR-0016 第 3 步「服务层切到新端口」—— 未做，且与 0018/0019 抢同一个 PR

- 0016 §5 落地顺序表：第 3 步 = 「服务层切到新端口 + 擦除档位」，验收 = 「真实栈擦除契约（16/16）与真实栈门禁（10/10）保持全绿」。
- 事实：服务层**仍用旧的 `MemoryBackend`**（`grep -n "retain(\|\.recall(\|point_lookup\|bulk_list\|purge_residue" src/thinkback/memory/service.py` **零命中**；`self.backend.add` / `.search` / `.get` / `.get_all` / `.delete_many` / `.delete_all` / `.purge_history` 遍布全文）。
- `Mem0EngineAdapter`（`memory/backends/mem0_adapter.py`）存在，但**只被用来取能力声明**（`mem0_library.py:990`：`return Mem0EngineAdapter(self).capabilities`）。

**这意味着 ADR-0016 §3 的「档位由服务层判定」目前是「服务层用旧端口自己判」**——行为上勉强对得上（`memory/service.py:3075` 的 `_erase_tier_detail` 确实是服务层判的），但**能力位在擦除路径上完全没被消费**（冲突 3-B）。

**并且**：0018 §2 明确说「路由设计随 ADR-0016 第 3 步一起做」——**两个未决事项抢同一个 PR**，都会动 `MEMORY_LIST_PAGE_LIMIT` 与 `by_backend_id` 语义。

**需要什么前置**：0016 第 3 步必须先落地，或者 0018 §2 的待定块必须先解掉。

---

## 3. 实现与 ADR 的偏差

### 3.1 B-1：擦除幂等重放丢失证明与档位（**严重**）

- **ADR 要求**：0020 §2(a)「擦除响应返回 `EraseReceipt`…含 `tier_achieved`（四档）、范围、数量、时间、操作人、复核结果」；0020 §3「证明要包含…」
- **实现**：`memory/service.py:2915-2921`：

  ```text
  def _existing_erase_response(self, task: TaskEntry) -> DeleteMemoryResponse:
      return DeleteMemoryResponse(
          status="completed",
          task_id=task.task_id,
          affected_memories=int(task.result.get("affected_memories", 0) or 0),
          summary_state=SummaryState.DIRTY,
      )   # ← 没有 erase_tier，没有 erase_proof
  ```

  这个方法在 `memory/service.py:2366` 被调用（`existing_task.status is TaskStatus.COMPLETED` 分支）。

- **实测**：

  ```
  FIRST erase  -> status: completed tier: unreachable proof_digests: 1
  REPLAY erase -> status: completed tier: None proof: None
  ```

- **为什么这严重**：ADR-0020 的**核心交付物是「可被第三方独立核验的证明」**。同一个 `operation_id` 的第二次调用（这是**客户端重试的标准行为**）返回 `completed` 但**没有证明**——客户端拿到一个「已完成但无法举证」的响应。**这比不返回更糟**：不返回客户端会重试，返回 `completed` 客户端会认为完事并把没有证明的响应交给审计方。
- **注意**：证明数据**还在任务结果里**（`task.result["erase_proof"]`，`memory/service.py:2768`），只是没被读出来。修复成本很低。
- **修正**：见 §5 的 R-1。

### 3.2 B-2：重试导致同一原文产生两个散列

- **ADR/契约要求**：`domain/proof.py:193-203` 的 `record_content` docstring：「同一份内容重复出现只记一次 —— 散列是内容指纹，不是次数。」测试 `tests/unit/test_erase_proof.py:167`（`test_duplicate_content_is_recorded_once`）钉住了这个契约。
- **实现**：`memory/service.py:2703-2705` 在「history」阶段算散列并存进 `task.result["proof_digests"]`；`memory/service.py:3054-3069` 的 `_proof_builder_for` 恢复散列到**新 builder**（**新随机盐**），然后 `memory/service.py:2703` 又调 `record_content(text)` **重算一遍**。
- **根因**：`ProofBuilder.record_content` 的去重是按 `digest not in self._digests`（`domain/proof.py:202`）——**散列字符串**比较，不是**内容**比较。恢复过来的旧散列（盐 A）与新算的散列（盐 B）字符串不同 → 去重失效。

- **实测**（对每个 `_mutate_task_with_retry` 调用点注入失败后重试）：

  ```
  fail at mutate #1 -> retry proof digest count = 1
  fail at mutate #2 -> retry proof digest count = 1
  fail at mutate #3 -> retry proof digest count = 1
  fail at mutate #4 -> retry proof digest count = 1
  fail at mutate #5 -> retry proof digest count = 2   ← mark_done("history") 落库失败
  fail at mutate #6 -> retry proof digest count = 1
  ```

  两个散列**都能被第三方验算通过**（同一个原文、两个盐）：

  ```
  digest[0] salt=03db56ec.. verifies=True
  digest[1] salt=4fdd3c12.. verifies=True
  ```

- **为什么这严重**：ADR-0020 §3 的判据是「核对者不需要信任 Thinkback」。**同一份原文在证明里出现两次，且都是有效散列**——核对者无法判断「这条记忆被记了几次」，也无法区分「真的有两段不同原文」与「重试产生的重复」。这直接破坏了「散列是内容指纹，不是次数」的语义。
- **修正**：见 §5 的 R-2。

### 3.3 B-3：证明散列的是 L1 轮次原文，不是向量库里存的事实

- **ADR 要求**：0020 §3「被擦除原文的**散列**（证明「确实是这段原文被删了」）」+「各存储位置（向量库 / 历史库 / 对象存储 / 备份）的**扫描结果**」；0020 §5「散列与原文必须逐字保真」。
- **实现**：`memory/service.py:2703` 的 `erased_texts = self._erased_message_texts(source_refs, namespace)` → `memory/service.py:2884-2914` 读的是 `entry.messages[*]["content"]` —— **L1 轮次的原始消息正文**。
- **而向量库里存的是**：`memory/service.py:5284` 的 `events = self.backend.add(...)` 返回的抽取结果 → `memory/service.py:5284` 附近把 `event["memory"]` 写进本地索引 `memory_text`（`infra/database/models.py:126`）。**那是 LLM 抽取后的事实**，与 L1 原文不同。

- **实测**（用一个会做抽取的假后端，把 fact 改成 `"用户的门禁卡号是 C12345"`）：

  ```
  L3 memory_text (what is IN the vector store): '用户的门禁卡号是 C12345'
  Third party verifies with the FACT (what's in the vector store): False
  Third party verifies with the L1 round text: True
  vector_store scan outcome: [{'location': 'vector_store', 'outcome': 'not_found', ...}]
  ```

  **证明声称「向量库里没找到」，但证明里的散列对应的是另一段文本（用户原话），不是向量库里被删掉的那段（抽取后的事实）。**

- **为什么这严重**：这是**证明的核心语义错位**。0020 §3 说散列是「证明『确实是这段原文被删了』」，并要求「各存储位置的扫描结果」——**散列必须与被扫描位置里的内容对应**。现在：
  - 扫 `vector_store` → 结论 NOT_FOUND
  - 散列 → 对应 L1 原文
  - 第三方拿向量库里删掉的内容去验 → **对不上**

  唯一能验通的是「用户当时说的原话」——但那**不是被向量库删除的东西**。

- **根因**：`ProofBuilder` 只有一个 `content_digests` 列表（`domain/proof.py:118`），**不区分「哪个位置的哪段内容」**。0020 §3 要求的其实是「每个位置一份散列」。

- **修正**：见 §5 的 R-3。

### 3.4 0020 四档 vs 实现：只 2 档可达

见 §1.3 冲突 3-A 与 §2-B。

补充一条偏差：`EraseTierDetail.verified`（`memory/schemas.py:689`）在**任何情况下都是 `True`**——`memory/service.py:3128-3132` 硬编码 `verified=True`，**即使 `supported=False`（后端根本不支持清理）也一样**。

实测：

```
verified when NOTHING was verified: True
```

这与 0016 §3「**查不到就按还在**——谎报已擦除是合规事故」的精神直接冲突：**什么都没验出来，却说「已复核」**。

### 3.5 0016 能力声明 vs 实现

| ADR-0016 条款 | 实现状态 | 证据 |
| --- | --- | --- |
| §1 能力位表（10 位） | ✅ 全部存在，**外加** `HYBRID_KEYWORD_SEARCH`（ADR 未列） | `domain/engine.py:70-114` |
| §2 强制能力 RETAIN/RECALL/SCOPED_ERASE 启动期硬失败 | ✅ 已实现 | `domain/engine.py:129-132`、`api/app.py:58` |
| §2 缺 `POINT_LOOKUP` → 擦除不得声明物理擦除 | ❌ **擦除路径不查能力位** | 冲突 3-B |
| §2 缺 `HISTORY_PURGE` → 档位封顶逻辑删除 + 声明残留位置与期限 | ⚠️ 部分：用 `purged["supported"]` 判，**与能力位无关** | `memory/service.py:3104` |
| §2 缺 `CALLER_EXTRACTION` → 归属校验降级为「不可用」+ `degradation_reasons` | ❌ 未查能力位 | `grep -n "CALLER_EXTRACTION" src/thinkback/memory/service.py` 零命中 |
| §3 档位由服务层判定，不由引擎自报 | ⚠️ 服务层确实判（`_erase_tier_detail`），但端口留了 `tier_achieved` 字段且适配器在填 | 冲突 3-C |
| §5 第 1 步（端口 + 适配器） | ✅ | `domain/engine.py`、`mem0_adapter.py` |
| §5 第 2 步（能力声明 + 启动期校验） | ✅ | `api/app.py:47-64` |
| §5 第 3 步（服务层切新端口 + 擦除档位） | ❌ **服务层仍用旧 `MemoryBackend`** | §2-I |
| §5 第 4 步（`expiration_date` 收归服务层） | ❌ 未做（`ports.py:464` 仍有该参数） | 与 ADR「独立 PR」一致，属计划中 |

**一个具体的实现问题**：`_validate_engine_capabilities`（`api/app.py:56-58`）用 `getattr(backend, "engine_id", None) or type(backend).__name__` 取引擎 ID。但 `Mem0LibraryMemoryBackend` **没有 `engine_id` 属性**（只有 `Mem0EngineAdapter` 有，`mem0_adapter.py:64`）。实测：

```
Mem0LibraryMemoryBackend has engine_id? False
engine_id resolved at startup: Mem0LibraryMemoryBackend
```

所以启动日志里引擎 ID 显示的是**类名**而不是 `"mem0"`——能力校验的报错信息会指向一个不存在的引擎标识。（不阻塞启动，但排障时误导。）

### 3.6 0019 向量库分档：整体未实现

**ADR-0019 是四份里落地程度最低的。** 逐条核对：

| 0019 条款 | 实现状态 | 证据 |
| --- | --- | --- |
| §1 `VectorStoreAdmin` 端口（4 方法） | ❌ **完全未实现** | `grep -rn "VectorStoreAdmin" src/` 零命中 |
| §1 抽象落在「向量存储」层 | ⚠️ 概念上没冲突，但端口不存在 | — |
| §2 分档表（Milvus/Qdrant 一等，pgvector/Weaviate 部分） | ❌ provider 硬编码 milvus | `mem0_library.py:110` |
| §3 BM25 缺失「声明可见」（启动日志 + 健康检查） | ❌ 未实现 | `grep -rn "无 BM25" src/thinkback/infra/ src/thinkback/api/` 零命中 |
| §4 schema 按后端能力裁剪（字段表） | ❌ 只有 Milvus 版 | `infra/milvus_collection.py:158-190` |
| §5 镜像机制泛化 + 名字泛化 + `_ALIASES` 旧名别名 | ❌ 未实现 | `config.py:93` 仍是 `memory_milvus_mirror_collection`；`grep -rn "_ALIASES" src/` 零命中（只有测试文件里有，且那个 `_ALIASES` 是 `DATABASE_URL` 别名，无关） |
| §5 `begin_mirror` / `finish_mirror` | ❌ 未实现 | 现有是 `milvus_collection.py` 的散函数 `copy_rows`/`mirror_rows`/`delete_mirror_rows` |
| §6 换向量库是迁移，不是改配置 | ❌ 无迁移机制 | — |
| 代价「就绪探针要按后端分派：`infra/readiness.py` 现在直接调 Milvus，要改成走 `VectorStoreAdmin.health()`」 | ❌ 未做 | `infra/readiness.py:167-180` 直接 `MilvusClient(...)` |
| 代价「`infra/milvus.py` 与 `infra/milvus_collection.py`（525 行）要拆分」 | ❌ 未做 | `milvus_collection.py` 现 401 行（已从 525 缩过，但通用/专属未拆） |
| 验证「契约测试：每个支持的后端跑同一组用例」 | ❌ 无 | 只有 Milvus 的 |
| 验证「跨后端召回一致性（Jaccard）」 | ❌ 无 | — |

**唯一的「部分实现」**：`domain/engine.py:95-101` 新增了 `HYBRID_KEYWORD_SEARCH` 位，注释里写明「向量库分档的一部分（ADR-0019）：mem0 只在 Milvus / Qdrant / Weaviate 实现 BM25，pgvector 没有」。**但这一位从未被任何引擎声明**（实测 `False`），所以它目前是一张**空头支票**。

### 3.7 0018 多语言三轴：只落地了「声明」，三条轴都没实现

| 0018 条款 | 实现状态 | 证据 |
| --- | --- | --- |
| §1 抽取指令改语言中立版 | ❌ **未改** | `domain/prompts.py:25` 仍是 `(Chinese conversations → Chinese memories)` |
| §1 繁体保持源字形不归一化 | ❌ 无实现 | 无归一化代码，但 prompt 也没写这条约束 |
| §1 不做跨语言查询改写 | ✅ 天然成立（没做改写） | — |
| §2 `memory_milvus_analyzer` 改名 `memory_text_analyzer` | ❌ 未改 | `config.py:90` 仍是 `memory_milvus_analyzer`；`api/dependencies.py:150` 仍读旧名 |
| §2 analyzer 取值集合 chinese/japanese/standard | ⚠️ 配置项存在但**无校验** | `config.py:90` 是裸 `str`，任意值都能填 |
| §2 按语言分集合 + 路由 | ❌ 未实现，且依赖 §2-C | — |
| §3 判定侧按语言分派策略 | ❌ 未实现 | `grep -rn "language_support" src/thinkback/memory/` 零命中 |
| §3 未命中语言跳过判定而非按中文判 | ❌ 未实现 | 同上 |
| §4 `MULTILINGUAL` 能力位 | ⚠️ 改成了 `LANGUAGE_CAPABILITY_MATRIX`（另一套东西） | `domain/engine.py:144` |
| §4 语言能力矩阵 | ✅ **存在**（`domain/engine.py:144-150`），但**无人消费** | `grep -rn "language_support" src/` 只有定义处 + 测试 |
| 验证「多语言语料集 / 不改字形断言 / 日语判定=否」 | ❌ 无 | `tests/` 无多语言语料 |

**`LANGUAGE_CAPABILITY_MATRIX` 的值与 ADR-0018 的自述不一致**：

```text
Language.SIMPLIFIED_CHINESE: (True, True, True),
Language.TRADITIONAL_CHINESE: (True, True, True),
Language.ENGLISH:           (True, True, False),
Language.JAPANESE:          (True, True, False),
```

0018 §2 的表说 `japanese` analyzer 支持日语 → 「分词支持」= True ✅；0018 §3 说日语判定**本阶段不实现** → 「判定支持」= False ✅；0018 §代价 说「英文策略要从零写」→ 判定 = False ✅。**矩阵本身与 ADR 一致**，问题是**没有消费方**——它是一张「声明过的缺口清单」，而 0018 §4 说「缺哪一列就声明哪一列不支持，不含糊」，但**没有说谁来读这张表**。如果没人读，它就是死代码。

### 3.8 0020 证明：已实现部分与未实现部分

| 0020 条款 | 实现状态 | 证据 |
| --- | --- | --- |
| §2(a) 擦除回执带档位 | ✅ `EraseTierDetail`（`schemas.py:663`）+ `erase_tier` 字段（`schemas.py:708`） | — |
| §2(a) 四档真的分四档 | ❌ 只 2 档可达 | §3.4 |
| §2(b) 记忆带可查谱系 | ❌ 未做 | §2-H |
| §2(c) 合规导出 | ❌ 未做 | §2-G |
| §3 散列（可复算的量） | ✅ `content_digests` + `salted_digest`（HMAC-SHA256） | `domain/proof.py:154` |
| §3 各存储位置的扫描结果 | ⚠️ 5 个位置，但**扫描走引擎旧端口**（冲突 6-A） | `memory/service.py:2990-3040` |
| §3 复核时刻与复核方法 | ❌ **字段不存在** | §2-A |
| §3 三态扫描（找到/未找到/扫不了） | ✅ `ScanOutcome`（`proof.py:42`） | — |
| §3 散列必须在删除前算 | ⚠️ **顺序正确**（在「history」阶段，「backend」阶段之后、「l1」阶段之前），但算的是 L1 原文 | §3.3 |
| §3 证明不含原文 | ✅ 有测试钉住（`tests/unit/test_erase_proof.py:72`） | — |
| §4 覆盖面只做记忆 | ✅ | — |
| §5 扫描是 `VectorStoreAdmin` 的能力 | ❌ | 冲突 6-A |
| §5 散列与原文逐字保真 | ❌ 散列对象错位 | §3.3 |
| 验证「让没读过 Thinkback 代码的人自己跑一遍扫描」 | ❌ 无此测试/文档 | `tests/unit/test_erase_proof.py:212` 只验了散列可复算，**没有验证扫描可复现** |

**另外两个实现细节问题**：

1. **证明的 `vector_store` 扫描范围比「backend」阶段的复核窄**：
   - 阶段复核（`memory/service.py:2661-2668`）：`target_ids = backend_ids + deleted_backend_ids`（含无本地索引行的「暗数据」）
   - 证明扫描（`memory/service.py:2993-2999`）：`target_ids = backend_ids`（**不含暗数据**）
   
   两者口径不一致。实测 ALL 范围下 `proof.memory_ids` 含 `dark-001`，但扫描没查它。

2. **`ProofBuilder.notes` 从未被填充**：`domain/proof.py:187` 定义了，`grep` 全项目无写入点。证明的「额外说明」栏永远为空。

---

## 4. 隐藏的顺序依赖

### 4.1 依赖图

```
        ADR-0016 (引擎中立 + 能力声明)
        ├─ 步骤1: domain/engine.py 端口 + mem0 适配器      ✅ 已完成
        ├─ 步骤2: 能力声明 + 启动期校验                     ✅ 已完成
        ├─ 步骤3: 服务层切新端口 + 擦除档位                  ❌ 未完成  ← 阻塞 A、C、E
        └─ 步骤4: expiration_date 收归服务层                ❌ 未开始
                  │
                  │ (步骤3 是以下三项的共同前置)
                  ▼
    ┌─────────────────────────────┬──────────────────────────────┐
    │ ADR-0018 §2 路由            │ ADR-0019 VectorStoreAdmin     │ ADR-0020 §5 扫描归 VectorStoreAdmin
    │ (随 0016 步骤3 一起做,       │ (运维动作抽端口)              │
    │  0018 §2 自己就这么写的)      │                              │
    │  ❌ 未决                    │ ❌ 未实现                      │
    └─────────────────────────────┴──────────────────────────────┘
                  │                                          │
                  ▼                                          ▼
    ┌─────────────────────────────┐          ┌──────────────────────────────┐
    │ ADR-0018 §3 判定按语言分派   │          │ ADR-0020 证明四档 + 扫描       │
    │ 依赖: 记忆记录有语言字段      │          │ 依赖: 擦除档位判据统一          │
    │ ❌ 无语言列                 │          │ 依赖: 扫描走 VectorStoreAdmin │
    │ ❌ 且需先做路由/集合注册表     │          │ ❌ 端口无扫描方法              │
    └─────────────────────────────┘          └──────────────────────────────┘
```

### 4.2 逐条依赖（带「谁卡谁」）

| # | 依赖 | 依据 | 阻塞什么 |
| --- | --- | --- | --- |
| **D-1** | **ADR-0020 的四档落地 → ADR-0016 第 3 步** | 0016 §5 第 3 步 = 「服务层切到新端口 + 擦除档位」；0020 §2(a) 要求四档 | 0020 的四档判据要在服务层重写，而擦除路径目前还在旧 `MemoryBackend` 上；能力位（`HISTORY_PURGE`）要成为档位判据的输入，就必须先切端口 |
| **D-2** | **ADR-0020 的证明扫描 → ADR-0019 的 `VectorStoreAdmin`** | 0020 §5「扫描是 `VectorStoreAdmin` 的能力」 | 0020 的「扫描能在任意向量库上跑」承诺；且 0019 §1 的协议里**没有扫描方法**，要先加协议 |
| **D-3** | **ADR-0019 的 BM25 声明可见 → ADR-0016 的能力位** | 0019 §3「这直接接上 ADR-0016 的能力位」；0019 §2「`SCORE_BREAKDOWN` 要区分『有 BM25 分解』与『只有语义分』」 | 0019 §3 的硬要求；且 `HYBRID_KEYWORD_SEARCH` 位已存在但没人声明 |
| **D-4** | **ADR-0018 §3 判定按语言分派 → 记忆语言字段 → ADR-0016 第 3 步** | 0018 §3「语言标记存在记忆记录上」+「路由设计随 ADR-0016 第 3 步一起做」 | 0018 的三条轴里最实质的一条 |
| **D-5** | **ADR-0018 §2 换 analyzer 迁移窗口 → ADR-0019 的镜像泛化** | 0018 代价段「迁移窗口机制……在这里复用，但**镜像机制本身也是 Milvus 特有的**——见 ADR-0019」 | 换语言要重建集合的迁移路径 |
| **D-6** | **0018 §2 路由 ↔ 0019 §6 换后端迁移** | 两者都动 `MEMORY_LIST_PAGE_LIMIT` 与 `by_backend_id` 的跨集合语义 | 0018 §2 待定块自己点名了这个冲突 |

### 4.3 最小可行落地顺序（建议）

```
第 0 批（无依赖，可立刻做）
  ├─ R-1  幂等重放恢复 proof/tier           （纯 service 层，~10 行）
  ├─ R-2  散列去重按内容而非散列            （domain/proof.py，~10 行）
  ├─ R-3  证明散列改为「按位置分桶」         （domain/proof.py + service，~50 行）
  ├─ R-4  证明补 verified_at / method 字段  （domain/proof.py + schemas，~20 行）
  └─ R-6  0018 §1 prompt 改语言中立版         （domain/prompts.py，1 行 + 重跑消融）

第 1 批（需要先定判据，不依赖别人）
  ├─ R-7  四档判据重写 + verified 诚实化      （需先补 ADR-0021 或 0020 §2(a) 判据句）
  └─ R-8  能力位接入擦除路径                  （0016 §2/§3 的兑现）

第 2 批（依赖第 1 批）
  └─ R-9  ADR-0016 第 3 步：服务层切新端口     （D-1）

第 3 批（依赖第 2 批）
  ├─ R-10 ADR-0019：VectorStoreAdmin 端口 + provider 泛化 + BM25 声明（D-2/D-3）
  └─ R-11 ADR-0018：语言字段 + 路由 + 判定分派（D-4/D-5）

第 4 批（依赖第 3 批）
  └─ R-12 ADR-0020 §2(b)(c)：谱系外露 + 合规导出
```

**关键路径**：`R-9（0016 第 3 步）` → `R-10（0019）` → `R-12（0020 剩余）`。
`R-7（四档判据）` 和 `R-8（能力位接入擦除）` 虽然无外部依赖，但**必须在 R-9 之前或同期**，否则能力位又要改一次。

---

## 5. 修正建议

> 每条给具体的「改哪份 ADR 的哪句话」或「改代码的哪里」。ADR 只增不改（`docs/adr/README.md:4`），所以对已采纳 ADR 的修正一律**新开一条修正 ADR**并在原 ADR 末尾加「已被 0021 修正」标注。

### R-1（对应 B-1，严重）幂等重放必须带证明与档位

**改代码**：`src/thinkback/memory/service.py:2915-2921`

```text
def _existing_erase_response(self, task: TaskEntry) -> DeleteMemoryResponse:
    tier = self._erase_tier_detail(
        purged=task.result.get("purged") or {},
        scope=DeleteScope(task.scope.get("delete_scope", "memory")),
    )
    proof_payload = task.result.get("erase_proof")
    return DeleteMemoryResponse(
        status="completed",
        task_id=task.task_id,
        affected_memories=int(task.result.get("affected_memories", 0) or 0),
        summary_state=SummaryState.DIRTY,
        erase_tier=tier,
        erase_proof=EraseProofDetail(**proof_payload) if isinstance(proof_payload, dict) else None,
    )
```

同时改 `_erase_in_progress_response`（`:2923-2930`）——它返回 `running` 时也应带 `erase_tier`（至少给 `unreachable` + 残留位置），否则客户端在 `running` 状态下完全看不到残留面。

**改 ADR**：新开 **ADR-0021**，写明「擦除响应在幂等重放路径上必须与首次执行返回一致（ADR-0020 §2(a) 的证明与档位不得丢失）」。

**补测试**：`tests/unit/test_erase_proof.py` 加一例「同 `operation_id` 第二次调用，`erase_proof` 非空且 `content_digests` 与首次相同」。

### R-2（对应 B-2，严重）散列去重要按内容，不按散列串

**改代码**：`src/thinkback/domain/proof.py:196-204`

现在的去重是 `if digest not in self._digests`。改成**同时记录内容指纹**：

```text
@dataclass
class ProofBuilder:
    ...
    _digests: list[str] = field(default_factory=list)
    _content_keys: set[bytes] = field(default_factory=set)   # 新增：内容指纹（无盐 sha256）

    def record_content(self, text: str) -> None:
        if not text:
            return
        key = hashlib.sha256(text.encode("utf-8")).digest()   # 内容指纹，只在内存里，不进证明
        if key in self._content_keys:
            return
        self._content_keys.add(key)
        self._digests.append(salted_digest(text, self._salt))
```

**注意**：内容指纹**绝不能进证明**（否则等于给出 unsalted 散列，低熵内容可被字典攻击——`domain/proof.py:161-170` 正是为此才用带盐 HMAC）。

**同时修恢复路径**：`memory/service.py:3066-3068` 恢复散列时，也要把对应内容指纹恢复回来——但**任务结果里没存内容指纹**。所以更简单的修法是：**恢复时直接信任已有散列，不再重算**。即在 `memory/service.py:2703` 那段加一个条件：

```text
already_hashed = bool(proof_builder._digests)   # 已有散列 → 不要再重算
for text in erased_texts:
    if not already_hashed:
        proof_builder.record_content(text)
```

但这会漏掉「重试时新增了原文」的情况。**更稳的做法是任务结果里同时存内容指纹**（`proof_content_keys`，base64 编码的 sha256 字节）——它是**一次性指纹**，不构成泄漏（证明本身已含带盐散列，攻击者拿不到原文）。

**改 ADR**：ADR-0020 §3 补一句「**散列是内容指纹，不是次数**——同一段原文在重试后不得产生多个散列」。

### R-3（对应 B-3，严重）证明的散列必须按「位置 × 内容」分桶

**这是 ADR-0020 §3 的语义修正，也是最大的一处设计变更。**

**问题**：`ProofBuilder.content_digests` 只有一个扁平列表（`domain/proof.py:118`），无法表达「哪个位置里的哪段内容」。

**改代码**：

1. `domain/proof.py`——把 `content_digests: tuple[str, ...]` 改成带位置标签的结构。建议：

   ```text
   @dataclass(frozen=True)
   class ContentDigest:
       #: 内容所在的位置（"l1_round" / "vector_store" / "engine_history" ...）
       location: str
       #: 带盐散列（salt:hexdigest）
       digest: str
   ```

   `EraseProof.content_digests` 改成 `tuple[ContentDigest, ...]`，`to_dict()` 输出 `[{"location":..., "digest":...}]`。

2. `memory/service.py:2990-3040` 的 `_build_erase_proof` —— 每个 `record_scan` 必须**配套**一个同位置的 `record_content`：
   - `vector_store` 位置的内容 = **抽取后的事实**（`memory_metadata` / `MemoryIndexEntry.memory_text`），不是 L1 原文
   - `l1_round` 位置的内容 = L1 轮次原文
   - `engine_history` 位置的内容 = 被 purge 的 history 行

3. 关键：**`vector_store` 的事实文本必须在删除前取到**。当前 `_build_erase_proof` 跑在 `index` 阶段之后（`memory/service.py:2765`），**本地索引行已经删了**（`memory/service.py:2761` 的 `delete_memory_rows`）。所以事实文本要在 **`index` 阶段之前**取出并存进任务结果。

   建议在 `_run_erase_stages` 的 `history` 阶段（`memory/service.py:2703` 附近）一并取：

   ```text
   erased_facts = self._erased_fact_texts(memory_ids)   # 从本地索引取抽取后的事实
   for text in erased_facts:
       proof_builder.record_content(text, location="vector_store")
   for text in erased_texts:
       proof_builder.record_content(text, location="l1_round")
   ```

4. `memory/schemas.py:623-659` 的 `EraseProofDetail.content_digests` 同步改成 `list[dict[str, str]]`（`location` + `digest`）。

**改 ADR**：ADR-0020 §3 的「被擦除原文的**散列**」改成「**按存储位置分列的**被擦原文散列——每份散列标明它对应哪个位置的哪段内容」。§3 的「各存储位置的扫描结果」与散列表**位置名必须一致**（现有代码已经在 `ScanRecord.location` 与 `residual_locations` 之间做了这个对齐，`domain/proof.py:63` 的注释说得对——散列侧要跟上）。

**补测试**：`tests/unit/test_erase_proof.py` 加一例「用抽取后的事实（向量库里真正被删的内容）能验通散列」，以及「L1 原文与向量库事实是不同散列」。

### R-4（对应 §2-A）证明补「复核时刻 + 复核方法」

**改代码**：

- `src/thinkback/domain/proof.py:59-75` 的 `ScanRecord` 加两个字段：

  ```text
  #: 复核时刻（UTC，ISO 8601）。
  checked_at: str = ""
  #: 复核方法（可复算的描述，如 "backend.point_lookup(id)"）。
  method: str = ""
  ```

- `src/thinkback/memory/service.py:3000-3040` 的每个 `record_scan` 调用补 `checked_at=datetime.now(UTC).isoformat()` 与 `method="..."`。

- `src/thinkback/domain/proof.py:88-93` 的 `EraseProof` 加 `verification_method: str`（整体复核方法）与 `verified_at: str`。

- `src/thinkback/memory/schemas.py:648-651` 的 `EraseProofDetail` 同步。

**改 ADR**：0020 §3 已经写了这条要求，**代码补齐即可**，ADR 不必改。

### R-5（对应 §2-B、冲突 3-A）重写四档判据

**先改 ADR**（新开 **ADR-0021**），把 ADR-0016 §3 的五档阶梯与 ADR-0020 §2(a) 的四档**合并成一套**，建议口径：

| 档 | 判据 | 残留声明 |
| --- | --- | --- |
| `unreachable` | 无 `SCOPED_ERASE` 能力，或后端不支持历史清理（`supported=False`） | 全部位置 |
| `logical` | 记录已删 + 复核通过，但**服务可控**位置有残留（引擎历史 / 跨会话消息） | 全部 |
| `physical` | 记录已删 + 复核通过 + **服务可控**位置无残留（仅剩备份这类不可控面） | 仅 `backups` |
| `backup_expiry` | 服务可控位置已清，剩余残留全部是服务不可控面（备份 / 快照） | 仅 `backups` |

关键改动：**把「残留」分成「服务可控」与「服务不可控」两类**，`physical` 与 `backup_expiry` 的分界是「**是否还有服务能清的东西**」，而不是「残留列表是否为空」。

**再改代码**：`src/thinkback/memory/service.py:3104-3128`：

```text
CONTROLLABLE = {"engine_history", "engine_messages_other_sessions"}
residual: list[str] = []
if not supported:
    residual.append("engine_history")
else:
    residual.append("backups")
if scope is not DeleteScope.ALL:
    residual.append("engine_messages_other_sessions")

uncontrollable = {"backups"}
if not supported:
    tier = "unreachable"
elif any(loc in CONTROLLABLE for loc in residual):
    tier = "logical"        # ← 新增：可达
elif residual:
    tier = "backup_expiry"  # 只剩 backups
else:
    tier = "physical"       # ← 新增：可达
```

**同时修 `verified`**：`memory/service.py:3128-3132` 硬编码 `verified=True` 改成：

```text
verified = residual_ok   # 复核是否真的做过（backend 阶段跑过复核 = True）
```

若复核未执行（`supported=False` 且无法点查），应为 `False` 或 `None`，**不能是 `True`**。

**补测试**：四档各一个用例（当前 `tests/` 里没有覆盖 `logical` / `physical` 的用例——正因为它们不可达）。

### R-6（对应冲突 5-A）落地 ADR-0018 §1 的语言中立 prompt

**改代码**：`src/thinkback/domain/prompts.py:25`，把

```
1. Language: write each memory text in the SAME language as the conversation (Chinese conversations → Chinese memories). Never translate Chinese names, nicknames, places, or brands into English.
```

换成 ADR-0018 §1 给出的精确文本：

```
1. Language: write each memory text in the SAME language as the conversation. Never translate names, nicknames, places, or brands. Preserve the original script exactly — do not convert between simplified and traditional Chinese, and do not convert between kanji and kana.
```

**注意**：0018 §代价 已经写了「抽取指令改动要重跑消融实验：第 1 条是实测调优出来的 8 条约束之一（消融证明每条承重），改成语言中立版必须重跑 `tests/eval/ablation` 确认覆盖率不掉」。**这一步不能跳**，否则就是用一个未验证的 prompt 换掉了已验证的 prompt。

### R-7（对应冲突 3-B、3-C）把能力位接进擦除路径

**改代码**：`src/thinkback/memory/service.py` 的 `_erase_tier_detail`（`:3075`）加两个入参：

```text
def _erase_tier_detail(
    self,
    *,
    purged: dict[str, int],
    scope: DeleteScope,
    capabilities: EngineCapabilities | None = None,   # 新增
    point_lookup_verified: bool = False,                # 新增
) -> EraseTierDetail:
```

- 若 `capabilities` 不含 `POINT_LOOKUP` → 档位**封顶为 `logical`**，且 `residual_locations` 必须含 `vector_store`（无法复核就不能说清了）。
- 若 `capabilities` 不含 `HISTORY_PURGE` → 强制 `supported=False` 口径（不要只看 `purged["supported"]`）。

**并删除 `EraseReceipt.tier_achieved`**（`src/thinkback/domain/engine.py:275`）——这是 ADR-0016 §3「档位由服务层判定，不由引擎自报」的直接兑现：端口里**不应该有这个字段**，引擎无处可填。同时删掉 `mem0_adapter.py:211`、`:219`、`:248` 的三处赋值。

**改 ADR**：ADR-0016 §1 的 `EraseReceipt` 表格删掉 `tier_achieved` 一列（改在新开的 ADR-0021 里注明）。

### R-8（对应 §2-B）修正 ADR-0016 §1 能力位表 + ADR-0018 §4 的 `MULTILINGUAL`

**改 ADR-0016 §1**（通过 ADR-0021 修正）：能力位表加一行

| `HYBRID_KEYWORD_SEARCH` | 关键词（BM25）分路存在 | 与 `SCORE_BREAKDOWN` 分开：后者是「能不能看到分解」，这一位是「有没有第二路信号」 |

**改 ADR-0018 §4**：「ADR-0016 的能力声明加一位：`MULTILINGUAL`（引擎与分词侧支持多语言）。**声明的粒度是「支持哪些语言」**，不是布尔」

改为：

> 引擎侧的语言支持**不进 `EngineCapabilities` Flag**（Flag 是布尔的，装不下「支持哪些语言」）。它由 Thinkback 侧的 `LANGUAGE_CAPABILITY_MATRIX`（`domain/engine.py`）承载，矩阵的「抽取支持」列即引擎侧能力，「分词支持」列即向量库侧能力（ADR-0019 分档），「判定支持」列即治理层能力。

**并补一句**（这是当前最大的缺口）：

> **矩阵的消费方**：服务层在写路径上按记忆的抽取语言决定判定策略；未命中语言时**跳过判定**（不按中文判）。因此矩阵必须在**写路径**上被查询，而不是只作为文档。

### R-9（对应冲突 2-A、2-B、§2-F）ADR-0019 的落地顺序 + BM25 声明

**改代码**（分三小步）：

1. `src/thinkback/memory/backends/mem0_adapter.py:68-77` 的能力集加 `HYBRID_KEYWORD_SEARCH`——**但要按实际部署条件加**：mem0 在 Milvus / Qdrant / Weaviate 有 BM25，pgvector 没有。当前 provider 硬编码 milvus（`mem0_library.py:110`），所以直接加是对的，但**加了之后 pgvector 支持一落地就会变成谎报**——必须同步做第 2 步。

2. `src/thinkback/infra/config.py` 加 `memory_vector_store_provider: str = "milvus"`，`src/thinkback/memory/backends/mem0_library.py:110` 改为读它。

3. `src/thinkback/infra/readiness.py:143-200` 的 `check_milvus` → 改名为 `check_vector_store`，走 `VectorStoreAdmin.health()`，并按 0019 §3 的硬要求，在 provider 无 BM25 时返回 `detail` 里带「无 BM25 分路」。

**改 ADR**：ADR-0019 §3 的「引擎的 `SCORE_BREAKDOWN` 能力**不含** bm25 分量」改为「引擎的 `HYBRID_KEYWORD_SEARCH` 能力位为否时，`SCORE_BREAKDOWN` 的分解里不含 bm25 分量」——两处自相矛盾的话（§2 与 §3）统一到 `HYBRID_KEYWORD_SEARCH` 这一位上。

### R-10（对应冲突 4-A、4-C）镜像集合的 analyzer 必须可独立配置

**改代码**：`src/thinkback/memory/backends/mem0_library.py:1072-1080` —— 现在的循环把同一个 `self.collection_analyzer` 传给主集合与镜像集合。改成：

```text
analyzer_for = {
    collection_name: self.collection_analyzer,
}
if self.mirror is not None:
    analyzer_for[self.mirror.collection] = self.mirror_analyzer  # 新增独立配置，默认同主集合
```

`Mem0LibraryMemoryBackend.__init__`（`:257`）加 `mirror_analyzer: str | None = None`（None = 与主集合相同）。

**改配置**：`src/thinkback/infra/config.py:93` 旁边加 `memory_milvus_mirror_analyzer: str = ""`（空 = 同主集合）。

**改 ADR**：ADR-0018 §2 补一句明确条款：

> 迁移窗口内**主集合与镜像集合的 analyzer 可以不同**（主集合用新语言 analyzer，镜像集合保留旧 analyzer 以支持零风险回滚）。代价：两侧的 BM25 分词不同，**跨窗口期的 BM25 分数不可比**，因此 ADR-0019 要求的「跨后端召回一致性评测」在换 analyzer 时**不适用**（该评测只在换向量库时做）。

同时在 ADR-0019 §代价里补：「镜像集合的 analyzer 与主集合不同 → 双写期间两侧的关键词检索结果不同，`MilvusMirror` 的『命中不足回落旧集合』语义在关键词分路上不再等价」。

**补代码**：`src/thinkback/memory/backends/mem0_library.py:1181-1189` 的 `_mirror_write` 失败时只 `logger.warning`——跨语言双写时这一条更危险，建议升级为 fail-visible。

### R-11（对应 §2-C、§2-D、§2-H）记忆的语言字段与谱系外露

**改代码**（三处一起，动一次 Alembic 迁移）：

1. `src/thinkback/infra/database/models.py:102-146` 的 `MemoryRecord` 加：
   ```text
   extraction_language: Mapped[str | None] = mapped_column(String(16), nullable=True)
   extraction_prompt_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
   policy_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
   ```

2. `src/thinkback/domain/entities.py` 的 `MemoryIndexEntry` 同步加三个字段。

3. `src/thinkback/memory/schemas.py:569-593` 的 `ManagedMemoryItem` 加这三个字段（对外可查谱系，ADR-0020 §2(b)）。

**注意**：0018 §3 说「语言标记存在记忆记录上（随策略版本一起留存，见 ADR-0009）」——**策略版本（ADR-0009）本来就在 `memory_metadata` JSON 里，现在顺手提成结构化列**，一石二鸟。

**历史数据回填**：新增 Alembic 迁移 + 一个回填脚本（语言用启发式检测，允许少量误判；策略版本从 `memory_metadata` 里搬）。**回填脚本要写明误判率**，并提供 `NULL` 时的降级行为（按中文判 vs 跳过判定——ADR-0018 §3 说「未命中语言时的行为是『跳过判定』」，所以 `NULL` 应该**跳过**，不是按中文判）。

### R-12（对应 §2-G）合规导出接口

**改代码**：`src/thinkback/api/` 新增一个导出端点（建议 `GET /v1/memory/compliance-report`），输出：

```json
{
  "version": "1",
  "generated_at": "...",
  "user_id": "...",
  "memories": [
    {"memory_id": "...", "content_digest": "salt:hex", "policy_version": "...",
     "extraction_prompt_version": "...", "language": "zh-Hans",
     "expires_at": "...", "erase_tier": "..."}
  ],
  "erase_proofs": [ ... ]
}
```

**改 ADR**：ADR-0020 §2(c) 标注状态为「未启动」，并写明依赖 ADR-0011 的契约变更评估。

### R-13（对应 §3.5）引擎 ID 取值修正

**改代码**：`src/thinkback/api/app.py:56-58`：

```text
backend = getattr(service, "backend", None)
engine_id = getattr(backend, "engine_id", None) or type(backend).__name__
```

改为优先从能力声明的来源拿：

```text
adapter = getattr(backend, "engine_adapter", None)   # 或在 backend 上补 engine_id 属性
engine_id = getattr(backend, "engine_id", None) or (
    getattr(adapter, "engine_id", None) or type(backend).__name__
)
```

或在 `Mem0LibraryMemoryBackend` 上直接补一个 `engine_id` 属性返回 `"mem0"`（最省事）。

---

## 6. 附录：复现脚本

本评审的每条「实测」结论都可用以下脚本复现（`.venv/bin/python`，`PYTHONPATH=src`）。

### A. 四档只 2 档可达

```text
import sys; sys.path.insert(0, "src")
from thinkback.memory.service import MemoryService
from thinkback.memory.schemas import DeleteScope

fn = MemoryService._erase_tier_detail
class Fake: pass
obj = Fake()
tiers = set()
for scope in (DeleteScope.MEMORY, DeleteScope.SESSION, DeleteScope.ALL):
    for supported in (True, False):
        for hist in (0, 5):
            for msg in (0, 3):
                d = fn(obj, purged={"supported":supported,"history":hist,"messages":msg}, scope=scope)
                tiers.add(d.tier)
print("REACHABLE TIERS:", sorted(tiers))
# -> REACHABLE TIERS: ['backup_expiry', 'unreachable']
```

### B. 幂等重放丢证明

```text
# 追加一条记忆 → erase → 用同一个 request 再 erase 一次
# FIRST erase  -> status: completed tier: unreachable proof_digests: 1
# REPLAY erase -> status: completed tier: None proof: None
```

### C. 重试产生重复散列

```text
# 对 MemoryService._mutate_task_with_retry 注入失败（fail at mutate #5 = mark_done("history")），
# 第一次失败后用同一 operation_id 重试
# fail at mutate #5 -> retry proof digest count = 2
#   digest[0] salt=03db56ec.. verifies=True
#   digest[1] salt=4fdd3c12.. verifies=True
```

### D. 散列对象错位（向量库里的事实 vs 散列的 L1 原文）

```text
# 用一个把抽取结果改成 "用户的门禁卡号是 C12345" 的假后端
# Third party verifies with the FACT (what's in the vector store): False
# Third party verifies with the L1 round text: True
```

---

## 7. 一句话结论

**四份 ADR 之间没有根本性的方向冲突**——0016→0019→0018→0020 的依赖链是自洽的，0020 §5 甚至显式承认了它。但**条款层面有 12 处冲突，其中 4 处阻塞落地**；**实现层面离 ADR-0020 的承诺最远**（四档只 2 档可达、证明散列的对象错位、幂等重放丢证明、重试产生重复散列），**离 ADR-0019 最远**（`VectorStoreAdmin` 端口完全不存在，provider 仍硬编码 milvus）。

**建议的推进顺序**：先做 R-1/R-2/R-3/R-4（纯代码、无外部依赖、直接修掉 3 个严重 bug + 1 个字段缺失），同时新开 ADR-0021 统一四档判据（R-5）与能力位表（R-7/R-8），然后推进 ADR-0016 第 3 步（R-9），最后才是 ADR-0019（R-10）与 ADR-0018（R-11）的重活，以及 ADR-0020 的剩余导出物（R-12）。
