"""记忆擦除证明（ADR-0020）。

一份证明要能回答两个问题：

1. **「删的是不是那段内容？」** —— 用散列。证明里记被擦原文的 SHA-256，
   核对者手上若有那段内容，可以自己对一遍。
2. **「它还在哪些地方？」** —— 用位置清单。每个被扫过的存储位置记一条
   扫描结论（找到 / 未找到 / 扫不了），**扫不了也要写出来**。

**为什么不能只有一份「已擦除」的声明**：那是自证。ADR-0020 §3 的判据是
「核对者不需要信任 Thinkback」——他能自己跑一遍扫描，对照散列。

**散列必须在删除前算**：原文算完散列就销毁，证明里只留散列。这既让证明
可核验，又不因证明本身而保留原文（否则证明就成了新的泄漏面）。

**证明不含原文**，也不含可反推原文的信息（散列不可逆，但要注意
低熵内容——所以正文用带盐的散列，见 ``_salted_digest``）。
"""

from __future__ import annotations

import hashlib
import hmac
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

#: 证明里散列用的盐。**每次擦除一个随机盐**——固定盐会让散列可被字典
#: 攻击反推（低熵内容如「是的」「不知道」）。
#:
#: 盐只存在于证明里（``salt`` 字段），核对者用它重算。这不削弱安全性：
#: 攻击者要反推原文，需要同时拿到盐与散列——而拿到证明就拿到了两者。
#: 真正的保护是「证明不含原文」这一点。
_SALT_BYTES = 16


class ScanOutcome(StrEnum):
    """一次扫描的结论。

    三态而不是两态：**「扫不了」必须说出来**。把「没找到」和「没看」混成
    一个状态，核对者就无法判断这份证明的强度。
    """

    #: 扫过，没找到残留。
    NOT_FOUND = "not_found"
    #: 扫过，找到了残留 —— 证明不成立。
    FOUND = "found"
    #: 扫不了（后端不支持该操作、无权限、位置不可达）。
    NOT_SCANNABLE = "not_scannable"


@dataclass(frozen=True)
class ScanRecord:
    """一个存储位置的扫描结论。

    ``location`` 用**稳定的可读标识**（如 ``engine_history``、
    ``vector_store``），不写具体路径 —— 路径会随部署变化，写进证明会让
    同一份证明在另一套环境里无法对照。
    """

    #: 位置标识（与 ``EraseTierDetail.residual_locations`` 用同一套词汇）。
    location: str
    #: 扫描结论。
    outcome: ScanOutcome
    #: 扫描时该位置里被找到的残留条数（``FOUND`` 时有意义）。
    residual_count: int = 0
    #: 补充说明（如「后端不支持历史清理」）。
    detail: str = ""
    #: 复核时刻（UTC ISO 8601）—— 三态结论在什么时刻成立。
    checked_at: str = ""
    #: 复核方法与范围（结构化、可复算的扫描谓词描述）。
    method: str = ""

    def to_dict(self) -> dict[str, Any]:
        """可落字段形态（与 ``_scan_to_dict`` 一致）。"""
        return {
            "location": self.location,
            "outcome": self.outcome.value,
            "residual_count": self.residual_count,
            "detail": self.detail,
            "checked_at": self.checked_at,
            "method": self.method,
        }


def _scan_to_dict(scan: ScanRecord | dict[str, Any]) -> dict[str, Any]:
    """``ScanRecord`` 或 dict 形态统一转成 dict。"""
    if isinstance(scan, ScanRecord):
        return {
            "location": scan.location,
            "outcome": scan.outcome.value,
            "residual_count": scan.residual_count,
            "detail": scan.detail,
            "checked_at": scan.checked_at,
            "method": scan.method,
        }
    return {
        "location": str(scan.get("location", "")),
        "outcome": str(scan.get("outcome", ScanOutcome.NOT_SCANNABLE.value)),
        "residual_count": int(scan.get("residual_count", 0) or 0),
        "detail": str(scan.get("detail", "")),
        "checked_at": str(scan.get("checked_at", "")),
        "method": str(scan.get("method", "")),
    }


@dataclass(frozen=True)
class ContentDigest:
    """一条「位置 × 内容」的散列。

    **为什么必须按位置分桶**（ADR-0020 §3 的语义修正）：

    一次擦除会删掉**不同存储位置里的不同内容** ——
    向量库里是**抽取后的事实**（``用户的门禁卡号是 C12345``），
    L1 轮次里是**用户原话**（``我的门禁卡号是 C12345``）。
    两者内容不同。第三方拿向量库里被删掉的内容去验一个「扁平散列列表」，
    会对不上。

    所以散列必须标明**它对应哪个位置的哪段内容**，且位置名与
    ``ScanRecord.location`` / ``residual_locations`` 用同一套词汇 ——
    否则「证明说向量库扫过了、散列却是 L1 原文的」会自相矛盾。
    """

    #: 内容所在的位置（``vector_store`` / ``l1_round`` / ``engine_history`` …）。
    location: str
    #: 带盐散列（``salt:hexdigest``）。
    digest: str


@dataclass(frozen=True)
class EraseProof:
    """一份擦除证明。

    字段按「核对者需要什么」组织，而不是按「系统内部有什么」：

    - ``what``：擦的是什么（范围、数量、ID 列表）；
    - ``content_digests``：**按存储位置分列的**被擦内容散列（证明「删的是
      那段内容」——每条散列标明它对应哪个位置）；
    - ``scans``：每个位置的扫描结论（证明「不在那里」）；
    - ``residual_locations``：仍可能留有原文的位置（**这是最重要的一栏**——
      它决定这份证明能不能用来回应「删干净了吗」）。

    ``tier`` 与 ``residual_locations`` 一致（ADR-0001 的四档）。
    """

    #: 操作 ID（与擦除请求的 operation_id 相同，可回溯到任务与审计行）。
    operation_id: str
    #: 操作人。
    operator: str
    #: 擦除范围：MEMORY / SESSION / ALL。
    scope: str
    #: 生成时刻（UTC）。
    generated_at: str
    #: 被擦除的记忆条数。
    affected_memories: int
    #: 被擦除的后端记录 ID。
    memory_ids: tuple[str, ...]
    #: 被擦内容的散列，**按存储位置分列**（每条含位置与 ``salt:hexdigest``）。
    content_digests: tuple[ContentDigest, ...]
    #: 各存储位置的扫描结论。
    #:
    #: 存 ``ScanRecord`` 或它的 dict 形态都行 —— 证明从 JSON 落库后读回来
    #: 就是 dict。``to_dict()`` 两种都能处理。
    scans: tuple[ScanRecord | dict[str, Any], ...]
    #: 仍可能留有原文的位置。
    residual_locations: tuple[str, ...]
    #: 达成的擦除档位（ADR-0001 四档）。
    tier: str
    #: 证明版本。格式变了要能区分 —— 旧证明不该被当成新格式读。
    version: str = "1"
    #: 引擎侧实际清除的行数。
    engine_rows_purged: int = 0
    #: **复核时刻**（UTC ISO 8601）—— 这个结论在什么时刻成立。
    verified_at: str = ""
    #: **复核方法** —— 怎么验的（哪段代码 / 什么查询 / 什么工具版本）。
    verified_method: str = ""
    #: 证明等级（ADR-0024）：服务进程内自证 / 可独立复算。
    #: 服务生成的证明默认为 ``service_attested``；不能用它冒充第三方独立验证。
    attestation_level: str = "service_attested"
    #: 复核范围（独立扫描器据此定位要查的存储位置）。
    user_id: str = ""
    namespace: str = ""
    local_memory_ids: tuple[str, ...] = ()
    round_ids: tuple[str, ...] = ()
    sessions: tuple[str, ...] = ()
    #: **产出这份证明的引擎 id**（``mem0`` / ``hindsight`` / …）。
    #:
    #: 独立核验器据此选择扫描实现：mem0 走 SQLite history 表扫描，
    #: Hindsight 走它自己的 HTTP 点查。**扫不了就说扫不了** —— 引擎对不上
    #: 时报 ``not_scannable``，不能拿 mem0 的扫描器去查 Hindsight 的库
    #: （那是「没看」冒充「没找到」）。
    engine_id: str = ""
    #: 扫描器/证明格式版本。
    scanner_version: str = "1"
    #: 是否在本次擦除中显式声明停止处理（ADR-0026）及生效时刻。
    processing_stopped: bool = False
    processing_stopped_at: str = ""
    #: 额外说明。
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """机器可读的 JSON 形态。"""
        return {
            "version": self.version,
            "operation_id": self.operation_id,
            "operator": self.operator,
            "scope": self.scope,
            "generated_at": self.generated_at,
            "affected_memories": self.affected_memories,
            "memory_ids": list(self.memory_ids),
            "content_digests": [
                {
                    "location": digest.location,
                    "digest": digest.digest,
                }
                if isinstance(digest, ContentDigest)
                else {
                    "location": str(digest.get("location", "")),
                    "digest": str(digest.get("digest", "")),
                }
                for digest in self.content_digests
            ],
            "scans": [_scan_to_dict(scan) for scan in self.scans],
            "residual_locations": list(self.residual_locations),
            "tier": self.tier,
            "engine_rows_purged": self.engine_rows_purged,
            "verified_at": self.verified_at,
            "verified_method": self.verified_method,
            "attestation_level": self.attestation_level,
            "user_id": self.user_id,
            "namespace": self.namespace,
            "local_memory_ids": list(self.local_memory_ids),
            "round_ids": list(self.round_ids),
            "sessions": list(self.sessions),
            "engine_id": self.engine_id,
            "scanner_version": self.scanner_version,
            "processing_stopped": self.processing_stopped,
            "processing_stopped_at": self.processing_stopped_at,
            "notes": list(self.notes),
        }


def salted_digest(text: str, salt: bytes) -> str:
    """带盐的 SHA-256，返回 ``salt_hex:digest_hex``。

    **不能用裸 sha256**：记忆正文常是低熵的（「是的」「不知道」「在杭州」）。
    裸散列能被字典攻击反推，带盐的不能 —— 核对者拿到证明（含盐）仍能重算，
    但拿到证明的人**不能**靠字典反推原文。

    用 HMAC 而不是 ``sha256(salt + text)``：HMAC 是为「带密钥的消息认证」
    设计的，拼接方案在长度扩展攻击下有已知弱点。
    """
    salt_hex = salt.hex()
    digest = hmac.new(salt, text.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{salt_hex}:{digest}"


def new_salt() -> bytes:
    return os.urandom(_SALT_BYTES)


def digest_matches(text: str, combined_digest: str) -> bool:
    """核对器核对一条文本是否匹配证明里的 ``salt_hex:digest_hex``。

    独立扫描器（ADR-0024）与证明自检共用这一函数；只用标准库即可复算。
    """
    salt_hex, separator, expected = combined_digest.partition(":")
    if not separator or not salt_hex or not expected:
        return False
    try:
        salt = bytes.fromhex(salt_hex)
    except ValueError:
        return False
    actual = hmac.new(salt, text.encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(actual, expected)


@dataclass
class ProofBuilder:
    """累积证明的各部分，最后产出 ``EraseProof``。

    分步累积是必要的：擦除是多阶段的（backend → history → l1 → index），
    散列要在删除前算、扫描要在删除后做，两者在流程上不同。
    """

    operation_id: str
    operator: str
    scope: str
    tier: str = "logical"
    residual_locations: tuple[str, ...] = ()
    engine_rows_purged: int = 0
    verified_at: str = ""
    verified_method: str = ""
    attestation_level: str = "service_attested"
    user_id: str = ""
    namespace: str = ""
    local_memory_ids: tuple[str, ...] = ()
    round_ids: tuple[str, ...] = ()
    sessions: tuple[str, ...] = ()
    #: 产出这份证明的引擎 id（独立核验器据此选扫描实现）。
    engine_id: str = ""
    scanner_version: str = "1"
    processing_stopped: bool = False
    processing_stopped_at: str = ""
    #: 证明格式版本（构造器固定为 "1"）。
    version: str = "1"
    notes: list[str] = field(default_factory=list)
    _digests: list[ContentDigest] = field(default_factory=list)
    #: 内容指纹（**无盐 sha256**）—— 只用于去重，**绝不进证明**。
    #:
    #: 为什么需要它：去重要按**内容**而不是按散列串。散列带随机盐，重试时
    #: 同一段原文会算出两个不同盐的散列 —— 按散列串去重会失效，于是「散列
    #: 是内容指纹不是次数」的契约被破坏（同一段原文在证明里出现两次）。
    #:
    #: **键是「位置 + 内容」**：同一段内容在两个位置是**两个不同的被删对象**
    #: （向量库里存抽取后的事实、L1 轮次里存原文 —— 不抽取时两者可能完全
    #: 一样）。只按内容去重会把其中一个位置的散列吞掉。
    #:
    #: 为什么它不进证明：无盐 sha256 对低熵内容可被字典攻击反推（那正是
    #: ``salted_digest`` 存在的原因）。它只在内存与任务结果里短暂存在。
    _content_keys: set[bytes] = field(default_factory=set)
    _memory_ids: list[str] = field(default_factory=list)
    _scans: list[ScanRecord] = field(default_factory=list)
    _salt: bytes = field(default_factory=new_salt)

    def record_content(self, text: str, *, location: str) -> None:
        """记一条被擦内容的散列（**必须在删除前调用**）。

        ``location`` 标明这段内容来自哪个存储位置 —— 散列与扫描结论靠它对齐
        （ADR-0020 §3：散列必须与被扫描位置里的内容对应）。

        同一份内容在**同一位置**重复出现只记一次 —— 散列是内容指纹，不是次数。
        """
        if not text:
            return
        key = self._content_key(text, location)
        if key in self._content_keys:
            return
        self._content_keys.add(key)
        self._digests.append(
            ContentDigest(location=location, digest=salted_digest(text, self._salt))
        )

    @staticmethod
    def _content_key(text: str, location: str) -> bytes:
        """「位置 + 内容」的去重键。"""
        return hashlib.sha256(f"{location}\x00{text}".encode()).digest()

    def restore_content(self, location: str, digest: str, content_key: bytes | None = None) -> None:
        """恢复已记录的散列（阶段重入时用）。

        ``content_key`` 是「位置 + 内容」的去重键；给了它才能在重试时继续
        按内容去重。
        """
        self._digests.append(ContentDigest(location=location, digest=digest))
        if content_key is not None:
            self._content_keys.add(content_key)

    def record_memory_ids(self, memory_ids: list[str]) -> None:
        for memory_id in memory_ids:
            if memory_id and memory_id not in self._memory_ids:
                self._memory_ids.append(memory_id)

    def record_scan(
        self,
        location: str,
        outcome: ScanOutcome,
        *,
        residual_count: int = 0,
        detail: str = "",
        checked_at: str = "",
        method: str = "",
    ) -> None:
        self._scans.append(
            ScanRecord(
                location=location,
                outcome=outcome,
                residual_count=residual_count,
                detail=detail,
                checked_at=checked_at,
                method=method,
            )
        )

    def build(self, *, affected_memories: int) -> EraseProof:
        return EraseProof(
            operation_id=self.operation_id,
            operator=self.operator,
            scope=self.scope,
            generated_at=datetime.now(UTC).isoformat(),
            affected_memories=affected_memories,
            memory_ids=tuple(self._memory_ids),
            content_digests=tuple(self._digests),
            scans=tuple(self._scans),
            residual_locations=tuple(self.residual_locations),
            tier=self.tier,
            version=self.version,
            engine_rows_purged=self.engine_rows_purged,
            verified_at=self.verified_at or datetime.now(UTC).isoformat(),
            verified_method=self.verified_method
            or "service_in_process_scan: scan conclusions recorded at build time",
            attestation_level=self.attestation_level,
            user_id=self.user_id,
            namespace=self.namespace,
            local_memory_ids=tuple(self.local_memory_ids),
            round_ids=tuple(self.round_ids),
            sessions=tuple(self.sessions),
            engine_id=self.engine_id,
            scanner_version=self.scanner_version,
            processing_stopped=self.processing_stopped,
            processing_stopped_at=self.processing_stopped_at,
            notes=tuple(self.notes),
        )
