"""Thinkback 治理审计链独立核验器（ADR-0036）。

与 ``thinkback-verify-erase`` 同一套纪律：**不启动 Thinkback 服务、不信任
服务自报的结论**。它直接查审计表，把每一条重算一遍散列，检查链的前后
衔接，再与**库外锚**对照。

用法::

    # 核对审计链（无锚：只能验链身自洽）
    thinkback-verify-audit --database-url postgresql+asyncpg://...

    # 带锚（完整核验：链身 + 链头 + 签名）
    thinkback-verify-audit --database-url postgresql+asyncpg://... \
        --anchor-file /var/lib/thinkback/audit-anchor.jsonl \
        --anchor-secret-env MEMORY_AUDIT_ANCHOR_SECRET

退出码（与擦除核验器一致）：

- **0** = 链身自洽，且（有锚时）链头与签名都对上。
- **1** = 发现篡改迹象（链身断裂、链头与锚不符、签名对不上）。
- **2** = **无法核验** —— 数据库不可达、锚文件不可读、密钥缺失。
  「核不了」不是「核过了」：这条路径**不能**报成功。

这个区别是整个工具的要点：一条**没有锚**的链，即便自身自洽，也**挡不住
「改库后重算整条链」**。所以无锚时本工具会明确报「chain_self_consistent
但 unanchored」，退出码仍是 2 —— 只有链身自洽的**证据强度**，
没有「没被整链替换」的**证据强度**。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from thinkback.domain.audit_anchor import (
    find_anchor_for_head,
    load_secret_from_env,
    read_anchors,
    verify_anchor,
)
from thinkback.domain.audit_chain import ChainLink, verify_chain

VERIFIER_VERSION = "1"


def _build_repository(database_url: str) -> Any:
    """按 DSN 构造 SQLAlchemy 仓储（走与生产相同的读接口）。"""

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from thinkback.memory.repositories import SqlAlchemyMemoryRepository

    engine = create_async_engine(database_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    return SqlAlchemyMemoryRepository(session_factory=factory)


def build_audit_report(
    repository: Any,
    *,
    anchor_file: Path | None = None,
    anchor_secret: bytes | None = None,
) -> dict[str, Any]:
    """跑一次审计链核验，产出报告。

    分三段结论，**分开报**：

    1. ``chain_self_consistent`` —— 链身是否自洽（每条散列对不对、
       前后接不接得上）。这一段**不需要锚**。
    2. ``anchored`` —— 链头是否与库外锚一致、签名是否对得上。
       这一段**需要锚与密钥**。
    3. ``status`` —— 三态（``verified`` / ``tampered`` /
       ``unverifiable``），与退出码一一对应。

    「有锚但锚没覆盖当前链头」也算 ``unverifiable``：链头推进与锚定之间
    有窗口，窗口内的链头找不到对应锚 —— 这不是篡改，是「还没锚到那么远」。
    """

    chain_entries = repository.list_admin_audit_chain()
    links = [
        ChainLink(
            audit_id=entry.audit_id,
            created_at=entry.created_at,
            operator=entry.operator,
            action=entry.action,
            target=entry.target,
            detail=entry.detail,
            prev_hash=entry.prev_hash,
            entry_hash=entry.entry_hash,
        )
        for entry in chain_entries
    ]

    anchors = []
    anchor_error = ""
    if anchor_file is not None:
        try:
            anchors = read_anchors(anchor_file)
        except Exception as exc:  # noqa: BLE001
            anchor_error = f"cannot read anchor file: {exc}"

    anchor = None
    if anchors:
        anchor = find_anchor_for_head(anchors, entry_count=len(links))

    anchor_head = anchor.head_hash if anchor is not None else None
    anchor_signature = anchor.signature if anchor is not None else None

    verification = verify_chain(
        links,
        anchor_head=anchor_head,
        anchor_signature=anchor_signature,
        anchor_secret=anchor_secret if anchor_secret else None,
    )

    signature_ok = True
    if anchor is not None and anchor_secret:
        signature_ok = verify_anchor(anchor, secret=anchor_secret)

    chain_self_consistent = not verification.breaks or all(
        item.kind in ("chain_head_mismatch", "anchor_mismatch") for item in verification.breaks
    )
    # 链头不匹配 / 锚签名不匹配 = 整链可能被替换 ⇒ 链身自洽也不作数。
    tampered = bool(verification.breaks) or not signature_ok

    if tampered:
        status = "tampered"
    elif anchor is None:
        # 链身自洽但没有锚：核不了「整链是否被替换」。
        status = "unverifiable"
    elif not anchor_secret:
        status = "unverifiable"
    else:
        status = "verified"

    return {
        "verifier_version": VERIFIER_VERSION,
        "status": status,
        "chain_self_consistent": chain_self_consistent,
        "anchored": anchor is not None,
        "signature_verified": signature_ok if anchor is not None and anchor_secret else False,
        "checked": verification.checked,
        "head_hash": verification.head_hash,
        "anchor_head": anchor_head,
        "anchor_recorded_at": anchor.recorded_at if anchor is not None else "",
        "anchor_entry_count": anchor.entry_count if anchor is not None else 0,
        "anchor_count": len(anchors),
        "breaks": [
            {"kind": item.kind, "audit_id": item.audit_id, "detail": item.detail}
            for item in verification.breaks
        ],
        "anchor_error": anchor_error,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Thinkback 治理审计链独立核验器")
    parser.add_argument(
        "--database-url",
        default="",
        help="审计库 DSN（如 postgresql+asyncpg://user:pass@host/db）",
    )
    parser.add_argument(
        "--anchor-file",
        default="",
        help="库外锚文件路径（JSONL，每行一条锚定记录）",
    )
    parser.add_argument(
        "--anchor-secret-env",
        default="MEMORY_AUDIT_ANCHOR_SECRET",
        help="存放 HMAC 密钥的环境变量名（支持 file: 前缀读文件）",
    )
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    args = parser.parse_args(argv)

    if not args.database_url:
        print("--database-url is required", file=sys.stderr)
        return 2

    anchor_file = Path(args.anchor_file) if args.anchor_file else None
    secret = load_secret_from_env(args.anchor_secret_env) if anchor_file else b""

    repository = None
    try:
        repository = _build_repository(args.database_url)
        report = build_audit_report(
            repository,
            anchor_file=anchor_file,
            anchor_secret=secret,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"audit verification failed: {exc}", file=sys.stderr)
        return 2
    finally:
        if repository is not None and hasattr(repository, "close"):
            repository.close()

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(
            f"audit verification: {report['status']} "
            f"(checked={report['checked']}, "
            f"self_consistent={report['chain_self_consistent']}, "
            f"anchored={report['anchored']})"
        )
        for item in report["breaks"]:
            print(f"  BREAK[{item['kind']}] {item['audit_id']}: {item['detail']}")
        if report["anchor_error"]:
            print(f"  ANCHOR ERROR: {report['anchor_error']}")
        if report["anchored"] and not report["signature_verified"]:
            print("  ANCHOR SIGNATURE MISMATCH: anchor file was replaced")

    if report["status"] == "tampered":
        return 1
    if report["status"] != "verified":
        # 核不了 ≠ 核过了：无锚、锚读不出、密钥缺失都走这条。
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
