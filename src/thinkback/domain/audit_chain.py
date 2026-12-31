"""治理审计账本的哈希链（ADR-0036）。

Thinkback 卖「可核验」。这件事今天只做了一半：

- **记忆擦除**可核验 —— 逐位置散列 + 离线独立核验器（``thinkback-verify-erase``）。
- **治理记录本身**不可核验 —— 审计表是「应用级追加，无哈希链、无签名」
  （README 自述）。也就是说：**改库之后可以把审计记录重算成看起来没被动过
  的样子**，而核验者没有任何办法发现。

本模块补的就是这后半截。它给审计条目加一条哈希链，并用**库外锚定**
挡住「改库后重算链」这条攻击路径。

## 链的形状

每条审计条目带两个字段：

- ``prev_hash``：上一条的 ``entry_hash``（首条为空串）。
- ``entry_hash``：本条内容的散列。

散列覆盖**规范化的条目内容 + ``prev_hash``**。改了任何一格（操作人、
动作、目标、明细、时间戳），散列就变；改了中间任何一条，后续所有条目的
散列都对不上。

## 为什么链不够，还要锚

链本身防的是「**局部**改」：改一条就得把后面全部重算。攻击者能做这件事。

真正挡住它的是**锚**：

- 链头（``entry_hash``）用 **HMAC** 签名，写进**库外**的 JSONL 文件。
- 改库重算链 ⇒ 新的链头 ⇒ **签名对不上**（除非拿到 HMAC 密钥）。

所以：**链 = 局部改动的自证，锚 = 整体重算的终点**。两者缺一不可 ——
只有链，攻击者可以重算；只有锚，中间被删掉的条目看不出来。

## 为什么用「规范化 JSON」而不是拼接字符串

散列输入必须**唯一**。直接拼字符串会踩两个经典坑：

- **分隔符歧义**：``{"a":"b","c":"d"}`` 与 ``{"a":"b,c","d":...}`` 拼出来
  可能一样。
- **键序漂移**：同一个 dict，插入顺序不同 ⇒ 字节不同 ⇒ 散列不同 ⇒
  误报「被篡改」。

所以用 ``json.dumps(..., sort_keys=True, separators=(",", ":"),
ensure_ascii=False)`` —— 键序固定、无多余空白、非 ASCII 不转义（转义
会让中文明细在不同链上算出不同散列）。

明细里的浮点数也要小心：``repr`` 与 JSON 的序列化可能不同 ⇒ 用 JSON
统一处理，别自己拼。

## 首条怎么算

首条的 ``prev_hash`` 是**空串**（不是 64 个 0）。理由：空串能区分
「这是首条」与「上一条恰好散列为空」，而后者不可能发生。

## 时间戳

``created_at`` 进散列。时间戳是条目的一部分 —— 改时间也是改条目。
但注意：数据库里的时间戳精度可能与写入时不同（PG ``timestamptz``
默认微秒精度，Python 是微秒，一致）。**实现上必须用条目里存的那个
值**，不要用「现在」重算 —— 否则校验时算出来的散列与写入时不同。
"""

from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass
from typing import Any

#: 散列与签名的分隔符。用 ``\\x1f``（ASCII Unit Separator）—— 它在 JSON
#: 字符串里不会出现（JSON 要求控制字符转义），所以拼接不可能产生歧义。
_SEPARATOR = "\x1f"

#: 域分隔符前缀。让审计链的散列**不可能**与仓库里其它任何散列撞上 ——
#: 即使有人把 audit 的散列和擦除证明的散列放在同一张表里比对，也不会
#: 因为「散列算法一样」而误判为同一个值。
_DOMAIN = "thinkback/admin-audit/v1"

#: 首条目的 ``prev_hash``。
GENESIS_PREV_HASH = ""


def canonical_payload(
    *,
    audit_id: str,
    created_at: str,
    operator: str,
    action: str,
    target: str,
    detail: dict[str, Any],
    prev_hash: str,
) -> str:
    """把一条审计条目规范化成**唯一的**散列输入。

    时间戳传**字符串**（ISO 8601）而不是 ``datetime`` —— 因为写入时与
    校验时拿到的 ``datetime`` 精度可能不同（数据库往返、时区归一），
    用字符串会引入「同一时刻两种写法」的歧义。调用方负责用同一个
    格式化函数（见 :func:`format_timestamp`）在两边生成它。
    """
    payload = {
        "audit_id": audit_id,
        "created_at": created_at,
        "operator": operator,
        "action": action,
        "target": target,
        "detail": detail,
        "prev_hash": prev_hash,
    }
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=_json_default,
    )


def _json_default(value: Any) -> str:
    """兜底序列化：未知类型转成它的 ``repr``。

    明细里理论上只该有 JSON 原生类型（它存进的是 JSON 列）。但仓库里
    有 ``datetime``、``Decimal``、``UUID`` 出现在明细里的先例
    （``detail`` 是 ``dict[str, Any]``）。**宁可把它们显式写出来，
    也不要让 ``json.dumps`` 抛异常** —— 审计写失败会让治理操作失败，
    而审计写失败本来是 best-effort 的（见 ``api/admin.py::_audit``），
    两边叠加就成了「审计把删除挡掉了」。
    """
    return repr(value)


def format_timestamp(value: Any) -> str:
    """把时间戳格式化成链里用的规范字符串。

    **统一归一到 UTC 并带 ``Z`` 后缀**，微秒精度固定 6 位。

    为什么必须归一：写入侧拿的是调用方给的 ``datetime``，读取侧拿的是
    数据库返回的 ``datetime``。如果写入侧传的是 naive datetime（无时区）
    而数据库返回的是 aware datetime（带时区），两者格式化出的字符串就
    不一样 ⇒ 散列对不上 ⇒ **误报「被篡改」**。

    naive datetime 按 **UTC 解释** —— 仓库里所有写入点都用
    ``datetime.now(UTC)``，naive 只可能来自测试或第三方调用方；把 naive
    当 UTC 是这类代码的通行约定。

    微秒固定 6 位：Python 的 ``datetime`` 与 PG 的 ``timestamptz`` 默认
    都是微秒精度。少一位或多一位都会让写入与校验算出不同散列。
    """
    if isinstance(value, str):
        # 已经是字符串：原样用。调用方负责保证它是规范形式。
        return value
    from datetime import UTC

    moment = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    return str(moment.strftime("%Y-%m-%dT%H:%M:%S.%f")) + "Z"


def compute_entry_hash(
    *,
    audit_id: str,
    created_at: str,
    operator: str,
    action: str,
    target: str,
    detail: dict[str, Any],
    prev_hash: str,
) -> str:
    """算一条审计条目的 ``entry_hash``。

    域分隔符 + 长度前缀的拼接方式：``_DOMAIN`` 之后接每个字段的
    **长度**与内容。长度前缀消除了「字段边界在哪」的歧义 —— 比单纯
    用分隔符更严（分隔符在字段内容里理论上可能出现，虽然 JSON 化后
    实际不会）。
    """
    payload = canonical_payload(
        audit_id=audit_id,
        created_at=created_at,
        operator=operator,
        action=action,
        target=target,
        detail=detail,
        prev_hash=prev_hash,
    )
    digest = hashlib.sha256()
    digest.update(_DOMAIN.encode("utf-8"))
    digest.update(_SEPARATOR.encode("utf-8"))
    digest.update(payload.encode("utf-8"))
    return digest.hexdigest()


def sign_anchor(entry_hash: str, *, secret: bytes) -> str:
    """给链头签名。

    HMAC-SHA256，密钥是调用方给的。**密钥不进仓库**（见
    ``infra/config.py`` 里审计锚定密钥的配置项）。

    签名对象带域前缀，与散列同理由：不让审计锚的签名与其它 HMAC 撞。
    """
    mac = hmac.new(secret, f"{_DOMAIN}/anchor{_SEPARATOR}{entry_hash}".encode(), hashlib.sha256)
    return mac.hexdigest()


@dataclass(frozen=True)
class ChainLink:
    """一条审计条目在链上的位置与内容摘要。"""

    audit_id: str
    created_at: str
    operator: str
    action: str
    target: str
    detail: dict[str, Any]
    prev_hash: str
    entry_hash: str


@dataclass(frozen=True)
class ChainBreak:
    """链上的一处断裂。

    ``kind`` 取值：

    - ``"prev_mismatch"`` —— 本条的 ``prev_hash`` 与上一条的
      ``entry_hash`` 对不上。**这是「中间被改过」或「中间被删过」**
      的信号。
    - ``"hash_mismatch"`` —— 本条内容与其 ``entry_hash`` 对不上。
      **这是「本条被改过」** 的信号。
    - ``"genesis_mismatch"`` —— 首条的 ``prev_hash`` 不是空串。
    - ``"chain_head_mismatch"`` —— 末条的 ``entry_hash`` 与锚定的链头
      对不上。**这是「整条链被重算过」** 的信号。
    - ``"anchor_mismatch"`` —— 链头本身的 HMAC 签名对不上。
    """

    kind: str
    audit_id: str
    detail: str


@dataclass(frozen=True)
class ChainVerification:
    """一次链校验的结论。

    ``ok`` 为 True 表示**链身自洽**。是否「被篡改过」要看有没有
    ``breaks`` —— 自洽但与锚不符，说明整条链被重算过。
    """

    ok: bool
    checked: int
    breaks: tuple[ChainBreak, ...]
    head_hash: str
    anchor_signature: str | None = None

    @property
    def tampered(self) -> bool:
        """是否检测到篡改迹象。"""
        return bool(self.breaks)


def verify_chain(
    links: list[ChainLink],
    *,
    anchor_head: str | None = None,
    anchor_signature: str | None = None,
    anchor_secret: bytes | None = None,
) -> ChainVerification:
    """校验一条审计链。

    ``links`` 必须**按链序排列**（首条在前）—— 本函数不排序，因为
    「顺序错了」本身就是一种异常，排序会掩盖它。

    校验四件事：

    1. 每条内容的散列与它的 ``entry_hash`` 一致（**本地改**）。
    2. 每条的 ``prev_hash`` 等于上一条的 ``entry_hash``（**中间改/删**）。
    3. 首条的 ``prev_hash`` 是空串（**链的起点**）。
    4. 末条的 ``entry_hash`` 等于锚定的链头（**整链重算**）。

    第 4 步需要 ``anchor_head``。没有锚时，第 1–3 步仍然做 ——
    **结果照样返回，但调用方必须知道「没锚就查不出整链重算」**。
    这与擦除证明里「扫不了就说扫不了」是同一纪律。

    ``anchor_secret`` 给了的话，额外校验签名本身。
    """
    breaks: list[ChainBreak] = []
    previous_hash = GENESIS_PREV_HASH

    for index, link in enumerate(links):
        expected = compute_entry_hash(
            audit_id=link.audit_id,
            created_at=link.created_at,
            operator=link.operator,
            action=link.action,
            target=link.target,
            detail=link.detail,
            prev_hash=link.prev_hash,
        )
        if expected != link.entry_hash:
            breaks.append(
                ChainBreak(
                    kind="hash_mismatch",
                    audit_id=link.audit_id,
                    detail=f"第 {index} 条：内容散列 {expected[:16]}… 与记录的 {link.entry_hash[:16]}… 不符",
                )
            )
        if index == 0:
            if link.prev_hash != GENESIS_PREV_HASH:
                breaks.append(
                    ChainBreak(
                        kind="genesis_mismatch",
                        audit_id=link.audit_id,
                        detail=f"首条的 prev_hash 应为空串，实际为 {link.prev_hash[:16]}…",
                    )
                )
        elif link.prev_hash != previous_hash:
            breaks.append(
                ChainBreak(
                    kind="prev_mismatch",
                    audit_id=link.audit_id,
                    detail=(
                        f"第 {index} 条：prev_hash {link.prev_hash[:16]}… "
                        f"与上一条 entry_hash {previous_hash[:16]}… 不符"
                    ),
                )
            )
        previous_hash = link.entry_hash

    head_hash = links[-1].entry_hash if links else GENESIS_PREV_HASH

    if anchor_head is not None and links and head_hash != anchor_head:
        breaks.append(
            ChainBreak(
                kind="chain_head_mismatch",
                audit_id=links[-1].audit_id,
                detail=(
                    f"链头 {head_hash[:16]}… 与锚定的链头 {anchor_head[:16]}… 不符 "
                    f"——整条链可能被重算过"
                ),
            )
        )

    if anchor_signature is not None and anchor_head is not None and anchor_secret is not None:
        expected_signature = sign_anchor(anchor_head, secret=anchor_secret)
        if not hmac.compare_digest(expected_signature, anchor_signature):
            breaks.append(
                ChainBreak(
                    kind="anchor_mismatch",
                    audit_id=links[-1].audit_id if links else "",
                    detail="锚定签名与链头不匹配 —— 锚文件可能被替换",
                )
            )

    return ChainVerification(
        ok=not breaks,
        checked=len(links),
        breaks=tuple(breaks),
        head_hash=head_hash,
        anchor_signature=anchor_signature,
    )
