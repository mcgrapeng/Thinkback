"""独立擦除扫描器：``memory/erase_scanner``。

这是 ADR-0024 要求的「核对者不需要信任服务进程」的那一份扫描实现 ——
同一套谓词，服务进程内与独立 CLI 各跑一遍，判定不会漂移。

最要紧的边界：**扫不了 ≠ 没找到**。

- 仓储没有暴露扫描方法 → ``not_scannable``（不是 ``not_found``）；
- 扫描抛异常 → ``not_scannable``（不是「大概干净」）；
- 记忆库 SQLite 表结构漂移 → 标成未扫并在 ``detail`` 里写明；
- 文件不存在 → 未扫（无法核对表结构），不编造 ``not_found``。

这些判错的后果是「档位误升到 physical」—— 对外说了假话。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from thinkback.domain.proof import ScanOutcome
from thinkback.memory.erase_scanner import (
    mem0_session_scope,
    scan_history_sqlite,
    scan_local_index_repository,
)

# ── session_scope 拼法 ─────────────────────────────────────────────


def test_the_session_scope_key_follows_the_mem0_convention() -> None:
    """键按字母序：agent_id → run_id → user_id（不传 run_id）。"""

    assert mem0_session_scope("u-1", "ns") == "agent_id=ns&user_id=u-1"


def test_the_session_scope_key_escapes_the_separators() -> None:
    """``%`` / ``&`` / ``=`` 必须转义 —— 否则一个 user_id 能拼出另一个的键。"""

    scope = mem0_session_scope("a&b=c%d", "ns")

    assert "agent_id=ns" in scope
    assert "user_id=a%26b%3Dc%25d" in scope
    assert scope.count("&") == 1


# ── mem0 history SQLite 扫描 ───────────────────────────────────────


def _make_history_db(path: Path, *, with_tables: bool = True) -> None:
    connection = sqlite3.connect(path)
    try:
        if with_tables:
            connection.execute("CREATE TABLE history (memory_id TEXT, memory TEXT)")
            connection.execute("CREATE TABLE messages (session_scope TEXT, content TEXT)")
    finally:
        connection.close()


def test_an_unconfigured_path_is_not_scannable() -> None:
    result = scan_history_sqlite(
        None,
        user_id="u-1",
        namespace="ns",
        memory_ids=["m-1"],
        message_texts=["secret"],
        purge_all_messages=False,
    )

    assert result["supported"] is False
    assert result["history_scanned"] is False
    assert result["messages_scanned"] is False
    assert result["detail"]


def test_a_missing_file_is_reported_as_not_scanned(tmp_path: Path) -> None:
    """文件不存在 → 未扫（无法核对表结构），不编造「没找到」。"""

    result = scan_history_sqlite(
        str(tmp_path / "absent.db"),
        user_id="u-1",
        namespace="ns",
        memory_ids=["m-1"],
        message_texts=["secret"],
        purge_all_messages=False,
    )

    assert result["supported"] is True
    assert result["history_scanned"] is False
    assert result["messages_scanned"] is False
    assert "does not exist" in result["detail"]


def test_a_changed_schema_is_reported_in_the_detail(tmp_path: Path) -> None:
    """表结构漂移必须可观测 —— 静默当成「干净」就是虚假证明。"""

    db = tmp_path / "history.db"
    _make_history_db(db, with_tables=False)
    result = scan_history_sqlite(
        str(db),
        user_id="u-1",
        namespace="ns",
        memory_ids=["m-1"],
        message_texts=["secret"],
        purge_all_messages=False,
    )

    assert result["history_scanned"] is False
    assert result["messages_scanned"] is False
    assert "schema changed" in result["detail"]


def test_remaining_history_rows_are_counted(tmp_path: Path) -> None:
    db = tmp_path / "history.db"
    _make_history_db(db)
    connection = sqlite3.connect(db)
    try:
        connection.execute("INSERT INTO history VALUES ('m-1', 'secret')")
        connection.execute("INSERT INTO history VALUES ('m-2', 'other')")
        connection.commit()
    finally:
        connection.close()

    result = scan_history_sqlite(
        str(db),
        user_id="u-1",
        namespace="ns",
        memory_ids=["m-1"],
        message_texts=[],
        purge_all_messages=False,
    )

    assert result["history_scanned"] is True
    assert result["history"] == 1


def test_remaining_messages_are_counted_by_scope_and_content(tmp_path: Path) -> None:
    db = tmp_path / "history.db"
    _make_history_db(db)
    scope = mem0_session_scope("u-1", "ns")
    connection = sqlite3.connect(db)
    try:
        connection.execute("INSERT INTO messages VALUES (?, ?)", (scope, "secret"))
        connection.execute("INSERT INTO messages VALUES (?, ?)", (scope, "other"))
        connection.execute("INSERT INTO messages VALUES (?, ?)", ("agent_id=other", "secret"))
        connection.commit()
    finally:
        connection.close()

    result = scan_history_sqlite(
        str(db),
        user_id="u-1",
        namespace="ns",
        memory_ids=[],
        message_texts=["secret"],
        purge_all_messages=False,
    )

    assert result["messages_scanned"] is True
    assert result["messages"] == 1


def test_purge_all_messages_counts_every_row_in_the_scope(tmp_path: Path) -> None:
    """非 ALL 擦除 → 按正文核对；ALL 擦除 → 按作用域整片核对。"""

    db = tmp_path / "history.db"
    _make_history_db(db)
    scope = mem0_session_scope("u-1", "ns")
    connection = sqlite3.connect(db)
    try:
        connection.execute("INSERT INTO messages VALUES (?, ?)", (scope, "secret"))
        connection.execute("INSERT INTO messages VALUES (?, ?)", (scope, "other"))
        connection.commit()
    finally:
        connection.close()

    result = scan_history_sqlite(
        str(db),
        user_id="u-1",
        namespace="ns",
        memory_ids=[],
        message_texts=[],
        purge_all_messages=True,
    )

    assert result["messages_scanned"] is True
    assert result["messages"] == 2


def test_without_target_texts_the_message_face_is_not_scanned(tmp_path: Path) -> None:
    """没有目标正文时无法按正文核对 —— 诚实标成未扫。"""

    db = tmp_path / "history.db"
    _make_history_db(db)

    result = scan_history_sqlite(
        str(db),
        user_id="u-1",
        namespace="ns",
        memory_ids=[],
        message_texts=[],
        purge_all_messages=False,
    )

    assert result["messages_scanned"] is False


# ── 本地索引扫描 ───────────────────────────────────────────────────


class _CleanRepository:
    """所有扫描方法都返回 None —— 一个干净面。"""

    def get_memory_index(self, memory_id: str) -> Any:
        return None

    def get_round(self, round_id: str) -> Any:
        return None

    def get_summary(self, user_id: str, session_id: str, *, namespace: str) -> Any:
        return None


class _IncompleteRepository:
    """不暴露扫描方法 —— 仓储没有这项能力。"""

    pass


def test_a_repository_without_scan_methods_is_not_scannable() -> None:
    record = scan_local_index_repository(
        _IncompleteRepository(),
        user_id="u-1",
        namespace="ns",
        memory_ids=["m-1"],
        round_ids=[],
        session_ids=[],
    )

    assert record.outcome is ScanOutcome.NOT_SCANNABLE
    assert "does not expose" in record.detail


def test_a_clean_local_index_reports_not_found() -> None:
    record = scan_local_index_repository(
        _CleanRepository(),
        user_id="u-1",
        namespace="ns",
        memory_ids=["m-1"],
        round_ids=["r-1"],
        session_ids=["s-1"],
    )

    assert record.outcome is ScanOutcome.NOT_FOUND
    assert record.residual_count == 0
    assert record.checked_at
    assert record.method


def test_a_remaining_memory_row_is_found() -> None:
    class Repository(_CleanRepository):
        def get_memory_index(self, memory_id: str) -> Any:
            return SimpleNamespace(memory_id=memory_id)

    record = scan_local_index_repository(
        Repository(),
        user_id="u-1",
        namespace="ns",
        memory_ids=["m-1"],
        round_ids=[],
        session_ids=[],
    )

    assert record.outcome is ScanOutcome.FOUND
    assert record.residual_count == 1
    assert "m-1" in record.detail


def test_a_remaining_round_is_found() -> None:
    class Repository(_CleanRepository):
        def get_round(self, round_id: str) -> Any:
            return SimpleNamespace(round_id=round_id)

    record = scan_local_index_repository(
        Repository(),
        user_id="u-1",
        namespace="ns",
        memory_ids=[],
        round_ids=["r-1"],
        session_ids=[],
    )

    assert record.outcome is ScanOutcome.FOUND
    assert record.residual_count == 1


def test_a_non_empty_summary_is_found() -> None:
    class Repository(_CleanRepository):
        def get_summary(self, user_id: str, session_id: str, *, namespace: str) -> Any:
            return SimpleNamespace(summary_text="still there", structured_sections=None)

    record = scan_local_index_repository(
        Repository(),
        user_id="u-1",
        namespace="ns",
        memory_ids=[],
        round_ids=[],
        session_ids=["s-1"],
    )

    assert record.outcome is ScanOutcome.FOUND
    assert record.residual_count == 1


def test_an_empty_summary_is_not_a_residual() -> None:
    """空摘要不算残留 —— 摘要行还在但内容已空。"""

    class Repository(_CleanRepository):
        def get_summary(self, user_id: str, session_id: str, *, namespace: str) -> Any:
            return SimpleNamespace(summary_text="", structured_sections=None)

    record = scan_local_index_repository(
        Repository(),
        user_id="u-1",
        namespace="ns",
        memory_ids=[],
        round_ids=[],
        session_ids=["s-1"],
    )

    assert record.outcome is ScanOutcome.NOT_FOUND


def test_a_failing_scan_is_not_scannable() -> None:
    """扫描抛异常 → 未扫，不是「大概干净」。"""

    class Repository(_CleanRepository):
        def get_memory_index(self, memory_id: str) -> Any:
            raise RuntimeError("db unreachable")

    record = scan_local_index_repository(
        Repository(),
        user_id="u-1",
        namespace="ns",
        memory_ids=["m-1"],
        round_ids=[],
        session_ids=[],
    )

    assert record.outcome is ScanOutcome.NOT_SCANNABLE
    assert "scan failed" in record.detail


def test_duplicate_ids_are_scanned_once() -> None:
    """重复 id 不能把残留计数放大。"""

    class Repository(_CleanRepository):
        def get_memory_index(self, memory_id: str) -> Any:
            return SimpleNamespace(memory_id=memory_id)

    record = scan_local_index_repository(
        Repository(),
        user_id="u-1",
        namespace="ns",
        memory_ids=["m-1", "m-1", "m-1"],
        round_ids=[],
        session_ids=[],
    )

    assert record.residual_count == 1


def test_empty_ids_are_skipped() -> None:
    """空 id 不该被当成残留（否则残留面凭空多一条）。"""

    record = scan_local_index_repository(
        _CleanRepository(),
        user_id="u-1",
        namespace="ns",
        memory_ids=["", ""],
        round_ids=[""],
        session_ids=[""],
    )

    assert record.outcome is ScanOutcome.NOT_FOUND
    assert record.residual_count == 0
