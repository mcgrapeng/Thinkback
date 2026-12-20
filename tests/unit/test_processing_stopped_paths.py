"""ADR-0026 停止处理（processing_stopped）的全派生路径与独立核验覆盖。

ADR 缺口写的是「全派生路径与独立核验覆盖仍需补齐」：标记、过滤分支与证明
字段已经存在，但没有任何用例走过 ``stop_processing=True`` 的擦除路径 ——
失败续跑窗口里标记是否落库、L1/L2/L3 是否真的都停、冲突/取代/重建是否
跳过它、独立核验器能否按证明里的声明重算第五档，全都没有证据。

四条线（对应 ADR「验证」一节）：

1. 可扫干净的引擎 + 显式声明 → ``processing_stopped``；引擎扫不了或
   可控面有残留 → 诚实降档（漏判即降档）。
2. 擦除中途失败时标记已落库，召回三通道（L1/L2/L3）都不返回它。
3. 冲突候选、取代清扫、重建已处理集合都不把已停止的记忆当活记忆。
4. 独立核验器按证明里的声明重算档位：干净面 → 第五档；发现可控残留 →
   降回 ``logical``。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest

from thinkback.cli.verify_erase import build_verification_report
from thinkback.domain.engine import EngineCapabilities
from thinkback.domain.proof import ScanOutcome, ScanRecord
from thinkback.memory.backends import FakeMemoryBackend
from thinkback.memory.repositories import InMemoryMemoryRepository
from thinkback.memory.schemas import (
    AppendMemoryRequest,
    DeleteMemoryRequest,
    DeleteScope,
    MessageRole,
    RebuildMemoryRequest,
    RecallMemoryRequest,
    SummaryState,
)
from thinkback.memory.service import MemoryService

USER_ID = "user-1"
SESSION_ID = "session-1"
NAMESPACE = "thinkback"


def _service(
    backend: FakeMemoryBackend | None = None,
) -> tuple[MemoryService, InMemoryMemoryRepository]:
    repository = InMemoryMemoryRepository()
    service = MemoryService(
        repository=repository,
        backend=backend or FakeMemoryBackend(),
        l3_write_mode="sync",
    )
    return service, repository


def _append(
    service: MemoryService,
    round_id: str = "round-1",
    content: str = "我的门禁卡号是 C12345",
) -> None:
    service.append(
        AppendMemoryRequest(
            request_id=f"req-{round_id}",
            user_id=USER_ID,
            session_id=SESSION_ID,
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


def _erase_request(
    memory_id: str,
    *,
    stop_processing: bool = False,
    operation_id: str = "op-erase",
) -> DeleteMemoryRequest:
    return DeleteMemoryRequest(
        request_id=f"req-{operation_id}",
        user_id=USER_ID,
        scope=DeleteScope.MEMORY,
        operation_id=operation_id,
        memory_id=memory_id,
        stop_processing=stop_processing,
    )


class _CleanHistoryBackend(FakeMemoryBackend):
    """声明 HISTORY_PURGE 且独立扫描干净的后端。

    真实 mem0 适配器支持清引擎侧历史并暴露 scan_history；FakeMemoryBackend
    如实声明不支持（所以擦除档位封顶在 logical）。这里只为测第五档：可控面
    全部扫干净后，显式声明停止处理应当能升到 processing_stopped。
    """

    @property
    def engine_capabilities(self) -> EngineCapabilities:
        return super().engine_capabilities | EngineCapabilities.HISTORY_PURGE

    def purge_history(
        self,
        *,
        user_id: str,
        memory_ids: list[str],
        namespace: str,
        message_texts: list[str],
        purge_all_messages: bool,
    ) -> dict[str, int]:
        _ = (user_id, namespace, purge_all_messages)
        return {"history": len(memory_ids), "messages": len(message_texts), "supported": True}

    def scan_history(
        self,
        *,
        user_id: str,
        memory_ids: list[str],
        namespace: str,
        message_texts: list[str],
        purge_all_messages: bool,
    ) -> ScanRecord:
        _ = (user_id, memory_ids, namespace, message_texts, purge_all_messages)
        return ScanRecord(location="engine_history", outcome=ScanOutcome.NOT_FOUND, detail="clean")


class _FailsOnceDeleteBackend(FakeMemoryBackend):
    """第一次 delete_many 抛错：模拟擦除中途失败、等待续跑。"""

    def __init__(self) -> None:
        super().__init__()
        self.fail_next_delete_many = True

    def delete_many(self, memory_ids: list[str]) -> int:
        if self.fail_next_delete_many:
            self.fail_next_delete_many = False
            raise RuntimeError("delete_many failed once")
        return super().delete_many(memory_ids)


# ── 档位：可扫干净才升第五档，扫不了就降档 ────────────────────────────


def test_a_scannable_engine_with_stop_processing_reaches_the_fifth_tier() -> None:
    """可控面全部扫干净 + 显式声明 → processing_stopped（只留备份残留）。"""
    service, repository = _service(_CleanHistoryBackend())
    _append(service)
    memory = repository.active_memories(USER_ID, NAMESPACE)[0]

    response = service.erase(_erase_request(memory.memory_id, stop_processing=True))

    tier = response.erase_tier
    proof = response.erase_proof
    assert tier is not None and proof is not None
    assert tier.tier == "processing_stopped"
    assert tier.verified is True
    assert tier.residual_locations == ["backups"]
    assert proof.tier == "processing_stopped"
    assert proof.residual_locations == ["backups"]
    # 证明带「停止处理」结论与生效时刻（ADR-0026 §2.3）。
    assert proof.processing_stopped is True
    assert proof.processing_stopped_at


def test_without_stop_processing_a_clean_controllable_face_stays_at_backup_expiry() -> None:
    """同一份扫描结论，没声明停止处理就诚实停在 backup_expiry。"""
    service, repository = _service(_CleanHistoryBackend())
    _append(service)
    memory = repository.active_memories(USER_ID, NAMESPACE)[0]

    response = service.erase(_erase_request(memory.memory_id, stop_processing=False))

    tier = response.erase_tier
    proof = response.erase_proof
    assert tier is not None and proof is not None
    assert tier.tier == "backup_expiry"
    assert proof.processing_stopped is False
    assert proof.processing_stopped_at == ""


def test_stop_processing_downgrades_when_the_engine_cannot_be_scanned() -> None:
    """引擎扫不了（缺 HISTORY_PURGE）→ 漏判即降档：档位必须是 logical。"""
    service, repository = _service()
    _append(service)
    memory = repository.active_memories(USER_ID, NAMESPACE)[0]

    response = service.erase(_erase_request(memory.memory_id, stop_processing=True))

    tier = response.erase_tier
    proof = response.erase_proof
    assert tier is not None and proof is not None
    assert tier.tier == "logical"
    assert "engine_history" in tier.residual_locations
    # 声明本身仍如实记录；只是档位不能跟着升。
    assert proof.processing_stopped is True
    assert proof.processing_stopped_at


# ── 失败续跑窗口：标记已落库，召回三通道都停 ───────────────────────────


def test_a_failed_stop_processing_erase_marks_the_memory_and_stops_recall() -> None:
    """擦除中途失败：标记必须先落库，L1/L2/L3 与摘要派生都不得再返回它。"""
    service, repository = _service(_FailsOnceDeleteBackend())
    _append(service)
    memory = repository.active_memories(USER_ID, NAMESPACE)[0]
    request = _erase_request(memory.memory_id, stop_processing=True)

    with pytest.raises(RuntimeError, match="delete_many failed once"):
        service.erase(request)

    # 1) 记忆行还在（擦除没完成），但停止处理标记已落库。
    row = repository.get_memory_index(memory.memory_id)
    assert row is not None
    assert row.metadata["processing_stopped"] is True
    assert row.metadata["processing_stopped_at"]
    assert row.metadata["processing_stopped_reason"] == "erase_stop_processing"

    # 2) 派生路径 1：active_memories 不再包含它（L3 与冲突候选都读这个集合）。
    assert repository.active_memories(USER_ID, NAMESPACE) == []
    # 3) 派生路径 2：来源轮次进排除集（L1 / 摘要 / 重抽取都按排除集过滤）。
    assert (SESSION_ID, "round-1") in repository.excluded_source_refs_for_user(USER_ID, NAMESPACE)
    # 4) 派生路径 3：来源会话的摘要被标脏，L2 不再返回旧摘要。
    summary = repository.get_summary(USER_ID, SESSION_ID, namespace=NAMESPACE)
    assert summary is not None
    assert summary.summary_state is SummaryState.DIRTY

    recalled = service.recall(
        RecallMemoryRequest(user_id=USER_ID, session_id=SESSION_ID, query="门禁卡号")
    )
    assert all("C12345" not in item.content for item in recalled.items)
    assert "l2_dirty_skipped" in recalled.degradation_reasons

    # 续跑：同一个 operation_id 再擦一次能完成，且保留停止处理声明与生效时刻。
    retried = service.erase(request)
    proof = retried.erase_proof
    assert retried.status == "completed"
    assert proof is not None
    assert proof.processing_stopped is True
    assert proof.processing_stopped_at == row.metadata["processing_stopped_at"]


# ── 冲突 / 取代 / 重建派生路径 ────────────────────────────────────────


def _seed_slot_memory(
    repository: InMemoryMemoryRepository,
    backend_id: str,
    *,
    metadata: dict[str, Any] | None = None,
) -> Any:
    return repository.add_memory_index(
        backend_memory_id=backend_id,
        user_id=USER_ID,
        memory_scope_id=NAMESPACE,
        source_refs=[{"session_id": SESSION_ID, "round_id": f"round-{backend_id}"}],
        memory_text="用户喜欢别人叫他老王",
        metadata=metadata,
        memory_type="profile",
    )


def test_a_stopped_memory_is_not_a_conflict_candidate() -> None:
    """冲突裁决读 active_memories：已停止处理的旧事实不得再参与覆盖。"""
    service, repository = _service()
    live = _seed_slot_memory(repository, "backend-live")
    stopped = _seed_slot_memory(
        repository,
        "backend-stopped",
        metadata={"processing_stopped": True, "processing_stopped_at": "2026-01-01T00:00:00+00:00"},
    )

    candidates = service._conflicting_active_memories(
        user_id=USER_ID,
        memory_scope_id=NAMESPACE,
        backend_memory_id="backend-new",
        memory_text="用户喜欢别人叫他老李",
        memory_type="profile",
    )

    ids = {memory.memory_id for memory in candidates}
    assert live.memory_id in ids
    assert stopped.memory_id not in ids


def test_the_slot_supersede_sweep_skips_a_stopped_memory() -> None:
    """被取代槽位的清扫不得把已停止处理的墓碑行改成 DELETED。"""
    service, repository = _service()
    stopped = _seed_slot_memory(
        repository,
        "backend-stopped",
        metadata={"processing_stopped": True, "processing_stopped_at": "2026-01-01T00:00:00+00:00"},
    )
    plain = _seed_slot_memory(repository, "backend-plain")
    repository.mark_memory_superseded(stopped.memory_id)
    repository.mark_memory_superseded(plain.memory_id)

    service._mark_superseded_slot_sources_deleted(
        user_id=USER_ID,
        memory_scope_id=NAMESPACE,
        slot="preferred_nickname",
        deleted_memory_id="backend-new",
    )

    # 对照：普通 SUPERSEDED 行被清扫成 DELETED；已停止的那条保持原状。
    plain_row = repository.get_memory_index(plain.memory_id)
    stopped_row = repository.get_memory_index(stopped.memory_id)
    assert plain_row is not None and plain_row.memory_status.name == "DELETED"
    assert stopped_row is not None and stopped_row.memory_status.name == "SUPERSEDED"


def test_rebuild_does_not_count_a_stopped_memorys_rounds_as_processed() -> None:
    """重建的「已处理来源」集合跳过已停止处理的记忆，避免把它的轮次当已抽取。"""
    service, repository = _service()
    live = _seed_slot_memory(repository, "backend-live")
    stopped = _seed_slot_memory(
        repository,
        "backend-stopped",
        metadata={"processing_stopped": True, "processing_stopped_at": "2026-01-01T00:00:00+00:00"},
    )
    request = RebuildMemoryRequest(request_id="req-rb", user_id=USER_ID, operation_id="op-rb")

    processed = service._processed_l3_source_refs(request, set())

    assert (SESSION_ID, f"round-{live.backend_memory_id}") in processed
    assert (SESSION_ID, f"round-{stopped.backend_memory_id}") not in processed


# ── 独立核验器：按证明里的声明重算档位 ──────────────────────────────────


class _CleanRepository:
    def get_memory_index(self, memory_id: str) -> Any:
        return None

    def get_round(self, round_id: str) -> Any:
        return None

    def get_summary(self, user_id: str, session_id: str, *, namespace: str) -> Any:
        return None


class _ResidualRepository(_CleanRepository):
    def get_memory_index(self, memory_id: str) -> Any:
        return {"memory_id": memory_id} if memory_id == "m-1" else None


def _history_db(path: Path) -> Path:
    connection = sqlite3.connect(path)
    try:
        connection.execute("CREATE TABLE history (memory_id TEXT, memory TEXT)")
        connection.execute("CREATE TABLE messages (session_scope TEXT, content TEXT)")
        connection.commit()
    finally:
        connection.close()
    return path


def _clean_vector_scan(**_kwargs: Any) -> ScanRecord:
    return ScanRecord(location="vector_store", outcome=ScanOutcome.NOT_FOUND, detail="clean")


def _proof(*, processing_stopped: bool) -> dict[str, Any]:
    return {
        "operation_id": "op-1",
        "user_id": "u-1",
        "namespace": "ns",
        "scope": "memory",
        "memory_ids": ["m-1"],
        "local_memory_ids": ["m-1"],
        "round_ids": ["r-1"],
        "sessions": ["s-1"],
        "processing_stopped": processing_stopped,
        "scans": [
            {"location": "local_index", "outcome": "not_found"},
            {"location": "engine_history", "outcome": "not_found"},
            {"location": "vector_store", "outcome": "not_found"},
            {"location": "backups", "outcome": "not_scannable"},
            {"location": "engine_messages_other_sessions", "outcome": "not_found"},
            {"location": "engine_sibling_facts", "outcome": "not_found"},
        ],
    }


def test_independent_verification_recomputes_the_fifth_tier(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """独立扫描可控面全干净 + 证明声明停止处理 → 独立重算也是第五档。"""
    monkeypatch.setattr("thinkback.cli.verify_erase._scan_vector_store", _clean_vector_scan)
    db = _history_db(tmp_path / "history.db")

    report = build_verification_report(
        _proof(processing_stopped=True),
        repository=_CleanRepository(),
        history_db=str(db),
        milvus_url="http://milvus.invalid",
    )

    assert report["proof_scan_mismatches"] == []
    assert report["status"] == "verified"
    assert report["verified"] is True
    assert report["tier_from_independent_scan"] == "processing_stopped"


def test_independent_verification_without_the_declaration_stays_at_backup_expiry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """同一份干净扫描，证明没声明停止处理 → 独立重算只能是 backup_expiry。"""
    monkeypatch.setattr("thinkback.cli.verify_erase._scan_vector_store", _clean_vector_scan)
    db = _history_db(tmp_path / "history.db")

    report = build_verification_report(
        _proof(processing_stopped=False),
        repository=_CleanRepository(),
        history_db=str(db),
        milvus_url="http://milvus.invalid",
    )

    assert report["tier_from_independent_scan"] == "backup_expiry"


def test_independent_verification_downgrades_a_claim_when_residue_is_found() -> None:
    """证明声明停止处理，但独立扫描在可控面找到残留 → 降回 logical。"""
    report = build_verification_report(
        _proof(processing_stopped=True),
        repository=_ResidualRepository(),
        history_db=None,
        milvus_url=None,
    )

    assert report["status"] == "residue_found"
    assert report["verified"] is False
    assert report["tier_from_independent_scan"] == "logical"
