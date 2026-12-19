"""可独立运行的真实擦除扫描实现（ADR-0020 / 0024）。

服务进程内扫描与独立 CLI 扫描器共用这一份实现：同一套 SQL / 仓储谓词，
不同进程运行。这样两边判定不会漂移，核对者也不必信任服务进程。

每个扫描函数只读取存储、不改状态；扫不了（表结构漂移 / 连接失败 /
仓储没有能力）一律返回 ``not_scannable``，绝不把「没看」说成「没找到」。
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from thinkback.domain.proof import ScanOutcome, ScanRecord

#: SQLite 单条 IN 查询的占位符分块上限。
SQLITE_MAX_VARIABLES = 500


def mem0_session_scope(user_id: str, namespace: str) -> str:
    """复刻 mem0 的 session_scope 拼法（与 mem0 2.2.1 对齐）。

    键按字母序：agent_id → run_id → user_id（不传 run_id）。与
    ``Mem0LibraryMemoryBackend._mem0_session_scope`` 同一口径，独立扫描器
    不依赖服务进程也能算出同一个 scope 键。
    """
    values = {"agent_id": namespace, "user_id": user_id}

    def escape(value: str) -> str:
        return value.replace("%", "%25").replace("&", "%26").replace("=", "%3D")

    parts = [
        f"{key}={escape(str(values[key]))}"
        for key in ("agent_id", "run_id", "user_id")
        if values.get(key)
    ]
    return "&".join(parts)


def scan_history_sqlite(
    history_db_path: str | None,
    *,
    user_id: str,
    namespace: str,
    memory_ids: list[str],
    message_texts: list[str],
    purge_all_messages: bool,
) -> dict[str, Any]:
    """真实查询 mem0 SQLite 的 ``history`` / ``messages`` 表残留。

    返回计数与是否真的扫过；调用方据此组装 ``ScanRecord``。数据库文件不
    存在或表不存在时不编造 ``not_found``：表结构漂移必须可观测。
    """
    result: dict[str, Any] = {
        "supported": False,
        "history_scanned": False,
        "messages_scanned": False,
        "history": 0,
        "messages": 0,
        "detail": "",
    }
    if not isinstance(history_db_path, str) or not history_db_path:
        result["detail"] = "memory history sqlite path is not configured"
        return result
    if not Path(history_db_path).is_file():
        # 文件不存在：没有历史/消息行落盘，但也无法核对表结构。
        # 返回未扫让上层决定（当前 mem0 purge 会创建文件，所以正常路径
        # 不会走到这里）。
        result["supported"] = True
        result["detail"] = "memory history sqlite file does not exist"
        return result
    try:
        connection = sqlite3.connect(history_db_path, timeout=10.0)
    except sqlite3.Error as exc:
        result["supported"] = True
        result["detail"] = f"cannot open history sqlite: {exc}"
        return result
    try:
        result["supported"] = True
        tables = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        if memory_ids:
            if "history" not in tables:
                result["detail"] = "history table is missing; schema changed"
            else:
                remaining_history = 0
                for start in range(0, len(memory_ids), SQLITE_MAX_VARIABLES):
                    chunk = memory_ids[start : start + SQLITE_MAX_VARIABLES]
                    placeholders = ",".join("?" for _ in chunk)
                    cursor = connection.execute(
                        f"SELECT COUNT(*) FROM history WHERE memory_id IN ({placeholders})",
                        chunk,
                    )
                    remaining_history += int(cursor.fetchone()[0])
                result["history"] = remaining_history
                result["history_scanned"] = True
        else:
            result["history_scanned"] = True

        scope_key = mem0_session_scope(user_id, namespace)
        if "messages" not in tables:
            result["detail"] = "messages table is missing; schema changed"
        else:
            remaining_messages = 0
            if purge_all_messages:
                cursor = connection.execute(
                    "SELECT COUNT(*) FROM messages WHERE session_scope = ?",
                    (scope_key,),
                )
                remaining_messages = int(cursor.fetchone()[0])
                result["messages_scanned"] = True
            elif message_texts:
                for start in range(0, len(message_texts), SQLITE_MAX_VARIABLES):
                    chunk = message_texts[start : start + SQLITE_MAX_VARIABLES]
                    placeholders = ",".join("?" for _ in chunk)
                    cursor = connection.execute(
                        "SELECT COUNT(*) FROM messages WHERE session_scope = ? "
                        f"AND content IN ({placeholders})",
                        (scope_key, *chunk),
                    )
                    remaining_messages += int(cursor.fetchone()[0])
                result["messages_scanned"] = True
            else:
                # 没有目标正文时无法按正文核对（非 ALL 擦除）；诚实标成未扫。
                result["messages_scanned"] = False
            result["messages"] = remaining_messages
    except sqlite3.Error as exc:
        result["detail"] = f"history scan failed: {exc}"
    finally:
        connection.close()
    return result


def _scan(
    *,
    location: str,
    outcome: ScanOutcome,
    residual_count: int = 0,
    detail: str = "",
    method: str = "",
) -> ScanRecord:
    """统一扫描记录：带复核时刻与可复算的方法描述（ADR-0020 / 0024）。"""
    return ScanRecord(
        location=location,
        outcome=outcome,
        residual_count=residual_count,
        detail=detail,
        checked_at=datetime.now(UTC).isoformat(),
        method=method or "repository query",
    )


def scan_local_index_repository(
    repository: Any,
    *,
    user_id: str,
    namespace: str,
    memory_ids: list[str],
    round_ids: list[str],
    session_ids: list[str],
) -> ScanRecord:
    """真实检查本地索引 / L1 轮次 / L2 摘要里是否还有目标残留。

    ``local_index`` 不能再是硬编码 ``not_found``（ADR-0024 §3）：未删除的
    记忆行、未删的轮次或未清空的摘要都会让结论变成 ``found``。
    """

    required = ("get_memory_index", "get_round", "get_summary")
    if not all(callable(getattr(repository, name, None)) for name in required):
        return _scan(
            location="local_index",
            outcome=ScanOutcome.NOT_SCANNABLE,
            detail="repository does not expose local index scan methods",
            method="repository.get_memory_index/get_round/get_summary",
        )
    residual = 0
    detail_parts: list[str] = []
    try:
        for memory_id in dict.fromkeys(memory_ids):
            if not memory_id:
                continue
            if repository.get_memory_index(memory_id) is not None:
                residual += 1
                detail_parts.append(f"memory row remains: {memory_id}")
        for round_id in dict.fromkeys(round_ids):
            if not round_id:
                continue
            if repository.get_round(round_id) is not None:
                residual += 1
                detail_parts.append(f"round remains: {round_id}")
        for session_id in dict.fromkeys(session_ids):
            if not session_id:
                continue
            summary = repository.get_summary(user_id, session_id, namespace=namespace)
            if summary is None:
                continue
            if getattr(summary, "summary_text", "") or getattr(
                summary, "structured_sections", None
            ):
                residual += 1
                detail_parts.append(f"summary remains: {session_id}")
    except Exception as exc:  # noqa: BLE001 - 扫描失败按未扫处理
        return _scan(
            location="local_index",
            outcome=ScanOutcome.NOT_SCANNABLE,
            detail=f"local index scan failed: {exc}",
            method="repository.get_memory_index/get_round/get_summary",
        )
    if residual:
        return _scan(
            location="local_index",
            outcome=ScanOutcome.FOUND,
            residual_count=residual,
            detail="; ".join(detail_parts[:5]),
            method=(
                f"repository.get_memory_index/get_round/get_summary "
                f"user={user_id} namespace={namespace}"
            ),
        )
    return _scan(
        location="local_index",
        outcome=ScanOutcome.NOT_FOUND,
        detail=(
            f"checked memories={len(memory_ids)}, rounds={len(round_ids)}, "
            f"sessions={len(session_ids)}"
        ),
        method=(
            f"repository.get_memory_index/get_round/get_summary "
            f"user={user_id} namespace={namespace}"
        ),
    )
