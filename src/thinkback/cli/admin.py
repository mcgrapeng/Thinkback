"""运维管理命令入口：``thinkback-admin``（B2，规格 §3）。

当前提供子命令：

- ``migrate-admission``：把持久策略里的准入开关显式切换为开启（或关闭）。
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from datetime import UTC, datetime

from thinkback.infra.admission_policy import upsert_policy_row
from thinkback.infra.config import Settings, get_settings

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_UNVERIFIABLE = 2

EngineScanner = Callable[[list[object]], tuple[int, int, int, list[str]]]


def default_engine_scanner() -> EngineScanner:
    """引擎侧未标注行扫描器：返回 ``(scanned, untagged, failed, samples)``。"""

    from thinkback.api.dependencies import get_memory_backend, get_memory_engine
    from thinkback.domain.engine import EngineScope

    def _scan(items: list[object]) -> tuple[int, int, int, list[str]]:
        settings = get_settings()
        backend = get_memory_backend(settings)
        engine = get_memory_engine(backend, settings)
        scanned = 0
        untagged = 0
        failed = 0
        samples: list[str] = []
        for entry in items:
            memory_id = str(getattr(entry, "backend_memory_id", "") or "")
            if not memory_id:
                continue
            scanned += 1
            scope = EngineScope(
                user_id=str(getattr(entry, "user_id", "")),
                memory_scope_id=str(getattr(entry, "memory_scope_id", "")),
                namespace=str(getattr(entry, "memory_scope_id", "")),
            )
            try:
                current = engine.point_lookup(memory_id, scope=scope)
            except Exception as exc:  # noqa: BLE001 - 单条失败记下来，不当成「已带标签」
                failed += 1
                if len(samples) < 5:
                    samples.append(f"{memory_id}: {type(exc).__name__}")
                continue
            if current is not None and current.metadata.get("acl_audience"):
                continue
            untagged += 1
        return scanned, untagged, failed, samples

    return _scan


def _sample_index_entries(namespace: str | None, limit: int, database_url: str) -> list[object]:
    """从本地索引 ``ins_memory`` 取前 ``limit`` 行供引擎侧抽查（只读 SQL 直查）。"""

    import threading

    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
    from sqlalchemy.pool import NullPool

    from thinkback.infra.database.models import MemoryRecord

    async def _query() -> list[object]:
        engine = create_async_engine(database_url, poolclass=NullPool)
        try:
            async with AsyncSession(engine) as session:
                stmt = select(MemoryRecord)
                if namespace is not None:
                    stmt = stmt.where(MemoryRecord.memory_scope_id == namespace)
                result = await session.scalars(stmt.limit(limit))
                return list(result)
        finally:
            await engine.dispose()

    box: list[list[object]] = [[]]
    errors: list[BaseException] = []

    def _run() -> None:
        try:
            box[0] = asyncio.run(_query())
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    thread = threading.Thread(target=_run, name="admission-engine-sample", daemon=True)
    thread.start()
    thread.join()
    if errors:
        raise errors[0]
    return [e for e in box[0] if getattr(e, "backend_memory_id", None)]


def _check_db_backfill_consistency(repository: object) -> tuple[int, list[str]]:
    """核对 DB 侧未回填行数（应与 Alembic ``20261228_0033`` 完成后为 0 一致）。

    返回 ``(unfilled_count, sample_ids)``。``list_memories_for_backfill`` 只返回
    ``acl_audience`` 为空的行（不限 ``memory_status``，与迁移口径一致）。
    """

    entries = repository.list_memories_for_backfill(limit=1000)  # type: ignore[attr-defined]
    samples = [str(getattr(e, "memory_id", "")) for e in entries[:10]]
    return len(entries), samples


def _audit_admin_change(database_url: str, action: str, detail: dict[str, object]) -> None:
    """把策略切换写进只追加审计链（与仓库其它治理动作同一账本）。"""

    from thinkback.memory.repositories.sqlalchemy import SqlAlchemyMemoryRepository

    repository = SqlAlchemyMemoryRepository()
    try:
        from thinkback.domain.entities import AdminAuditEntry

        repository.save_admin_audit(
            AdminAuditEntry(
                audit_id=f"audit_adm_{datetime.now(UTC).strftime('%Y%m%d%H%M%S%f')}",
                created_at=datetime.now(UTC),
                operator="admin-cli",
                action=action,
                target="admission_policy",
                detail=detail,
            )
        )
    finally:
        close = getattr(repository, "close", None)
        if callable(close):
            close()


def _run_engine_side_check(
    repository: object,
    settings: Settings,
    namespace: str | None,
    limit: int,
    engine_scanner: EngineScanner | None,
) -> dict[str, object]:
    """引擎侧检查：只报告、不阻塞，但必须区分「查不了」与「没问题」。

    注意取的是**全部** L3 本地索引行（不是 ``list_memories_for_backfill`` —— 后者只列
    DB 侧未打标的行，而 DB 迁移成功后它是空的，拿它去查引擎会永远扫到 0 条）。
    """

    active_entries = _sample_index_entries(
        namespace, limit, database_url=settings.database_url
    )
    scanner = engine_scanner or default_engine_scanner()
    scanned, untagged, failed, samples = scanner(active_entries)

    if active_entries and failed == scanned:
        return {
            "status": "unverifiable",
            "reason": "all engine point_lookup calls failed; cannot tell tagged from untagged",
            "scanned": scanned,
            "untagged": untagged,
            "failed": failed,
            "sample_errors": samples,
        }
    return {
        "status": "reported",
        "scanned": scanned,
        "untagged_in_engine": untagged,
        "failed": failed,
        "note": (
            "引擎侧无标签的行在 pre-top-k 过滤下不会被引擎返回（fail-closed，不会泄露），"
            "但 DB 侧标签已补齐：授权判定的权威在服务层。"
        ),
    }


def _migrate_admission(
    args: argparse.Namespace,
    settings: Settings,
    *,
    repository: object | None = None,
    engine_scanner: EngineScanner | None = None,
) -> int:
    # ① 可信身份源校验：显式开准入必须先配好可信头（规格 §3 步骤①）。
    target_enabled = not args.disable
    req_header = (args.trusted_requester_header or settings.trusted_requester_header).strip()
    grp_header = (args.trusted_groups_header or settings.trusted_groups_header).strip()
    if target_enabled and (not req_header or not grp_header):
        print(
            json.dumps(
                {
                    "status": "rejected",
                    "reason": "missing trusted headers",
                    "detail": (
                        "开启准入必须同时配置 TRUSTED_REQUESTER_HEADER 与 TRUSTED_GROUPS_HEADER"
                        "（可在环境变量或 --trusted-*-header 传入）。没有可信身份源时 requester "
                        "来自请求体自报，准入形同虚设（ADR-0033）。"
                    ),
                },
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return EXIT_UNVERIFIABLE

    if repository is None:
        from thinkback.memory.repositories.sqlalchemy import SqlAlchemyMemoryRepository

        repository = SqlAlchemyMemoryRepository()

    # ② DB 侧未回填计数核对：与 Alembic 结果不一致（还有未打标行）⇒ 报错停下。
    unfilled, sample_ids = _check_db_backfill_consistency(repository)
    if target_enabled and unfilled > 0:
        print(
            json.dumps(
                {
                    "status": "rejected",
                    "reason": "db backfill incomplete",
                    "unfilled_db_rows": unfilled,
                    "sample_memory_ids": sample_ids,
                    "detail": (
                        "数据库里仍有未打 acl_audience 标签的行，与 Alembic 20261228_0033 的"
                        "预期结果不一致。请先确认迁移 20261228_0033 已执行完成（必要时检查 "
                        "alembic current），不要带着半迁移状态开启准入。"
                    ),
                },
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return EXIT_FAILED

    # ③ 引擎侧报告。
    engine_report = _run_engine_side_check(
        repository, settings, args.namespace, args.limit, engine_scanner
    )
    report = {
        "target_admission_enabled": target_enabled,
        "trusted_headers": {"requester": req_header or None, "groups": grp_header or None},
        "db_unfilled_rows": unfilled,
        "engine_side": engine_report,
        "dry_run": not args.yes,
    }

    if engine_report["status"] == "unverifiable" and target_enabled:
        print(
            json.dumps({**report, "status": "unverifiable"}, ensure_ascii=False, indent=2),
            file=sys.stderr,
        )
        return EXIT_UNVERIFIABLE

    if not args.yes:
        report["status"] = "dry_run"
        report["hint"] = "未写任何数据。确认报告无误后加 --yes 执行切换（切换后需重启服务生效）。"
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return EXIT_OK

    # ④ --yes ⇒ 持久化策略行 + 审计留痕。
    import asyncio

    async def _persist() -> None:
        from sqlalchemy.ext.asyncio import create_async_engine
        from sqlalchemy.pool import NullPool

        engine = create_async_engine(settings.database_url, poolclass=NullPool)
        try:
            async with engine.begin() as conn:
                # 先确保表存在（避免运维跳过迁移直接跑 CLI 时报晦涩错误）。
                from sqlalchemy import inspect as sa_inspect

                exists = await conn.run_sync(
                    lambda sc: sa_inspect(sc).has_table("ins_runtime_policy")
                )
                if not exists:
                    raise RuntimeError(
                        "ins_runtime_policy 表不存在：请先执行迁移（alembic upgrade head）"
                    )
                await upsert_policy_row(
                    conn,
                    enabled=target_enabled,
                    source="cli",
                    now=datetime.now(UTC),
                )
        finally:
            await engine.dispose()

    asyncio.run(_persist())
    try:
        _audit_admin_change(
            settings.database_url,
            "admin.migrate_admission",
            {"admission_enabled": target_enabled, "unfilled_db_rows": unfilled},
        )
    except Exception as exc:  # noqa: BLE001 - 审计失败不改已落库的策略，但要显式报出
        report["audit_warning"] = f"{type(exc).__name__}: {exc}"

    report["status"] = "applied"
    report["hint"] = (
        "持久策略已更新（source=cli）。重启服务后生效；若环境变量 MEMORY_ADMISSION_ENABLED "
        "被显式设置，它的优先级高于数据库策略。"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="thinkback-admin", description="Thinkback 运维管理命令")
    sub = parser.add_subparsers(dest="command", required=True)

    mig = sub.add_parser("migrate-admission", help="显式切换准入开关（默认开启）")
    mig.add_argument("--yes", action="store_true", help="确认执行（不加则只输出报告）")
    mig.add_argument("--disable", action="store_true", help="关闭准入而不是开启")
    mig.add_argument("--trusted-requester-header", default=None, help="可信 requester 头名")
    mig.add_argument("--trusted-groups-header", default=None, help="可信 groups 头名")
    mig.add_argument("--namespace", default=None, help="限定引擎侧抽查的命名空间")
    mig.add_argument("--limit", type=int, default=200, help="引擎侧抽查条数上限")
    args = parser.parse_args(argv)

    settings = get_settings()
    if args.command == "migrate-admission":
        return _migrate_admission(args, settings)
    return EXIT_FAILED


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
