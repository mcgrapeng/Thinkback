"""Thinkback 擦除证明独立核验器（ADR-0024）。

与其他进程里的独立扫描器共用 ``memory/erase_scanner.py`` 的扫描实现，
但**不启动 Thinkback 服务、不信任服务生成的扫描结论**：它拿着证明里的
作用域与 ID 列表，直接去查存储（PG 本地索引 / L1 / L2、mem0 SQLite
history/messages、可选 Milvus），输出自己的扫描结论。

用法::

    # 离线核对一份证明（PG + history db）
    thinkback-verify-erase --proof proof.json \
        --database-url postgresql+asyncpg://... \
        --history-db .mem0/history.db

    # 可选向量库核对（后端无关；--milvus-url 是旧名，仍可用）
    thinkback-verify-erase --proof proof.json \
        --vector-store-provider milvus --vector-store-url http://localhost:19540

退出码：0 = 独立扫描结论与证明一致且服务可控面干净；1 = 发现了残留 /
与证明不一致；2 = 外部存储不可达或证明不可读（无法核验，非成功）。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from thinkback.domain.erase import CONTROLLABLE_LOCATIONS, derive_erase_tier
from thinkback.domain.proof import ScanOutcome, ScanRecord, digest_matches
from thinkback.domain.vector_store_admin import VectorStoreAdmin
from thinkback.memory.erase_scanner import scan_history_sqlite, scan_local_index_repository

VERIFIER_VERSION = "1"


def build_vector_store_admin(
    *,
    provider: str,
    url: str,
    token: str = "",
    database: str = "default",
    collection: str = "thinkback",
    mirror_collection: str = "",
    analyzer: str = "chinese",
) -> VectorStoreAdmin | None:
    """按后端构造向量库的运维端口（ADR-0019 §1）。

    **未知后端返回 ``None``** —— 调用方据此报 ``not_scannable``，而不是
    悄悄用默认后端去扫一个不同的库（那会得到「查了没有」这种**看起来像
    干净**的假象，而实际上是「根本没看过」）。

    核验器**不 import 引擎适配器**：它要能在「没有服务进程」的地方跑。
    它只认向量库后端，而向量库后端是**基础设施**（不是引擎）——
    这正是 ADR-0019 把运维动作抽成端口的理由。
    """

    if not url:
        return None
    normalized = provider.strip().lower()
    if normalized in ("", "milvus"):
        from thinkback.infra.milvus_admin import MilvusVectorStoreAdmin

        return MilvusVectorStoreAdmin(
            url=url,
            database=database,
            collection=collection,
            token=token,
            mirror_collection=mirror_collection,
            analyzer=analyzer,
        )
    return None


def _load_proof(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("proof file must contain a JSON object")
    return payload


def _build_repository(database_url: str) -> Any:
    """按 DSN 构造 SQLAlchemy 仓储（走与生产相同的读接口）。"""

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from thinkback.memory.repositories import SqlAlchemyMemoryRepository

    engine = create_async_engine(database_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    return SqlAlchemyMemoryRepository(session_factory=factory)


def _scan_vector_store(
    *,
    admin: VectorStoreAdmin | None,
    provider: str,
    user_id: str,
    namespace: str,
    memory_ids: list[str],
) -> ScanRecord:
    """向量库扫描：按 ID 点查（不依赖服务进程）。

    **走 ``VectorStoreAdmin`` 端口**（ADR-0019 §1）：换后端时核验能力跟着
    后端走，不会因为「这个核验器只认 Milvus」而变成永久的
    ``not_scannable`` —— 那等于治理台宣称「可独立核验」而实际上换个引擎
    就核不了。

    **扫不了就是扫不了**：端口不存在（后端未知 / 没给地址）、端口抛异常、
    依赖缺失 —— 三种都报 ``not_scannable``，绝不报 ``not_found``。
    """

    if admin is None:
        return ScanRecord(
            location="vector_store",
            outcome=ScanOutcome.NOT_SCANNABLE,
            detail=(
                f"no vector store admin for provider {provider!r} "
                "(unknown backend or no address provided); not scanned"
            ),
        )
    try:
        present = admin.present_ids(memory_ids=[m for m in dict.fromkeys(memory_ids) if m])
    except Exception as exc:  # noqa: BLE001 - 查不了与查了没有必须能区分
        return ScanRecord(
            location="vector_store",
            outcome=ScanOutcome.NOT_SCANNABLE,
            detail=f"vector store scan failed: {type(exc).__name__}: {exc}",
        )
    if present:
        return ScanRecord(
            location="vector_store",
            outcome=ScanOutcome.FOUND,
            residual_count=len(present),
            detail=f"{len(present)} vector row(s) still present",
        )
    return ScanRecord(
        location="vector_store",
        outcome=ScanOutcome.NOT_FOUND,
        detail=(
            f"point lookup checked ids={len(memory_ids)} in {admin.provider} "
            f"for {user_id}/{namespace}"
        ),
    )


def _scan_engine_history(
    *,
    engine_id: str,
    history_db: str | None,
    user_id: str,
    namespace: str,
    memory_ids: list[str],
    message_texts: list[str],
    purge_all_messages: bool,
) -> ScanRecord:
    """按**产出这份证明的引擎**选扫描实现。

    为什么必须分派：mem0 的引擎侧历史在**进程本地 SQLite**（``history`` /
    ``messages`` 表），Hindsight 的引擎侧历史在**它自己的 PostgreSQL** 里、
    且 HTTP 面没有读入口。两者的扫描路径完全不同 —— 拿 mem0 的扫描器去查
    Hindsight 的库会得到「表里没有」这种**看起来像干净**的假象，而实际上
    是**根本没看过**。

    引擎对不上（证明来自 ``hindsight``，但只给了 mem0 的 history.db 路径）
    时报 ``not_scannable``：扫不了就是扫不了。
    """
    if engine_id in ("", "mem0"):
        raw_history = scan_history_sqlite(
            history_db,
            user_id=user_id,
            namespace=namespace,
            memory_ids=memory_ids,
            message_texts=message_texts,
            purge_all_messages=purge_all_messages,
        )
        if not raw_history.get("supported"):
            return ScanRecord(
                location="engine_history",
                outcome=ScanOutcome.NOT_SCANNABLE,
                detail=str(raw_history.get("detail") or "history scan unsupported"),
            )
        if not raw_history.get("history_scanned") or (
            (purge_all_messages or bool(message_texts)) and not raw_history.get("messages_scanned")
        ):
            return ScanRecord(
                location="engine_history",
                outcome=ScanOutcome.NOT_SCANNABLE,
                detail=str(raw_history.get("detail") or "history scan incomplete"),
            )
        remaining = int(raw_history.get("history", 0) or 0) + int(
            raw_history.get("messages", 0) or 0
        )
        return ScanRecord(
            location="engine_history",
            outcome=ScanOutcome.FOUND if remaining else ScanOutcome.NOT_FOUND,
            residual_count=remaining,
            detail=(
                f"history={raw_history.get('history', 0)}, "
                f"messages={raw_history.get('messages', 0)}"
            ),
        )

    if engine_id == "hindsight":
        # Hindsight 的引擎侧历史（llm_requests / audit_log）没有 HTTP 读入口。
        # 唯一能复核的是「记忆单元还在不在」—— 那是向量库位置，不是引擎
        # 历史位置。所以引擎历史这一项**扫不了**，如实报。
        return ScanRecord(
            location="engine_history",
            outcome=ScanOutcome.NOT_SCANNABLE,
            detail=(
                "hindsight engine-side history tables (llm_requests / audit_log) "
                "have no HTTP read path — not scannable by the independent verifier"
            ),
        )

    return ScanRecord(
        location="engine_history",
        outcome=ScanOutcome.NOT_SCANNABLE,
        detail=f"no independent scanner for engine {engine_id!r}",
    )


def _scan_all(
    proof: dict[str, Any],
    *,
    repository: Any | None,
    history_db: str | None,
    vector_store_admin: VectorStoreAdmin | None,
    vector_store_provider: str,
    contents: list[str],
) -> list[ScanRecord]:
    scans: list[ScanRecord] = []
    user_id = str(proof.get("user_id") or "")
    namespace = str(proof.get("namespace") or "thinkback")
    memory_ids = [str(item) for item in proof.get("memory_ids") or []]
    local_memory_ids = [str(item) for item in proof.get("local_memory_ids") or []]
    round_ids = [str(item) for item in proof.get("round_ids") or []]
    sessions = [str(item) for item in proof.get("sessions") or []]
    scope = str(proof.get("scope") or "").lower()
    message_texts = contents

    if repository is not None:
        scans.append(
            scan_local_index_repository(
                repository,
                user_id=user_id,
                namespace=namespace,
                memory_ids=local_memory_ids or memory_ids,
                round_ids=round_ids,
                session_ids=sessions,
            )
        )
    else:
        scans.append(
            ScanRecord(
                location="local_index",
                outcome=ScanOutcome.NOT_SCANNABLE,
                detail="database-url not provided",
            )
        )

    scans.append(
        _scan_engine_history(
            engine_id=str(proof.get("engine_id") or ""),
            history_db=history_db,
            user_id=user_id,
            namespace=namespace,
            memory_ids=memory_ids,
            message_texts=message_texts,
            purge_all_messages=scope == "all",
        )
    )

    scans.append(
        _scan_vector_store(
            admin=vector_store_admin,
            provider=vector_store_provider,
            user_id=user_id,
            namespace=namespace,
            memory_ids=memory_ids,
        )
    )

    scans.append(
        ScanRecord(
            location="backups",
            outcome=ScanOutcome.NOT_SCANNABLE,
            detail="备份与快照不在服务控制范围内，只能等保留期到期",
        )
    )
    history_scan = next((item for item in scans if item.location == "engine_history"), None)
    history_clean = history_scan is not None and history_scan.outcome is ScanOutcome.NOT_FOUND
    vector_scan = next((item for item in scans if item.location == "vector_store"), None)
    vector_clean = vector_scan is not None and vector_scan.outcome is ScanOutcome.NOT_FOUND
    if scope == "all":
        message_detail = (
            "ALL 范围已按作用域核对引擎侧原始消息"
            if history_clean
            else "ALL 范围引擎侧原始消息扫描未完成"
        )
    else:
        message_detail = "独立核验：按目标正文核对 engines messages 表"
    scans.append(
        ScanRecord(
            location="engine_messages_other_sessions",
            outcome=ScanOutcome.NOT_FOUND if history_clean else ScanOutcome.NOT_SCANNABLE,
            detail=message_detail,
        )
    )
    scans.append(
        ScanRecord(
            location="engine_sibling_facts",
            outcome=(
                ScanOutcome.NOT_FOUND
                if history_clean and vector_clean
                else ScanOutcome.NOT_SCANNABLE
            ),
            detail=(
                "独立核验：同源兄弟事实已纳入引擎历史与向量库扫描"
                if history_clean and vector_clean
                else "独立核验：引擎历史或向量库扫描未完成，无法确认同源兄弟事实"
            ),
        )
    )
    return scans


def build_verification_report(
    proof: dict[str, Any],
    *,
    repository: Any | None,
    history_db: str | None,
    vector_store_admin: VectorStoreAdmin | None = None,
    vector_store_provider: str = "milvus",
    contents: list[str] | None = None,
    milvus_url: str | None = None,
    milvus_token: str = "",
    milvus_database: str = "default",
    collection: str = "thinkback",
) -> dict[str, Any]:
    """独立扫描并对照证明，返回可离线校验的报告。

    ``milvus_url`` / ``milvus_token`` / ``milvus_database`` / ``collection``
    是**兼容入口**（旧调用方用它们给向量库地址）。它们只用于**构造端口**，
    扫描本身一律走 ``vector_store_admin`` —— 这样「怎么查这个后端」由
    后端自己决定，核验器不认 Milvus 的 API。
    """

    if vector_store_admin is None and milvus_url:
        vector_store_admin = build_vector_store_admin(
            provider=vector_store_provider,
            url=milvus_url,
            token=milvus_token,
            database=milvus_database,
            collection=collection,
        )

    scans = _scan_all(
        proof,
        repository=repository,
        history_db=history_db,
        vector_store_admin=vector_store_admin,
        vector_store_provider=vector_store_provider,
        contents=list(contents or []),
    )
    proof_scans = {
        str(scan.get("location", "")): str(scan.get("outcome", ""))
        for scan in (proof.get("scans") or [])
        if isinstance(scan, dict)
    }
    mismatches: list[str] = []
    for scan in scans:
        claimed = proof_scans.get(scan.location)
        if claimed is None:
            continue
        # 证明说 not_found 而独立扫描找到残留或扫不了 → 不一致；「独立扫描
        # 没看」不能当成与「服务说干净」一致（ADR-0024）。
        if claimed == ScanOutcome.NOT_FOUND.value and scan.outcome is ScanOutcome.FOUND:
            mismatches.append(
                f"{scan.location}: proof says not_found but independent scan found "
                f"{scan.residual_count}"
            )
        elif claimed == ScanOutcome.NOT_FOUND.value and scan.outcome is ScanOutcome.NOT_SCANNABLE:
            mismatches.append(
                f"{scan.location}: proof says not_found but independent scan could not look"
            )
        elif claimed == ScanOutcome.FOUND.value and scan.outcome is ScanOutcome.NOT_FOUND:
            mismatches.append(
                f"{scan.location}: proof says found but independent scan did not find residue"
            )
        elif claimed == ScanOutcome.NOT_SCANNABLE.value and scan.outcome is ScanOutcome.FOUND:
            mismatches.append(
                f"{scan.location}: proof says not_scannable but independent scan found "
                f"{scan.residual_count}"
            )
    digest_results: list[dict[str, Any]] = []
    content_list = list(contents or [])
    for digest in proof.get("content_digests") or []:
        combined = str(digest.get("digest", ""))
        matched_index = next(
            (index for index, text in enumerate(content_list) if digest_matches(text, combined)),
            None,
        )
        digest_results.append(
            {
                "location": str(digest.get("location", "")),
                "matched": matched_index is not None,
                "content_index": matched_index,
            }
        )
        if content_list and matched_index is None:
            mismatches.append(
                f"{digest.get('location', '')}: supplied content did not match proof digest"
            )
    controllable_found = any(
        scan.outcome is ScanOutcome.FOUND and scan.location in CONTROLLABLE_LOCATIONS
        for scan in scans
    )
    outcomes = {scan.location: scan.outcome for scan in scans}
    controllable_clean = all(
        outcomes.get(location) is ScanOutcome.NOT_FOUND for location in CONTROLLABLE_LOCATIONS
    )
    if mismatches or controllable_found:
        status = "residue_found"
    elif controllable_clean:
        status = "verified"
    else:
        status = "unverified"
    history_clean = outcomes.get("engine_history") is ScanOutcome.NOT_FOUND
    return {
        "verifier_version": VERIFIER_VERSION,
        "attestation_level": "independently_verifiable",
        "operation_id": str(proof.get("operation_id", "")),
        "verified": status == "verified",
        "status": status,
        "verified_at": datetime.now(UTC).isoformat(),
        "verified_method": (
            "independent database/history/vector scans; digest checks via standard-library HMAC"
        ),
        "tier_from_independent_scan": derive_erase_tier(
            scans=scans,
            engine_purge_supported=history_clean,
            scoped_erase_supported=True,
            processing_stopped=bool(proof.get("processing_stopped")),
        )[0],
        "scans": [scan.to_dict() for scan in scans],
        "proof_scan_mismatches": mismatches,
        "digest_checks": digest_results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Thinkback 擦除证明独立核验器")
    parser.add_argument("--proof", required=True, help="erase_proof JSON 文件路径")
    parser.add_argument("--database-url", default="", help="PG async DSN（校验本地索引/L1/L2）")
    parser.add_argument("--history-db", default="", help="mem0 history.db SQLite 路径")
    parser.add_argument(
        "--vector-store-url",
        "--milvus-url",
        dest="vector_store_url",
        default="",
        help="可选：向量库地址（校验向量库残留）。--milvus-url 是旧名，保留兼容",
    )
    parser.add_argument(
        "--vector-store-provider",
        default="milvus",
        help="向量库后端（默认 milvus）。未知后端会明确报「扫不了」，不会退回默认后端",
    )
    parser.add_argument(
        "--vector-store-token", "--milvus-token", dest="vector_store_token", default=""
    )
    parser.add_argument(
        "--vector-store-database",
        "--milvus-database",
        dest="vector_store_database",
        default="default",
    )
    parser.add_argument(
        "--collection",
        default="thinkback",
        help="集合名（默认与服务默认集合同名）",
    )
    parser.add_argument(
        "--content",
        action="append",
        default=[],
        help="可选：已知原文（可多次），用于核对 proof 里的盐化散列",
    )
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    args = parser.parse_args(argv)

    try:
        proof = _load_proof(Path(args.proof))
    except Exception as exc:  # noqa: BLE001
        print(f"cannot load proof: {exc}", file=sys.stderr)
        return 2

    repository = None
    try:
        if args.database_url:
            repository = _build_repository(args.database_url)
        vector_store_admin = build_vector_store_admin(
            provider=args.vector_store_provider,
            url=args.vector_store_url,
            token=args.vector_store_token,
            database=args.vector_store_database,
            collection=args.collection,
        )
        report = build_verification_report(
            proof,
            repository=repository,
            history_db=args.history_db or None,
            vector_store_admin=vector_store_admin,
            vector_store_provider=args.vector_store_provider,
            contents=args.content,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"independent scan failed: {exc}", file=sys.stderr)
        return 2
    finally:
        if repository is not None and hasattr(repository, "close"):
            repository.close()

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"independent erase verification: {report['status']} (verified={report['verified']})")
        for scan in report["scans"]:
            print(
                f"  {scan['location']:<34} {scan['outcome']:<14} "
                f"residual={scan['residual_count']} {scan['detail']}"
            )
        for mismatch in report["proof_scan_mismatches"]:
            print(f"  MISMATCH: {mismatch}")
    if report["proof_scan_mismatches"]:
        return 1
    if any(
        scan["outcome"] == "found" and scan["location"] in CONTROLLABLE_LOCATIONS
        for scan in report["scans"]
    ):
        return 1
    if report["status"] != "verified":
        # 独立扫描有未覆盖位置（例如未提供 Milvus 地址）：无法核验 ≠ 核验通过。
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
