"""B2 准入默认策略的契约测试（规格 §3：新部署默认开、存量保持关、显式切换）。

规格验收条件：
- 新部署默认开且缺可信头启动失败；
- 存量显式切换；
- DB 侧计数不一致则拒绝执行。
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from thinkback.cli import admin as admin_cli
from thinkback.infra import admission_policy as ap
from thinkback.infra.config import Settings

REPO_ROOT = Path(__file__).resolve().parents[2]
MIGRATION_0037_PATH = (
    REPO_ROOT / "alembic" / "versions" / "20261231_0037_admission_runtime_policy.py"
)


def _load_0037() -> Any:
    spec = importlib.util.spec_from_file_location("migration_0037", MIGRATION_0037_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestResolveAdmissionDecision:
    def test_env_explicit_true_wins_over_stored_false(self) -> None:
        d = ap.resolve_admission_decision(
            explicit_enabled=True,
            trusted_requester_header="X-Req",
            trusted_groups_header="X-Grp",
            stored_row=(False, "upgrade"),
            database_url="sqlite+aiosqlite:///:memory:",
        )
        assert d.enabled is True
        assert d.source == "env"

    def test_env_explicit_false_wins_over_stored_true(self) -> None:
        """运维在 ConfigMap 显式关掉 ⇒ 不能被库里的 True 强开。"""
        d = ap.resolve_admission_decision(
            explicit_enabled=False,
            stored_row=(True, "cli"),
        )
        assert d.enabled is False
        assert d.source == "env"

    def test_unset_reads_stored_policy_row(self) -> None:
        d = ap.resolve_admission_decision(
            explicit_enabled=None,
            stored_row=(False, "upgrade"),
            trusted_requester_header="",
            trusted_groups_header="",
        )
        assert d.enabled is False
        assert d.source == "policy"
        assert d.policy_origin == "upgrade"

    def test_unset_with_stored_true_and_no_trusted_headers_fails(self) -> None:
        """新库持久策略为 True 但运维没配可信头 ⇒ 装配时失败（lifespan 起不来）。"""
        with pytest.raises(ValueError, match="MEMORY_ADMISSION_ENABLED=true requires"):
            ap.resolve_admission_decision(
                explicit_enabled=None,
                stored_row=(True, "bootstrap"),
                trusted_requester_header="",
                trusted_groups_header="",
            )

    def test_missing_row_defaults_to_enabled_without_hard_failure(self) -> None:
        """库里没策略行（迁移还没跑 / 查不到库）⇒ 回落 True，但**不**硬失败。

        硬失败必须是「有信息」的失败（读到了明确的策略）。环境还没准备好时
        抛异常会把「装配服务」变成「必须能连上库」，那是新的启动阻塞点。
        """
        d = ap.resolve_admission_decision(
            explicit_enabled=None,
            stored_row=None,
            database_url="",
        )
        assert d.enabled is True
        assert d.source == "default"

    def test_missing_row_defaults_to_enabled_with_headers(self) -> None:
        d = ap.resolve_admission_decision(
            explicit_enabled=None,
            stored_row=None,
            database_url="",
            trusted_requester_header="X-Req",
            trusted_groups_header="X-Grp",
        )
        assert d.enabled is True
        assert d.source == "default"


class TestSettingsAdmissionFlag:
    def test_empty_string_is_treated_as_unset(self) -> None:
        s = Settings(_env_file=None, memory_admission_enabled="")  # type: ignore[arg-type]
        assert s.memory_admission_enabled is None

    def test_explicit_true_without_headers_still_fails_at_construction(self) -> None:
        with pytest.raises(ValueError, match="requires a trusted identity source"):
            Settings(_env_file=None, memory_admission_enabled=True)  # type: ignore[arg-type]

    def test_docker_and_k8s_templates_default_to_policy(self) -> None:
        env_example = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
        assert "\nMEMORY_ADMISSION_ENABLED=\n" in env_example
        configmap = (REPO_ROOT / "k8s" / "configmap.yaml").read_text(encoding="utf-8")
        assert 'MEMORY_ADMISSION_ENABLED: ""' in configmap


class TestMigration0037AndEntrypoint:
    def test_migration_0037_creates_table_and_inserts_bootstrap_row(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        module = _load_0037()
        calls: list[str] = []
        tables_created: list[str] = []

        class _Op:
            def get_bind(self) -> object:
                return object()

            def create_table(self, name: str, *_args: object) -> None:
                tables_created.append(name)

            def execute(self, stmt: Any) -> None:
                calls.append(str(stmt))

        monkeypatch.setattr(
            module.sa,
            "inspect",
            lambda _b: SimpleNamespace(has_table=lambda _t: False),
        )
        monkeypatch.setattr(module, "op", _Op())
        module.upgrade()

        assert tables_created == ["ins_runtime_policy"]
        assert len(calls) == 1
        assert "'admission', true" in calls[0]
        assert ":source" in calls[0]
        assert "ON CONFLICT (policy_key) DO NOTHING" in calls[0]

    def test_migration_0037_is_idempotent_when_table_exists(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        module = _load_0037()
        created: list[str] = []

        class _Op:
            def get_bind(self) -> object:
                return object()

            def create_table(self, name: str, *_args: object) -> None:
                created.append(name)

            def execute(self, _stmt: Any) -> None:
                pass

        monkeypatch.setattr(module, "_has_existing_data", lambda _b: False)

        monkeypatch.setattr(
            module.sa,
            "inspect",
            lambda _b: SimpleNamespace(has_table=lambda _t: True),
        )
        monkeypatch.setattr(module, "op", _Op())
        module.upgrade()
        assert created == []

    def test_the_migration_writes_bootstrap_for_an_empty_database(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """空库（业务表无数据）⇒ 新部署 ⇒ enabled=True, source='bootstrap'。"""

        module = _load_0037()
        statements: list[str] = []

        class _Op:
            def get_bind(self) -> object:
                return object()

            def create_table(self, *_a: object, **_k: object) -> None:
                pass

            def execute(self, stmt: Any) -> None:
                statements.append(str(stmt))

        monkeypatch.setattr(
            module.sa, "inspect", lambda _b: SimpleNamespace(has_table=lambda _t: True)
        )
        monkeypatch.setattr(module, "op", _Op())
        monkeypatch.setattr(module, "_has_existing_data", lambda _b: False)
        module.upgrade()

        assert "'admission', true" in statements[0]
        assert ":source" in statements[0]

    def test_the_migration_writes_upgrade_false_when_data_exists(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """业务表有数据 ⇒ 存量升级 ⇒ enabled=False, source='upgrade'。

        存量库被误判成新库 ⇒ 准入翻开 ⇒ 没带标签的存量记忆全部不可见
        （fail-closed，用户看到「记忆全丢了」）。这是本条最危险的失败模式。
        """

        module = _load_0037()
        statements: list[str] = []

        class _Op:
            def get_bind(self) -> object:
                return object()

            def create_table(self, *_a: object, **_k: object) -> None:
                pass

            def execute(self, stmt: Any) -> None:
                statements.append(str(stmt))

        monkeypatch.setattr(
            module.sa, "inspect", lambda _b: SimpleNamespace(has_table=lambda _t: True)
        )
        monkeypatch.setattr(module, "op", _Op())
        monkeypatch.setattr(module, "_has_existing_data", lambda _b: True)
        module.upgrade()

        assert "'admission', false" in statements[0]
        assert ":source" in statements[0]

    def test_existing_data_detection_checks_the_business_tables(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """判据是「业务表里有没有行」，不是「表在不在」—— 新库跑到本迁移时表已建好。"""

        module = _load_0037()

        class _Bind:
            def __init__(self, rows: dict[str, bool]) -> None:
                self._rows = rows

            def execute(self, stmt: Any) -> Any:
                table = str(stmt)
                for name, has_row in self._rows.items():
                    if name in table:
                        return SimpleNamespace(first=lambda hr=has_row: object() if hr else None)
                return SimpleNamespace(first=lambda: None)

        present = {"ins_memory", "ins_admin_audit", "ins_current_summary"}
        monkeypatch.setattr(
            module.sa,
            "inspect",
            lambda _b: SimpleNamespace(has_table=lambda t: t in present),
        )
        assert (
            module._has_existing_data(_Bind({"ins_memory": False, "ins_admin_audit": True})) is True
        )
        assert (
            module._has_existing_data(_Bind({"ins_memory": False, "ins_admin_audit": False}))
            is False
        )


class _FakeRepository:
    def __init__(self, unfilled_ids: list[str]) -> None:
        self._unfilled = [
            SimpleNamespace(
                memory_id=mid, backend_memory_id=f"bm-{mid}", user_id="u1", memory_scope_id="s1"
            )
            for mid in unfilled_ids
        ]

    def list_memories_for_backfill(self, **_kw: Any) -> list[Any]:
        return list(self._unfilled)


class TestMigrateAdmissionCli:
    @pytest.fixture(autouse=True)
    def _patch_sample(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def _sample(_ns: object, _lim: int, **_kw: object) -> list[object]:
            return []

        monkeypatch.setattr(admin_cli, "_sample_index_entries", _sample)

    def _settings(self) -> Settings:
        return Settings(_env_file=None)  # type: ignore[arg-type]

    def test_missing_trusted_headers_rejected_with_exit_2(self) -> None:
        args = argparse.Namespace(
            disable=False,
            trusted_requester_header=None,
            trusted_groups_header=None,
            namespace=None,
            limit=200,
            yes=True,
        )
        rc = admin_cli._migrate_admission(
            args,
            self._settings(),
            repository=_FakeRepository([]),
            engine_scanner=lambda _i: (0, 0, 0, []),
        )
        assert rc == admin_cli.EXIT_UNVERIFIABLE

    def test_db_backfill_mismatch_rejects_execution(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """DB 侧仍有未打标行 ⇒ 与 Alembic 结果不一致 ⇒ 拒绝执行（退出码 1）。"""
        args = argparse.Namespace(
            disable=False,
            trusted_requester_header="X-Req",
            trusted_groups_header="X-Grp",
            namespace=None,
            limit=200,
            yes=True,
        )
        rc = admin_cli._migrate_admission(
            args,
            self._settings(),
            repository=_FakeRepository(["m1", "m2"]),
            engine_scanner=lambda _i: (0, 0, 0, []),
        )
        err = json.loads(capsys.readouterr().err)
        assert rc == admin_cli.EXIT_FAILED
        assert err["status"] == "rejected"
        assert err["reason"] == "db backfill incomplete"
        assert err["unfilled_db_rows"] == 2

    def test_engine_all_failed_is_unverifiable_not_zero(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """引擎全部查询失败 ⇒ 退出码 2，不能当成「0 条待补」（ADR-0033 纪律）。"""
        monkeypatch.setattr(
            admin_cli,
            "_sample_index_entries",
            lambda *_a, **_k: [SimpleNamespace(backend_memory_id="bm-m1")],
        )
        args = argparse.Namespace(
            disable=False,
            trusted_requester_header="X-Req",
            trusted_groups_header="X-Grp",
            namespace=None,
            limit=200,
            yes=True,
        )
        rc = admin_cli._migrate_admission(
            args,
            self._settings(),
            repository=_FakeRepository([]),
            engine_scanner=lambda _i: (1, 0, 1, ["bm-m1: Timeout"]),
        )
        out = capsys.readouterr().err
        assert rc == admin_cli.EXIT_UNVERIFIABLE
        assert '"status": "unverifiable"' in out

    def test_dry_run_does_not_write(self, capsys: pytest.CaptureFixture[str]) -> None:
        args = argparse.Namespace(
            disable=False,
            trusted_requester_header="X-Req",
            trusted_groups_header="X-Grp",
            namespace=None,
            limit=200,
            yes=False,
        )
        rc = admin_cli._migrate_admission(
            args,
            self._settings(),
            repository=_FakeRepository([]),
            engine_scanner=lambda _i: (0, 0, 0, []),
        )
        out = json.loads(capsys.readouterr().out)
        assert rc == admin_cli.EXIT_OK
        assert out["status"] == "dry_run"
        assert out["dry_run"] is True

    def test_yes_persists_policy_and_writes_audit(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        db_url = f"sqlite+aiosqlite:///{tmp_path / 'cli.db'}"

        async def _create_table() -> None:
            engine = create_async_engine(db_url)
            try:
                async with engine.begin() as conn:
                    await conn.run_sync(
                        lambda sc: ap.RuntimePolicyTable.create(sc, checkfirst=True)
                    )
            finally:
                await engine.dispose()

        asyncio.run(_create_table())

        audits: list[Any] = []
        monkeypatch.setattr(admin_cli, "_audit_admin_change", lambda a, d: audits.append((a, d)))
        s = Settings(_env_file=None, raw_database_url=db_url)  # type: ignore[arg-type]
        # Settings.database_url 对 sqlite+aiosqlite 走原样返回（检查属性行为）：
        if not s.database_url.startswith("sqlite"):
            monkeypatch.setattr(Settings, "database_url", property(lambda _self: db_url))

        args = argparse.Namespace(
            disable=False,
            trusted_requester_header="X-Req",
            trusted_groups_header="X-Grp",
            namespace=None,
            limit=200,
            yes=True,
        )
        rc = admin_cli._migrate_admission(
            args,
            s,
            repository=_FakeRepository([]),
            engine_scanner=lambda _i: (0, 0, 0, []),
        )
        out = json.loads(capsys.readouterr().out)
        assert rc == admin_cli.EXIT_OK
        assert out["status"] == "applied"
        # 审计写失败在 CLI 里只记 warning（不改已落库的策略）。断言**没有** warning，
        # 否则审计链路断了测试还是绿的 —— 那是最容易被漏掉的失败模式。
        assert "audit_warning" not in out, f"审计写入失败：{out.get('audit_warning')}"
        assert audits and audits[0][0] == "admin.migrate_admission"

        assert ap.read_policy_row_sync(db_url) == (True, "cli")
