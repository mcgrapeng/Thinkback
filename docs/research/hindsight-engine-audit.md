# Hindsight 引擎语义与契约审计（hindsightai/hindsight @ v1.3.2）

Date: 2026-11-XX. 审计对象：**Hindsight**（`hindsightai/hindsight`，tag `v1.3.2`，MIT）是否可替换 / 插拔进 Thinkback 的 `MemoryBackend` 端口。
审计目标不是检索质量，而是 Thinkback 的四项差异化契约能否在 Hindsight 上成立：**诚实失败**（`degraded` + `degradation_reasons`）、**写入后回读校验**、**事实归属校验**、**四档擦除承诺**。

## 证据纪律

本文每条结论标注三类来源之一：

- **[SRC]** = 读到的源码事实（给出 `文件:行号` + 片段）。全部来自本地 checkout `/tmp/research/hindsight`（tag v1.3.2）。
- **[DOC]** = README / 文档声明（未在代码中核实，或与代码不一致）。
- **[INF]** = 本审计的推断（**不是**源码或文档说的）。

核实不了的写「**未核**」。行号以本次 checkout 为准；Hindsight 仍在快速演进，引用时需复核。

实现主体在 `hindsight-api-slim/hindsight_api/`（顶层 `hindsight-api/` 只是包装）。

---

## 0. 结论摘要

**建议分两层看：Hindsight 适合做 Thinkback 的 L3 引擎（它确实比 mem0 强），但必须带部署基线约束；不适合直接当作「带治理的记忆服务」使用。**

理由不是能力不足——Hindsight 在检索融合、抽取、bank 隔离上明显强于 mem0 OSS。理由是**它的默认配置与 Thinkback 的治理契约冲突**：

1. **擦除**：默认把记忆原文写进 `llm_requests` 表（LLM trace），而**单条记忆删除路径不清理它**（`memory_engine.py:12356-12519` 全文无 `llm_requests` 引用）。用户要求「物理擦除一条记忆」后，原文仍留在 trace 表（默认 1 天）。
2. **隔离**：默认部署无认证、无租户隔离（`DefaultTenantExtension` 不做任何鉴权）。
3. **抽取控制权**：没有面向单次写入的「调用方提交事实列表」API——最接近的 `chunks` 模式是「原文整段当一条事实」（不调 LLM，但事实原子性由 Hindsight 的分块器决定），transfer import 能无 LLM 写入但要求 zip 归档。

### 缺口可配置关闭（修正：这些不是硬伤，是默认配置问题）

**[SRC]** 复核后确认，缺口 1 与 2 都有配置解：

| 缺口 | 配置 | 生效点 | 代价 |
|---|---|---|---|
| trace 存原文 | `HINDSIGHT_API_LLM_TRACE_ENABLED=false` | `llm_trace.py:808-818` `is_enabled()` 直接返回 False | 丢失 LLM 调用可观测性（token / 延迟 / 失败归因） |
| trace 存原文（精筛） | `HINDSIGHT_API_LLM_TRACE_EXCLUDE_SCOPES=retain_extract_facts,reflect*,memory_think,final_rewrite,consolidation_dedup` | `llm_trace.py:814` `_scope_matches` 支持 `*` 前缀通配，且 **exclude 优先于 allowlist** | 保留 embeddings / rerank 的可观测性，只去原文 |
| 删文档时清 trace | `HINDSIGHT_API_LLM_TRACE_DELETE_WITH_DOCUMENT=true` | `memory_engine.py:11980` | **不解决单条删除**（该 flag 只在 `delete_document` 生效），且有 0.5s 竞态 |
| 无鉴权 | 自实现 `TenantExtension` 或用内置 `ApiKeyTenantExtension` | `extensions/builtin/tenant.py` | 单 key 单 schema；多租户要自己写 |

**[SRC]** 全部 13 个 scope 的含原文判定（逐个核过）：

| scope | 含原文 | 依据 |
|---|---|---|
| `retain_extract_facts` | **是** | `fact_extraction.py:2511` |
| `consolidation_dedup` | **是** | `consolidator.py:374-377` `_DEDUP_PROMPT.format(new=anchor_text, existing=best_text)` |
| `reflect` / `reflect_structured` / `reflect_tool_call` | **是** | reflect 读记忆文本推理 |
| `memory_think` | **是** | 同上 |
| `final_rewrite` | **是** | 改写记忆文本 |
| `decision_recall_dedup` / `decision_recall_rerank` / `decision_consolidation_triage` | 可能 | `decision_reranker.py:125` 传入 `state`（候选记忆） |
| `mental_model_delta_ops` / `mental_model_retraction_ops` | 可能 | 同上 |
| `verification` | **否** | `xai_oauth_llm.py:665-673` 只发 `"Say 'ok'"` 做 provider 探测 |
| `embedding_*`（前缀） | **待实测** | `llm_trace.py:658` 单独归类；embeddings input 是文本，接入前应实测 |

**[INF]** 接入时建议先跑一次 trace 表审计：写入几条记忆后 `SELECT scope, length(input) FROM llm_requests` 看实际落了什么，再定排除列表。

**结论**：Hindsight 可以作为 Thinkback 的引擎，但**必须把上述配置写进部署基线并加契约测试钉住**，否则就继承了默认的治理缺口。Thinkback 的价值不在于「不用 Hindsight」，而在于**把这些约束变成可审计、可验证的部署契约**（见 `docs/research/engine-port-redesign.md`）。

---

## 1. 写入契约

### 1.1 retain 是异步的（async），有两条入口

**[SRC]** `engine/interface.py:63-84`：

```text
@abstractmethod
async def retain_batch_async(
    self, bank_id: str, contents: list[dict[str, Any]], *,
    request_context: "RequestContext", document_tags: list[str] | None = None,
) -> dict[str, Any]:
    """... Returns: Dict with processing results."""
```

**[SRC]** `engine/interface.py` 文件末另有 `submit_async_retain(...) -> dict[str, Any]`，docstring：「Returns: Dict with operation_id and items_count.」——即**提交即返回 operation id**，真正写入在 worker 里跑。

两种都是 `async def`。`submit_async_retain` 是**真异步**（队列）；`retain_batch_async` 是**协程内的同步语义**（await 返回即写完）。

### 1.2 返回什么

**[SRC]** `engine/retain/types.py` `RetainBatchResult`：

```text
@dataclass(frozen=True)
class RetainBatchResult:
    memory_ids: list[list[str]]
    """Created memory-unit ids, one inner list per submitted content item, in order."""
    usage: TokenUsage
    processed_content_tokens: int | None
```

`memory_ids` 是 **unit id 的二维列表**，按提交顺序对齐。**这是可点查的 ID**（见 §2）。

`processed_content_tokens` 语义细致到可以直接做计费对账 **[SRC]**（`types.py` 同上）：

> `0` when nothing was re-extracted (a delta whose chunks all matched), and `None` when the path does not account for it. **`None` and `0` are therefore *not* interchangeable**: the former means "unknown", the latter "known to be nothing".

### 1.3 有没有 ADD/UPDATE/DELETE 事件语义

**没有。** **[SRC]** retain 返回的是 `memory_ids`，不返回事件类型。全仓库没有任何 `event: "ADD"|"UPDATE"|"DELETE"` 形态的返回结构。

Hindsight 的「更新」语义是**文档级覆盖**，不是记忆级事件 **[SRC]** `engine/retain/types.py` `RetainContentDict`：

```text
update_mode: Literal["replace", "append"]
# "replace" (default) deletes old data and reprocesses.
# "append" concatenates new content to the existing document and reprocesses.
```

`replace` 会**删掉旧文档的所有 facts** 再重抽（`engine/retain/fact_storage.py` `handle_document_tracking`：先 `scan_memories` 找出全部 outgoing unit ids → sweep 派生 observations → `delete_document_for_replace`）。**调用方拿不到「哪些事实被删了」的事件**——只有删除后的最终 unit id 列表。

**[INF]** 这对 Thinkback 意味着：`MemoryBackend.add()` 契约里「返回列表的元素通常形如 `{"id":..., "memory":..., "event": "ADD|UPDATE"}`」（`src/thinkback/domain/ports.py:447`）无法由 Hindsight 满足；Thinkback 的本地索引将无法区分「新写入」与「覆盖重抽」，`mark_memory_superseded` / `mark_memory_deleted` 的语义要重新设计。

### 1.4 写入失败会不会静默

**不会静默——这是 Hindsight 相对 mem0 的明确优势。** **[SRC]** `engine/retain/fact_extraction.py`（`extract_facts_from_contents` 内）：

```text
    # Never silently drop a document's memory. Any extraction failure (provider
    # rate-limit / timeout / 5xx, malformed response, token-limit, etc.)
    # propagates so the streaming producer surfaces it and the worker's
    # RetryTaskAt machinery retries the task — and ultimately fails it *loudly*
    # if the problem persists. Swallowing the error and substituting an empty
    # result here used to commit the document with 0 facts and mark the
    # operation `completed`, losing the memory with no signal. See issue #1833.
    valid_results = []
    for content, result in zip(contents, all_fact_results):
        if isinstance(result, Exception):
            raise result
```

抽取失败**上抛**，不提交事务。`extract_facts_from_text` 里更明确 **[SRC]**（同文件）：

```text
        # Fail the entire retain — partial extraction is not acceptable.
        # All successfully extracted facts are discarded because the transaction
        # hasn't committed yet.
        raise RuntimeError(f"Fact extraction failed: {len(failed_chunks)}/{len(chunks)} chunks failed. ...")
```

还区分了确定性失败类型（`ProviderContentPolicyError` / `ProviderAuthError` / `ProviderRateLimitResetError`），避免把不可重试的失败塞进重试循环。

**[SRC]** 但有一个**配置开关**会把这条改掉（`config.py`，「Retain reliability defaults」段）：

```text
DEFAULT_FAIL_ON_EXTRACTION_ERRORS = (
    False  # Preserve existing behavior: retain completes even if some chunks fail extraction
)
```

**默认 False**——即默认「retain completes even if some chunks fail extraction」。

#### 1.4.1 张力已解开：两条路径行为相反（复核补记）

**[SRC]** 上面「无条件 raise」与「默认 False」不矛盾，它们在**不同的代码路径**上：

| 路径 | 函数 | chunk 失败时 | 受 flag 支配 |
|---|---|---|---|
| 同步 / streaming | `extract_facts_from_contents` / `extract_facts_from_text` | **raise**（不提交事务，整个 retain 失败） | 否 |
| **batch API** | `engine/retain/fact_extraction.py:3507-3862` | **不 raise**，记进 `extraction_errors` 后 `continue`，chunk 记 0 fact | **是** |

batch 路径的证据 **[SRC]**（`fact_extraction.py`）：

```text
3511:    extraction_errors = RetainExtractionErrors()
...
3532:        if len(results) > 1:                      # 重复 custom_id
3535:            extraction_errors.add(message)
3536:            chunks_metadata.append(ChunkMetadata(chunk_text=chunk_content, fact_count=0, ...))
3541:            continue                              # ← 不 raise
3543:        if not results:                           # 缺失结果
3546:            extraction_errors.add(message)
3552:            continue                              # ← 不 raise
3557:        if result.error:                          # provider 报错
3560:            extraction_errors.add(message)
3566:            continue                              # ← 不 raise
```

末尾 `3862: await _write_batch_extraction_errors(pool, operation_id, schema, extraction_errors)` 把错误计数写进 `async_operations.result_metadata.extraction_errors_count`，再由 `memory_engine.py:6085-6089` 读它决定终态：

```text
fail_on_errors = get_config().fail_on_extraction_errors
if fail_on_errors and extraction_errors_count > 0:
    # 标 failed
```

`memory_engine.py:6064-6069` 的 docstring 自己说这是「Opt-in escape hatch」，并点明它要解决的就是静默：

> This surfaces **silently-dropped facts** as a hard failure rather than a clean success. Default is off, so existing behavior is unchanged (see issue #2700).

**结论 [SRC]**：batch 路径下，chunk 级抽取失败（provider 报错、结果缺失、结果重复、fact 缺 `what` 字段）**默认记 0 fact 并报 completed**——与 mem0 issue #7997 同一类静默失败，只是 Hindsight 至少把它记在了 `result_metadata` 里。`DEFAULT_FAIL_ON_EXTRACTION_ERRORS=False` 让这条路径默认不升级为失败。

**对 Thinkback 的意义 [INF]**：这恰好是 ADR-0015 治的病（`verify_l3_writes` 写入后回读校验）。若接 Hindsight，Thinkback **必须**把 `HINDSIGHT_API_FAIL_ON_EXTRACTION_ERRORS=true` 写进部署基线，并额外加一条「`result_metadata.extraction_errors_count > 0` 即 `degraded=true`」的检查——因为 flag 只把 operation 标 `failed`，不等于把错误翻译成 Thinkback 的 `degradation_reasons`。

### 1.5 幂等键

**有，且比 mem0 强。** **[SRC]** `engine/retain/orchestrator.py` `_persist_operation_document_id` / `_persist_facts_committed_checkpoint`：把 `document_ids`、`facts_committed`、`facts_committed_document_ids` 写进 `async_operations.result_metadata`，实现**流式 retain 的崩溃恢复**：

```text
async def _persist_facts_committed_checkpoint(conn, table, operation_id, document_id, unit_ids_count):
    """Record the streaming-retain crash-recovery checkpoint on an async operation."""
```

**[SRC]** 幂等性由 `operation_id` 承载（`orchestrator.py` `AppendWouldTruncateDocument` docstring：「the caller resubmits, and **retain is idempotent by `operation_id`**」）。

**[SRC]** 另有内容级去重：chunk `content_hash`（`fact_storage.py` `handle_document_tracking` 用 `sha256(combined_content)`），以及并发同内容写入时的「已存 chunk 跳过」（`orchestrator.py` `_drop_committed_chunks`）。

**[SRC]** 还有一条 append 单调性护栏——`orchestrator.py` `AppendWouldTruncateDocument`，值得 Thinkback 借鉴：

```text
    """An append produced a body that does not extend the document it was appending to.
    ... When that does not hold, the write is about to DESTROY committed content — and
    silently, because the chunks come from the real content, so extraction still looks
    correct and only the stored body is wrong. That is exactly how #3989 went unnoticed:
    an oversized append reported the new tail as the whole document, and the next append
    diffed against the truncated body and tombstoned the facts of the turns that were
    no longer in it.
    Raised rather than logged. ..."""
```

---

## 2. 写入后能否点查验证

**能。** 这是 Hindsight 满足 Thinkback ADR-0015 回读校验的前提。

**[SRC]** store 层有按 id 点查：`engine/memories/postgres.py` → `curation.get_memory_unit`；实现见 `engine/memories/pg/curation.py` `get_memory_unit(*, conn, ops, fq_table, bank_id, unit_id) -> dict[str, Any] | None`：

```text
    row = await conn.fetchrow(
        f"SELECT {select_cols}, NULL::text AS invalidation_reason, ... "
        f"FROM {fq_table('memory_units')} WHERE id = $1 AND bank_id = $2",
        unit_id, bank_id,
    )
    unit_state = "valid"
    if not row:
        row = await conn.fetchrow(
            f"SELECT {select_cols}, invalidation_reason, invalidated_at "
            f"FROM {fq_table('invalidated_memory_units')} WHERE id = $1 AND bank_id = $2", ...)
        unit_state = "invalidated"
    if not row:
        return None
```

注意三点语义：
1. **点查 miss 时会 fall back 到归档表** `invalidated_memory_units`，并把 `state` 标为 `"invalidated"`。所以「点查得到」不等于「可召回」——回读校验要读 `state` 字段，否则会把「已失效但可恢复」当成「已落盘且有效」。
2. `bank_id` 是点查的必需参数（`WHERE id = $1 AND bank_id = $2`）。跨 bank 点查会返回 None —— **这既是隔离也是约束**（Thinkback 的 `get(memory_id)` 签名没有 bank 维度，需要适配）。
3. HTTP 层存在 `GET_MEMORY_UNIT` 读操作枚举 **[SRC]** `extensions/operation_validator.py` `BankReadOperation.GET_MEMORY_UNIT`。

**[SRC]** `MemoryBackend.get` 契约（`ports.py:517-524`）要求「不存在返回 `None`」——Hindsight 满足。

**[INF]** 但 `MemoryBackend` 还要求 `get_all(user_id, memory_scope_id, limit)`（重试对账用）。Hindsight 对应物是 `list_memory_units(bank_id, *, limit=100, offset=0, ...)`（`interface.py`）——**分页 API，默认 100**，与 Thinkback 的 `MEMORY_LIST_PAGE_LIMIT = 4096` 单页上限语义不同。Thinkback 的注释说 mem0 一次只列一页，所以「逐个点查才能证明」；Hindsight 同理，`list_memory_units` 是 offset 分页，**同样需要点查作为擦除/写入的最终证据**。

---

## 3. 召回契约

### 3.1 每条结果带什么

**[SRC]** `engine/response_models.py` `MemoryFact`（节选）：

| 字段 | 说明 |
|---|---|
| `id`, `text`, `fact_type`, `context` | 基础 |
| `entities`, `tags`, `metadata`, `document_id`, `chunk_id` | 归属与来源 |
| `occurred_start` / `occurred_end` / `mentioned_at` | 三个时间轴（事件起/止/被提及） |
| `source_fact_ids`, `proof_count` | **仅 observation**：证据链与支持数 |
| `scores: RecallScores \| None` | 分数分解（见下） |

### 3.2 分数分解：有，但只有 4 项，且 2 项是「非 null 即过阈」

**[SRC]** `engine/response_models.py` `RecallScores`：

```text
class RecallScores(BaseModel):
    """Per-result recall scores from different stages of the pipeline.
    ``final`` is the value results are ranked by. ..."""
    final: float
    reranker: float | None   # Cross-encoder relevance, normalized 0-1. None when passthrough (rrf/interleave)
    semantic: float | None   # Vector cosine similarity (0-1). None if not surfaced semantically
    keyword: float | None    # Keyword/full-text (BM25) score (>= 0, unbounded). None if not surfaced by keyword
```

**四路检索里只有 semantic / keyword 两路的原始分被暴露；graph 与 temporal 两路没有分数返回。** **[SRC]** `engine/search/fusion.py` `reciprocal_rank_fusion`：

```text
            if source_name == "semantic" and retrieval.similarity is not None:
                arm_scores[doc_id].semantic = retrieval.similarity
            elif source_name == "bm25" and retrieval.bm25_score is not None:
                arm_scores[doc_id].keyword = retrieval.bm25_score
```

`source_names = ["semantic", "bm25", "graph", "temporal"]` ——graph / temporal 只记 rank（`source_ranks[doc_id][f"{source_name}_rank"] = rank`），**不记分**。**[SRC]** `engine/search/types.py` `ArmScores` 只有 `semantic` / `keyword` 两个字段。

**[SRC]** RRF 分数本身**不参与最终排序**：`engine/search/reranking.py` `apply_combined_scoring`：

```text
        # RRF: kept at 0.0 for trace continuity but excluded from scoring.
        # RRF is batch-relative (min-max normalised) and redundant after reranking.
        sr.rrf_normalized = 0.0
```

最终分是 `combined_score = CE_normalized × recency_boost × temporal_boost × proof_count_boost`（同函数）。**recency / temporal / proof_norm 三个中间量在 `ScoredResult` 上，但不在 `RecallScores` 响应模型里**——即调用方看得到 `final`，看不到 `final` 是怎么由三路 boost 乘出来的。

**[SRC]** `MinScores` 的语义警告值得逐字引用（`response_models.py`）：

> ``semantic`` and ``keyword`` are **retrieval-level** cutoffs pushed into their own SQL arm ... Each one constrains **only the arm it names**. Recall fuses four arms ... and a result reaches the response if *any* arm surfaced it, so a returned result may legitimately carry ``null`` for a stage it was not surfaced by ... Setting both does **not** restrict the response to results that clear both ... ``reranker`` and ``final`` are **post-query** filters ... so these *are* per-result predicates.

**[INF]** Thinkback 想要的「semantic/bm25/graph/temporal 各路贡献」在 Hindsight 上**只能拿到 2/4**，且 graph/temporal 只有 rank 没有分。若 Thinkback 的 explain 契约要求四路贡献，Hindsight 不满足。

### 3.3 explain

**没有 `explain` 参数。** `recall_async`（`interface.py:88-122`）的参数是 `budget / max_tokens / enable_trace / fact_type / question_date / include_entities / max_entity_tokens / include_chunks / max_chunk_tokens` ——**没有 explain**。

最接近的是 **`enable_trace: bool = False`** → `RecallResult.trace: dict[str, Any] | None`（`response_models.py`）。trace 里含 per-stage timings（`retrieval.py` 的 `timings` 字典：`temporal_extraction` / `store_recall` 等）。

**[SRC]** trace 的 per-arm timings 在 store-owned 路径下**全是 0.0**，且代码明说这不是「瞬间」而是「未测量」（`retrieval.py`）：

```text
            # A store-owned recall returns every arm from ONE call, so there is no per-arm
            # split to report and these stay 0.0 -- they are "not measured", not "instant", and
            # reading them as instant is what sent an investigation looking for the missing time
            # outside the store. `store_recall` carries what IS measurable: the whole call.
```

### 3.4 rerank 在哪一层、能不能关

**[SRC]** rerank 在**融合之后**（`fusion.py` 产出 `MergedCandidate` → `reranking.py` `CrossEncoderReranker._rerank` 打分）。融合有两种策略（`fusion.py`）：

- `reciprocal_rank_fusion(result_lists, k=60)` —— RRF
- `interleave_fusion(result_lists)` —— round-robin，docstring 解释了为什么存在：RRF 会把「只在单路 rank #1」的候选平均下去，导致 consolidation 去重找不到「twin」而重复建 observation

**[SRC]** rerank **可以关**，通过 `reranking` 模式：`engine/memories/base.py` `FullRecallRequest.reranking`：

```text
    #: ``"rrf"``, ``"interleave"`` or ``"cross_encoder"`` — the engine's ``reranking`` mode. The
    #: first two are passthrough (the fusion order stands); only the third calls a reranker.
    reranking: str = "rrf"
```

即 `rrf` / `interleave` 是 **passthrough（不调 reranker）**，`cross_encoder` 才调。

**[SRC]** 关键：**passthrough 时 final 分数会退化成纯 recency 排序**，代码为此打了补丁（`reranking.py` `apply_combined_scoring`）：

```text
    # When the configured cross-encoder is a passthrough (e.g.
    # RRFPassthroughCrossEncoder used by slim deployments), every
    # cross_encoder_score_normalized is identical and provides no relevance
    # signal. In that case the multiplicative recency / temporal / proof_count
    # boosts below become the *only* ranking signal — making the final order a
    # pure recency sort regardless of how relevant a candidate actually is.
    #
    # Detect that case and seed cross_encoder_score_normalized from the RRF
    # rank instead, so the boosts modulate a meaningful base score rather than
    # replacing it.
```

**[INF]** 「关掉 rerank」在 Hindsight 上不是「少一层排序」这么简单——它在 slim 部署下会改变排序语义。Thinkback 若提供 `rerank` 开关，必须知道这一层。

**[SRC]** 决策模型 reranker 的分数是**位置不是置信度**（`engine/search/decision_reranker.py` `DecisionModelReranker` docstring）：

> The scores handed back are positions, not confidences: descending from 1.0 in rank order. With `prune` on, a candidate judged no help scores exactly 0.0 ... The best candidate always survives.

且 `RANK_SCORE_PROVIDERS = frozenset({"typesafe", "decision_model"})` 时 `min_scores.reranker` 会被 **HTTP 400 拒绝**（`cross_encoder.py` 注释 + `MinScores` docstring）。

### 3.5 p95 延迟量级

**未核。** 本次审计未找到 Hindsight 官方发布的 p95 延迟数字（仓库内无 benchmark 报告；`benchmarks.hindsight.ai` 是外部站点，本次无网络访问工具，无法核实）。README 提到 benchmark 覆盖 "per-model accuracy, latency and cost"，但**具体数字未核**。

**[SRC]** 代码内可引用的延迟相关实测（**不是 p95，是特定微基准**）：
- `engine/search/temporal_extraction.py`：16 并发时间抽取 `inline total=1318ms / loop stall max=1318ms` → `max_workers=1 total=1438ms / loop stall max=2.8ms`（据此选了单 worker）
- `engine/search/retrieval.py` 注释：`parallel_retrieval` 报 135ms vs 裸 store 查询 33ms
- `engine/embeddings.py`：TEI `903 texts/s @ 1 in-flight` vs `2,080 @ 8`（#4039）
- `engine/llm_trace.py`：`orjson` 优化前 stdlib `json.dumps` 占 API busy CPU 的 ~3.5%（450 recalls/s 时）

---

## 4. 擦除完整性缺口（**本次审计最重要的产出**）

### 4.1 删除能力清单：完整，且远超 README 呈现

README 全文搜不到 forget/erase/delete/purge/gdpr（已核实）。**但删除能力在源码里非常完整**——这是第一个「README 没说但源码里有」的反差。

| 能力 | 入口 | 物理/逻辑 | 源码位置 |
|---|---|---|---|
| 单条记忆删除 | `delete_memory_unit(unit_id, *, bank_id=None)` | **物理**（PG 路径） | `memory_engine.py:12356` |
| 批量记忆删除 | `delete_memory_units(unit_ids, *, bank_id=None)` | **物理** | `memory_engine.py:12519` |
| 文档删除（连带其 memories） | `delete_document(document_id, bank_id)` | **物理** | `memory_engine.py:11950` |
| bank 级删除 / 只清记忆 | `delete_bank(bank_id, *, fact_type=None, delete_bank_profile=True)` | **物理** | `memory_engine.py:12737` |
| 清空 observations | `clear_observations(bank_id)` | **物理** | `memory_engine.py`（`delete_bank` 之后） |
| 失效（不删除，可恢复） | `invalidate_memory(...)` | **逻辑**（迁表） | `pg/writes.py` |
| 恢复已失效 | `restore_memory(...)` | 逻辑→物理回迁 | `pg/writes.py` |

**[SRC]** 单条删除的级联语义（`memory_engine.py:12356` `delete_memory_unit` docstring）：

```text
        Delete a single memory unit and all its associated links.
        Due to CASCADE DELETE constraints, this will automatically delete:
        - All links from this unit (memory_links where from_unit_id = unit_id)
        - All links to this unit (memory_links where to_unit_id = unit_id)
        - All entity associations (unit_entities where unit_id = unit_id)
        Observations referencing this memory are deleted and their other source
        memories are reset for re-consolidation.
```

返回 `{"success": bool, "unit_id": str|None, "message": str}`。**注意：这是「删除是否命中」的布尔，不是擦除回执**——它不证明原文在所有存储位置都消失了。

### 4.2 tombstone：存在，且是 store-owned 路径的**唯一**写入

**[SRC]** `memory_engine.py:12439` 附近（`delete_memory_unit` 内）：

```text
                    # For a store that owns its memories the tombstone is the ONLY write here: the
                    # relink/prune enqueues above route to the store too, so nothing in this Postgres
                    # transaction has to be atomic with it.
```

**[SRC]** tombstone 语义在 store 层是**替换式写入**的一部分，不是独立的「防复活」记录（`engine/memories/base.py` `RetainDocumentPart`）：

```text
    #: What this part replaces, if anything: `None` replaces nothing, an empty list replaces the
    #: WHOLE document, and a non-empty list names the chunk ids whose facts go. Only the first part
    #: of a document may carry it — a later one would tombstone its own siblings.
    replace_chunk_ids: list[str] | None = None
```

**[SRC]** tombstone 误杀旧事实是**已知且已修的历史缺陷**（`orchestrator.py` `AppendWouldTruncateDocument`，已在 §1.5 引用）：append 截断导致下一轮 diff 把被截掉内容的事实 tombstone 掉。**这是真实的数据丢失事故，已加单调性护栏。**

**[SRC]** PG 路径下删除是**真物理 DELETE**，没有 tombstone 表：`engine/memories/pg/engine_curation.py`

```text
async def delete_memory(*, conn, ops, fq_table, bank_id, unit_id) -> str | None:
    """Delete one memory (its links first, in lock order); the deleted id, or None."""
    if bank_id:
        await ops.delete_unit_links(conn, fq_table("memory_links"), bank_id, [unit_id])
    deleted = await conn.fetchval(f"DELETE FROM {fq_table('memory_units')} WHERE id = $1 RETURNING id", unit_id)
    return str(deleted) if deleted is not None else None
```

### 4.3 history/audit 表是否保留已删原文

分三套机制，**结论各不相同**——这是最容易搞错的地方。

#### (a) `document_history`（变更历史）：**不存原文**，但有界且同步路径不进

**[SRC]** `engine/document_history.py` 模块 docstring（逐字）：

> No table of its own: each change is written onto the async operation that carried it, as a ``document_events`` list in ``result_metadata`` — **ids and counts only, never text**, every id list capped at :data:`MAX_IDS`. ... That bounds it by design: it reaches back as far as operations are kept (``HINDSIGHT_API_OPERATION_RETENTION_DAYS``), and **a change that ran without an operation — a synchronous retain, or an edit with auto-consolidation off — is not in it**.

**[SRC]** `MAX_IDS = 100`（同文件）：「Ids kept per list on one event. The count is always exact; past this only the first ids are kept.」

**[SRC]** `DocumentEvent` 的字段全是 id / 计数：`document_id, kind, operation_id, fact_id, facts_added, facts_removed, observations_created/updated/removed`（各为 `ObservationIdSample{count, ids}`）。**没有 text 字段。**

**关键修正（相对编排者提供的线索）**：`HINDSIGHT_API_OPERATION_RETENTION_DAYS` 的默认值是 **0 = 永不清**。**[SRC]** `config.py`：

```text
# Terminal rows keep their payload and metadata for one coherent debug/retry TTL.
# Zero retention days disables automatic pruning entirely, and is the default:
# operation history is a user-visible audit trail, so bounding it is an opt-in
# policy decision rather than something an upgrade silently applies.
DEFAULT_OPERATION_RETENTION_DAYS = 0
```

**所以默认情况下 operation 历史是永久保留的**（不是编排者推测的「到期就清」）。这意味着 `document_events` 默认永久累积——但因为只存 id/计数，**不构成原文泄漏**。

**[INF]** 对 Thinkback 的意义：删除历史不存原文 → **物理擦除不会因审计表泄漏原文**，这比 mem0 强（mem0 的 `history` 表存 `old_memory`/`new_memory` 原文，Thinkback 得靠 `purge_history` 去清）。但 Hindsight 的账本**id 列表截断到 100**、**同步 retain 不进历史**，且**没有操作人字段**——不满足 Thinkback「审计只留范围、数量、时间与操作人」的可验证承诺（`DocumentEvent` 有 `created_at`，无 actor/operator）。

#### (b) `audit_log`（操作审计）：**默认关，且存完整 request/response JSON**

**[SRC]** `config.py`（「Audit log defaults」段）：

```text
DEFAULT_AUDIT_LOG_ENABLED = False  # Disabled by default
DEFAULT_AUDIT_LOG_ACTIONS = ""  # Empty = audit all eligible actions
DEFAULT_AUDIT_LOG_RETENTION_DAYS = -1  # -1 = keep forever
```

**[SRC]** `engine/audit.py` `AuditLogger._safe_log` 的 INSERT 列：

```text
                    INSERT INTO {table}
                        (id, action, transport, bank_id, started_at, ended_at, request, response, metadata)
```

**`request` 与 `response` 是完整 JSON body**。`audit_context` 用法（`audit.py`）：

```text
    async with audit_context(logger, "retain", "http", bank_id, request_dict) as entry:
        result = await do_work()
        entry.response = result_dict
```

**[SRC]** 且 `audit_log` 的写入是 **fire-and-forget，失败只 warning**（`audit.py` `_safe_log`：`except Exception as e: logger.warning(f"Audit log write failed...")`），`log_fire_and_forget` 靠 `PendingWrites` 异步排空。**审计可能丢行且不告知调用方。**

**[SRC]** 默认关 + 保留期永久 = **默认部署下 `audit_log` 是空的**。启用后它是**原文泄漏源**（recall 的 response body 含记忆文本；retain 的 request 含提交内容）。

**[SRC]** 一个值得注意的设计：`DESTRUCTIVE_ACTIONS`（`audit.py`）——无论 audit 开关如何，破坏性操作都强制打一条 INFO 日志：

```text
# Actions that remove or replace a bank's data. Each call logs one INFO line whatever the
# audit setting, so "who deleted my bank" has an answer with audit off (#5960).
DESTRUCTIVE_ACTIONS: frozenset[str] = frozenset({
    "delete_bank", "clear_memories", "delete_document", "delete_mental_model",
    "clear_mental_model", "delete_page_node", "delete_directive", "delete_bank_alias",
    "delete_webhook", "clear_observations", "clear_memory_observations",
    "import_bank_template", "import_documents", "import_bank_transfer",
})
```

**注意 `delete_memory_unit` / `delete_memory_units`（单条/批量记忆删除）不在这个集合里**——**单条记忆删除连强制日志都没有**。**[INF]** 这是 Thinkback 擦除审计的直接缺口：最频繁的删除动作（单条）既不进 `audit_log`（默认关），也不进 `DESTRUCTIVE_ACTIONS` 的兜底日志。

#### (c) `llm_requests`（LLM trace）：**默认开，存原文，单条删除不清理** ← **致命缺口**

**[SRC]** `config.py`（「LLM request tracing defaults」段，逐字）：

```text
DEFAULT_LLM_TRACE_ENABLED = True  # Enabled by default
DEFAULT_LLM_TRACE_SCOPES = ""  # Empty = trace all call scopes
DEFAULT_LLM_TRACE_EXCLUDE_SCOPES = ""  # Empty = exclude nothing
DEFAULT_LLM_TRACE_RETENTION_DAYS = 1  # Retain trace rows for 1 day by default
DEFAULT_LLM_TRACE_MAX_CHARS = 50000  # Truncate stored input/output beyond this many chars
DEFAULT_LLM_TRACE_DELETE_WITH_DOCUMENT = False  # Keep a deleted document's trace rows until the retention sweep
```

**[SRC]** `engine/llm_trace.py` 模块 docstring：

> Fire-and-forget recording of every model call Hindsight makes (both successes and failures) into the ``llm_requests`` table, per bank: LLM calls, embeddings, reranker calls and decision-model calls. ... **Each row captures the input, the output**, token usage ..., finish reason, and caller metadata.

**[SRC]** `_INSERT_COLUMNS` 含 `input, output` 两列 jsonb；`LLMRequestRecord` 的 `input` 是 `structured_input` 或 `list(messages)`——**即送进模型的完整 prompt**。对 retain 而言，**input 就是用户提交的事件原文**（chunk 文本），**output 是抽出的事实**。

**[SRC]** `max_chars` 默认 50000（`LLMTraceRecorder.__init__(..., max_chars: int = 50000)`），截断而非丢弃（`_safe_json`）。

**[SRC]** 清理路径**只有三条，单条记忆删除不在其中**：

1. **按时间的 retention sweep**（`engine/maintenance.py` `_run_retention`）：
```text
    async def _run_retention(self, cfg: ConfigLike) -> None:
        if cfg.audit_log_retention_days > 0:
            await self._purge_expired("audit_log", "started_at", cfg.audit_log_retention_days)
        if cfg.llm_trace_enabled and cfg.llm_trace_retention_days > 0:
            await self._purge_expired("llm_requests", "started_at", cfg.llm_trace_retention_days)
```
默认 1 天。**这是「等过期」，不是「擦除」。**

2. **按文档的删除**（`memory_engine.py:11950` `delete_document`）：受 `HINDSIGHT_API_LLM_TRACE_DELETE_WITH_DOCUMENT` 控制，**默认 False**。置 True 时（`memory_engine.py` `delete_document` 内）：
```text
                        _traced = llm_requests_locked_in_id_order(
                            _llm_table,
                            "bank_id = $1 AND (metadata->>'document_id' = $2"
                            " OR metadata->'memory_ids' ?| $3::text[]"
                            " OR metadata->'source_memory_ids' ?| $3::text[])",
                        )
                        await conn.execute(f"{_traced} DELETE FROM {_llm_table} t USING target WHERE t.id = target.id", ...)
```
即按 `document_id` / `memory_ids` / `source_memory_ids` 三个 metadata 键删行。**这是按文档的，不是按单条记忆的**——`delete_memory_unit` 里**没有**这段代码（已通读 `memory_engine.py:12356-12519` 全文确认）。

3. **按 bank 的删除**（`memory_engine.py:12737` `delete_bank`）：**无条件清理**，且代码注释确认 trace 里确有记忆原文：
```text
                        if delete_bank_profile:
                            # The bank's request history holds its prompts and model output (memory
                            # text included) and has no FK to banks, so it goes with the bank rather
                            # than waiting for the retention sweep (#5839). PG-only table.
```
**注意**：`delete_bank_profile=False`（只清记忆、保留 bank）时**不清 trace**。

**[SRC]** 那个 opt-in 开关的实现自己承认有窗口（`delete_document`）：
```text
            # The recorder holds new rows for up to 0.5s before writing them: a retain answered just
            # before this delete would otherwise land its row after the DELETE below and outlive the
            # document. This only covers this process; a worker's in-flight calls can still land
            # late, and the retention sweep removes those.
```

### 4.4 结论：Thinkback 四档承诺的映射

| Thinkback 档位 | Hindsight 能否满足 | 依据 |
|---|---|---|
| 1 不可召回 | ✅ | `delete_memory_unit` 物理删 `memory_units` 行，recall 四路都查不到 |
| 2 逻辑删除 | ✅ | `invalidate_memory` 迁表到 `invalidated_memory_units`，可 `restore_memory` 回迁 |
| 3 **物理擦除** | ❌ **不满足** | 原文仍留在 `llm_requests.input/output`（默认 1 天；运维调大则更久）；单条删除不触发任何 trace 清理 |
| 4 备份过期 | — | Thinkback 明确「无机制故不宣称」（ADR-0001）；Hindsight 的 trace 保留期实质是这一档 |

**[INF]** Thinkback 声明第三档「在单副本部署下成立」，而 Hindsight 的第三档实际是第四档语义（「等保留期过期」）——**这正是 Thinkback 明确说「无机制故不宣称」的那一档**。若 Thinkback 接入 Hindsight 并沿用现有对外口径，就是**对外宣称了实际不成立的擦除承诺**——按 ADR-0001 的措辞，这是合规事故而非质量缺陷。

**可行的缓解措施**（均为配置/运维层，不改 Hindsight 代码）：
- `HINDSIGHT_API_LLM_TRACE_ENABLED=false` —— 彻底关掉 trace（代价：丢失全部 LLM 可观测性）
- `HINDSIGHT_API_LLM_TRACE_EXCLUDE_SCOPES=<retain 抽取 scope>` —— 排除 retain 抽取（代价：抽取失败无 trace 可查；**retain 抽取的 scope 名本次未核**，见 §12.6）
- `HINDSIGHT_API_LLM_TRACE_RETENTION_DAYS` 调到最小 + 缩短 `HINDSIGHT_API_RETENTION_SWEEP_INTERVAL_SECONDS` —— 缩小窗口但**不消除**
- 擦除流程里由 Thinkback **自己**执行 `DELETE FROM llm_requests WHERE bank_id=? AND (metadata->'memory_ids' ?| ?)` —— 复刻 `delete_document` 的 SQL。**但这是绑定 Hindsight 私有表结构**，与 Thinkback 在 mem0 上踩过的坑同性质（landscape 文档 §9 已警示 mem0 的 `history`/`messages` 是私有实现细节）。

### 4.5 embeddings 向量：PG 路径下随行删除

**[SRC]** 向量是 `memory_units.embedding` 列（`pg/writes.py` `insert_facts` 用 `embedding_to_pgvector`），**不是独立索引表**。`delete_memory` 的 `DELETE FROM memory_units` 一并删掉向量列。

**[SRC]** 但**per-bank HNSW 索引是独立的 DDL 对象**，删除 bank 后才 drop（`delete_bank`）：
```text
            # Drop per-bank vector indexes AFTER the transaction commits: the
            # drop runs CONCURRENTLY (see ops.drop_bank_vector_indexes), which
            # cannot run inside a transaction block. ...
            if bank_internal_id:
                await retry_with_backoff(
                    lambda: bank_utils.drop_bank_vector_indexes(conn, bank_internal_id, ops=self._backend.ops),
                    max_retries=7, max_delay=10.0)
```

**[SRC]** 单条记忆删除后，向量索引里会留下**指向已删行的索引项**（HNSW 图节点）直到 vacuum——这是 PostgreSQL/pgvector 的固有行为，Hindsight 未做额外处理（`_submit_vector_index_maintenance_quietly(..., grew=False)` 只在 bank 保留时触发 reconcile，不做 vacuum）。

**[INF]** 这是「物理擦除」的字节级硬伤：已删向量在 vacuum 前仍可能从索引页读出。**但注意 mem0 + Milvus 有完全相同的问题**（Milvus 的 growing segment / compaction），所以这不是 Hindsight 相对 mem0 的退化——是共同边界。Thinkback 现有口径（「第三档在单副本部署下成立」）若已接受 Milvus 的 compaction 语义，则向量残留可接受；**真正的新增缺口是 `llm_requests` 里的明文原文**。

### 4.6 对象存储（附件 / 导出归档）

**[SRC]** `engine/storage/base.py` `FileStorage.delete_prefix`：

```text
    async def delete_prefix(self, prefix: str) -> int:
        """Delete every file whose key starts with ``prefix``; return how many.
        How a bank's files go when the bank does: its keys share one prefix
        (see bank_storage_prefix), so the sweep needs no row to enumerate them.
        Not abstract, so a backend written before this existed still loads; callers treat it as best-effort."""
        raise NotImplementedError(...)
```

`delete_prefix` **不是抽象方法**——未实现的后端会 `NotImplementedError`，而调用方「treat it as best-effort」。**[INF]** 即：老后端上「删 bank」会静默留下对象存储里的全部文件。

**[SRC]** 删除路径上确实调用了文件清理，且 `_delete_files_quietly` 在事务**提交之后**执行（`delete_document`：`await retry_with_backoff(_delete)` → `await self._delete_files_quietly(orphaned_files)`）。

**[SRC]** `delete_bank` 的前缀清理区分「删 bank」与「清记忆」：
```text
        if not fact_type:
            prefix = bank_storage_prefix(bank_id)
            await self._delete_files_quietly(
                legacy_files,
                prefixes=[prefix] if delete_bank_profile
                # `documents/` holds the per-document attachment copies; `attachments/`
                # is where a bank retained before an attachment belonged to its
                # document still keeps its shared blobs.
                else [f"{prefix}documents/", f"{prefix}attachments/", f"{prefix}files/"],
            )
```

**[SRC]** 附件行的清理是**派生而非声明**（`fact_storage.py` `sync_document_attachments`）：
> Which attachments a document carries is *derived* from its canonical text, never supplied, so a re-ingest, an append or a delta re-extraction cannot leave behind a row the text stopped referencing. ... **The bytes are not deleted here.** This runs inside the retain's transaction, and a rollback would restore rows whose blobs are already gone; the caller reclaims them afterwards.

**[SRC]** 还有 legacy key 的兜底（`pg/engine_curation.py` `purge_bank_rows`）：pre-tenant-prefix 的文件 key 不在 bank prefix 下，只有 `attachments`/`documents` 行知道，所以读出来交给 post-commit sweep。

**[INF]** 对象存储是**多副本共享**的——Thinkback ADR-0001 的「单副本是当前发布边界，『本 pod』即『全部』」在这里**不成立**：对象存储（S3/GCS/Azure）跨进程共享，一次擦除可以清到全部副本；但反过来，**任何漏掉的路径也是全局泄漏**。`_delete_files_quietly` 是 best-effort（quietly），失败只记日志。

---

## 5. 隔离强度

### 5.1 bank 隔离是**应用层 filter**，不是 schema 级

**[SRC]** bank 隔离 = 每张表都有 `bank_id` 列，每条 SQL 带 `WHERE bank_id = $1`。例：`pg/curation.py` `get_memory_unit` 的 `WHERE id = $1 AND bank_id = $2`；`pg/engine_curation.py` `purge_bank_rows` 的 `DELETE FROM ... WHERE bank_id = $1`。

**schema 是租户级，不是 bank 级**。**[SRC]** `engine/schema.py`：

```text
def fq_table(table_name: str) -> str:
    """Get fully-qualified table name using the current schema context. ..."""
    _guard(table_name)
    return fq_store_table(table_name)

def fq_store_table(table_name: str) -> str:
    if _is_oracle():
        return table_name
    return f"{get_current_schema()}.{table_name}"
```

**[SRC]** `extensions/tenant.py` `TenantContext` docstring：

```text
    """Tenant context returned by authentication.
    Contains the PostgreSQL schema name for tenant isolation.
    All database queries will use fully-qualified table names
    with this schema (e.g., schema_name.memory_units)."""
    schema_name: str
```

### 5.2 TenantExtension 的 PG schema 隔离**默认不开**，且默认**不做鉴权**

**[SRC]** `extensions/builtin/tenant.py` `DefaultTenantExtension`：

```text
class DefaultTenantExtension(TenantExtension):
    """Default single-tenant extension with no authentication.
    This is the default extension used when no tenant extension is configured.
    It provides single-tenant behavior using the configured schema from
    HINDSIGHT_API_DATABASE_SCHEMA (defaults to 'public').

    Features:
    - No authentication required (passes all requests)
    - Uses configured schema from environment
    ..."""

    async def authenticate(self, context: RequestContext) -> TenantContext:
        """Return configured schema without any authentication."""
        return TenantContext(schema_name=self._schema)
```

**默认部署：任何能连到 8888 端口的调用方都能读写任何 bank。** 内置的 `ApiKeyTenantExtension` 也只是**单 key + 单 schema**：

```text
    async def authenticate(self, context: RequestContext) -> TenantContext:
        """Validate API key and return configured schema context."""
        if context.api_key != self.expected_api_key:
            raise AuthenticationError("Invalid API key")
        return TenantContext(schema_name=get_config().database_schema)
```

多租户（每租户一个 schema）需要**自己实现 TenantExtension**：「For multi-tenant setups with separate schemas per tenant, implement a custom TenantExtension that looks up the schema based on the API key or token claims.」

**[INF]** 这与 mem0 OSS 的处境**同构**（landscape §1.7：「Multi-tenant isolation = filter-level only. Any caller can pass any `user_id`」）。Thinkback 现有的判断——「隔离是服务属性，不是引擎属性，Thinkback 可以 enforce scope-by-caller 并 fail closed」——对 Hindsight 同样适用。**但 Hindsight 提供了 mem0 没有的隔离原语**：

**[SRC]** bank 内的**标签级隔离**（`extensions/operation_validator.py` `resolve_tag_scope`），这是一个真正强的设计：

> The engine AND-s the returned groups into every tag-scoped operation, on top of whatever filter the caller asked for, so a caller can narrow its scope but never widen it:
> - filtered reads ... only see rows inside the scope;
> - reads and writes of one item by id ... answer **404** when the item's tags fall outside it;
> - a mental model created or updated by the caller records the scope in its trigger (`scope_tag_groups`), which every refresh AND-s in;
> - whole-bank operations (export, clone, import, bank-wide clears, deleting the bank, changing its config ...) are **refused (403)**: they cannot be narrowed.

**[SRC]** 标签过滤下的计数/日期**重算而非读存储值**（`pg/curation.py` `visible_entity_stats_sql`）：
> The stored ``entities.mention_count`` / ``first_seen`` / ``last_seen`` count every memory in the bank, so a tag-filtered read that returned them would tell the reader how much out-of-scope memories mention an entity (#5031).

**[SRC]** 源文本跟随**文档**的标签而非事实的标签（`engine/source_scope.py` 模块 docstring）：
> Source text (a chunk, or a document's full text) therefore follows its DOCUMENT's tags, not the fact's: returning it because the fact matched hands the reader the rest of a document their filter excludes.

**但 `resolve_tag_scope` 是可选扩展钩子，默认返回 None（不限制）。** **[SRC]** `operation_validator.py`：

```text
    async def resolve_tag_scope(self, ctx: TagScopeContext) -> "list[TagGroup] | None":
        """... Returns: Tag groups every reachable row must satisfy (AND-ed), or None for no restriction."""
        return None
```

### 5.3 跨 bank 泄漏可能

**[SRC]** 有一处历史泄漏已修：`engine/chunk_ids.py` 模块 docstring：

> The naive ``f"{bank_id}_{document_id}_{index}"`` was not injective. Bank ids and document ids are arbitrary caller-supplied strings, so ``("a", "b_c")`` and ``("a_b", "c")`` both produced ``a_b_c_0`` and **the second bank's retain overwrote the first bank's chunk text (issue #4244)**. Escaping the separator inside each component makes the join unambiguous.

**[SRC]** bank alias 解析的缓存键必须带 schema，否则跨租户串流量（`engine/bank_aliases.py`）：
```text
def _key(alias: str) -> tuple[str, str]:
    """Keyed on ``(schema, alias)``, never the alias alone: schema is the tenant
    boundary, and aliases are caller-chosen, so two tenants routinely pick the same
    string. A key without the schema would route one tenant's traffic into another's bank."""
```

**[SRC]** 还有一处**已知未关闭的竞态**（`bank_aliases.py` `create_alias`）：
> That leaves one race: a bank auto-created under this exact string between the NOT EXISTS and the commit. **It is left open on purpose** rather than paid for with an advisory lock on the bank-create hot path, because :func:`resolve` checks ``banks`` first -- so the real bank wins, and the loser is a dead alias rather than misrouted data.

**[INF]** 结论：Hindsight 的 bank 隔离强度 **≈ mem0 OSS**（应用层 filter，无引擎级强制），但**多提供了两个可选的强原语**（PG schema 级租户、TenantExtension 标签 scope），而这两个默认都不开。Thinkback 接入时必须自己在服务层做 scope-by-caller 绑定——与现在对 mem0 的做法一致，不是新增工作量。

---

## 6. 抽取控制权：有 `infer=False` 的近似物（`chunks` 模式），但语义不等价

这是 Thinkback 归属校验与 `extraction_mode=own` 逃生舱的落地障碍。

### 6.1 抽取模式只有 5 种，全部由引擎的 LLM 决定事实内容

**[SRC]** `config.py`（「retain extraction」段）：

```text
DEFAULT_RETAIN_EXTRACTION_MODE = "concise"  # Extraction mode: "concise", "verbose", or "custom"
RETAIN_EXTRACTION_MODES = ("concise", "verbose", "custom", "verbatim", "chunks")  # Allowed extraction modes
```

| 模式 | 事实文本来自 | 是否调 LLM |
|---|---|---|
| `concise`（默认） | LLM 抽取 | 是 |
| `verbose` | LLM 抽取（更详尽） | 是 |
| `custom` | LLM 抽取 + 自定义指令 | 是 |
| `verbatim` | **原始 chunk 文本** | **是**（只抽 metadata：when/where/who/fact_type/entities） |
| `chunks` | **原始 chunk 文本** | **否** |

**[SRC]** `chunks` 模式（`engine/retain/fact_extraction.py` `_extract_facts_chunks`）：

```text
    """
    chunks mode: no LLM call, no entity extraction.
    Each chunk becomes one memory unit with the raw text as fact_text.
    User-provided entities from RetainContent.entities are picked up downstream
    by entity_processing.py — they are the sole source of entity data in this mode.
    """
```

且 dispatch 位置保证了它**不碰 LLM 队列**（`extract_facts_from_contents`）：

```text
    # chunks mode: skip LLM entirely, store each chunk as-is
    # Must come before the batch-API check so no LLM queue/locks are acquired
    if config.retain_extraction_mode == "chunks":
        return _extract_facts_chunks(contents, config)
```

**[SRC]** `verbatim` 模式仍调 LLM 抽 metadata，但事实文本被 chunk 原文覆盖（`_collapse_to_verbatim`）。

### 6.2 与 Thinkback 需求的差距

**[INF]** Thinkback 需要的是「**自己给 facts，不让引擎的 LLM 抽**」——即调用方提交的是**事实列表**，引擎只负责 embed + 存储 + 建索引。Hindsight 的最接近物是 `chunks` 模式，但它是「**把原文整段当一条事实**」：

- `chunks` 模式下「一条 chunk = 一条记忆」。Thinkback 提交一条「原子事实」，仍会被 `chunk_text()` 按 `retain_chunk_size` 切分（`fact_extraction.py` `chunk_text`）——**事实的原子性由 Hindsight 的分块器决定，不由 Thinkback 决定**。
- `chunks` 模式**不做实体抽取**（`entities=[]`），只接受 `RetainContent.entities` 里调用方给的实体。所以 Thinkback 得自己解析实体，且 `entity_processing.py` 仍会做模糊解析（`resolve_entities=True` 默认会跟库内已有实体合并；`resolve_entities=False` 才按字面）。
- **没有 `infer` 参数**：`retain_batch_async(bank_id, contents, *, request_context, document_tags)` 里 `contents` 的每个 dict 只能是 `RetainContentDict`（content / context / event_date / metadata / document_id / entities / resolve_entities / tags / attachment_filenames / observation_scopes / update_mode / force_reextract）——**没有「这是事实不是原文」的标志**。

**[SRC]** 唯一「调用方接管抽取」的现成路径是 **transfer import**（`engine/transfer/importer.py` 模块 docstring）：

> For each batch of documents the importer rebuilds the extracted facts, re-embeds them with the *target* bank's embedding model, then runs entity resolution (Phase 1) and the fact/link insert (Phase 2) — exactly the steps a multi-item retain runs after LLM extraction. **No LLM is called.**

**[INF]** 但它要求输入是 Hindsight 自己的 **transfer archive zip 格式**（`manifest.json` + `documents/*.json` + `observations.json` + …）。Thinkback 每次写入都构造一个 zip 归档 = **荒谬的开销**。这条路径证明了「架构上支持无 LLM 写入」，但**没有面向单次写入的 API**。

**[SRC]** 另一处部分控制：`extensions/operation_validator.py` `filter_retain_facts`：

```text
    async def filter_retain_facts(self, ctx: RetainFactsContext) -> list[MemoryReview] | None:
        """
        Review the memories a retain extracted, before they are embedded and stored.
        Return one ``MemoryReview`` per ``ctx.facts`` item, in order, to drop a memory or
        replace its tags; return None to keep them all unchanged. ...
        """
```

`MemoryReview` 的能力边界被明确限定：
> Deliberately small: an extension may **drop the item or replace its tags, nothing else**. Rewriting text is not offered — the text is what the embedding, entities and links are built from, and a rewrite would have to redo all of them.

**[SRC]** 拦截点确认在 **embed 之前**（`orchestrator.py` `_extract_and_embed`）：
```text
    # Reviewed before embedding, so a dropped memory costs no embedding and every later step
    # (entities, links, observations) sees only what the extension kept.
    if fact_filter is not None:
        extracted_facts = await fact_filter.review(extracted_facts, document_id)
        if not extracted_facts:
            return _EmbeddedExtraction(extracted_facts, [], chunks, usage)
```

**[INF]** 即 Thinkback 可以**否决**一条抽取结果（`keep=False`），但**不能提供**自己的事实。归属校验（ADR-0015 §2）的语义是「拒绝未接地的编造」——`filter_retain_facts` 恰好能实现这半（且拒绝发生在 embed 之前，成本可接受，与 Thinkback 现有的「被拒的不进本地索引」口径兼容）。**但无法实现 `extraction_mode=own`**（自己抽、引擎只存），而 ADR-0015 §3 的自建抽取逃生舱需要后者。

---

## 7. 原生能力清单与 Thinkback L1/L2/L3 的映射

### 7.1 各自解决什么问题

| 能力 | 解决什么 | 源码锚点 |
|---|---|---|
| **retain** | 写入：LLM 抽事实 → 归一化实体/时间/链接 → 存 world/experience | `engine/retain/orchestrator.py` |
| **recall** | 读取：4 路并行检索 → 融合 → rerank → token 预算裁剪 | `engine/search/retrieval.py` + `fusion.py` + `reranking.py` |
| **reflect** | 推理：agent loop 检索 + 生成答案，返回 `based_on` 证据分组 | `interface.py` `reflect_async`；`ReflectResult.based_on` |
| **observations** | 合并层：从多条事实合成「去重的、有证据支持的信念」，带 `proof_count` + `source_memory_ids`，新证据**强化/削弱/扩展**而非覆盖 | `engine/consolidation/`；`response_models.py` `ObservationResult` |
| **mental models** | 预计算视图：一个「问题」的常驻答案，后台重写；读取是**纯 DB 读，无检索无 LLM** | `engine/mental_model_refresh.py`；`response_models.py` `MentalModel` |
| **pages** | mental model 的 UI 化：wiki 式活文档，带文件夹树，可投影为磁盘 markdown | `knowledge_pages` 表 + `transfer/importer.py` `_restore_pages` |
| **decision models** | 用 0.8B 小模型替代 LLM 做「小判断」（这条事实新不新、哪些记忆重要、这篇 page 要不要改），返回**类型化答案** | `engine/search/decision_reranker.py`；`engine/decision_model.py` |

### 7.2 Thinkback L2「上下文视图」能直接复用什么

Thinkback 的 L2 是**分段结构化**：画像 / 近期事实 / 未决事项 / 约束（`ports.py` `upsert_summary_from_rounds(structured_sections=...)`，G4）。

**[SRC]** Hindsight 的 `pages` / `mental models` 在形态上高度契合：
- `pages` 是「活文档，organized in folders like a wiki」，可投影为 markdown（README）——**与 L2 的四段结构化输出同构**。
- mental model 读取是**纯数据库读**（README：「Reading one is a database read — no retrieval, no LLM call」）——**正是 Thinkback L2「不让 LLM 每次重新发现」的设计目标**。
- **[SRC]** 有 `ReflectResult.structured_output` + `response_schema`（`interface.py` `reflect_async(response_schema: dict | None = None)`）——可以要结构化输出。
- **[SRC]** mental model 的 delta 模式保留未变段落（`response_models.py` `MentalModelTrigger.mode`）：
> 'delta' performs surgical edits against the existing content: **unchanged sections are preserved byte-for-byte**, stale content is removed, new content is added.

**[INF]** 可直接复用的：**L2 的「结构化四段 + 后台重写 + 读取是 DB 读」可以用 mental model / page 承载**，且 delta 模式天然对应 Thinkback 的 `preserve_llm=True` 语义（「若当前摘要已是 llm 版则跳过 concat 覆盖」）。这是 Hindsight 相对 mem0 的**实质增量**。

### 7.3 哪些会与 Thinkback L1/L2/L3 冲突

| 冲突点 | 原因 | 证据 |
|---|---|---|
| **L1（会话轮次原文）与 documents/chunks 重叠** | Hindsight 的 `documents.original_text` + `chunks.chunk_text` 就是 L1 的原文层。Thinkback 的 L1 存在自己的 PG（`save_round` / `get_l1`），同时 Hindsight 也存一份 → **双写**，且擦除时要清两处 | `fact_storage.py` `_upsert_document_row`：`original_text = combined_content if store_document_text else None`；`store_document_text` 可关（`config.store_document_text`），**但关了会破坏 delta retain 的去重**（content_hash 仍算，但原文没了） |
| **L2（会话摘要）与 observations 重叠** | observations 是「跨事实合并的信念」，与 Thinkback 的 L2 会话摘要是**不同粒度、不同生命周期**的两种聚合。两者并存会产出语义冲突的两套「用户画像」 | `ObservationResult`（`proof_count` / `source_memory_ids`）vs Thinkback `SummaryEntry`（`structured_sections` 四段） |
| **L3（长期记忆）与 memory_units 重叠** | 同一个事实会有 Thinkback 的 `MemoryIndexEntry`（本地索引，带 `source_refs` / `data_classification` / `valid_at` / `expires_at` / `memory_type` / 策略版本）与 Hindsight 的 `memory_units`（带 embedding / links / entities / tags）两份 | `ports.py` `add_memory_index(...)` 的 11 个字段 |
| **策略版本随每条记忆留存** | Hindsight 的 `metadata: dict[str, str]`（`RetainContentDict.metadata`）是自由 KV，**能存**策略版本。但它是 `dict[str, str]`（`response_models.py` `MemoryFact.metadata` 注释「User-defined metadata」），且 `MemoryFact.parse_metadata` 会**把非字符串值强转成字符串、丢掉 null 键**——策略版本必须序列化成字符串 | `response_models.py` `MemoryFact.parse_metadata` |
| **抑制（Suppress）语义 vs Hindsight 的 invalidate** | 见 §7.4 | — |
| **擦除四档** | 见 §4.4 | — |
| **诚实失败契约** | Hindsight 有 `StoreWriteUnavailable` / `StoreWriteConflict` 等类型化失败（`memories/base.py`），但**没有 `degraded` + `degradation_reasons` 这种「部分降级仍返回结果」的契约**。它的失败模式是抛异常（extract）或 best-effort 静默（trace/audit/webhook） | `engine/background_writes.py`：所有 fire-and-forget 写都是「never surface errors into the calling path」 |

### 7.4 `FACT_INVALIDATED` / `FACT_RESTORED` 与 Thinkback 的「抑制」是不是同一语义

**[SRC]** Hindsight 的 invalidate 是**迁表**，不是打标记（`pg/writes.py` 模块注释）：

> Invalidation moves a rejected memory between two tables rather than flagging it, so recall / consolidation / graph never carry a "valid?" predicate: live facts live in `memory_units`, invalidated ones in `invalidated_memory_units`. **The archive is cold storage — no index, so it drops the `embedding` and `search_vector` columns, which are recomputed on the way back.**

**相似点**（Thinkback 抑制 = 「不再被召回但保留记录与墓碑，防止旧事实复活」）：
- ✅ 不再可召回（从 `memory_units` 移出，四路检索都查不到）
- ✅ 保留记录（archive 表存 `text` / `fact_type` / `context` / 四个时间 / `tags` / `metadata` / `proof_count` / `entity_ids` / `invalidation_reason` / `invalidated_at`）
- ✅ **可恢复**（`restore_memory`）
- ✅ 归档表**没有 embedding / search_vector** → 不可语义检索
- ✅ `invalidation_reason` 是自由文本（Thinkback 抑制是枚举状态）

**差异点**（**不是**同一语义）：
- ❌ **Hindsight invalidate 的原文仍在主表之外的可查询表里**：`list_memory_units(state="invalidated")` 会列出全部原文（`pg/curation.py` `list_memory_units` 的 `is_archived` 分支）。Thinkback 的「抑制」是否要求原文不可读，需要核对 Thinkback 自己的定义——**本次未核 Thinkback 侧 ADR**。
- ❌ **Hindsight 有明确的「恢复」API**（`restore_memory` 重建 embedding、search_vector、entity postings、causal edges，并 requeue consolidation）。Thinkback 的抑制是单向的（`mark_memory_suppressed` → `SUPPRESSED`），**`ports.py` 里没有 un-suppress 路径**（只有 `mark_memory_active`，语义是「墓碑行复活」而非「抑制解除」，需 Thinkback 侧确认）。
- ❌ **Thinkback 的抑制核心目的是「防止旧事实复活」**——它的对立面是「重试对账 / rebuild 回放时旧事实重新入库」。Hindsight 的 invalidate **没有防复活机制**：它是显式的 curation 动作（人工/agent 判定「这条不对」），不是自动的生命周期状态。
- ⚠️ Hindsight 的 restore 有个 order-independent / idempotent 的因果边重建（`pg/writes.py` `rematerialize_causal_links`：「Edges whose peer is still archived or permanently deleted are skipped — the peer keeps its own copy and recreates the edge when it reverts」）。

**[INF]** 结论：**形态高度相似（都是「不可召回 + 保留记录 + 可逆」），但目的不同**。Hindsight 的 invalidate 是**人工 curation 动作**，Thinkback 的抑制是**自动生命周期状态 + 防复活**。Thinkback 的设计有外部形态印证（不必重造「冷存储 + 可逆」这套机制），但**防复活语义在 Hindsight 里没有对应物，仍需 Thinkback 自己实现**。

---

## 8. 成熟度风险

### 8.1 MIT 许可：已读 LICENSE 文件本身

**[SRC]** `/tmp/research/hindsight/LICENSE`（逐字前 3 行 + 授权条款）：

```
MIT License

Copyright (c) 2025 Vectorize AI, Inc.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:
...
```

**MIT 确认**（不是读 API 的 spdx_id）。版权方是 **Vectorize AI, Inc.**（README 说明「Vectorize is now Hindsight AI」，公司更名，许可不变）。

**注意一个细节** **[SRC]**：README 的 star-history / footer 徽章仍指向 `vectorize-io/hindsight`（`api.star-history.com/svg?repos=vectorize-io/hindsight`），且 Python/Node 客户端包名仍是 `hindsight-client` / `@vectorize-io/hindsight-client`。**[INF]** 组织迁移进行中，依赖包名可能变。

### 8.2 数据丢失 / 召回错误 / 隔离泄漏的严重 issue

**[SRC]** 代码注释里引用的 issue（**均为本次在源码中读到的一手引用，非推测**）：

| issue | 类别 | 位置 | 状态 |
|---|---|---|---|
| **#3989** | **数据丢失**：append 截断导致下一轮 tombstone 误杀旧事实 | `orchestrator.py` `AppendWouldTruncateDocument` | 已修（单调性护栏 + raise） |
| **#1833** | **数据丢失**：抽取失败被吞，提交 0 事实并标 `completed` | `fact_extraction.py` | 已修（改为 raise） |
| **#4244** | **跨 bank 泄漏**：chunk id 不单射，B bank 覆盖 A bank 的 chunk 文本 | `chunk_ids.py` | 已修（转义分隔符） |
| **#5031** | **隔离泄漏**：tag 过滤下返回存储的 entity 计数，泄漏 scope 外信息 | `pg/curation.py` `visible_entity_stats_sql` | 已修（改为重算） |
| #3217 | 召回错误：病态时间短语（"十万年前"）让整个 bank 的 recall 确定性失败 | `temporal_extraction.py` | 已修（降级为「无时间约束」） |
| #3282 | 大文档 `full_document_body` 绕过 Memory Defense screening | `orchestrator.py` `redact_document_body` | 已修（拆分前统一 redact） |
| #6191/#6006 | deadlock：`llm_requests` 行锁顺序相反 | `llm_trace.py` `llm_requests_locked_in_id_order` | 已修（按 id 排序锁） |
| #5839 | trace 表无 FK，bank 删除后原文等 retention sweep | `memory_engine.py` `delete_bank` | 已修（bank 删除时清 trace） |
| #4696 | reranker 超时导致 recall 永不返回 | `cross_encoder.py` `RerankTimeoutError` | 已修（部分分数 + 尾部保 RRF 序） |
| #6098 | 删文档时 trace 行残留 | `memory_engine.py` `delete_document` | **未默认开**（opt-in flag） |
| #4307 | store-owned bank 删除时计数读错位置，报「删除 0 条」而实际全删 | `memory_engine.py` `delete_bank` | 已修（按 store 计） |
| #4969 | store-owned bank 的归档行写错位置，报「已导入」而 `get-archived` 查不到 | `transfer/importer.py` `_restore_invalidated_units` | 已修 |

**[INF]** 这份清单说明两件事：(1) Hindsight 团队对数据丢失/泄漏类问题**响应积极且留痕诚实**（注释里直接写「That is exactly how #3989 went unnoticed」）；(2) **但 issue 密度很高**——在一个 2 万+ 行的 `memory_engine.py` 里，注释引用的 issue 编号从 #1833 到 #7305，横跨 5500+ 号。**这是快速演进期的典型特征，v1.x 的稳定性风险实在。**

**open issues 本身：未核**（本次无 `gh` / 网络工具，无法查询 GitHub issue 列表）。

### 8.3 v1.x breaking change 频率

**未核。** 仓库根目录**没有 `CHANGELOG.md`**（已尝试读取，`ENOENT`）。README 无 changelog 章节。

**[SRC]** 代码里有几处明确的 breaking-change 痕迹：

1. **`config.py`**：「Remove in 2.x」——`_RENAMED_CONFIG_KEYS` 有过渡期：
```text
# Config keys that were renamed: old name -> new name. Old names keep working
# everywhere a key is read ..., so no stored row needs migrating. Remove in 2.x.
_RENAMED_CONFIG_KEYS = {"knowledge_page_default_trigger": "page_default_trigger"}
```

2. **`engine/response_models.py`**：稳定策略是「核心模型与 API 模型分离」：
```text
"""...
API response models should be kept separate and convert from these core models to maintain
API stability even if internal models change.
"""
```

3. **config 的显式弃用**：`DEFAULT_RETAIN_EXTRACTION_MODE` 的注释还停留在旧的三模式（「"concise", "verbose", or "custom"」），而 `RETAIN_EXTRACTION_MODES` 已是五模式（含 `verbatim` / `chunks`）——**注释与代码不同步**。`decision_reranker.py` 里 `typesafe` reranker 标为 deprecated（「It replaces the deprecated ``typesafe`` reranker provider」）。

4. **[SRC]** 内部表结构不稳定：`async_operations.result_metadata` 的形状被反复扩展（`document_events` / `facts_committed_document_ids` / `extraction_errors_*`），且 `_RETAIN_PARAMS_NOT_REPLAYED` 的注释记录了**三次静默字段丢失**：
> The inclusion list this replaces silently dropped three fields in turn — `strategy`, `entities`, and `resolve_entities` — each written by api_retain and each never captured, so a reprocess re-extracted under the bank's default strategy with entity resolution it was told not to do. **Every one of those was invisible: the reprocess succeeds and only the resulting facts are wrong.**

**[INF]** `result_metadata` 是**私有实现细节**（`operation_metadata.py` docstring：「The metadata is exposed in the API for debugging purposes and **may change without notice**」）。Thinkback 若读它做对账，就是在重复 landscape §9 里对 mem0 `history`/`messages` 的同一个警告。

### 8.4 官方 benchmark 可复现性

**[DOC]** README 声明：

> The benchmark performance data for Hindsight has been **independently reproduced by research collaborators at the Virginia Tech Sanghani Center for Artificial Intelligence and Data Analytics and The Washington Post**. Other scores are self-reported by software vendors.

并链接 `benchmarks.hindsight.ai`（"Live, continuously updated results — including per-model accuracy, latency and cost"）、arXiv 论文 `2512.12818`。

**[INF]** 「独立复现」的说法**本次无法核实**（无网络工具，无法访问 benchmarks 站点、论文或第三方报告）。README 的表述本身是可信的措辞（点名了具体机构，而非「业界广泛验证」），但**是否可复现、有没有第三方验证，属未核**。

**[SRC]** 代码里能看到 benchmark 基础设施的痕迹，说明不是纯宣称：
- `hindsight-dev/benchmarks/micro/vector_serialization.py`（`retain/types.py` 引用）
- 决策模型 reranker 的实测数据（`decision_reranker.py`）：「recall@1 0.94 against 0.87」「0.59 against 0.79 on a 20-question answer-quality set」
- KB reranker 的实测（`config.py`）：ViDoRe V3 nDCG@10 72.55 / 73.12 / 72.75；LegalBench-RAG recall@5 80.9 → 86.1
- `PDF_GEMMA.md` / `CHUNKING.md` 等实验笔记被引用

**[INF]** 有实测数据支撑的调参是加分项，但这些数字都是**特定子任务的**（rerank 排序质量、PDF 检索），**不是端到端记忆 benchmark（LoCoMo/LongMemEval）的可复现证据**。

---

## 9. 能力矩阵（Hindsight vs mem0 2.2.1，对 Thinkback 契约）

图例：**N** = 原生实现；**P** = 部分（有实现但有边界/缺口）；**A** = 缺失。括号 = 缺口说明。

### 9.1 写入契约

| 能力 | Hindsight v1.3.2 | mem0 2.2.1 |
|---|---|---|
| 异步 API | **N**（`retain_batch_async` / `submit_async_retain`） | **N**（`AsyncMemory`） |
| 返回可点查 ID | **N**（`RetainBatchResult.memory_ids: list[list[str]]`） | **N**（`{"id":...}`） |
| ADD/UPDATE/DELETE 事件语义 | **A**（只有 id 列表，无事件类型） | **P**（v3 ADD-only，见 landscape §1） |
| 抽取失败上抛（不静默） | **P**（默认 raise，但 `DEFAULT_FAIL_ON_EXTRACTION_ERRORS=False` 的作用点未核） | **A**（#7997 / #8201 静默） |
| 幂等键 | **N**（`operation_id` + chunk `content_hash` + 崩溃恢复 checkpoint） | **A** |
| 覆盖写入时的数据丢失护栏 | **N**（append 单调性断言，#3989） | **A** |
| 调用方可完全接管抽取 | **P**（`chunks` 模式**不调 LLM**，但语义是「原文整段=一条事实」，原子性由引擎分块器决定；无「提交事实列表」的单次写入 API；transfer import 要求 zip 归档） | **N**（`infer=False`） |
| 调用方可否决单条抽取结果 | **N**（`filter_retain_facts`，embed 之前） | **A** |
| 抽取指令自定义 | **N**（`retain_extraction_mode=custom` + `retain_custom_instructions` + `retain_mission` + per-item `strategy`） | **P**（`custom_instructions` / `prompt=`） |

### 9.2 召回契约

| 能力 | Hindsight v1.3.2 | mem0 2.2.1 |
|---|---|---|
| 混合检索路数 | **N**（4 路：semantic / BM25 / graph / temporal） | **P**（3 信号，BM25 需 fastembed） |
| 融合策略 | **N**（RRF **或** interleave，可配） | **P**（固定 fusion） |
| rerank 可关 | **N**（`rrf`/`interleave` 为 passthrough）**但** passthrough 时排序语义会退化（已打补丁） | **N**（`rerank=False` 默认） |
| 每条结果的分数分解 | **P**（`final`/`reranker`/`semantic`/`keyword`；**graph/temporal 无分**，只有 rank） | **P**（`explain=True` → signal scores） |
| 中间 boost 可观测 | **A**（`recency`/`temporal`/`proof_norm` 在内部 `ScoredResult` 上，不在响应里） | **A** |
| explain 参数 | **A**（最接近的是 `enable_trace`） | **N**（`explain=True`） |
| 分数阈值的语义清晰度 | **N**（`MinScores` docstring 明确区分 retrieval-level 与 post-query 两类） | **P**（`threshold` 单一） |
| 时间感知检索 | **N**（temporal arm + `temporal_window` 可显式指定） | **A**（Platform-only） |
| 证据链（observation → source facts） | **N**（`source_fact_ids` + `proof_count` + `source_facts` map） | **A**（issue #7047 open） |
| 多语言保留 | **N**（抽取 prompt 强制「same language and script」，实体保持原生文字） | **A** |

### 9.3 删除 / 擦除（**决策关键**）

| 能力 | Hindsight v1.3.2 | mem0 2.2.1 |
|---|---|---|
| 单条删除 | **N**（物理 DELETE + 链接/实体/observation 级联） | **N**（硬删向量记录） |
| 批量删除 | **N**（`delete_memory_units`，按 bank 分组） | **P**（`delete_all` 限 3 个 identity key） |
| 范围删除（按文档） | **N**（`delete_document`） | **A** |
| bank 级清空 | **N**（`delete_bank`，可按 `fact_type`） | **P**（`delete_all`） |
| 逻辑删除 / 可恢复 | **N**（invalidate → 归档表 → restore） | **P**（history 行 `is_deleted=1`，无恢复 API） |
| tombstone | **P**（仅 store-owned 路径的替换语义；PG 路径无 tombstone） | **A** |
| **删除后原文是否残留** | ❌ **残留**：`llm_requests.input/output`（默认 1 天）、`audit_log.request/response`（启用时永久） | ❌ 残留：history 表 `old_memory`/`new_memory` + `messages` 表（#7452） |
| 删除路径是否清 trace | **P**：bank 删除 ✅ 无条件；文档删除 ⚠️ opt-in 默认关；**单条删除 ❌ 完全不清** | **A**（Thinkback 靠 `purge_history` 自己清） |
| 擦除回执（证明已擦除） | **A**（只返回 `{"success": bool}`，不验证跨存储残留） | **A** |
| 删除审计 | **P**（`document_events` 只有 id/计数、无 actor；`audit_log` 默认关；**单条删除不在 `DESTRUCTIVE_ACTIONS`**） | **P**（per-memory `history`，无 project-wide log） |
| 擦除审计的原文安全性 | ✅ **`document_events` 只存 id/计数，永不存 text** | ❌ history 存原文 |
| 对象存储清理 | **P**（`_delete_files_quietly` best-effort；`delete_prefix` 非抽象方法，老后端 `NotImplementedError`） | **A**（无对象存储） |
| embedding 残留 | **P**（向量随行删；HNSW 索引项 vacuum 前残留——与 Milvus 同性质） | **P**（Milvus compaction） |

### 9.4 隔离

| 能力 | Hindsight v1.3.2 | mem0 2.2.1 |
|---|---|---|
| 隔离键 | **N**（`bank_id`，每表每查询） | **P**（`user_id`/`agent_id`/`run_id`） |
| 引擎级强制隔离 | **A**（任何调用方可传任何 bank_id） | **A** |
| 默认鉴权 | **A**（`DefaultTenantExtension` 不鉴权） | **A**（库无鉴权） |
| PG schema 级租户隔离 | **P**（TenantExtension 可实现，**默认单 schema**） | **A** |
| bank 内标签级 scope | **N**（`resolve_tag_scope`，AND-in 不可放宽，scope 外 404，bank 级操作 403）**但默认 None** | **A** |
| scope 外计数泄漏防护 | **N**（tag 过滤下重算计数而非读存储值，#5031） | **A** |
| 源文本跟随文档标签 | **N**（`source_scope.py`，防「事实匹配但文档越权」） | **A** |
| 跨 bank ID 碰撞历史 | 已修（chunk_id 转义，#4244） | 已修（`_strip_identity_keys`） |

### 9.5 可观测性与运维

| 能力 | Hindsight v1.3.2 | mem0 2.2.1 |
|---|---|---|
| Prometheus 指标 | **N**（`metrics.get_metrics_collector()`，`record_retain_document` 等） | **A** |
| OpenTelemetry | **N**（GenAI span recorder + OTLP exporter + `otel_trace_id` 写入 trace 行） | **A** |
| LLM 调用 trace | **N**（`llm_requests`，按 bank / operation / trace_id 分组，含 memory_ids 映射）**但这正是擦除缺口** | **A** |
| 操作审计 | **P**（`audit_log`，默认关，fire-and-forget 可能丢行） | **P**（`request_logs` 无 actor/content） |
| 变更历史 | **P**（`document_events`，只 id/计数，同步路径不进） | **P**（per-memory history，存原文） |
| Webhook | **N**（retain / consolidation / refresh / memory_defense 生命周期） | **A**（Platform-only） |
| 失败类型化 | **P**（`StoreWriteUnavailable` / `StoreWriteConflict` / `ConcurrentAppendConflict` / `AppendWouldTruncateDocument`） | **A** |
| `degraded` + `degradation_reasons` 等价物 | **A** | **A**（Thinkback 自己实现） |
| Admin CLI | **N**（migrations / bank repair / stuck operations） | **A** |

---

## 10. 「README 没说但源码里有」/「README 说了但源码里找不到」的反差

### 反差 1：README 全文无 delete/erase/forget/gdpr，但源码有 7 个删除入口 + 完整可恢复的归档机制

README 的 Core Concepts 只讲 retain / recall / reflect / observations / mental models / pages / decision models / banks，**一个字不提删除**。源码里：

- `delete_memory_unit` / `delete_memory_units` / `delete_document` / `delete_bank` / `clear_observations` / `invalidate_memory` / `restore_memory`
- `BankWriteOperation` 枚举里有 12 个 `DELETE_*` / `CLEAR_*` 操作（`operation_validator.py`）
- `DESTRUCTIVE_ACTIONS` 列出 14 个破坏性动作（`audit.py`）

**[INF]** README 不提删除是产品定位选择（memory 系统营销页不强调删除），不是能力缺失。**但这也意味着 Thinkback 团队此前「README 里搜不到所以可能缺失」的判断是错的**——必须读源码。

### 反差 2：README 说「Memory Defense 扫 45 种 PII 模式」，但 45 条里**只有 2 条是真正的 PII**

**[DOC]** README：「An opt-in, per-bank policy that scans every retain for secrets and PII against **45 patterns**」。

**[SRC]** `extensions/memory_defense.py` `_REDACTION_PATTERNS` 共 **45 条**，与 README 的数字**完全一致**（复核：按 label 名 grep 得 44 个，加跨行书写的 `credit_card` 共 45；初稿误计为 46，已纠正）。按源码分组注释（`# ---` 行）：AI/LLM providers 13、Cloud 4、Source control & CI 9、Payment 4、Communication/email 7、Commerce 1、DB connection strings 3、Private keys & generic credentials 2、**PII 2**。

**[SRC]** 注释自己承认 PII 覆盖极窄：

```text
    # --- PII (US-centric defaults; can be tuned per deployment) ---
    ("credit_card", _ascii_token_pattern(r"(?<!\d)(?<!\d\.)(?:\d{4}[ -]?){3}\d{1,4}(?!\d)(?!\.\d)")),
    ("ssn_us", _ascii_token_pattern(r"\d{3}-\d{2}-\d{4}")),
```

且模块 docstring 明确：

> Scope: high-confidence patterns with unambiguous prefixes (low false-positive rate). **Context-dependent matches (e.g. Cohere/Mistral keys that only stand out near surrounding "cohere"/"mistral" tokens) are NOT covered by pure regex** — operators who need that should layer a context-aware secret scanner (detect-secrets, trufflehog) on top.

**[SRC]** 所以「45 patterns」的数字没错，**错在把 secrets 当 PII 卖**：43 条是 secrets（API key / token / 私钥 / 连接串），只有 2 条是 PII（信用卡、SSN）。**没有邮箱、没有电话、没有地址、没有姓名、没有身份证、没有中国手机号**。

**[SRC]** 拦截点确认：**在 retain 写入前**（`orchestrator.py` `redact_document_body` + Memory Defense `screen()`），且**默认关**（`DefensePolicy.enabled: bool = False`）。`redact_document_body` 的注释还记录了一个已修的绕过（#3282）：

> A `full_document_body` (the full original text of an oversized item ...) never goes through `screen()` and would otherwise persist verbatim into `documents.original_text`, so the splitting caller runs it through this redactor once, before handing the same body to every slice.

**[SRC]** 值得肯定的一点：这一段的注释明确选择 **fail-closed 而非 fail-open**（`redact_document_body`）：

> No try/except around the parse. A malformed policy must fail the retain, not quietly skip screening: this is a security control, so fail-open is the wrong default even for an unreachable state.

**[INF]** 对 Thinkback：「45 种 PII 模式」不能作为内容安全网关的采购依据。Thinkback 若需要 PII 脱敏（`data_classification` 已有 `normal/personal/sensitive/restricted` 四档，见 `ports.py` `count_memories_by_classification`），Hindsight 的 Memory Defense 只覆盖美式信用卡/SSN，**中文 PII 完全空白**。

### 反差 3：README 说「Isolation is strict: no cross-bank leakage」，但默认部署无鉴权且 bank 隔离是应用层 filter

**[DOC]** README：「A **bank** is an isolated memory store — one "brain" for one user, agent, or project. **Isolation is strict: no cross-bank leakage.**」

**[SRC]** 默认 TenantExtension：

```text
class DefaultTenantExtension(TenantExtension):
    """Default single-tenant extension with no authentication.
    Features:
    - No authentication required (passes all requests)
    ..."""
    async def authenticate(self, context: RequestContext) -> TenantContext:
        """Return configured schema without any authentication."""
        return TenantContext(schema_name=self._schema)
```

**[SRC]** bank 隔离是每条 SQL 的 `WHERE bank_id = $1`（应用层 filter），不是数据库 schema / RLS。引擎**不校验**「这个调用方是否有权访问这个 bank」——`bank_id` 是 URL 路径参数，任何调用方可传任何值。

**[SRC]** 且历史上确实发生过**跨 bank 数据覆盖**（`chunk_ids.py`，#4244）：「the second bank's retain overwrote the first bank's chunk text」。

**[INF]** README 的「strict: no cross-bank leakage」在**已修的已知缺陷**意义上成立（代码里没有已知的跨 bank 泄漏路径，且对 ID 碰撞做了转义），但在**威胁模型**意义上不成立：默认部署下没有鉴权，「no leakage」的前提是「调用方不会故意传别人的 bank_id」。这与 mem0 OSS 完全同构（landscape §1.7），所以不是 Hindsight 独有的问题——但 README 的措辞比 mem0 的文档更绝对，容易误导。

### 反差 4：README 完全不提「默认把每条记忆的原文留在 trace 表里，且删记忆不清」

README 的「Running in Production」列了 Storage / Configuration / Monitoring / Operations / Events / Extensibility / Managed，**没有 Retention / Erasure / Data governance 条目**。

**[SRC]** 而默认配置下 `llm_requests` 存原文（`DEFAULT_LLM_TRACE_ENABLED = True` + `DEFAULT_LLM_TRACE_MAX_CHARS = 50000`），单条记忆删除不清（`delete_memory_unit` 无 trace 清理代码）。

**[INF]** 这是**最大的反差**：一个把「Memory Defense / 隔离 / 可观测性」写得这么细的 README，**完全没提它默认把每条记忆的原文留在 trace 表里，且删除记忆不会清掉**。Thinkback 团队若只看 README 决定接入，会直接踩进四档擦除承诺的击穿点。

---

## 11. 对 Thinkback 的建议

### 11.1 决策：不要替换，不要插拔

| 维度 | 判断 |
|---|---|
| 替换 mem0 | ❌ 擦除承诺被击穿（§4.4），抽取控制权缺失（§6），且替换成本高（L1/L2/L3 三层都要重映射，§7.3） |
| 插拔为可选后端 | ❌ 同上；且 Hindsight 的 `MemoryBackend` 适配需要处理 4 个契约缺口（无事件语义、无 explain、无 `infer`、无 `degraded`），适配层比 mem0 厚 |
| 借鉴其设计 | ✅ 见 §11.2 |

### 11.2 值得借鉴的（不需要接入引擎）

1. **`MinScores` 的两类阈值语义**（`response_models.py`）——retrieval-level（只约束单路）vs post-query（约束每条结果）。Thinkback 若提供 `threshold`，应照此明确「阈值约束的是哪一路」。
2. **`DocumentEvent` 的「ids and counts only, never text」纪律**（`document_history.py`）——审计账本永不存原文。Thinkback 的 `AdminAuditEntry` / `save_admin_audit` 应确认同款纪律。
3. **`AppendWouldTruncateDocument` 的单调性断言**（`orchestrator.py`）——「写入即将静默销毁已提交内容时 raise 而非 log」。Thinkback 的 rebuild / 回放路径值得加同款护栏。
4. **`resolve_tag_scope` 的「AND-in 不可放宽 + scope 外 404 + bank 级操作 403」**（`operation_validator.py`）——这是 Thinkback 隔离设计的现成参照。
5. **`visible_entity_stats_sql` 的「scope 过滤下重算计数而非读存储值」**（`pg/curation.py`）——防侧信道泄漏。
6. **抽取 prompt 的「每个事实的文本里写明是谁说的」**（`fact_extraction.py` `_SOURCE_SECTION`）——直接对应 Thinkback 的事实归属校验：Hindsight 在**抽取阶段**就把说话人写进事实文本（「User says the staging server runs Ubuntu」），而 Thinkback 是**抽取后**用 `memory_supported_by_source` 做门禁。**[INF]** 前者更省事（LLM 一次性做对），但不可控（Thinkback 无法否决）；后者可控但要多一次校验。值得评估是否在前端 prompt 里加同款指令。
7. **多语言保留规则**（`_DEFAULT_LANGUAGE_RULE`：31 tokens，实测 30/30 保持源语言）——Thinkback 的中文语料（半导体领域）可直接复用这条规则。
8. **`redact_document_body` 的 fail-closed 选择**——「安全控制默认 fail-open 是错的」，即使是不可达状态。

### 11.3 若未来仍要评估接入，前置条件

1. `HINDSIGHT_API_LLM_TRACE_ENABLED=false` 写进部署基线，**并加测试证明**（Thinkback 的 `make check` 应包含「擦除后 trace 表无残留」的断言）。
2. **先核实 `DEFAULT_FAIL_ON_EXTRACTION_ERRORS` 的实际行为**（§12.5），确认默认是否真的会静默吞掉 chunk 级抽取失败。
3. 自建 TenantExtension 实现 scope-by-caller 绑定（不复用 `DefaultTenantExtension`）。
4. 抽取控制权：接受「无法完全接管」的限制，归属校验改用 `filter_retain_facts` 扩展实现「否决」语义（embed 之前，成本可接受）。
5. 复核 `store_document_text=false` 是否可接受（会关掉 `documents.original_text`，影响 delta retain）。
6. 明确 `audit_log` 启用策略：**启用 = 引入新的原文泄漏源**（`request`/`response` 完整 body），必须同时配 retention 与擦除联动。
7. 接受 v1.x 的不稳定性：pin 死版本，`result_metadata` / `llm_requests` / `async_operations` 都视为私有实现细节。

---

## 12. 未核清单

以下项目本次无法核实（无 `gh` / 网络访问工具，或源码不在 checkout 内）：

1. **GitHub open issues 列表**——数据丢失 / 召回错误 / 隔离泄漏类 issue 的当前状态。源码注释引用的 issue 编号已在上表列出，但 issue 本身的状态（open/closed/是否有 follow-up）未核。
2. **p95 延迟**——README 提到 benchmarks 站点有 latency 数据，仓库内无数字，未核。
3. **LoCoMo / LongMemEval 官方数字与可复现性**——README 声明有 Virginia Tech 与 Washington Post 的独立复现，**未核**（无法访问 benchmarks.hindsight.ai、arXiv 2512.12818 或第三方报告）。
4. **CHANGELOG / releases 的 breaking change 频率**——仓库根无 `CHANGELOG.md`；代码内有 2.x 迁移注释与 deprecation 标记，但完整 breaking change 历史未核。
5. ~~**`DEFAULT_FAIL_ON_EXTRACTION_ERRORS` 的作用点**~~ **已核（见 §1.4.1）**：flag 只支配 **batch API 路径**（`fact_extraction.py:3507-3862`，chunk 失败记 `extraction_errors` 后 `continue`，不 raise）；同步/streaming 路径无条件 raise，不受它影响。默认 `False` 意味着 **batch 路径默认静默**。§9.1 的「抽取失败上抛」格应按路径拆分，不能整体算 P。
6. **retain 抽取的 LLM scope 名**——`HINDSIGHT_API_LLM_TRACE_EXCLUDE_SCOPES` 需要填 scope 名才能排除 retain 抽取，未核其具体取值。
7. **`hindsight-docs/` 的文档内容**——目录存在但本次尝试的路径均 `ENOENT`（无目录列举工具），未能读到 docs 里关于删除 / 隔离的说法，因此 §10 的「文档 vs 源码」反差只覆盖 README，未覆盖 docs 站点。
8. **Thinkback 侧「抑制」的完整语义**——`docs/adr/` 下未找到抑制的 ADR（`ports.py` 只有 `mark_memory_suppressed` 的 docstring：「置 SUPPRESSED（不可达而非删除）并幂等落失效时刻」），§7.4 的对比基于该 docstring 与 `FACT_INVALIDATED`/`FACT_RESTORED` 的源码语义。
9. ~~**Memory Defense 的 45 vs 46 精确计数**~~ **已核**：按 label 名逐条数得 45 条（含跨行书写的 `credit_card`），与 README 的「45 patterns」一致。初稿的 46 是多数了一条。真正的反差不是数量不符，而是 **45 条里只有 2 条是 PII**（见 §10 反差 2）。
10. **`retain` 的 HTTP 层返回形状**——`api/http.py` 有 1 万+ 行，本次未通读；`retain_batch_async` 返回的 `dict[str, Any]` 具体键（`MemoryEngine` 包装层如何把 `RetainBatchResult` 转成 dict）未核。
11. **`RecallResult.trace` 的具体内容**——`enable_trace=True` 时 trace dict 里到底有哪些键（是否含 per-arm 分数或候选池），未核；§3.3 只确认了 `timings` 的一部分。

---

## 13. Sources

### Kept（一手源码，本地 checkout `/tmp/research/hindsight` @ v1.3.2）

- `LICENSE` — MIT 许可本身（§8.1），非 API spdx_id
- `README.md` — 能力宣称（45 PII patterns / strict isolation / benchmark 独立复现），用于反差核对
- `hindsight-api-slim/hindsight_api/engine/interface.py` — 公开接口；`retain_batch_async` / `recall_async` / `reflect_async` / `delete_*` 签名
- `engine/retain/orchestrator.py` — retain 主流水线；Memory Defense 拦截点；append 单调性护栏（#3989）；幂等 checkpoint；`filter_retain_facts` 调用点（embed 之前）
- `engine/retain/types.py` — `RetainBatchResult` / `RetainContentDict` / `update_mode`
- `engine/retain/fact_extraction.py` — 5 种抽取模式；抽取失败 raise（#1833）；`_SOURCE_SECTION`（说话人入事实文本）
- `engine/retain/fact_storage.py` — 文档覆盖写入、附件派生清理、`store_document_text`
- `engine/retain/fold.py` — 多次 append 折叠（纯优化，不改正确性）
- `engine/search/fusion.py` — RRF + interleave；`ArmScores` 只记 semantic/keyword
- `engine/search/reranking.py` — combined scoring；RRF 归零；passthrough 退化补丁
- `engine/search/types.py` — `RetrievalResult` / `ArmScores` / `MergedCandidate` / `ScoredResult`
- `engine/search/retrieval.py` — 4 路检索入口；per-arm timings 的「未测量 ≠ 瞬间」注释
- `engine/search/decision_reranker.py` — 决策模型 reranker；分数是位置不是置信度
- `engine/search/temporal_extraction.py` — 时间抽取降级（#3217）+ 单 worker 实测数据
- `engine/response_models.py` — `MemoryFact` / `RecallScores` / `MinScores` / `RecallResult` / `ReflectResult` / `MentalModelTrigger`
- `engine/memory_engine.py` — `delete_memory_unit`(12356) / `delete_memory_units`(12519) / `delete_bank`(12737) / `delete_document`(11950)；trace 清理的三条路径
- `engine/llm_trace.py` — `llm_requests` 存 input/output；`max_chars=50000`；fire-and-forget
- `engine/audit.py` — `audit_log` 存 request/response；`DESTRUCTIVE_ACTIONS`（单条删除不在其中）
- `engine/document_history.py` — `document_events`「ids and counts only, never text」；`MAX_IDS=100`
- `engine/maintenance.py` — 按时间的 retention sweep（audit_log / llm_requests）
- `engine/background_writes.py` — fire-and-forget 写「never surface errors」
- `engine/memories/base.py` — memories store 契约；`RetainDocumentPart.replace_chunk_ids`（tombstone）；失败类型
- `engine/memories/postgres.py` — PG store 薄封装
- `engine/memories/pg/engine_curation.py` — 物理 DELETE SQL；`purge_bank_rows`；legacy 文件 key
- `engine/memories/pg/writes.py` — invalidate/restore 归档迁表；archive 丢弃 embedding/search_vector
- `engine/memories/pg/curation.py` — `get_memory_unit` 点查（含 archive fallback + `state`）；tag 过滤下重算计数（#5031）
- `engine/memories/pg/documents.py` — 文档删除与文件 key 读取
- `engine/storage/base.py` — `delete_prefix` 非抽象；obstore 后端
- `engine/schema.py` — schema 限定表名；`STORE_TABLES` 边界守卫
- `engine/chunk_ids.py` — chunk id 单射性（#4244 跨 bank 覆盖）
- `engine/bank_aliases.py` — alias 解析的 schema 维度；未关闭的竞态
- `engine/bank_life.py` — 后台任务防写入已删 bank（#6344）
- `engine/bank_stats_cache.py` — 缓存失效语义
- `engine/embeddings.py` — 向量 provider；TEI 并发实测
- `engine/cross_encoder.py` — reranker 抽象；`RerankTimeoutError`；`RANK_SCORE_PROVIDERS`
- `engine/operation_metadata.py` — `result_metadata` 形状「may change without notice」
- `engine/transfer/importer.py` — 无 LLM 写入路径（要求 zip 归档）
- `engine/source_scope.py` — 源文本跟随文档标签
- `extensions/memory_defense.py` — 45 条 regex（仅 2 条 PII）；默认关；fail-closed
- `extensions/operation_validator.py` — `filter_retain_facts` / `resolve_tag_scope` / 操作枚举
- `extensions/tenant.py` + `extensions/builtin/tenant.py` — `DefaultTenantExtension` 不鉴权
- `config.py` — 全部默认值（audit / trace / retention / extraction modes / operation retention）

### Rejected / deprioritized

- `hindsight-docs/**` — 多次尝试路径均 ENOENT，无目录列举工具，未能读取；docs 站点的删除/隔离说法**未核**（已列入 §12.7）
- `hindsight-api/`（顶层）— 仅包装，实现主体在 `hindsight-api-slim/`
- `benchmarks.hindsight.ai` / arXiv 2512.12818 / 第三方复现报告 — 无网络工具，**未核**（§8.4、§12.3）
- GitHub issue 列表 — 无 `gh` 工具，**未核**（§8.2）
- `api/http.py` — 1 万+ 行，本次未通读；retain 的 HTTP 返回形状**未核**（§12.10）

---

## Footnote — 每条结论的来源类型

**§1 写入契约**：`interface.py:63-84` [SRC]；`types.py` `RetainBatchResult` [SRC]；`types.py` `RetainContentDict.update_mode` [SRC]；`fact_extraction.py` raise 注释 #1833 [SRC]；`config.py` `DEFAULT_FAIL_ON_EXTRACTION_ERRORS` [SRC]，其作用点 [未核]；`orchestrator.py` 幂等 checkpoint + `AppendWouldTruncateDocument` [SRC]。

**§2 点查**：`pg/curation.py` `get_memory_unit` [SRC]；`operation_validator.py` `GET_MEMORY_UNIT` [SRC]；`interface.py` `list_memory_units` 分页 [SRC]；与 Thinkback `ports.py` 的对比 [INF]。

**§3 召回**：`response_models.py` `MemoryFact`/`RecallScores`/`MinScores` [SRC]；`fusion.py` 只记 2 路分数 [SRC]；`reranking.py` RRF 归零 + passthrough 补丁 [SRC]；`decision_reranker.py` 位置分数 [SRC]；`retrieval.py` timings 语义 [SRC]；p95 [未核]；trace 具体内容 [未核]。

**§4 擦除**：`memory_engine.py` 四个 delete 入口 [SRC]；`pg/engine_curation.py` 物理 DELETE [SRC]；`pg/writes.py` invalidate/restore [SRC]；`document_history.py` docstring [SRC]；`config.py` 全部默认值 [SRC]；`llm_trace.py` input/output [SRC]；`audit.py` request/response + `DESTRUCTIVE_ACTIONS` [SRC]；`maintenance.py` `_run_retention` [SRC]；`storage/base.py` `delete_prefix` [SRC]；四档映射 [INF]。

**§5 隔离**：`schema.py` [SRC]；`builtin/tenant.py` [SRC]；`operation_validator.py` `resolve_tag_scope` [SRC]；`pg/curation.py` #5031 [SRC]；`chunk_ids.py` #4244 [SRC]；`bank_aliases.py` [SRC]；`source_scope.py` [SRC]；与 mem0 同构的判断 [INF]。

**§6 抽取**：`config.py` 五模式 [SRC]；`fact_extraction.py` `_extract_facts_chunks` + dispatch [SRC]；`orchestrator.py` `fact_filter` 调用点 [SRC]；`transfer/importer.py` docstring [SRC]；`operation_validator.py` `filter_retain_facts` + `MemoryReview` [SRC]；与 `infer=False` 的差距 [INF]。

**§7 能力清单**：README [DOC] + 各 `engine/*` 模块 [SRC]；L1/L2/L3 冲突分析 [INF]；抑制语义对比 [SRC + INF]。

**§8 成熟度**：`LICENSE` [SRC]；代码注释引用的 issue 编号 [SRC]；open issues / CHANGELOG / benchmark 可复现性 [未核]。

**§9 能力矩阵**：Hindsight 列全部 [SRC]；mem0 列引自 `2026-11-01-memory-oss-landscape.md` §1/§6。

**§10 反差**：README [DOC] vs 源码 [SRC]；解读 [INF]。
