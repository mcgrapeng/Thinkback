"""旧数据 ``access_grant`` 回填的契约（ADR-0033 §3）。

为什么这条迁移要单独测：它是**数据-destructive 的** —— 跑错了要么把
已有标签覆盖成更严的（权限收紧），要么把标签清空（记忆变不可见）。
而它跑在**升级路径**上：失败会让服务起不来，跑歪了会让存量部署的
记忆「看起来全丢了」。

所以这里钉三件事：

1. **只补没有标签的** —— 已有标签是调用方的真实意图，回填成 private
   会把 public 降级，那是权限收紧不是迁移。
2. **补的值是属主可见**（``user:<owner>``）—— 不是「谁都看不到」：
   后者让属主也看不到自己的记忆，且没有机制会把它修回来。
3. **幂等** —— 重跑不改变结果。

SQL 本身在真实 PostgreSQL 上验过（本机 PG18 + pgvector）；这里用
SQLite 无法验（``jsonb`` 与 ``::json`` 是 PG 语法），所以本文件测的是
**迁移的形状与意图**，用假 connection 记录发出的 SQL。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
MIGRATION_PATH = REPO_ROOT / "alembic" / "versions" / "20261228_0033_backfill_access_grant.py"


def _load_migration() -> Any:
    """按路径加载迁移模块（alembic/versions 不是包）。"""
    spec = importlib.util.spec_from_file_location("migration_0033", MIGRATION_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _RecordingOp:
    """记录 ``op.execute`` 发出的 SQL。"""

    def __init__(self) -> None:
        self.statements: list[str] = []

    def execute(self, statement: Any) -> None:
        self.statements.append(str(statement))

    @property
    def sql(self) -> str:
        return "\n".join(self.statements)


@pytest.fixture
def migration(monkeypatch: pytest.MonkeyPatch) -> Any:
    module = _load_migration()
    recorder = _RecordingOp()
    monkeypatch.setattr(module, "op", recorder)
    module._recorder = recorder  # type: ignore[attr-defined]
    return module


def test_the_migration_only_touches_rows_without_an_audience(migration: Any) -> None:
    """只回填「没有标签」的行。

    已有标签是调用方的真实意图。回填成 private 会把 public 降级 ——
    那是权限收紧，不是迁移。
    """
    migration.upgrade()

    sql = migration._recorder.sql
    assert sql.count("COALESCE(") >= 3
    # 三处回填都要带「标签为空」的条件。
    assert sql.count("WHERE COALESCE(") == 3


def test_the_migration_covers_all_three_local_tables(migration: Any) -> None:
    """三处存储都要回填：L3 索引、L1 轮次、L2 摘要。"""
    migration.upgrade()

    sql = migration._recorder.sql
    assert "ins_memory" in sql
    assert "ins_summary_round_journal" in sql
    assert "ins_current_summary" in sql


def test_the_backfilled_audience_is_the_owner(migration: Any) -> None:
    """补的标签是「属主可见」—— 不是「谁都看不到」。

    「谁都看不到」= 空串。那不是保守，是**数据丢失**：连属主自己也
    看不到自己的记忆，且没有任何机制会把它修回来。
    """
    migration.upgrade()

    sql = migration._recorder.sql
    assert "'user:' || COALESCE(" in sql
    assert "user_id" in sql


def test_the_json_backfill_goes_through_jsonb(migration: Any) -> None:
    """JSON 的合并走 ``jsonb`` —— 用字符串拼 JSON 转义不可靠。

    ``{"acl_audience": "user:" || owner}` 这种拼法在 owner 里有引号或
    反斜杠时会产出**非法 JSON**（写入报错）或**错误内容**（静默改数据）。
    """
    migration.upgrade()

    sql = migration._recorder.sql
    assert "::jsonb" in sql
    assert "jsonb_build_object" in sql


def test_the_migration_is_idempotent_by_construction(migration: Any) -> None:
    """幂等靠「只补空的」这个条件 —— 重跑不会覆盖已填的标签。"""
    migration.upgrade()

    sql = migration._recorder.sql
    # 每个 UPDATE 都有「标签为空」的前置条件 ⇒ 第二遍是 no-op。
    assert "->> 'acl_audience'" in sql
    assert "COALESCE(acl_audience, '') = ''" in sql


def test_downgrade_does_not_clear_the_labels(migration: Any) -> None:
    """回填**不可逆**，且 downgrade 不清标签。

    反向操作要判断「这条标签是迁移补的还是调用方写的」—— 两者在库里
    长得一模一样。清空它们会让升级前写入的记忆重新变成「谁都看不到」，
    那是数据损失，不是回滚。
    """
    migration.downgrade()

    assert migration._recorder.statements == []


def test_the_migration_is_wired_into_the_alembic_chain() -> None:
    """迁移链不能断 —— 断链会让 ``alembic upgrade head`` 停在旧版本。"""
    module = _load_migration()

    assert module.revision == "20261228_0033"
    assert module.down_revision == "20261217_0018"


def test_the_audience_token_matches_the_domain_encoding() -> None:
    """回填的令牌格式必须与 ``audience_token`` 一致。

    两边用同一个函数生成令牌才不会「写进去的标签读不出来」——
    写 ``user:alice`` 而读出来是 ``user:alice`` 看着一样，但域里
    ``AudienceKind.USER`` 的格式若变了，这里就会静默失配。
    """
    from thinkback.domain.admission import AudienceKind, audience_token

    assert audience_token(AudienceKind.USER, "u-alice") == "user:u-alice"


# ── 回填脚本的出口码契约 ──────────────────────────────────────


def _load_script() -> Any:
    """按路径加载回填脚本（scripts/ 不是包）。"""
    path = REPO_ROOT / "scripts" / "backfill_access_grant.py"
    spec = importlib.util.spec_from_file_location("backfill_access_grant", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _FakeRepository:
    """返回若干条「待补」的记忆索引行。"""

    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def list_memories_for_backfill(self, **_kwargs: Any) -> list[Any]:
        return self._rows


class _FakeEngine:
    """``point_lookup`` 按预设结果回答。

    ``tagged=True`` 时返回带 ``acl_audience`` 的记录（= 已回填）。
    """

    def __init__(
        self, *, missing: bool = False, raising: bool = False, tagged: bool = False
    ) -> None:
        self._missing = missing
        self._raising = raising
        self._tagged = tagged

    def point_lookup(self, memory_id: str, *, scope: Any) -> Any:
        if self._raising:
            raise RuntimeError("engine down")
        if self._missing:
            return None
        return _FakeRecord(memory_id, tagged=self._tagged)


class _FakeRecord:
    def __init__(self, memory_id: str, *, tagged: bool = False) -> None:
        self.backend_memory_id = memory_id
        self.user_id = "u-alice"
        self.memory_scope_id = "thinkback"
        self.metadata: dict[str, Any] = {"acl_audience": "user:u-alice"} if tagged else {}


def _run_script(
    monkeypatch: pytest.MonkeyPatch,
    *,
    rows: list[Any],
    engine: Any,
) -> int:
    """跑脚本的 ``main()``，返回出口码。

    ``sys.argv`` 必须在**加载模块之前**换掉 —— 脚本在 import 期就读它
    （``--env-file`` 的解析），加载完再换就晚了。
    """
    monkeypatch.setattr(sys, "argv", ["backfill_access_grant.py", "--dry-run"])
    script = _load_script()
    monkeypatch.setattr(script, "get_settings", lambda: object())
    monkeypatch.setattr(script, "SqlAlchemyMemoryRepository", lambda: _FakeRepository(rows))
    monkeypatch.setattr(script, "get_memory_backend", lambda _settings: object())
    monkeypatch.setattr(script, "get_memory_engine", lambda _backend, _settings: engine)
    return int(script.main())


def _rows(count: int) -> list[Any]:
    return [_FakeRecord(f"m-{index}") for index in range(count)]


def test_the_script_reports_cannot_verify_when_every_lookup_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """**全部查失败**不能报成「不用补」。

    这是真踩过的坑：引擎不可达时每条 ``point_lookup`` 都抛异常，
    ``needs_backfill`` 停在 0 —— 脚本于是打印「引擎侧数据已带受众标签」
    并退出 0。那是**假的成功**：运维以为补完了，其实一条都没查成。

    出口码必须是 2（无法核验），与「引擎侧回填未实现」同一个语义。
    """
    assert _load_script().EXIT_UNIMPLEMENTED == 2
    exit_code = _run_script(
        monkeypatch,
        rows=_rows(3),
        engine=_FakeEngine(raising=True),
    )

    assert exit_code == 2


def test_the_script_reports_success_only_when_the_lookups_actually_succeeded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """查得到、且确实都已带标签 ⇒ 才是「不用补」。

    这里的引擎返回带 ``acl_audience`` 的记录。
    """
    exit_code = _run_script(
        monkeypatch,
        rows=_rows(2),
        engine=_FakeEngine(tagged=True),
    )

    assert exit_code == 0
