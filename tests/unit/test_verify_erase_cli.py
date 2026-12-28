"""独立擦除核验器：``cli/verify_erase``。

这是 ADR-0024 的落点：核对者拿着证明，**自己**跑一遍扫描，对照散列，
判断「原文是否真的不在那里」—— 不需要信任 Thinkback 服务进程。

所以它的判据是**双向**的：

- 证明说 ``not_found``，独立扫描却找到了残留或扫不了 → 不一致（退出 1）；
- 证明说 ``found``，独立扫描却没找到 → 也不一致（退出 1）；
- 「独立扫描没看」（``not_scannable``）**不能**当成与「服务说干净」一致。

退出码语义（对外承诺，不能混）：

- 0 = 核验通过：结论一致且服务可控面干净；
- 1 = 发现残留或与证明不一致；
- 2 = 无法核验（外部存储不可达 / 证明不可读）—— **不是成功**。
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from thinkback.cli.verify_erase import build_verification_report, main
from thinkback.domain.proof import ScanOutcome, digest_matches, new_salt, salted_digest


class _CleanRepository:
    """所有扫描方法都返回 None —— 干净面。"""

    def get_memory_index(self, memory_id: str) -> Any:
        return None

    def get_round(self, round_id: str) -> Any:
        return None

    def get_summary(self, user_id: str, session_id: str, *, namespace: str) -> Any:
        return None


class _ResidualRepository(_CleanRepository):
    """有一条记忆行还在。"""

    def get_memory_index(self, memory_id: str) -> Any:
        if memory_id == "m-1":
            return {"memory_id": memory_id}
        return None


def _history_db(path: Path, *, rows: int = 0) -> Path:
    connection = sqlite3.connect(path)
    try:
        connection.execute("CREATE TABLE history (memory_id TEXT, memory TEXT)")
        connection.execute("CREATE TABLE messages (session_scope TEXT, content TEXT)")
        for index in range(rows):
            connection.execute("INSERT INTO history VALUES (?, ?)", (f"m-{index}", "secret"))
        connection.commit()
    finally:
        connection.close()
    return path


def _proof(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "operation_id": "op-1",
        "user_id": "u-1",
        "namespace": "ns",
        "scope": "memory",
        "memory_ids": ["m-1"],
        "local_memory_ids": ["m-1"],
        "round_ids": ["r-1"],
        "sessions": ["s-1"],
        "scans": [],
    }
    base.update(overrides)
    return base


# ── 报告生成 ───────────────────────────────────────────────────────


def test_a_clean_local_index_with_no_external_storage_is_unverified() -> None:
    """没有数据库 / history / milvus → 可控面未扫全 → **不能**判 verified。

    「没看」不等于「干净」—— 这是整个工具的核心纪律。
    """

    report = build_verification_report(
        _proof(),
        repository=None,
        history_db=None,
        milvus_url=None,
    )

    assert report["verified"] is False
    assert report["status"] in {"unverified", "residue_found"}
    assert report["attestation_level"] == "independently_verifiable"
    assert report["proof_scan_mismatches"] == []


def test_a_clean_local_index_with_a_clean_history_db_still_needs_the_vector_face() -> None:
    """历史干净但没扫向量库 → 兄弟事实无法确认 → 不是 verified。"""

    db = _history_db(Path("/tmp") / "verify-erase-test-history.db")
    try:
        report = build_verification_report(
            _proof(),
            repository=_CleanRepository(),
            history_db=str(db),
            milvus_url=None,
        )
    finally:
        db.unlink(missing_ok=True)

    outcomes = {scan["location"]: scan["outcome"] for scan in report["scans"]}
    assert outcomes["local_index"] == ScanOutcome.NOT_FOUND.value
    assert outcomes["engine_history"] == ScanOutcome.NOT_FOUND.value
    assert outcomes["vector_store"] == ScanOutcome.NOT_SCANNABLE.value
    assert report["verified"] is False


def test_a_remaining_local_row_is_reported_as_residue() -> None:
    report = build_verification_report(
        _proof(),
        repository=_ResidualRepository(),
        history_db=None,
        milvus_url=None,
    )

    assert report["status"] == "residue_found"
    assert report["verified"] is False
    outcomes = {scan["location"]: scan["outcome"] for scan in report["scans"]}
    assert outcomes["local_index"] == ScanOutcome.FOUND.value


def test_a_remaining_history_row_is_reported_as_residue(tmp_path: Path) -> None:
    db = _history_db(tmp_path / "history.db", rows=2)
    report = build_verification_report(
        _proof(),
        repository=_CleanRepository(),
        history_db=str(db),
        milvus_url=None,
    )

    assert report["status"] == "residue_found"
    outcomes = {scan["location"]: scan["outcome"] for scan in report["scans"]}
    assert outcomes["engine_history"] == ScanOutcome.FOUND.value


# ── 与证明的对照 ───────────────────────────────────────────────────


def test_a_proof_claiming_clean_against_a_found_scan_is_a_mismatch() -> None:
    """证明说 not_found、独立扫描找到残留 → 必须报不一致。"""

    report = build_verification_report(
        _proof(
            scans=[{"location": "local_index", "outcome": "not_found"}],
        ),
        repository=_ResidualRepository(),
        history_db=None,
        milvus_url=None,
    )

    assert report["proof_scan_mismatches"]
    assert any("local_index" in item for item in report["proof_scan_mismatches"])


def test_a_proof_claiming_clean_against_an_unscanned_face_is_a_mismatch() -> None:
    """证明说 not_found、独立扫描却扫不了 → 也是不一致（「没看」≠「干净」）。"""

    report = build_verification_report(
        _proof(
            scans=[{"location": "vector_store", "outcome": "not_found"}],
        ),
        repository=_CleanRepository(),
        history_db=None,
        milvus_url=None,
    )

    assert report["proof_scan_mismatches"]
    assert any("vector_store" in item for item in report["proof_scan_mismatches"])


def test_a_proof_claiming_found_against_a_clean_scan_is_a_mismatch() -> None:
    """反向也要查：证明说有残留、独立扫描没找到 → 证明不可信。"""

    report = build_verification_report(
        _proof(
            scans=[{"location": "local_index", "outcome": "found"}],
        ),
        repository=_CleanRepository(),
        history_db=None,
        milvus_url=None,
    )

    assert report["proof_scan_mismatches"]
    assert any("local_index" in item for item in report["proof_scan_mismatches"])


def test_a_proof_claiming_not_scannable_against_a_found_scan_is_a_mismatch() -> None:
    report = build_verification_report(
        _proof(
            scans=[{"location": "local_index", "outcome": "not_scannable"}],
        ),
        repository=_ResidualRepository(),
        history_db=None,
        milvus_url=None,
    )

    assert report["proof_scan_mismatches"]


def test_a_position_the_proof_does_not_mention_is_not_a_mismatch() -> None:
    """证明没提的位置不算不一致 —— 证明可能只覆盖它扫描过的面。"""

    report = build_verification_report(
        _proof(scans=[{"location": "vector_store", "outcome": "not_found"}]),
        repository=_CleanRepository(),
        history_db=None,
        milvus_url=None,
    )

    # vector_store 是「证明说干净但独立扫描没看」→ 不一致（这条要报）
    # 但 local_index 证明没提 → 不算不一致
    assert all("local_index" not in item for item in report["proof_scan_mismatches"])


# ── 散列核对 ───────────────────────────────────────────────────────


def test_a_matching_content_passes_the_digest_check() -> None:
    content = "the door code is 9876"
    digest = salted_digest(content, new_salt())

    report = build_verification_report(
        _proof(content_digests=[{"location": "local_index", "digest": digest}]),
        repository=_CleanRepository(),
        history_db=None,
        milvus_url=None,
        contents=[content],
    )

    assert report["digest_checks"]
    assert report["digest_checks"][0]["matched"] is True
    assert report["proof_scan_mismatches"] == []


def test_a_non_matching_content_is_a_mismatch() -> None:
    """提供的原文与证明里的散列对不上 → 证明与内容不是一回事。"""

    digest = salted_digest("the door code is 9876", new_salt())

    report = build_verification_report(
        _proof(content_digests=[{"location": "local_index", "digest": digest}]),
        repository=_CleanRepository(),
        history_db=None,
        milvus_url=None,
        contents=["something else entirely"],
    )

    assert report["digest_checks"][0]["matched"] is False
    assert report["proof_scan_mismatches"]


def test_the_digest_helper_is_salted_and_verifiable() -> None:
    """同一内容的两次散列不同（每次随机盐），但都能验证。"""

    first = salted_digest("secret", new_salt())
    second = salted_digest("secret", new_salt())

    assert first != second
    assert digest_matches("secret", first) is True
    assert digest_matches("secret", second) is True
    assert digest_matches("other", first) is False


# ── 按引擎分派历史扫描 ─────────────────────────────────────────────


def _engine_history_scan(report: dict[str, Any]) -> dict[str, Any]:
    for scan in report["scans"]:
        if scan["location"] == "engine_history":
            return scan
    raise AssertionError("报告里没有 engine_history 这一项")


def test_a_mem0_proof_is_scanned_through_the_sqlite_history() -> None:
    """mem0 的引擎侧历史在进程本地 SQLite —— 走 SQLite 扫描器。"""

    db = _history_db(Path("/tmp") / "verify-erase-engine-mem0.db")
    try:
        report = build_verification_report(
            _proof(engine_id="mem0"),
            repository=_CleanRepository(),
            history_db=str(db),
            milvus_url=None,
        )
    finally:
        db.unlink(missing_ok=True)

    assert _engine_history_scan(report)["outcome"] == ScanOutcome.NOT_FOUND.value


def test_a_hindsight_proof_reports_the_engine_history_as_not_scannable() -> None:
    """Hindsight 的引擎侧历史没有 HTTP 读入口 —— 扫不了就说扫不了。

    拿 mem0 的 SQLite 扫描器去查 Hindsight 会得到「表里没有」这种**看起来
    像干净**的假象 —— 那是「根本没看过」，不是「没找到」。
    """

    db = _history_db(Path("/tmp") / "verify-erase-engine-hindsight.db")
    try:
        report = build_verification_report(
            _proof(engine_id="hindsight"),
            repository=_CleanRepository(),
            history_db=str(db),
            milvus_url=None,
        )
    finally:
        db.unlink(missing_ok=True)

    scan = _engine_history_scan(report)
    assert scan["outcome"] == ScanOutcome.NOT_SCANNABLE.value
    assert "hindsight" in scan["detail"]


def test_an_unknown_engine_is_not_scannable_rather_than_clean() -> None:
    """没见过的引擎 → 没有对应扫描器 → 报扫不了，不报干净。"""

    db = _history_db(Path("/tmp") / "verify-erase-engine-unknown.db")
    try:
        report = build_verification_report(
            _proof(engine_id="graphiti"),
            repository=_CleanRepository(),
            history_db=str(db),
            milvus_url=None,
        )
    finally:
        db.unlink(missing_ok=True)

    scan = _engine_history_scan(report)
    assert scan["outcome"] == ScanOutcome.NOT_SCANNABLE.value
    assert "graphiti" in scan["detail"]


# ── CLI 退出码 ─────────────────────────────────────────────────────


def test_an_unreadable_proof_exits_with_code_two(tmp_path: Path) -> None:
    """证明读不了 → 无法核验 → 退出 2（不是成功）。"""

    assert main(["--proof", str(tmp_path / "absent.json")]) == 2


def test_a_malformed_proof_exits_with_code_two(tmp_path: Path) -> None:
    proof_path = tmp_path / "proof.json"
    proof_path.write_text("not json", encoding="utf-8")

    assert main(["--proof", str(proof_path)]) == 2


def test_a_non_object_proof_exits_with_code_two(tmp_path: Path) -> None:
    proof_path = tmp_path / "proof.json"
    proof_path.write_text("[]", encoding="utf-8")

    assert main(["--proof", str(proof_path)]) == 2


def test_an_unverifiable_report_exits_with_code_two(tmp_path: Path, capsys: Any) -> None:
    """可控面没扫全 → 无法核验 → 退出 2（不是 0，也不是 1）。"""

    proof_path = tmp_path / "proof.json"
    proof_path.write_text(json.dumps(_proof()), encoding="utf-8")

    exit_code = main(["--proof", str(proof_path)])

    assert exit_code == 2
    assert "unverified" in capsys.readouterr().out


def test_a_residue_exits_with_code_one(tmp_path: Path) -> None:
    """发现残留 → 退出 1。"""

    proof_path = tmp_path / "proof.json"
    proof_path.write_text(
        json.dumps(_proof(scans=[{"location": "local_index", "outcome": "not_found"}])),
        encoding="utf-8",
    )

    exit_code = main(["--proof", str(proof_path)])

    assert exit_code == 1
