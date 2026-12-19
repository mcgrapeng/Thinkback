"""真实栈门禁的残留检查必须按**作用域**查，不能只按本次 marker 查。

为什么这是一条契约：残留检查原本按本次运行新生成的随机 marker（``GATE<uuid>``）
查。那只能证明「本次跑完自己那份是干净的」—— 而真实栈门禁反复在同一个
``history.db`` / Milvus / PG 上跑，早先某次运行留下的原文会一直躺在那儿，
marker 对不上，门禁照样绿。

实际踩到过：2026-11-04 的一次门禁运行在 ``.mem0/history.db`` 里留下了 8 行
明文（``history`` 5 行 + ``messages`` 3 行），到 2026-12-20 才被一次全存储
扫描发现 —— 中间 7 周里门禁每次都绿。

这些断言跑在**函数实现**上（用 AST 从源码里取出函数体执行），而不是 import
整个 ``gate_real.py`` —— 那个模块在 import 时就会 ``_prepare_environment()``，
会读凭据、清代理环境变量，不适合在单元测试里触发。
"""

from __future__ import annotations

import ast
import contextlib
import sqlite3
from pathlib import Path
from typing import Any

GATE_SCRIPT = Path(__file__).resolve().parents[1] / "script" / "gate_real.py"


def _load_from_source(*names: str) -> dict[str, Any]:
    """从 gate_real.py 的源码里取出指定的顶层定义并执行。

    不 import 整个模块：它在模块级就调了 ``_prepare_environment()``（读凭据、
    清代理环境变量），单元测试不该触发那些副作用。
    """
    source = GATE_SCRIPT.read_text(encoding="utf-8")
    tree = ast.parse(source)
    namespace: dict[str, Any] = {"Path": Path, "sqlite3": sqlite3}

    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            try:
                namespace[node.targets[0].id] = ast.literal_eval(node.value)
            except (ValueError, SyntaxError):
                # 表达式形式（如字符串拼接）—— 在已解析的命名空间里求值。
                with contextlib.suppress(Exception):
                    namespace[node.targets[0].id] = eval(
                        compile(ast.Expression(node.value), "<const>", "eval"), namespace
                    )

    wanted = [
        node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in names
    ]
    missing = set(names) - {node.name for node in wanted}
    assert not missing, f"gate_real.py 里找不到 {missing}"
    exec(  # noqa: S102 - 执行本仓自己的源码，不是外部输入
        compile(ast.Module(body=list(wanted), type_ignores=[]), str(GATE_SCRIPT), "exec"),
        namespace,
    )
    return namespace


def _make_db(
    path: Path, history_rows: list[tuple[str, str]], message_rows: list[tuple[str, str]]
) -> None:
    """造一个最小 mem0 history.db。

    ``history`` 行是 ``(old_memory, new_memory)``；``messages`` 行是
    ``(session_scope, content)``。
    """
    connection = sqlite3.connect(path, timeout=10.0)
    connection.executescript(
        """
        CREATE TABLE history (
            id TEXT PRIMARY KEY,
            memory_id TEXT,
            old_memory TEXT,
            new_memory TEXT,
            event TEXT,
            created_at TEXT,
            updated_at TEXT,
            is_deleted INTEGER DEFAULT 0,
            actor_id TEXT,
            role TEXT
        );
        CREATE TABLE messages (
            id TEXT PRIMARY KEY,
            session_scope TEXT,
            role TEXT,
            content TEXT,
            name TEXT,
            created_at TEXT
        );
        """
    )
    for index, (old, new) in enumerate(history_rows):
        connection.execute(
            "INSERT INTO history (id, memory_id, old_memory, new_memory, event) VALUES (?,?,?,?,?)",
            (f"h{index}", f"m{index}", old, new, "ADD"),
        )
    for index, (scope, content) in enumerate(message_rows):
        connection.execute(
            "INSERT INTO messages (id, session_scope, role, content) VALUES (?,?,?,?)",
            (f"g{index}", scope, "user", content),
        )
    connection.commit()
    connection.close()


def test_residue_catches_a_historical_marker_from_an_earlier_run(tmp_path: Path) -> None:
    """历史遗留的 marker（本次运行没生成过的那个）也必须被抓出来。"""
    namespace = _load_from_source("history_residue")
    db = tmp_path / "history.db"
    _make_db(
        db,
        history_rows=[
            ("GATE2254c447项目的良率敏感点是气浮平台。", "GATE2254c447的工艺节点是 28nm。")
        ],
        message_rows=[],
    )

    history_hits, message_hits = namespace["history_residue"](str(db))

    assert history_hits == 1, "历史 marker 的 history 残留没被抓出来"
    assert message_hits == 0


def test_residue_catches_a_stale_session_scope(tmp_path: Path) -> None:
    """老作用域（``user_id=gate-*``）里的原文，即使正文与任何 marker 都无关。"""
    namespace = _load_from_source("history_residue")
    db = tmp_path / "history.db"
    _make_db(
        db,
        history_rows=[],
        message_rows=[
            (
                "agent_id=thinkback&user_id=gate-98a59dbac2",
                "我平时用 Neovim 写 Python，报表口径按下季度。",
            )
        ],
    )

    history_hits, message_hits = namespace["history_residue"](str(db))

    assert message_hits == 1, "老作用域里的 messages 残留没被抓出来"
    assert history_hits == 0


def test_residue_ignores_unrelated_rows(tmp_path: Path) -> None:
    """不是门禁的数据不能被误判成残留 —— 否则门禁会一直红。"""
    namespace = _load_from_source("history_residue")
    db = tmp_path / "history.db"
    _make_db(
        db,
        history_rows=[("用户喜欢用 Neovim 写 Python。", "用户偏好 Neovim。")],
        message_rows=[
            ("agent_id=semiconductor&user_id=semi-case_x", "晶圆良率是 28nm 工艺节点的指标。"),
        ],
    )

    history_hits, message_hits = namespace["history_residue"](str(db))

    assert (history_hits, message_hits) == (0, 0)


def test_residue_does_not_match_a_marker_shaped_like_gate_but_not_hex(tmp_path: Path) -> None:
    """``GATE`` 后面不是 8 位十六进制的，不算门禁 marker。

    否则一个正常的业务数据里恰好有 ``GATE`` 字样（比如 ``GATEWAY``）就会
    被算成残留，门禁从此一直红。
    """
    namespace = _load_from_source("history_residue")
    db = tmp_path / "history.db"
    _make_db(
        db,
        history_rows=[("GATEWAY 网关的转发规则是 GATEWAY-AUTH。", "GATEWAY 网关的转发规则改了。")],
        message_rows=[],
    )

    history_hits, message_hits = namespace["history_residue"](str(db))

    assert (history_hits, message_hits) == (0, 0)


def test_the_scope_prefix_is_used_for_milvus_and_index_residue() -> None:
    """**残留**检查必须按作用域前缀查。

    注意只盯残留检查，不动一致性检查：``_milvus_row_ids`` 查的是「本次运行
    在引擎里的事实清单」，它要与「本次运行的本地索引行」比对 —— 那里必须
    精确匹配本次的 user_id，否则会把历史运行的事实也算进来，一致性检查就
    变成了另一个东西。

    残留检查（``_milvus_rows`` / ``history_residue`` / ``_index_residue``）
    则相反：它要回答「还有没有门禁的东西没清干净」，作用域前缀才对。
    """
    source = GATE_SCRIPT.read_text(encoding="utf-8")
    tree = ast.parse(source)

    residue_fn = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "_milvus_rows"
    )
    filters: list[str] = []
    for node in ast.walk(residue_fn):
        if not isinstance(node, ast.Call):
            continue
        if not (isinstance(node.func, ast.Attribute) and node.func.attr == "query"):
            continue
        for keyword in node.keywords:
            if keyword.arg == "filter":
                filters.append(ast.unparse(keyword.value))

    assert filters, "_milvus_rows 里没找到查询过滤条件"
    for filter_expr in filters:
        assert "GATE_SCOPE_PREFIX" in filter_expr or 'like "gate-%"' in filter_expr, (
            f"Milvus 残留检查还在精确匹配 user_id：{filter_expr!r} —— "
            "只覆盖本次运行，历史遗留查不到"
        )

    # 本地索引：必须用 like 前缀，不能是等值匹配。
    index_fn = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "_index_residue"
    )
    index_source = ast.unparse(index_fn)
    assert "like" in index_source and "GATE_SCOPE_PREFIX" in index_source, (
        "本地索引残留检查没有按作用域前缀查 —— 只覆盖本次运行"
    )
    assert "MemoryRecord.user_id ==" not in index_source, "本地索引残留检查还在精确匹配 user_id"


def test_the_consistency_check_still_scopes_to_this_run_only() -> None:
    """一致性检查必须继续精确匹配本次的 user_id。

    ``_milvus_row_ids`` 的结果要与「本次运行的本地索引行」比对。把它改成
    前缀匹配，历史运行的事实就会混进来 —— 孤儿判定（引擎有、索引没有）
    变成另一个东西，而这条检查会一直绿或一直红，都说明不了问题。
    """
    source = GATE_SCRIPT.read_text(encoding="utf-8")
    tree = ast.parse(source)

    ids_fn = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "_milvus_row_ids"
    )
    ids_source = ast.unparse(ids_fn)
    assert 'metadata["user_id"] == "{user_id}"' in ids_source, (
        "一致性检查（_milvus_row_ids）不再精确匹配本次的 user_id —— "
        "它要与本次运行的本地索引行比对，前缀匹配会把历史运行的事实混进来"
    )
