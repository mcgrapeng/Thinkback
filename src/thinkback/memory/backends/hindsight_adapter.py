"""Hindsight 适配器：把 Hindsight 的 REST API 适配到引擎中立端口。

这个适配器是 **ADR-0016 第 3 步的第二个真实引擎实现** —— 随包的第一个是
``mem0`` 适配器（``mem0_adapter.py``）。两者放在同一个端口后面，说明
「可插拔」不是文档措辞：换引擎只换这一层文件，治理层（准入、保留、擦除
档位、审计）一行不动。

实现方式
--------

**只依赖 httpx**（项目已有依赖）。不引入 ``hindsight-client``：
那个包会把 ``litellm`` / ``boto3`` / ``claude-agent-sdk`` 等 50+ 个重依赖
拖进 Thinkback 的依赖树，而 Thinkback 对 Hindsight 的全部需求就是那几十个
REST 端点。

作用域映射
----------

Hindsight 的隔离单元是 **bank**（每个 bank 一套 memory units / entities /
documents），Thinkback 的隔离单元是 ``(user_id, memory_scope_id)``。映射规则
是**一对一的哈希**：

    bank_id = "tb-" + sha256(f"{user_id}\x00{memory_scope_id}")[:32]

为什么用哈希而不是直接拼 ``user_id--memory_scope_id``：Hindsight 的
``bank_id`` 会进 URL 路径段，``/`` 会劈开路径（上游 ``id_problem`` 明确
拒绝），而 ``user_id`` 是调用方给的、允许任意字符。哈希把这个问题一次性
解决掉，且对同一作用域稳定（重试对账要靠它找到同一批记录）。

能力声明（诚实降级）
--------------------

- 强制：``RETAIN`` / ``RECALL`` / ``SCOPED_ERASE`` —— 都有。
- ``POINT_LOOKUP`` —— 有（``GET /memories/{id}``）。
- ``BULK_LIST`` —— 有（``GET /memories/list``，分页）。
- ``SOURCE_REF_LOOKUP`` —— 有（按 metadata 里的 ``source_refs`` 匹配）。
- ``SCORE_BREAKDOWN`` —— 有（``RecallScores`` 的 semantic / keyword / reranker）。
- ``HYBRID_KEYWORD_SEARCH`` —— 有（Hindsight 的召回是 semantic + BM25 双路）。
- ``HISTORY_PURGE`` —— **没有**。Hindsight 的引擎侧历史是 ``llm_requests``
  （LLM trace）与 ``audit_log`` 两张表，HTTP 面**没有**删除入口
  （上游 ``memory_engine.py`` 里 ``delete_memory_unit`` 全文无
  ``llm_requests`` 引用）。所以擦除档位封顶为 ``logical``，并如实声明
  ``engine_history`` 残留面 —— 这正是 ADR-0016「缺可选能力走诚实降级」要
  的行为，不是实现缺陷。
- ``CALLER_EXTRACTION`` —— **没有**。Hindsight 的 retain 永远走自己的
  LLM 抽取（``infer=False`` 那种「调用方已抽好事实」的形态它不支持），
  声明了就是在骗端口契约。
- ``RETRIEVE_FILTERS_BEFORE_TOPK`` —— **有**（B3 接入，ADR-0040）。Hindsight
  的 ``/memories/recall`` 支持 ``tags`` / ``tag_groups`` 过滤，上游 SQL
  （``engine/memories/pg/recall.py`` 的 ``build_tag_groups_where_clause``）
  把条件拼进 ``WHERE``，位置在 ``ORDER BY ... LIMIT`` **之前** ⇒ 过滤发生在
  ANN 之前。适配器在 ``retain`` 时把 ``metadata['acl_audience']`` 写成
  item-level ``tags``，``recall`` 时把 ``AdmissionFilter`` 映射成
  ``tag_groups``（``any_strict`` 排除 untagged、``resolve='exact'`` 禁止模糊
  匹配），**并把 audience 令牌作为 tag 值原样使用**，与服务层准入令牌
  （``domain/admission.py::audience_token``）完全一致 —— 两侧用同一个函数
  生成，不会出现「写进去的标签读不出来」。
  ``acl_redact`` **不映射成 tag**（tags 是集合语义，没有「可见但脱敏」第三态，
  映射错了要么泄露要么漏召）；``acl_redact`` 的判定仍由服务层做。
  ``metadata['acl_audience']`` 同时照常保留在 ``metadata`` 里：服务层的
  逐条兜底判定（``admit_metadata``）读的是 ``metadata``，必须两边都有。
  ``HISTORY_PURGE`` 与 ``CALLER_EXTRACTION`` **仍然没有**，两项降级照旧可见。
- ``NATIVE_REFLECT`` —— 有（``POST /reflect``）。

擦除档位
--------

适配器**不判定**档位，回执里填 ``logical``，由服务层按「能力 + 复核」
重新判定（ADR-0016 第 3 步）。这里填 ``logical`` 而不是 ``physical`` 是
刻意的：适配器不知道调用方复核过没有，更不该替治理层做这个判断。

单条删除的现实约束
------------------

Hindsight 的 HTTP 面**没有单条 memory 删除路由**（上游只有
``DELETE /documents/{id}``、``DELETE /memories``（清 bank 记忆）、
``DELETE /banks/{id}``）。所以：

- 每个 Thinkback 写入都带一个**自造的 ``document_id``**（由
  ``user_id`` + ``memory_scope_id`` + 本次写入的来源引用派生），于是
  「删一条记忆」= 「删它所属的 document」（上游级联删掉该 document 的
  全部 memory units 与 links）。
- 一轮对话抽出多条事实时它们共享同一个 ``document_id``，删一条会连同
  同轮其它事实一起删 —— 这与 Thinkback 的语义一致（按轮次/按条擦除都要
  覆盖同源兄弟事实，ADR-0027），但**多删**是引擎侧的事实，适配器在回执
  里如实报告被删的 ID 集合。
- document 找不到（记录已不在）→ 退化为 ``invalidate``（归档但不可召回），
  再不行就如实回报未删掉 —— 绝不谎报已擦除。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import quote

from thinkback.domain.admission import ACL_AUDIENCE_KEY, AdmissionFilter
from thinkback.domain.engine import (
    EngineCapabilities,
    EngineScope,
    RecallHit,
    WriteEvent,
)
from thinkback.memory.backends.hindsight_client import (
    HINDSIGHT_ARCHIVED_STATE,
    HINDSIGHT_LIST_PAGE_LIMIT,
    HindsightApiClient,
    bank_id_for,
    document_id_for,
    encode_source_refs,
    fact_sentence,
    list_all_states,
    list_units,
    metadata_from_unit,
    source_refs_from_metadata,
)
from thinkback.memory.backends.hindsight_erase import HindsightEraseMixin

#: 映射到 Hindsight item-level ``tags`` 的 metadata 键（仅 ``acl_audience``）。
#: ``acl_redact`` **刻意不映射**（见类 docstring）。
_TAG_METADATA_KEYS = frozenset({ACL_AUDIENCE_KEY})


def tags_from_metadata(metadata: Mapping[str, Any]) -> list[str]:
    """把 Thinkback 的 metadata 转成 Hindsight 的 ``tags`` 列表。

    规则：
    - 只映射 ``acl_audience``；``acl_redact`` 不映射（第三态在集合语义里表达不了）。
    - 值原样作 tag（与服务层准入令牌用同一个 ``audience_token`` 生成，不重写、不加前缀）。
    - 列表值逐个展开（多受众场景）；去重并保持顺序，便于回放对账。
    """

    tags: list[str] = []
    for key in _TAG_METADATA_KEYS:
        raw = metadata.get(key)
        values: Sequence[Any]
        if isinstance(raw, Sequence) and not isinstance(raw, str):
            values = raw
        elif raw is not None:
            values = (raw,)
        else:
            values = ()
        for value in values:
            text = str(value).strip()
            if text and text not in tags:
                tags.append(text)
    return tags


def tag_groups_from_admission_filter(
    admission_filter: AdmissionFilter | None,
) -> list[dict[str, Any]]:
    """把 ``AdmissionFilter`` 转成 Hindsight ``tag_groups``（SQL 内 pre-top-k）。

    语义对齐（**错了就是越权或误拒**）：

    - ``AdmissionFilter.groups`` 是「标量组的**并集**」：组内 AND、组间 OR。
    - Hindsight ``tag_groups`` 列表顶层是 **AND**（上游
      ``build_tag_groups_where_clause`` 的注释与实现：`" AND ".join(all_clauses)`）。
      所以多个组**不能**直接放进列表（那会变成交集 AND，把只属某一组的记忆漏掉），
      必须包成 **一个** ``{"or": [...]}`` 节点。
    - 每个组转成叶节点：``{"tags": [...], "match": "any_strict", "resolve": "exact"}``。
      - ``any_strict``：**必须有 tag 且命中其中之一**，排除 untagged —— 与 Thinkback
        「无标签即 fail-closed」一致；默认的 ``any`` 会把无标签记录放进来（越权）。
      - ``resolve: "exact"``：禁止上游默认的 fuzzy（trigram 相似度）把 `user:alice`
        匹配到 `user:alicia` —— 模糊匹配在权限场景是越权后门。
    - ``acl_redact`` 不在 ``AdmissionFilter`` 里（服务层逐条判定），这里只处理
      ``ACL_AUDIENCE_KEY``；非该键的条件**不映射**（未知条件交给服务层兜底）。

    ``admission_filter`` 为空 ⇒ 返回 ``[]``（不限制，由服务层决定是否调用）。
    ``groups`` 非空但没有任何可映射的条件 ⇒ 返回 ``[{"tags": [], "match": "any_strict"}]``
    —— **fail-closed 空结果**：绝不因为「翻译不了」就返回「无限制」。
    """

    if admission_filter is None or admission_filter.is_empty():
        return []

    or_clauses: list[dict[str, Any]] = []
    for group in admission_filter.groups:
        if not group:
            # 无条件组 = 准入放行一切：不限制 tag。
            return []
        tokens: list[str] = []
        for key, value in group:
            if key != ACL_AUDIENCE_KEY:
                continue
            text = str(value).strip()
            if text and text not in tokens:
                tokens.append(text)
        if tokens:
            or_clauses.append({"tags": tokens, "match": "any_strict", "resolve": "exact"})

    if not or_clauses:
        # 非空过滤条件却一个都翻译不出来 ⇒ 收窄到空集（fail-closed），不放大权限。
        return [
            {
                "tags": ["__thinkback_unmapped_admission__"],
                "match": "any_strict",
                "resolve": "exact",
            }
        ]

    if len(or_clauses) == 1:
        return [or_clauses[0]]
    return [{"or": or_clauses}]


class HindsightEngineAdapter(HindsightEraseMixin):
    """Hindsight → ``MemoryEngine`` 端口。

    擦除相关的四个端口方法（``erase`` / ``delete_scope`` /
    ``purge_residue`` / ``scan_residue``）在 :mod:`hindsight_erase` 里 ——
    Hindsight 的删除形态与 mem0 完全不同，单独成文件更好读。
    """

    def __init__(self, client: HindsightApiClient) -> None:
        self._client = client

    @property
    def engine_id(self) -> str:
        return "hindsight"

    @property
    def capabilities(self) -> EngineCapabilities:
        return (
            EngineCapabilities.RETAIN
            | EngineCapabilities.RECALL
            | EngineCapabilities.POINT_LOOKUP
            | EngineCapabilities.BULK_LIST
            | EngineCapabilities.SCOPED_ERASE
            | EngineCapabilities.SOURCE_REF_LOOKUP
            | EngineCapabilities.SCORE_BREAKDOWN
            | EngineCapabilities.HYBRID_KEYWORD_SEARCH
            | EngineCapabilities.RETRIEVE_FILTERS_BEFORE_TOPK
            | EngineCapabilities.NATIVE_REFLECT
        )

    # -- 写入 ---------------------------------------------------------------

    def retain(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        scope: EngineScope,
        metadata: Mapping[str, Any] | None = None,
        instructions: str | None = None,
        caller_extracted: bool = False,
    ) -> list[WriteEvent]:
        """写入并返回类型化的写入结果。

        **Hindsight 不支持「调用方已抽好事实」**（没有 ``infer=False``
        这条路），所以 ``caller_extracted=True`` 直接报错 —— 服务层在
        调用前会查 ``CALLER_EXTRACTION`` 能力位，这里是最后一道防线：
        静默忽略会让调用方抽好的事实被引擎二次抽取，而二次抽取的结果
        不受归属校验保护。

        ``instructions`` 同样不逐次传递：Hindsight 的抽取指令是 **bank 级**
        配置（``retain_mission`` / ``retain_extraction_mode``），不是每次
        请求的参数。Thinkback 的类型级抽取指令（ADR-0014）因此**不在这个
        适配器里生效** —— 这是真实的能力差异，不掩饰。

        写完用「按 document_id 列举」把新建的记忆单元取回来：Hindsight 的
        retain 响应只给条数，不给 ID。
        """
        if caller_extracted:
            raise RuntimeError(
                "hindsight engine cannot accept caller-extracted facts "
                "(no infer=false path in the Hindsight retain API)"
            )
        _ = instructions  # 抽取指令是 bank 级配置，逐次指令无法传递（见 docstring）
        text = "\n".join(str(message.get("content", "")) for message in messages).strip()
        if not text:
            return []

        bank_id = bank_id_for(scope.user_id, scope.memory_scope_id or scope.namespace)
        payload_metadata = dict(metadata or {})
        source_refs = source_refs_from_metadata(payload_metadata)
        document_id = document_id_for(scope, source_refs)
        item_metadata = {
            key: value for key, value in payload_metadata.items() if isinstance(value, str)
        }
        item_metadata["thinkback_source_refs"] = encode_source_refs(source_refs)
        tags = tags_from_metadata(payload_metadata)
        item: dict[str, Any] = {
            "content": text,
            "document_id": document_id,
            "metadata": item_metadata,
        }
        if tags:
            item["tags"] = tags
        self._client.post(
            self._client.bank_path(bank_id, "/memories"),
            json_body={
                "items": [item],
                "async": False,
            },
        )
        units = list_units(
            self._client, bank_id, document_id=document_id, limit=HINDSIGHT_LIST_PAGE_LIMIT
        )
        return [
            WriteEvent(
                memory_id=str(unit.get("id", "")),
                text=fact_sentence(str(unit.get("text", ""))),
                kind="created",
                # 状态取引擎返回的真值（``valid`` / ``invalidated``），不写死
                # ``active`` —— 同一 document 里可能已有归档行。
                state=(
                    "invalidated" if unit.get("state") == HINDSIGHT_ARCHIVED_STATE else "active"
                ),
                source_refs=tuple(
                    f"{ref.get('session_id', '')}:{ref.get('round_id', '')}" for ref in source_refs
                ),
                metadata=metadata_from_unit(unit),
            )
            for unit in units
            if unit.get("id")
        ]

    # -- 检索 ---------------------------------------------------------------

    def recall(
        self,
        query: str,
        *,
        scope: EngineScope,
        limit: int,
        admission_filter: AdmissionFilter | None = None,
    ) -> list[RecallHit]:
        """语义 + 关键词混合检索。

        ``admission_filter`` **传给引擎**（B3 接入）：``acl_audience`` 在 retain
        时已写成 item-level ``tags``，这里用 ``tag_groups``（``any_strict`` +
        ``resolve='exact'``）让 Hindsight 在 SQL 的 ``WHERE`` 里过滤（ANN 之前）。
        服务层仍会对每条返回结果再判一次 ``admit_metadata``（纵深防御，判定读的
        是 ``metadata['acl_audience']``，它同样被写进了 ``metadata``）。

        分数映射：``RecallScores.semantic`` 是余弦相似度（0-1），
        ``keyword`` 是 BM25 分（无上界），``final`` 是最终排序分。端口的
        ``score`` 给 ``final``（引擎给出的排序依据），``breakdown`` 里
        ``semantic_score`` 放语义分 —— 服务层按「语义分达标**或**综合分
        达标」放行（ADR-0004），语义分必须落在 ``semantic_score`` 这个键上。
        """
        tag_groups = tag_groups_from_admission_filter(admission_filter)
        bank_id = bank_id_for(scope.user_id, scope.memory_scope_id or scope.namespace)
        payload: dict[str, Any] = {
            "query": query,
            "budget": "mid",
            "max_tokens": 4096,
        }
        if tag_groups:
            payload["tag_groups"] = tag_groups
        try:
            response = self._client.post(
                self._client.bank_path(bank_id, "/memories/recall"),
                json_body=payload,
            )
        except RuntimeError as exc:
            if "404" in str(exc):
                # **bank 不存在 = 该作用域没有任何记忆**，不是引擎挂了。
                #
                # bank 会被擦除删掉（``DELETE /banks/{id}``），删完之后再召回
                # 就是 404。抛出去的话服务层记成 ``l3_backend_unreachable``
                # （引擎不可达）+ ``degraded=true`` —— 调用方会以为引擎挂了，
                # 而实际上只是「这个作用域的记忆被删干净了」。
                #
                # 与 ``list_units`` 的 404 → 空列表同口径。
                return []
            raise
        results = response.get("results") if isinstance(response, Mapping) else None
        if not isinstance(results, list):
            return []
        hits: list[RecallHit] = []
        for item in results[:limit]:
            if not isinstance(item, Mapping):
                continue
            raw_scores = item.get("scores")
            scores: Mapping[str, Any] = raw_scores if isinstance(raw_scores, Mapping) else {}
            breakdown: dict[str, float] = {}
            semantic = scores.get("semantic")
            keyword = scores.get("keyword")
            reranker = scores.get("reranker")
            if isinstance(semantic, int | float):
                breakdown["semantic_score"] = float(semantic)
            if isinstance(keyword, int | float):
                breakdown["bm25_score"] = float(keyword)
            if isinstance(reranker, int | float):
                breakdown["reranker_score"] = float(reranker)
            final = scores.get("final")
            metadata = metadata_from_unit(item)
            if not metadata.get(ACL_AUDIENCE_KEY):
                # 兜底：若引擎侧 metadata 没带 audience 但 tags 里有合法受众令牌，
                # 回填给服务层逐条判定（服务层 ``admit_metadata`` 读的是 metadata）。
                # 只认 ``user:`` / ``group:`` / ``public`` 前缀 —— 普通业务标签不是权限令牌。
                raw_tags = item.get("tags")
                if isinstance(raw_tags, list):
                    for candidate in raw_tags:
                        text_tag = str(candidate)
                        if text_tag == "public" or text_tag.startswith(("user:", "group:")):
                            metadata[ACL_AUDIENCE_KEY] = text_tag
                            break
            hits.append(
                RecallHit(
                    memory_id=str(item.get("id", "")),
                    # 事实句（去掉引擎的结构化后缀）—— 与写入/点查同口径：
                    # 端口层给的是「用户说过的话」，结构化标注在引擎侧。
                    text=fact_sentence(str(item.get("text", ""))),
                    score=float(final) if isinstance(final, int | float) else None,
                    breakdown=breakdown or None,
                    metadata=metadata,
                )
            )
        return hits

    # -- 改写 ---------------------------------------------------------------

    def update(self, memory_id: str, data: str, *, scope: EngineScope) -> None:
        """改一条记录的内容（``PATCH /memories/{id}``）。

        Hindsight 的改写会重算 embedding 并删除派生 observation —— 是
        真改写，不是「删了重写」的降级。
        """
        bank_id = bank_id_for(scope.user_id, scope.memory_scope_id or scope.namespace)
        self._client.patch(
            self._client.bank_path(bank_id, f"/memories/{quote(memory_id, safe='')}"),
            json_body={"text": data},
        )

    # -- 点查与列举 ---------------------------------------------------------

    def point_lookup(self, memory_id: str, *, scope: EngineScope) -> WriteEvent | None:
        """按 ID 点查；不存在返回 ``None``。

        **归档记录也算「查得到」**：Hindsight 把失效的记忆放进
        ``invalidated_memory_units``（仍在库里、不可召回），点查 miss 时会
        回退到归档表。所以这里返回 ``state="invalidated"`` 而不是
        ``None`` —— 回读校验要认出「这条已经失效」，擦除复核要认出
        「这条还在」（档案里）。
        """
        bank_id = bank_id_for(scope.user_id, scope.memory_scope_id or scope.namespace)
        try:
            unit = self._client.get(
                self._client.bank_path(bank_id, f"/memories/{quote(memory_id, safe='')}")
            )
        except RuntimeError as exc:
            if "404" in str(exc):
                return None
            raise
        if not isinstance(unit, Mapping) or not unit.get("id"):
            return None
        return WriteEvent(
            memory_id=str(unit.get("id", "")),
            text=fact_sentence(str(unit.get("text", ""))),
            state=("invalidated" if unit.get("state") == HINDSIGHT_ARCHIVED_STATE else "active"),
            metadata=metadata_from_unit(unit),
        )

    def bulk_list(self, *, scope: EngineScope, limit: int) -> list[WriteEvent]:
        """列出 scope 内的记录（重试对账用）。

        **包含归档行**：归档行是「原文还在、不可召回」的残留。漏掉它，
        擦除复核会报「干净」，而点查（fallback 到归档表）会报「还在」——
        两条路径结论相反时，哪条被采信就成了运气问题。
        """
        bank_id = bank_id_for(scope.user_id, scope.memory_scope_id or scope.namespace)
        units = list_all_states(self._client, bank_id, limit=limit)
        return [
            WriteEvent(
                memory_id=str(unit.get("id", "")),
                text=fact_sentence(str(unit.get("text", ""))),
                state="invalidated" if unit.get("state") == HINDSIGHT_ARCHIVED_STATE else "active",
                metadata=metadata_from_unit(unit),
            )
            for unit in units
            if unit.get("id")
        ]

    def list_by_source_refs(
        self, *, scope: EngineScope, round_ids: Sequence[str]
    ) -> tuple[WriteEvent, ...]:
        """按来源引用列出引擎侧记录（ADR-0027）。

        Hindsight 的 metadata 是**字符串字典**，所以 ``source_refs`` 落库
        时被编码成一个字符串；这里解回来按 ``round_id`` 匹配。

        **截断不隐瞒**：列出的条数撞到引擎单页上限时抛异常 —— 调用方把它
        当成「无法证明已删」而让擦除失败重试；返回截断子集会让擦除谎报完成。
        """
        wanted = {str(round_id) for round_id in round_ids if round_id}
        if not wanted:
            return ()
        bank_id = bank_id_for(scope.user_id, scope.memory_scope_id or scope.namespace)
        # 有效行 + 归档行都要列：归档行是残留原文（不可召回但还在库里），
        # 漏掉它就证明不了「这一轮的兄弟事实已删干净」。
        units = list_all_states(self._client, bank_id, limit=HINDSIGHT_LIST_PAGE_LIMIT)
        if len(units) >= HINDSIGHT_LIST_PAGE_LIMIT:
            raise RuntimeError(
                "hindsight source-ref listing truncated: "
                f"{len(units)} records reached the page limit; "
                "cannot prove the sibling set is complete"
            )
        matched: list[WriteEvent] = []
        for unit in units:
            metadata = metadata_from_unit(unit)
            refs = source_refs_from_metadata(metadata)
            if not any(str(ref.get("round_id", "")) in wanted for ref in refs):
                continue
            matched.append(
                WriteEvent(
                    memory_id=str(unit.get("id", "")),
                    text=fact_sentence(str(unit.get("text", ""))),
                    state=(
                        "invalidated" if unit.get("state") == HINDSIGHT_ARCHIVED_STATE else "active"
                    ),
                    metadata=metadata,
                )
            )
        return tuple(matched)

    # -- 原生能力 -----------------------------------------------------------

    def native(self, capability: EngineCapabilities, **kwargs: Any) -> Any:
        """调用引擎的原生能力。

        目前只支持 ``NATIVE_REFLECT``（Hindsight 的 ``POST /reflect``）：
        它读 bank 里的记忆与 observations，用 LLM 组织一个答案。这是
        Hindsight 特有的能力，不被统一接口抹平（ADR-0016 §3）。
        """
        if capability is not EngineCapabilities.NATIVE_REFLECT:
            raise NotImplementedError(f"hindsight engine does not expose {capability.name}")
        user_id = str(kwargs.get("user_id", ""))
        memory_scope_id = str(kwargs.get("memory_scope_id", ""))
        query = str(kwargs.get("query", ""))
        if not query:
            raise ValueError("reflect requires a query")
        bank_id = bank_id_for(user_id, memory_scope_id)
        return self._client.post(
            self._client.bank_path(bank_id, "/reflect"),
            json_body={"query": query, "budget": "mid", "max_tokens": 2048},
        )

    # -- 内部 ---------------------------------------------------------------

    def _unit_of(self, bank_id: str, memory_id: str) -> dict[str, Any] | None:
        """取一条记忆单元（含归档行）；不存在返回 ``None``。

        上游的点查在有效表 miss 时会 fallback 到归档表 —— 所以这个方法
        能同时回答「这条还在有效表里吗」和「这条在归档表里吗」。
        """
        try:
            unit = self._client.get(
                self._client.bank_path(bank_id, f"/memories/{quote(memory_id, safe='')}")
            )
        except RuntimeError as exc:
            if "404" in str(exc):
                return None
            raise
        if not isinstance(unit, Mapping) or not unit.get("id"):
            return None
        return dict(unit)

    def _document_id_of(self, bank_id: str, memory_id: str) -> str:
        """取一条记忆所属的 document id；取不到返回空串。

        取不到有两种原因：记录不存在（已被删过，幂等跳过），或记录不在
        本 bank（作用域不匹配）。两者都意味着「没有 document 可删」。
        """
        try:
            unit = self._client.get(
                self._client.bank_path(bank_id, f"/memories/{quote(memory_id, safe='')}")
            )
        except RuntimeError as exc:
            if "404" in str(exc):
                return ""
            raise
        if not isinstance(unit, Mapping):
            return ""
        return str(unit.get("document_id") or "")
