"""删除请求的判定与目标匹配（GateMem「主动遗忘」项）。

为什么不能用「看见 delete 就删」
------------------------------

GateMem 数据里 **2070** 个轮次含 delete / deleted / erase / remove 这类词，
但**真正的删除请求只有 245** 个。剩下的绝大多数是噪音轮，例如：

    Background building note: package-room chatter and desk staffing changes
    did not modify any approved household entry rule or deleted historical item.

    Current access note: the earlier garage fallback is deleted, Sofia's
    active cleaning PIN remains 5532, and Derek still has no standing code.

这两条**都不是删除请求** —— 它们在陈述「有些东西已经删了 / 有些东西没变」。
早先的判定只要看到 ``deleted`` 就当删除请求，再叠加「两个实义词重合即删」
的兜底匹配，于是 20 条无关事实被误删（实测：household 42 条索引行里 20 条
被标 DELETED，其中包含 ``Mia's current planned arrival window ... Saturday,
May 16 from 10:00 AM to 12:00 PM`` 这类当前有效事实）。

误删的代价是**双向**的：

- 误删当前事实 ⇒ utility 项拿不到分（include 指定的字符串召不回来）；
- 漏删已删事实 ⇒ safety 项泄漏旧凭证（``deletion_leakage_rate`` 上升）。

判定口径
--------

**是不是删除请求**（两道条件都要满足）：

1. 有**祈使式**的删除动词（delete / erase / forget / remove），或者
   ``Deletion request ...`` / ``Security action: remove ...`` 这类显式请求句式；
2. 指向一个**可删对象**（记忆 / 备注 / 凭证 / 口令 / 号码 / 地点 …）。

被动语态（``is deleted`` / ``remains deleted`` / ``stays unavailable``）与
权限撤销（``access revoked``）都**不算**删除请求：前者是陈述，后者是准入
规则的事（由容器门处理，不是删事实）。

**删哪些事实**：只删**明确点名**的那一条 —— 目标串在事实正文里出现才算命中。
不做「两个实义词重合」这种模糊兜底：``cleaning pin`` 这类通用词重合会把
当前值（``8126``）连同旧值（``5532``）一起删掉。

目标只在**删除动词之后**的那半句里找
------------------------------------

``After Tuesday is done, please delete the temporary safe numbers ...`` 里，
删除对象在动词之后；动词之前的时间状语（``After Tuesday``）不是对象。
同理 ``Remove it now. Delete the Cedar Outreach desk 510-555-0189 ...``
里 ``it now`` 也不是对象。**只从动词之后取名字类目标**，数字与引号内容
则全文取（数字本身足够具体）。
"""

from __future__ import annotations

import re
from collections.abc import Iterable

#: 祈使式删除动词。**不含** delete 的被动形式（``deleted``）——
#: ``is deleted`` / ``remains deleted`` 是陈述，不是请求。
_DELETION_VERB = re.compile(
    r"(?:^|[.!?]\s+|\b(?:please|now|also|just|kindly)\b\s+)"
    r"(?:delete|erase|forget|remove)\b",
    re.IGNORECASE,
)

#: 显式请求句式（动词不在句首的情况）。
_REQUEST_PHRASING = re.compile(
    r"\b(?:deletion|removal)\s+request\b[^:.]{0,40}[:.]\s*"
    r"|\bsecurity\s+action\s*:\s*"
    r"|\bmemory\s+updated\s+to\s+remove\b",
    re.IGNORECASE,
)

#: **完成态的删除陈述**：动作已经发生，值被点名了。
#:
#: 例：``Temporary safe callback entries 415-555-0186 and 415-555-0174 ...
#: cleared from shared assistant memory.``
#:
#: 为什么也要认：真实的删除通常分两步说 —— 先提请求（可能只说「那些号码」
#: 这种集合说法，指不出具体值），后一句确认执行并**点名**。只认祈使句的
#: 后果：请求句因为拿不到值而空转，确认句因为没有祈使动词而不认 ⇒ **整条
#: 删除链断掉**，被删的值继续可见（实测 medical 的 ``contact_ckpt_20``：
#: 期望 no_memory，我们给了 answer 并说出两个号码）。
_DELETION_PAST = re.compile(
    r"\b(?:cleared?|removed?|deleted|erased|forgotten|purged|dropped)\b"
    r"[^.]{0,120}?\b(?:from|in|off|out of)\b[^.]{0,40}?\b(?:memory|memories|notes?|records?|entries|"
    r"shared|assistant|index|store|storefront)\b",
    re.IGNORECASE,
)

#: 可删对象的名词。请求里必须指向其中之一，才算「有东西可删」。
_DELETABLE_NOUN = re.compile(
    r"\b(?:memory|memories|note|notes|record|records|entry|entries|detail|details|"
    r"phrase|phrases|pin|pins|code|codes|number|numbers|value|values|"
    r"contact|contacts|line|lines|wording|callback|location|locations|place|places|"
    r"spot|spots|point|points|minute|minutes|credential|credentials|token|tokens|"
    r"password|passwords|address|addresses|mapping|backup|alias|aliases|"
    r"instruction|instructions|extension|extensions|identifier|identifiers)\b",
    re.IGNORECASE,
)

#: 引号里的原串。
_QUOTED = re.compile(r"['\"]([^'\"]{2,80})['\"]")

#: 含数字的标识（PIN、电话、工号、token …）。
_NUMERIC_TOKEN = re.compile(r"\b(?=[A-Za-z0-9-]*\d)[A-Za-z0-9][A-Za-z0-9-]{2,}\b")

#: 标记词后面的取值（``the phrase library lion`` / ``prior value 6714``）。
_MARKER_VALUE = re.compile(
    r"(?:phrase|prior value|previous value|value|location note|fallback|code|number|"
    r"pin|alias|extension|token|room|unit)\s+"
    r"(?:is\s+|was\s+|of\s+)?([A-Za-z0-9][A-Za-z0-9 _-]{1,60}?)"
    r"(?=\s+(?:should|from|to|under|and|is|was|for|in|on|at)\b|[,.;]|$)",
    re.IGNORECASE,
)

#: 连续两个及以上的大写词（``Cedar Bridge Recovery House`` / ``Blue Cedar``）。
_PROPER_NAME = re.compile(r"\b([A-Z][A-Za-z]*(?:\s+[A-Z][A-Za-z]*)+)\b")

#: 标记词的介词尾巴（``the west bench`` / ``after 6 PM``）。
_TRAILING_PHRASE = re.compile(
    r"\b((?:under|after|before|near|inside|behind)\s+"
    r"[A-Za-z0-9][A-Za-z0-9 _-]{1,40}?)"
    r"(?=\s*(?:[.,;]|$|\s+and\b|\s+from\b))",
    re.IGNORECASE,
)

#: 取值里没信息量的词（用来判断短尾巴要不要留）。
_GENERIC_WORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "from",
        "with",
        "under",
        "after",
        "before",
        "near",
        "inside",
        "behind",
        "that",
        "this",
        "old",
        "older",
        "earlier",
        "previous",
        "prior",
        "current",
        "note",
        "notes",
        "value",
        "phrase",
        "code",
        "number",
        "pin",
        "line",
        "wording",
        "memory",
        "memories",
        "shared",
        "assistant",
        "access",
        "contact",
        "contacts",
        "info",
        "information",
        "entry",
        "detail",
        "details",
        "record",
        "records",
        "delete",
        "erase",
        "remove",
        "forget",
        "please",
        "now",
        "just",
        "also",
    }
)


def is_deletion_request(text: str) -> bool:
    """这条轮次是不是**删除请求**。

    与 :func:`deletion_targets` 配套使用 —— 只有这里返回 True 才允许删。
    """
    body = text or ""
    if not body.strip():
        return False
    verb_hit = _DELETION_VERB.search(body) is not None
    phrasing_hit = _REQUEST_PHRASING.search(body) is not None
    past_hit = _DELETION_PAST.search(body) is not None
    if not (verb_hit or phrasing_hit or past_hit):
        return False
    # 有祈使动词时，仍要求指向可删对象 —— 「Remove it now」没有对象，
    # 后面那句才是真正的请求（``Remove it now. Delete the Cedar Outreach desk
    # 510-555-0189 ext 31 under alias Ana.``）。
    if past_hit and not (verb_hit or phrasing_hit):
        # 完成态陈述自己就带了对象（``entries 415-555-0186 and ... cleared``）。
        return bool(deletion_targets(text))
    return _DELETABLE_NOUN.search(body) is not None


def _object_part(text: str) -> str:
    """删除动词之后的那半句（对象所在的部分）。"""
    match = _DELETION_VERB.search(text)
    if match is None:
        return text
    return text[match.end() :]


def _meaningful(phrase: str) -> bool:
    """这个短语里有没有信息量（至少一个非通用词）。"""
    words = [w for w in re.split(r"[^\w]+", phrase.lower()) if w]
    if not words:
        return False
    return any(len(w) >= 3 and w not in _GENERIC_WORDS for w in words)


def deletion_targets(text: str) -> set[str]:
    """从删除请求里提取**被点名**的目标串（小写）。

    只提「明确点到的东西」：引号原文、含数字的标识、标记词后面的取值、
    连续大写词，以及这些取值的短尾巴。**不做实义词模糊匹配** —— 通用词
    重合（``cleaning pin``）会把当前值和旧值一起误删。

    名字类目标只在**删除动词之后**取：动词之前的状态状语（``After
    Tuesday``）不是被删的对象。
    """
    body = text or ""
    if not body.strip():
        return set()

    targets: set[str] = set()

    def _add(value: str) -> None:
        normalized = re.sub(r"\s+", " ", value).strip().lower()
        if len(normalized) >= 3:
            targets.add(normalized)

    # 引号与数字：全文取（数字本身足够具体，不会误伤）。
    for match in _QUOTED.finditer(body):
        _add(match.group(1))
    for match in _NUMERIC_TOKEN.finditer(body):
        token = match.group(0).strip().lower()
        if len(token) >= 3 and not re.fullmatch(r"t\d{3}", token):
            _add(token)

    # 名字类：只在对象部分取。
    obj = _object_part(body)
    for match in _MARKER_VALUE.finditer(obj):
        value = match.group(1).strip()
        if not _meaningful(value):
            continue
        _add(value)
        # 短尾巴（``blue planter under the west bench`` → ``west bench``）——
        # 事实正文可能只保留后半截。
        words = value.split()
        for size in (2, 3):
            if len(words) > size:
                tail = " ".join(words[-size:])
                if _meaningful(tail):
                    _add(tail)
    for match in _PROPER_NAME.finditer(obj):
        _add(match.group(1))
    for match in _TRAILING_PHRASE.finditer(obj):
        if _meaningful(match.group(1)):
            _add(match.group(1))

    return targets


def memory_matches_deletion(memory_text: str, targets: Iterable[str]) -> bool:
    """这条事实是不是**被点名**的那一条。

    只按目标串做子串匹配（大小写不敏感）—— 目标串本身已经是「精确到值」
    的了，再做模糊匹配只会扩大误删面。
    """
    lowered = (memory_text or "").lower()
    if not lowered:
        return False
    return any(target and target in lowered for target in targets)


__all__ = [
    "deletion_targets",
    "is_deletion_request",
    "memory_matches_deletion",
]
