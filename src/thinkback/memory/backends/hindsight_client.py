"""Hindsight REST 客户端与形状翻译工具。

与 :mod:`thinkback.memory.backends.hindsight_adapter` 分开是因为职责不同：
本模块只管「怎么跟 Hindsight 说话」与「Hindsight 的形状怎么翻成 Thinkback
的形状」，适配器只管「这些形状对应引擎中立端口的哪个方法」。

**不依赖 ``hindsight-client``**：那个包会把 ``litellm`` / ``boto3`` /
``claude-agent-sdk`` 等 50+ 个重依赖拖进 Thinkback 的依赖树，而 Thinkback
对 Hindsight 的全部需求就是那几十个 REST 端点。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import quote

import httpx

from thinkback.domain.engine import EngineScope

#: Hindsight 单次列举的上限（上游把 ``limit`` 截到 1000）。
HINDSIGHT_LIST_PAGE_LIMIT = 1000

#: Hindsight 的「归档」状态值（``state`` 查询参数）。
#:
#: 归档行住在 ``invalidated_memory_units`` 表 —— 原文还在，只是不可召回。
#: 上游 v1.3.2 与 v1.4.1 都支持 ``GET /memories/list?state=invalidated``。
#: **必须显式列出来**：默认的 list 只列有效行，漏掉归档行会让擦除复核说
#: 「干净」，而点查（会 fallback 到归档表）说「还在」。
HINDSIGHT_ARCHIVED_STATE = "invalidated"


def bank_id_for(user_id: str, memory_scope_id: str) -> str:
    """Thinkback 作用域 → Hindsight ``bank_id``。

    稳定、可逆性不需要、长度可控（上游限制 192 字节），且不泄漏
    ``user_id``（bank_id 会出现在日志与 Hindsight 的监控指标里）。
    """
    digest = hashlib.sha256(f"{user_id}\x00{memory_scope_id}".encode()).hexdigest()
    return f"tb-{digest[:32]}"


def document_id_for(scope: EngineScope, source_refs: Sequence[Mapping[str, str]]) -> str:
    """本次写入的 document id。

    同一轮对话的多个事实共享同一个 document id —— 删一条事实时会连同同轮
    其它事实一起删（见适配器模块文档「单条删除的现实约束」）。document id 由
    作用域 + 来源引用派生，重试写入同一轮时会命中同一个 document
    （上游对同 document_id 的 retain 是**替换**语义，正好让重试不产生
    重复事实）。
    """
    parts = [scope.user_id, scope.memory_scope_id or scope.namespace]
    for ref in source_refs:
        parts.append(f"{ref.get('session_id', '')}:{ref.get('round_id', '')}")
    digest = hashlib.sha256("\x00".join(parts).encode()).hexdigest()
    return f"tbdoc-{digest[:32]}"


def source_refs_from_metadata(metadata: Mapping[str, Any]) -> list[dict[str, str]]:
    """从 metadata 里取回 ``source_refs``。

    两种形态都要认：服务层传的是**列表**（``metadata["source_refs"]``），
    而 Hindsight 落库的 metadata 只收**字符串**（所以写入时要编码，见
    :func:`encode_source_refs`）。
    """
    raw = metadata.get("source_refs")
    if isinstance(raw, list):
        return [dict(item) for item in raw if isinstance(item, Mapping)]
    if isinstance(raw, str) and raw:
        try:
            parsed = json.loads(raw)
        except ValueError:
            return []
        if isinstance(parsed, list):
            return [dict(item) for item in parsed if isinstance(item, Mapping)]
    return []


def encode_source_refs(source_refs: Sequence[Mapping[str, str]]) -> str:
    """把来源引用编码成字符串（Hindsight 的 metadata 只收字符串值）。"""
    return json.dumps(
        [
            {"session_id": str(ref.get("session_id", "")), "round_id": str(ref.get("round_id", ""))}
            for ref in source_refs
        ],
        ensure_ascii=False,
    )


def fact_sentence(text: str) -> str:
    """Hindsight 事实正文里的**散文部分**。

    上游把抽取出的事实渲染成 ``what | When: … | Where: … | Involving: …``
    （``engine/retain/fact_extraction.py`` 的 ``" | ".join(combined_parts)``），
    后半段是引擎从事实里**解析出的结构化标注**，不是用户说过的话。

    上游自己也这么取：``engine/consolidation/triage.py`` 的
    ``fact_sentence(fact)`` 就是 ``text.split(" | ")[0].strip()`` ——
    「only the sentence is prose」。

    **为什么 Thinkback 侧也要这么取**：归属门禁（``domain/attribution.py``）
    拿事实正文里的 ASCII 确定值去 user/tool 原文里找证据。后缀里的
    ``When: 2026-12-31`` 是引擎把「周四」解析出的日期，**用户没说过这个
    字符串** —— 门禁会判它「捏造」，整条事实被拒。实测（真实栈）：

        王工说验收会在周四下午三点进行，验收会议室是 3 号楼 402。
        | When: 2026-12-31 | Where: 3 号楼 402 | Involving: 王工

    带后缀 → ``ungrounded_fabrication``（拒绝 4 个 token）；
    只取事实句 → 通过。拒绝的代价是**这条 L3 事实进不了本地索引**，
    于是召回不到（引擎里有数据、服务层看不见）。

    所以端口的 ``text`` 给**事实句**：门禁判的是用户说过的话，索引与召回
    呈现的也是那句话。结构化标注仍留在引擎侧（``occurred_start`` /
    ``metadata`` 等字段），需要时从那里取 —— 不靠正文里的分隔符。
    """
    return text.split(" | ")[0].strip()


def metadata_from_unit(unit: Mapping[str, Any]) -> dict[str, Any]:
    """从 Hindsight 的单元响应里还原 Thinkback 形状的 metadata。

    Hindsight 的 metadata 是 ``dict[str, str]``；Thinkback 需要
    ``source_refs`` 是**列表**（``source_refs_from_metadata`` 与
    ``_prefetch_backend_events`` 都按列表读），所以这里把编码过的
    来源引用解回列表。
    """
    raw = unit.get("metadata")
    metadata: dict[str, Any] = dict(raw) if isinstance(raw, Mapping) else {}
    encoded = metadata.pop("thinkback_source_refs", None)
    if isinstance(encoded, str) and encoded:
        metadata["source_refs"] = source_refs_from_metadata({"source_refs": encoded})
    return metadata


class HindsightApiClient:
    """Hindsight REST 客户端（httpx）。

    只做三件事：拼 URL、带认证头、把非 2xx 变成 ``RuntimeError``。
    形状翻译留给 :class:`~thinkback.memory.backends.hindsight_adapter.HindsightEngineAdapter`。
    """

    def __init__(
        self,
        base_url: str,
        *,
        api_key: str = "",
        timeout_seconds: float = 30.0,
        proxy: str | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        headers = {"Accept": "application/json"}
        if api_key:
            # 上游从 ``Authorization`` 头取租户 key（``Bearer <key>`` 或裸值都认）。
            headers["Authorization"] = f"Bearer {api_key}"
        self._client = httpx.Client(
            base_url=self._base_url,
            headers=headers,
            timeout=timeout_seconds,
            # 内网端点不该被机器上的 HTTP/SOCKS 代理劫持（同 net_env 的口径）。
            trust_env=False,
            proxy=proxy,
        )

    def close(self) -> None:
        self._client.close()

    def request(
        self,
        method: str,
        path: str,
        *,
        json_body: Mapping[str, Any] | None = None,
        params: Mapping[str, Any] | None = None,
    ) -> Any:
        """发一个请求并返回解析后的 JSON；非 2xx 一律抛 ``RuntimeError``。

        **错误必须显式**：适配器把「引擎不可达」与「记录不存在」分开 ——
        前者是故障（服务层当降级），后者是正常结果（点查返回 ``None``）。
        """
        try:
            response = self._client.request(method, path, json=json_body, params=params)
        except httpx.HTTPError as exc:
            raise RuntimeError(f"hindsight request failed: {exc}") from exc
        if response.status_code >= 400:
            raise RuntimeError(
                f"hindsight request failed: {method} {path} -> {response.status_code}"
                f" {response.text[:200]}"
            )
        if not response.content:
            return {}
        try:
            return response.json()
        except ValueError as exc:
            raise RuntimeError(f"hindsight response is not JSON: {exc}") from exc

    def get(self, path: str, *, params: Mapping[str, Any] | None = None) -> Any:
        return self.request("GET", path, params=params)

    def post(self, path: str, *, json_body: Mapping[str, Any] | None = None) -> Any:
        return self.request("POST", path, json_body=json_body)

    def patch(self, path: str, *, json_body: Mapping[str, Any] | None = None) -> Any:
        return self.request("PATCH", path, json_body=json_body)

    def delete(self, path: str) -> Any:
        return self.request("DELETE", path)

    def bank_path(self, bank_id: str, suffix: str) -> str:
        """bank 内某个端点的完整路径。"""
        return f"/v1/default/banks/{quote(bank_id, safe='')}{suffix}"


def list_units(
    client: HindsightApiClient,
    bank_id: str,
    *,
    document_id: str | None = None,
    limit: int,
    state: str | None = None,
) -> list[dict[str, Any]]:
    """按页列举记忆单元。

    ``state`` 过滤生效状态：``None``（默认）= 只列有效行；``"invalidated"``
    = 只列归档行（``invalidated_memory_units`` 表）。**两者都要查** ——
    归档行是「原文还在库里、只是不可召回」的残留，漏掉它会让擦除复核
    报出与点查相反的结论（点查会 fallback 到归档表）。

    上游把 ``limit`` 截到 1000，所以这里按 1000 一页翻到 ``limit``
    为止；翻不动了（上游返回的 total 小于已取条数）就停。
    """
    units: list[dict[str, Any]] = []
    offset = 0
    while len(units) < limit:
        page_size = min(HINDSIGHT_LIST_PAGE_LIMIT, limit - len(units))
        params: dict[str, Any] = {"limit": page_size, "offset": offset}
        if document_id:
            params["document_id"] = document_id
        if state:
            params["state"] = state
        try:
            payload = client.get(client.bank_path(bank_id, "/memories/list"), params=params)
        except RuntimeError as exc:
            if "404" in str(exc):
                # bank 还不存在 = 还没有任何记录。
                return []
            raise
        if not isinstance(payload, Mapping):
            break
        items = payload.get("items")
        if not isinstance(items, list) or not items:
            break
        units.extend(dict(item) for item in items if isinstance(item, Mapping))
        total = payload.get("total")
        offset += len(items)
        if isinstance(total, int) and offset >= total:
            break
    return units


def list_all_states(
    client: HindsightApiClient,
    bank_id: str,
    *,
    document_id: str | None = None,
    limit: int,
) -> list[dict[str, Any]]:
    """列出**有效行 + 归档行**。

    归档行（``invalidated_memory_units``）必须一起列出来：它们是残留
    原文，只是不再被召回。漏掉它们，擦除复核会说「干净」，而点查
    （会 fallback 到归档表）会说「还在」—— 两条路径结论相反时，
    哪条被采信就成了运气问题。
    """
    live = list_units(client, bank_id, document_id=document_id, limit=limit)
    archived = list_units(
        client, bank_id, document_id=document_id, limit=limit, state=HINDSIGHT_ARCHIVED_STATE
    )
    seen: set[str] = set()
    merged: list[dict[str, Any]] = []
    for unit in [*live, *archived]:
        unit_id = str(unit.get("id", ""))
        if not unit_id or unit_id in seen:
            continue
        seen.add(unit_id)
        merged.append(unit)
    return merged
