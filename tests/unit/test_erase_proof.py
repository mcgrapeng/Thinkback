"""擦除证明（ADR-0020）。

证明的价值在两个可验证的性质上：

1. **第三方能独立复算散列** —— 只凭「证明 + 原文」就能确认「删的是那段
   内容」，不需要信任 Thinkback，也不依赖 Thinkback 的代码。
2. **「扫不了」必须说出来** —— 把「没找到」与「没看」混成一个状态，
   证明就失去了意义（核对者无法判断这份证明的强度）。

第三条：证明**不含原文**。算散列用带盐 HMAC（低熵内容如「是的」用裸
sha256 会被字典攻击反推）。
"""

from __future__ import annotations

import hmac
import json
from hashlib import sha256
from typing import Any

import pytest

from thinkback.domain.proof import (
    ContentDigest,
    EraseProof,
    ProofBuilder,
    ScanOutcome,
    new_salt,
    salted_digest,
)


def test_a_third_party_can_recompute_the_digest_without_thinkback() -> None:
    """核对者只凭「证明 + 原文」就能验证，且不需要 Thinkback 的代码。

    这里刻意只用标准库（hmac + hashlib）重算 —— 如果核对必须 import
    Thinkback 的模块，那「独立核验」就是假的。
    """
    original = "我的门禁卡号是 C12345"
    salt = new_salt()
    digest = salted_digest(original, salt)

    salt_hex, expected = digest.split(":")
    recomputed = hmac.new(bytes.fromhex(salt_hex), original.encode("utf-8"), sha256).hexdigest()

    assert recomputed == expected


def test_a_different_content_does_not_match_the_digest() -> None:
    """原文不对就散列不对 —— 这是证明有意义的前提。"""
    salt = new_salt()
    digest = salted_digest("原文 A", salt)
    _, expected = digest.split(":")

    other = hmac.new(salt, "原文 B".encode(), sha256).hexdigest()
    assert other != expected


def test_the_salt_is_per_proof_so_low_entropy_content_is_not_reversible() -> None:
    """每次证明用不同的盐 —— 固定盐会让低熵内容可被字典攻击。

    记忆正文常是「是的」「不知道」「在杭州」这种低熵内容。裸 sha256 的
    散列能被字典表反推；带盐的不能（除非攻击者同时拿到盐与散列）。
    """
    salt_a, salt_b = new_salt(), new_salt()
    assert salt_a != salt_b

    text = "在杭州"
    assert salted_digest(text, salt_a) != salted_digest(text, salt_b)


def test_the_proof_contains_no_plaintext() -> None:
    """证明里不能出现原文 —— 证明不是新的泄漏面。"""
    builder = ProofBuilder(operation_id="op-1", operator="user-1", scope="memory")
    builder.record_content("我的门禁卡号是 C12345", location="l1_round")
    proof = builder.build(affected_memories=1)

    serialized = json.dumps(proof.to_dict(), ensure_ascii=False)
    assert "C12345" not in serialized
    assert "我的门禁卡号" not in serialized


def test_scans_distinguish_not_found_from_not_scannable() -> None:
    """三态扫描：未找到 / 找到 / 扫不了。

    「没找到」与「没看」混成一个状态，核对者就无法判断这份证明的强度。
    """
    builder = ProofBuilder(operation_id="op-1", operator="user-1", scope="memory")
    builder.record_scan("vector_store", ScanOutcome.NOT_FOUND)
    builder.record_scan("backups", ScanOutcome.NOT_SCANNABLE, detail="不在服务控制范围内")
    builder.record_scan("engine_history", ScanOutcome.FOUND, residual_count=3)

    proof = builder.build(affected_memories=1)
    outcomes = {scan.location: scan.outcome for scan in proof.scans}

    assert outcomes["vector_store"] is ScanOutcome.NOT_FOUND
    assert outcomes["backups"] is ScanOutcome.NOT_SCANNABLE
    assert outcomes["engine_history"] is ScanOutcome.FOUND


def test_the_found_outcome_carries_the_residual_count() -> None:
    """找到残留时必须报出条数 —— 「找到了」不带数量等于没说。"""
    builder = ProofBuilder(operation_id="op-1", operator="user-1", scope="memory")
    builder.record_scan("engine_history", ScanOutcome.FOUND, residual_count=3)

    proof = builder.build(affected_memories=1)
    found = next(scan for scan in proof.scans if scan.location == "engine_history")

    assert found.residual_count == 3


def test_residual_locations_are_kept_separate_from_scans() -> None:
    """「扫过的位置」与「有残留的位置」是两件事。

    备份永远被扫（结论是扫不了），但**只有在可能留有原文时**才进残留
    清单。两栏混在一起会让「扫过但干净」看起来像「有残留」。
    """
    builder = ProofBuilder(operation_id="op-1", operator="user-1", scope="memory")
    builder.record_scan("vector_store", ScanOutcome.NOT_FOUND)
    builder.record_scan("backups", ScanOutcome.NOT_SCANNABLE)
    builder.residual_locations = ("backups",)

    proof = builder.build(affected_memories=1)

    assert [scan.location for scan in proof.scans] == ["vector_store", "backups"]
    assert proof.residual_locations == ("backups",)


def test_the_proof_round_trips_through_its_dict_form() -> None:
    """证明要能落库并原样取出 —— 存进任务结果的就是这个形态。"""
    builder = ProofBuilder(operation_id="op-1", operator="user-1", scope="all")
    builder.record_content("一条记忆", location="l1_round")
    builder.record_memory_ids(["m1", "m2"])
    builder.record_scan("vector_store", ScanOutcome.NOT_FOUND)
    builder.tier = "backup_expiry"
    builder.residual_locations = ("backups",)

    proof = builder.build(affected_memories=2)
    payload = proof.to_dict()
    restored = EraseProof(
        operation_id=payload["operation_id"],
        operator=payload["operator"],
        scope=payload["scope"],
        generated_at=payload["generated_at"],
        affected_memories=payload["affected_memories"],
        memory_ids=tuple(payload["memory_ids"]),
        content_digests=tuple(
            ContentDigest(location=d["location"], digest=d["digest"])
            for d in payload["content_digests"]
        ),
        scans=tuple(payload["scans"]),
        residual_locations=tuple(payload["residual_locations"]),
        tier=payload["tier"],
        version=payload["version"],
        engine_rows_purged=payload["engine_rows_purged"],
        verified_at=payload["verified_at"],
        verified_method=payload["verified_method"],
        attestation_level=payload["attestation_level"],
        user_id=payload["user_id"],
        namespace=payload["namespace"],
        local_memory_ids=tuple(payload["local_memory_ids"]),
        round_ids=tuple(payload["round_ids"]),
        sessions=tuple(payload["sessions"]),
        scanner_version=payload["scanner_version"],
        notes=tuple(payload["notes"]),
    )

    assert restored.to_dict() == payload


def test_duplicate_content_is_recorded_once() -> None:
    """散列是内容指纹，不是次数 —— 同一段原文出现两次只记一条。"""
    builder = ProofBuilder(operation_id="op-1", operator="user-1", scope="memory")
    builder.record_content("重复的原文", location="l1_round")
    builder.record_content("重复的原文", location="l1_round")

    proof = builder.build(affected_memories=1)
    assert len(proof.content_digests) == 1


def test_empty_content_is_not_recorded() -> None:
    """空内容没有可证明的对象，不记散列。"""
    builder = ProofBuilder(operation_id="op-1", operator="user-1", scope="memory")
    builder.record_content("", location="l1_round")

    proof = builder.build(affected_memories=0)
    assert proof.content_digests == ()


def test_the_proof_version_is_carried_so_old_proofs_are_not_misread() -> None:
    """证明格式会变；版本号让旧证明能被识别出来。"""
    builder = ProofBuilder(operation_id="op-1", operator="user-1", scope="memory")
    proof = builder.build(affected_memories=0)

    assert proof.version == "1"
    assert proof.to_dict()["version"] == "1"


@pytest.mark.parametrize("salt", [b"", b"\x00" * 16])
def test_the_digest_is_stable_for_a_given_salt(salt: bytes) -> None:
    """同一盐 + 同一原文 → 同一散列（核对者要能重算出同一个值）。"""
    text = "稳定的内容"
    assert salted_digest(text, salt) == salted_digest(text, salt)


# ── 端到端：擦除 → 证明产出 ───────────────────────────────────────────


def _service() -> tuple[Any, Any]:
    from thinkback.memory.backends import FakeMemoryBackend
    from thinkback.memory.repositories import InMemoryMemoryRepository
    from thinkback.memory.service import MemoryService

    repository = InMemoryMemoryRepository()
    service = MemoryService(
        repository=repository, backend=FakeMemoryBackend(), l3_write_mode="sync"
    )
    return service, repository


def _append(service: Any, round_id: str, content: str) -> None:
    from thinkback.domain.enums import MessageRole
    from thinkback.memory.schemas import AppendMemoryRequest

    service.append(
        AppendMemoryRequest(
            request_id=f"req-{round_id}",
            user_id="user-1",
            session_id="session-1",
            round_id=round_id,
            messages=[
                {
                    "message_id": f"{round_id}-u",
                    "role": MessageRole.USER,
                    "content": content,
                    "timestamp": "2026-05-04T10:00:00Z",
                }
            ],
            source_timestamp="2026-05-04T10:00:03Z",
        )
    )


def test_erasing_produces_a_proof_a_third_party_can_verify() -> None:
    """端到端：擦除后拿到证明，第三方能自己复算散列。

    这是 ADR-0020 的核心验收：**核对者不需要信任 Thinkback**。这里只用
    标准库重算，证明本身不含原文。
    """
    from thinkback.memory.schemas import DeleteMemoryRequest, DeleteScope

    service, repository = _service()
    original = "我的门禁卡号是 C12345"
    _append(service, "round-1", original)
    memory = repository.active_memories("user-1", "thinkback")[0]

    response = service.erase(
        DeleteMemoryRequest(
            request_id="req-erase",
            user_id="user-1",
            scope=DeleteScope.MEMORY,
            operation_id="op-erase",
            memory_id=memory.memory_id,
        )
    )

    proof = response.erase_proof
    assert proof is not None, "擦除必须产出证明"

    # 第三方视角：只有证明 + 原文，用标准库重算。
    digest = proof.content_digests[0]["digest"]
    salt_hex, expected = digest.split(":")
    recomputed = hmac.new(bytes.fromhex(salt_hex), original.encode(), sha256).hexdigest()
    assert recomputed == expected

    # 证明里不能有原文。
    assert original not in json.dumps(proof.model_dump(), ensure_ascii=False)


def test_the_proof_records_the_engine_that_produced_it() -> None:
    """独立核验器据此选扫描实现 —— 引擎对不上就报「扫不了」。

    没有这一栏，核验器只能默认按 mem0 扫；拿 mem0 的扫描器去查另一个
    引擎的库会得到「表里没有」这种**看起来像干净**的假象。
    """
    from thinkback.memory.schemas import DeleteMemoryRequest, DeleteScope

    service, repository = _service()
    _append(service, "round-1", "一条记忆")
    memory = repository.active_memories("user-1", "thinkback")[0]

    response = service.erase(
        DeleteMemoryRequest(
            request_id="req-erase",
            user_id="user-1",
            scope=DeleteScope.MEMORY,
            operation_id="op-erase",
            memory_id=memory.memory_id,
        )
    )

    proof = response.erase_proof
    assert proof is not None
    assert proof.engine_id == "mem0"
    # 对外的 JSON 形态也带上 —— 独立核验器读的是落盘的 JSON。
    assert proof.model_dump()["engine_id"] == "mem0"


def test_the_proof_declares_the_scanned_locations() -> None:
    """证明要覆盖每一个「原文可能在的地方」。

    少扫一个位置 = 证明在那个位置上是空白，核对者会误以为那里是干净的。
    """
    from thinkback.memory.schemas import DeleteMemoryRequest, DeleteScope

    service, repository = _service()
    _append(service, "round-1", "一条记忆")
    memory = repository.active_memories("user-1", "thinkback")[0]

    response = service.erase(
        DeleteMemoryRequest(
            request_id="req-erase",
            user_id="user-1",
            scope=DeleteScope.MEMORY,
            operation_id="op-erase",
            memory_id=memory.memory_id,
        )
    )

    proof = response.erase_proof
    assert proof is not None
    locations = {scan["location"] for scan in proof.model_dump()["scans"]}

    assert "vector_store" in locations
    assert "engine_history" in locations
    assert "local_index" in locations
    assert "backups" in locations


def test_the_proof_and_the_tier_agree_on_the_residual_locations() -> None:
    """档位说「还有残留」的位置，证明里必须扫过那个位置。

    两处不一致会自相矛盾：档位说备份里可能有残留，证明里却没有备份这一项
    —— 核对者会以为备份是干净的。
    """
    from thinkback.memory.schemas import DeleteMemoryRequest, DeleteScope

    service, repository = _service()
    _append(service, "round-1", "一条记忆")
    memory = repository.active_memories("user-1", "thinkback")[0]

    response = service.erase(
        DeleteMemoryRequest(
            request_id="req-erase",
            user_id="user-1",
            scope=DeleteScope.MEMORY,
            operation_id="op-erase",
            memory_id=memory.memory_id,
        )
    )

    tier = response.erase_tier
    proof = response.erase_proof
    assert tier is not None and proof is not None
    scanned = {scan["location"] for scan in proof.model_dump()["scans"]}

    for location in tier.residual_locations:
        assert location in scanned, f"残留位置 {location} 没被扫过"


def test_replaying_the_same_erase_still_returns_the_proof() -> None:
    """幂等重放（同 operation_id 第二次调用）必须带回第一次的证明与档位。

    重放拿到「已完成」却拿不到证明，等于告诉调用方「删干净了，但你没法
    核验」——这正是 ADR-0020 复核发现的 B-1。
    """
    from thinkback.memory.schemas import DeleteMemoryRequest, DeleteScope

    service, repository = _service()
    _append(service, "round-1", "一条记忆")
    memory = repository.active_memories("user-1", "thinkback")[0]
    request = DeleteMemoryRequest(
        request_id="req-erase",
        user_id="user-1",
        scope=DeleteScope.MEMORY,
        operation_id="op-erase",
        memory_id=memory.memory_id,
    )

    first = service.erase(request)
    assert first.erase_proof is not None
    assert first.erase_tier is not None

    second = service.erase(request)

    assert second.status == "completed"
    assert second.erase_proof is not None, "幂等重放丢了证明"
    assert second.erase_tier is not None, "幂等重放丢了档位"
    assert second.erase_proof.content_digests == first.erase_proof.content_digests


def test_the_digest_covers_the_engine_side_fact_not_the_raw_dialogue() -> None:
    """散列必须算**引擎侧存的那份事实**，第三方才核验得了。

    向量库里存的是抽取后的事实（「用户负责 28nm 工艺」），不是原始对话
    （「我负责 28nm 逻辑工艺的整合」）。第三方手里拿到的、要在向量库里比对
    的，是前者。散列若算原文，核验时对不上（ADR-0020 复核 B-3）。
    """
    from thinkback.memory.schemas import DeleteMemoryRequest, DeleteScope

    service, repository = _service()
    _append(service, "round-1", "我负责 28nm 逻辑工艺的整合，主要做前道 CMP 段的优化")
    memory = repository.active_memories("user-1", "thinkback")[0]
    fact_text = memory.memory_text

    response = service.erase(
        DeleteMemoryRequest(
            request_id="req-erase",
            user_id="user-1",
            scope=DeleteScope.MEMORY,
            operation_id="op-erase",
            memory_id=memory.memory_id,
        )
    )

    proof = response.erase_proof
    assert proof is not None

    digests = [d["digest"] for d in proof.content_digests]
    # 引擎侧那份事实的散列必须在里面。
    assert any(
        hmac.new(bytes.fromhex(d.split(":")[0]), fact_text.encode(), sha256).hexdigest()
        == d.split(":")[1]
        for d in digests
    ), f"证明里没有引擎侧事实正文的散列（事实正文：{fact_text[:40]!r}）"

    # 散列按位置分列：向量库那份与 L1 原文那份是**不同的内容、不同的散列**。
    locations = {d["location"] for d in proof.content_digests}
    assert "vector_store" in locations, "证明里没有向量库位置的散列"
    assert "l1_round" in locations, "证明里没有 L1 轮次位置的散列"

    # 第三方拿向量库里被删掉的内容（即事实正文）能验通 —— 这是 B-3 的正解。
    vector_digests = [d["digest"] for d in proof.content_digests if d["location"] == "vector_store"]
    assert any(
        hmac.new(bytes.fromhex(d.split(":")[0]), fact_text.encode(), sha256).hexdigest()
        == d.split(":")[1]
        for d in vector_digests
    ), "向量库位置的散列对不上事实正文 —— 第三方核验会失败"
