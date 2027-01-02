"""治理审计链（ADR-0036）。

钉的是三件事：

1. **链自洽** —— 每条散列对得上，前后接得上。
2. **篡改可见** —— 改任何一格（内容、时间、操作人、明细）都能被查出来。
3. **核不了 ≠ 核过了** —— 没有锚的时候，结论是 ``unverifiable``，
   不是 ``verified``。

第 3 条是本条 ADR 的要点：一条**自身自洽**的链挡不住「改库后把整条链
重算」。只有**库外锚**能挡。所以核验器必须把「无锚」说成「核不了」。

口径与 ``tests/unit/test_repository_contract.py`` 一致：两个仓储实现
（内存 / SQLAlchemy）跑同一组断言 —— 链在 SQL 上验过、在内存上不成立
的话，那条链就没被验过。
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
import os
from pathlib import Path
import time

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from thinkback.domain.audit_anchor import (
    append_anchor,
    find_anchor_for_head,
    load_secret_from_env,
    read_anchors,
    verify_anchor,
)
from thinkback.domain.audit_chain import (
    GENESIS_PREV_HASH,
    ChainBreak,
    ChainLink,
    compute_entry_hash,
    format_timestamp,
    sign_anchor,
    verify_chain,
)
from thinkback.domain.entities import AdminAuditEntry
from thinkback.infra.database.models import Base
from thinkback.memory.repositories import (
    InMemoryMemoryRepository,
    SqlAlchemyMemoryRepository,
)

_SECRET = b"0123456789abcdef0123456789abcdef"


# ── 夹具 ──────────────────────────────────────────────────────────────


@pytest.fixture(params=["in_memory", "sqlalchemy"])
def repository(request: pytest.FixtureRequest, tmp_path: Path):  # type: ignore[no-untyped-def]
    """两个仓储实现跑同一组断言（口径必须一致）。"""
    if request.param == "in_memory":
        yield InMemoryMemoryRepository()
        return

    db_path = tmp_path / "audit_chain.db"

    async def _create() -> None:
        engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}", poolclass=NullPool)
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        await engine.dispose()

    import asyncio

    asyncio.run(_create())
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}", poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    repo = SqlAlchemyMemoryRepository(session_factory=factory)
    yield repo
    repo.close()


def _entry(index: int, *, at: datetime | None = None) -> AdminAuditEntry:
    return AdminAuditEntry(
        audit_id=f"audit-{index}",
        created_at=at or datetime(2026, 12, 31, 2, 0, index, tzinfo=UTC),
        operator="admin",
        action="memory.erase",
        target=f"user-{index}/MEMORY",
        detail={"affected_memories": index, "erase_tier": "logical"},
    )


def _links(chain) -> list[ChainLink]:  # type: ignore[no-untyped-def]
    """把链条目转成校验用的链接。

    **必须从传入的链构造** —— 早先写成「每次从仓储重读」，那样测试里对
    列表的篡改根本不落到校验对象上，篡改测试会**假绿**（改的是副本，
    校验的还是原件）。这是这条测试自己踩的坑，记在这里以防回退。
    """
    return [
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
        for entry in chain
    ]


def _tamper_first_detail(repository) -> None:  # type: ignore[no-untyped-def]
    """把库里**第一条**审计的明细改掉（模拟「改库」）。

    直接改存储，不改读出来的列表 —— 校验器读的是存储。
    """
    if isinstance(repository, InMemoryMemoryRepository):
        repository.admin_audit[0].detail["affected_memories"] = 999
        return

    async def _update() -> None:
        from sqlalchemy import update

        from thinkback.infra.database.models import AdminAuditRecord

        async with repository.session_factory() as session:
            await session.execute(
                update(AdminAuditRecord)
                .where(AdminAuditRecord.audit_id == "audit-0")
                .values(detail={"affected_memories": 999})
            )
            await session.commit()

    repository._run(_update())


# ── 链的自洽 ──────────────────────────────────────────────────────────


def test_chain_links_entries_in_order(repository) -> None:  # type: ignore[no-untyped-def]
    """三条审计写成一条链：首条 prev 为空，每条的 prev 是上一条的 hash。"""
    for index in range(3):
        repository.save_admin_audit(_entry(index))

    chain = repository.list_admin_audit_chain()
    assert [entry.audit_id for entry in chain] == ["audit-0", "audit-1", "audit-2"]
    assert chain[0].prev_hash == GENESIS_PREV_HASH
    for index in range(1, len(chain)):
        assert chain[index].prev_hash == chain[index - 1].entry_hash


def test_chain_verifies_clean(repository) -> None:  # type: ignore[no-untyped-def]
    """没被动过的链自洽。"""
    for index in range(3):
        repository.save_admin_audit(_entry(index))

    verification = verify_chain(_links(repository.list_admin_audit_chain()))
    assert verification.ok is True
    assert verification.breaks == ()
    assert verification.checked == 3


def test_entry_hash_is_deterministic_across_calls(repository) -> None:  # type: ignore[no-untyped-def]
    """同一条内容算两次得到同一个散列 —— 散列必须是纯函数。"""
    entry = _entry(0)
    first = compute_entry_hash(
        audit_id=entry.audit_id,
        created_at=format_timestamp(entry.created_at),
        operator=entry.operator,
        action=entry.action,
        target=entry.target,
        detail=entry.detail,
        prev_hash=GENESIS_PREV_HASH,
    )
    second = compute_entry_hash(
        audit_id=entry.audit_id,
        created_at=format_timestamp(entry.created_at),
        operator=entry.operator,
        action=entry.action,
        target=entry.target,
        detail=entry.detail,
        prev_hash=GENESIS_PREV_HASH,
    )
    assert first == second


# ── 篡改可见 ──────────────────────────────────────────────────────────


def test_tampering_with_detail_is_detected(repository) -> None:  # type: ignore[no-untyped-def]
    """改明细里的一个数字 ⇒ 散列对不上。"""
    for index in range(3):
        repository.save_admin_audit(_entry(index))

    _tamper_first_detail(repository)

    verification = verify_chain(_links(repository.list_admin_audit_chain()))
    assert verification.ok is False
    assert [item.kind for item in verification.breaks] == ["hash_mismatch"]


def test_tampering_with_operator_is_detected(repository) -> None:  # type: ignore[no-untyped-def]
    """改操作人 ⇒ 散列对不上。"""
    repository.save_admin_audit(_entry(0))
    repository.save_admin_audit(_entry(1))

    if isinstance(repository, InMemoryMemoryRepository):
        # 链条目是 frozen dataclass（防止业务代码误改）。要模拟「改库」，
        # 得绕过冻结 —— 这正是「改库」的性质：它不走业务代码。
        object.__setattr__(repository.admin_audit[0], "operator", "someone-else")
    else:

        async def _update() -> None:
            from sqlalchemy import update

            from thinkback.infra.database.models import AdminAuditRecord

            async with repository.session_factory() as session:
                await session.execute(
                    update(AdminAuditRecord)
                    .where(AdminAuditRecord.audit_id == "audit-0")
                    .values(operator="someone-else")
                )
                await session.commit()

        repository._run(_update())

    verification = verify_chain(_links(repository.list_admin_audit_chain()))
    assert verification.ok is False
    assert "hash_mismatch" in [item.kind for item in verification.breaks]


def test_removing_a_middle_entry_breaks_the_link(repository) -> None:  # type: ignore[no-untyped-def]
    """删掉中间一条 ⇒ 后面那条的 prev 接不上。"""
    for index in range(3):
        repository.save_admin_audit(_entry(index))

    if isinstance(repository, InMemoryMemoryRepository):
        repository.admin_audit.pop(1)
    else:

        async def _delete() -> None:
            from sqlalchemy import delete

            from thinkback.infra.database.models import AdminAuditRecord

            async with repository.session_factory() as session:
                await session.execute(
                    delete(AdminAuditRecord).where(AdminAuditRecord.audit_id == "audit-1")
                )
                await session.commit()

        repository._run(_delete())

    verification = verify_chain(_links(repository.list_admin_audit_chain()))
    assert verification.ok is False
    assert "prev_mismatch" in [item.kind for item in verification.breaks]


def test_recomputing_the_chain_does_not_match_the_anchor(tmp_path: Path) -> None:
    """**整链重算**是链挡不住的攻击 —— 锚能挡。

    这是本条 ADR 存在的理由：链只能查出「哪一条被改过」，重算整条链
    之后链身依然自洽。锚在库外，重算出来的链头签名对不上。
    """
    anchor_file = tmp_path / "anchor.jsonl"
    original = compute_entry_hash(
        audit_id="audit-0",
        created_at=format_timestamp(datetime(2026, 12, 31, 2, 0, 0, tzinfo=UTC)),
        operator="admin",
        action="memory.erase",
        target="user-0/MEMORY",
        detail={"affected_memories": 1},
        prev_hash=GENESIS_PREV_HASH,
    )
    append_anchor(anchor_file, head_hash=original, secret=_SECRET, entry_count=1)

    # 攻击者改内容后重算整条链 —— 链身自洽。
    tampered_detail = {"affected_memories": 999}
    tampered_hash = compute_entry_hash(
        audit_id="audit-0",
        created_at=format_timestamp(datetime(2026, 12, 31, 2, 0, 0, tzinfo=UTC)),
        operator="admin",
        action="memory.erase",
        target="user-0/MEMORY",
        detail=tampered_detail,
        prev_hash=GENESIS_PREV_HASH,
    )
    recomputed = [
        ChainLink(
            audit_id="audit-0",
            created_at=format_timestamp(datetime(2026, 12, 31, 2, 0, 0, tzinfo=UTC)),
            operator="admin",
            action="memory.erase",
            target="user-0/MEMORY",
            detail=tampered_detail,
            prev_hash=GENESIS_PREV_HASH,
            entry_hash=tampered_hash,
        )
    ]

    # 链身自洽 —— 重算之后确实看不出来。
    assert verify_chain(recomputed).ok is True

    # 但锚对不上。
    anchors = read_anchors(anchor_file)
    anchor = find_anchor_for_head(anchors, entry_count=1)
    assert anchor is not None
    verification = verify_chain(
        recomputed,
        anchor_head=anchor.head_hash,
        anchor_signature=anchor.signature,
        anchor_secret=_SECRET,
    )
    assert verification.ok is False
    assert "chain_head_mismatch" in [item.kind for item in verification.breaks]


# ── 锚 ────────────────────────────────────────────────────────────────


def test_anchor_signature_verifies_with_the_right_secret(tmp_path: Path) -> None:
    anchor_file = tmp_path / "anchor.jsonl"
    append_anchor(anchor_file, head_hash="head-1", secret=_SECRET, entry_count=1)

    anchors = read_anchors(anchor_file)
    assert len(anchors) == 1
    assert verify_anchor(anchors[0], secret=_SECRET) is True
    assert verify_anchor(anchors[0], secret=b"wrong-secret") is False


def test_anchor_appends_rather_than_replaces(tmp_path: Path) -> None:
    """锚是**追加**的 —— 覆盖会让旧锚消失，链头变动就看不出来了。"""
    anchor_file = tmp_path / "anchor.jsonl"
    append_anchor(anchor_file, head_hash="head-1", secret=_SECRET, entry_count=1)
    append_anchor(anchor_file, head_hash="head-2", secret=_SECRET, entry_count=2)

    anchors = read_anchors(anchor_file)
    assert [anchor.head_hash for anchor in anchors] == ["head-1", "head-2"]


def test_anchor_covers_the_chain_up_to_its_own_entry_count(tmp_path: Path) -> None:
    """锚覆盖「到它那条为止」的链 —— 窗口内的链头仍可核验。"""
    anchor_file = tmp_path / "anchor.jsonl"
    append_anchor(anchor_file, head_hash="head-1", secret=_SECRET, entry_count=1)
    append_anchor(anchor_file, head_hash="head-2", secret=_SECRET, entry_count=5)
    anchors = read_anchors(anchor_file)

    # 当前链有 3 条 ⇒ 落在两条锚之间 ⇒ 覆盖它的是更早那条。
    assert find_anchor_for_head(anchors, entry_count=3).head_hash == "head-1"  # type: ignore[union-attr]
    # 当前链有 10 条 ⇒ 最新的锚覆盖它。
    assert find_anchor_for_head(anchors, entry_count=10).head_hash == "head-2"  # type: ignore[union-attr]
    # 当前链比所有锚都短 ⇒ 没有锚覆盖。
    assert find_anchor_for_head(anchors, entry_count=0) is None


def test_anchor_without_secret_is_refused(tmp_path: Path) -> None:
    """没有密钥 ⇒ 拒绝锚定 —— 空密钥等于没有签名。"""
    anchor_file = tmp_path / "anchor.jsonl"
    with pytest.raises(ValueError, match="secret"):
        append_anchor(anchor_file, head_hash="head-1", secret=b"", entry_count=1)


def test_missing_anchor_file_reads_as_empty_not_error(tmp_path: Path) -> None:
    """还没锚定过是正常状态，不是错误。"""
    assert read_anchors(tmp_path / "nope.jsonl") == []


# ── 核验口径 ──────────────────────────────────────────────────────────


def test_verification_without_anchor_is_unverifiable_not_verified(
    repository, tmp_path: Path
) -> None:  # type: ignore[no-untyped-def]
    """**核不了 ≠ 核过了**：无锚时结论必须是 unverifiable。

    这是本条 ADR 最容易被写错的地方 —— 链身自洽很容易被当成「通过」。
    """
    from thinkback.cli.verify_audit import build_audit_report

    for index in range(2):
        repository.save_admin_audit(_entry(index))

    report = build_audit_report(repository)
    assert report["chain_self_consistent"] is True
    assert report["anchored"] is False
    assert report["status"] == "unverifiable"


def test_verification_with_matching_anchor_is_verified(repository, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    from thinkback.cli.verify_audit import build_audit_report

    for index in range(2):
        repository.save_admin_audit(_entry(index))

    chain = repository.list_admin_audit_chain()
    anchor_file = tmp_path / "anchor.jsonl"
    append_anchor(
        anchor_file,
        head_hash=chain[-1].entry_hash,
        secret=_SECRET,
        entry_count=len(chain),
    )

    report = build_audit_report(repository, anchor_file=anchor_file, anchor_secret=_SECRET)
    assert report["status"] == "verified"
    assert report["anchored"] is True
    assert report["signature_verified"] is True
    assert report["breaks"] == []


def test_verification_detects_tampered_entry(repository, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    from thinkback.cli.verify_audit import build_audit_report

    for index in range(2):
        repository.save_admin_audit(_entry(index))

    chain = repository.list_admin_audit_chain()
    anchor_file = tmp_path / "anchor.jsonl"
    append_anchor(
        anchor_file,
        head_hash=chain[-1].entry_hash,
        secret=_SECRET,
        entry_count=len(chain),
    )

    # 改库里的一条内容（模拟「改库后没重算链」）。
    _tamper_first_detail(repository)

    report = build_audit_report(repository, anchor_file=anchor_file, anchor_secret=_SECRET)
    assert report["status"] == "tampered"
    assert any(item["kind"] == "hash_mismatch" for item in report["breaks"])


# ── 时间戳规范 ────────────────────────────────────────────────────────


def test_timestamp_formatting_is_stable_across_timezone_representations() -> None:
    """同一个时刻，naive 与 aware 两种表示必须格式化成同一个字符串。

    写入侧拿调用方的 datetime，读取侧拿数据库返回的 datetime —— 两者
    的时区表示可能不同。不归一的话散列对不上 ⇒ **误报被篡改**。
    """
    aware = datetime(2026, 12, 31, 2, 0, 0, tzinfo=UTC)
    naive = datetime(2026, 12, 31, 2, 0, 0)

    assert format_timestamp(aware) == format_timestamp(naive)
    assert format_timestamp(aware).endswith("Z")
    assert format_timestamp(aware).count(".") == 1


def test_timestamp_formatting_keeps_microsecond_precision() -> None:
    """微秒精度固定 6 位 —— 少一位散列就对不上。"""
    value = datetime(2026, 12, 31, 2, 0, 0, 123456, tzinfo=UTC)
    assert format_timestamp(value) == "2026-12-31T02:00:00.123456Z"


def test_timestamp_formatting_normalizes_a_non_utc_offset_to_utc() -> None:
    """带非零时区偏移的 aware datetime 必须被归一到 UTC。

    为什么这条不能省：上面那条用例拿的是 **UTC 的 aware** 与 **naive**。
    在 **UTC 机器**（CI runner 就是 UTC）上，``astimezone(UTC)`` 是空操作，
    于是「把 +08:00 的时刻换算成 UTC」这一步**根本没有被验证过** ——
    少了 ``astimezone`` 的变异体在那台机器上照样存活。变异审计实测：
    这条断言不在时，``audit_chain`` 有两个变异体只在 UTC 机器上存活。

    用一个**非 UTC 的偏移**做断言 ⇒ 换算动作在任何机器上都是可观测的。
    """
    plus_eight = datetime(2026, 12, 31, 10, 0, 0, tzinfo=timezone(timedelta(hours=8)))

    # 10:00+08:00 就是 02:00Z —— 归一后必须落回 UTC 的那个时刻。
    assert format_timestamp(plus_eight) == "2026-12-31T02:00:00.000000Z"


def test_timestamp_formatting_treats_a_naive_value_as_utc() -> None:
    """naive datetime 按 UTC 解释 —— 不受**运行机器的本地时区**影响。

    ``replace(tzinfo=UTC)`` 与「按本地时区解释」在 UTC 机器上等价，在
    UTC+8 机器上不等价。仓库里所有写入点都用 ``datetime.now(UTC)``，
    naive 只可能来自测试或第三方调用方；把 naive 当 UTC 是通行约定，
    这条断言把它钉死。
    """
    naive = datetime(2026, 12, 31, 2, 0, 0)

    assert format_timestamp(naive) == "2026-12-31T02:00:00.000000Z"


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="需要 POSIX tzset 才能切换进程时区")
def test_naive_timestamp_stays_utc_even_when_the_machine_is_not(monkeypatch: pytest.MonkeyPatch) -> None:
    """把进程时区换成一个非 UTC 的偏移，naive 的归一结果**不能变**。

    为什么必须换时区：``format_timestamp`` 对 naive 的处理有三种可能的
    错误实现 —— 按本地时区解释、剥掉时区、转成本地时区。在 **UTC 机器**
    （CI runner 就是 UTC）上，这三者的输出与正确实现**逐字节相同** ⇒
    任何只断言「输出字符串」的测试都杀不掉它们。变异审计实测：在 UTC
    机器上 ``audit_chain`` 有三个这样的存活体，而本地开发机（UTC+8）上是
    死的 —— 门禁因此在两台机器上给出不同结论。

    换掉进程时区，「本地时区解释」这件事才变成可观测的。
    """
    naive = datetime(2026, 12, 31, 2, 0, 0)
    plus_eight = datetime(2026, 12, 31, 10, 0, 0, tzinfo=timezone(timedelta(hours=8)))
    expected = "2026-12-31T02:00:00.000000Z"
    original_tz = os.environ.get("TZ")

    try:
        monkeypatch.setenv("TZ", "Asia/Shanghai")
        time.tzset()
        assert (
            format_timestamp(naive) == expected
        ), "naive 必须按 UTC 解释，不能按本地时区解释"
        # aware 输入：10:00+08:00 就是 02:00Z。归一必须是「换算到 UTC」，
        # 不能是「转成本地时区」—— 后者在 UTC 机器上与前者输出相同，
        # 只有换掉进程时区才区分得开。
        assert (
            format_timestamp(plus_eight) == expected
        ), "aware 必须换算到 UTC，不能转成本地时区"

        monkeypatch.setenv("TZ", "America/New_York")
        time.tzset()
        assert (
            format_timestamp(naive) == expected
        ), "naive 必须按 UTC 解释，不能按本地时区解释"
        assert (
            format_timestamp(plus_eight) == expected
        ), "aware 必须换算到 UTC，不能转成本地时区"
    finally:
        # tzset 改的是**进程全局**的时区 ⇒ 必须还原，否则后面的用例
        # 在别的时区下跑（顺序不同 ⇒ 结果不同 ⇒ 偶发红）。
        if original_tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = original_tz
        time.tzset()


# ── 密钥读取 ──────────────────────────────────────────────────────────


def test_anchor_secret_can_be_read_from_a_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    secret_file = tmp_path / "secret.txt"
    secret_file.write_text("s3cret\n", encoding="utf-8")
    monkeypatch.setenv("MEMORY_AUDIT_ANCHOR_SECRET", f"file:{secret_file}")

    assert load_secret_from_env() == b"s3cret"


def test_anchor_secret_is_empty_when_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MEMORY_AUDIT_ANCHOR_SECRET", raising=False)
    assert load_secret_from_env() == b""


@pytest.mark.parametrize(
    "raw",
    [
        "0123456789abcdef0123456789abcdef",  # 恰好也是合法 hex —— 真踩过的坑
        "s3cret-with-dashes",
        "中文密钥也可以",
    ],
)
def test_config_secret_and_env_secret_decode_identically(
    raw: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """**端到端抓到的真 bug 回归**：配置与核验器必须用同一个解码口径。

    事故过程：核验器原来写「看起来像 hex 就按 hex 解，否则按原文」。于是一个
    32 字符的密钥 ``0123456789abcdef0123456789abcdef`` 恰好也是合法 hex：
    - 配置侧按 utf-8 解 ⇒ 32 字节；
    - 核验器侧按 hex 解 ⇒ 16 字节。
    两边算出不同 HMAC ⇒ **链没动却报「锚签名不匹配 / 被篡改」**。

    端到端实测中，场景 1（未改动的链 + 有锚 + 有密钥）因此报 `tampered`。
    """
    from thinkback.domain.audit_anchor import parse_secret

    monkeypatch.setenv("MEMORY_AUDIT_ANCHOR_SECRET", raw)
    assert load_secret_from_env() == parse_secret(raw)
    assert load_secret_from_env() == raw.encode("utf-8")


def test_explicit_hex_prefix_decodes_hex(monkeypatch: pytest.MonkeyPatch) -> None:
    """``hex:`` 前缀显式声明编码 —— 无歧义。"""
    monkeypatch.setenv("MEMORY_AUDIT_ANCHOR_SECRET", "hex:6e6f7079")
    assert load_secret_from_env() == b"nopy"


def test_anchor_signature_is_deterministic() -> None:
    assert sign_anchor("head-1", secret=_SECRET) == sign_anchor("head-1", secret=_SECRET)
    assert sign_anchor("head-1", secret=_SECRET) != sign_anchor("head-2", secret=_SECRET)


# ---------------------------------------------------------------------------
# 以下断言来自变异审计（mutmut 对 audit_chain 跑出的存活体）：
# 早期测试只断言 `tampered == True`，于是 `ChainBreak(...)` 整个变成 `None`
# 的变异体照样存活（breaks 非空即判真）。现在**每条断言 breaks 的内容**：
# 类型、条数、kind、audit_id，以及返回体的 head_hash / anchor_signature。
# ---------------------------------------------------------------------------


def _link(
    audit_id: str,
    *,
    prev_hash: str = GENESIS_PREV_HASH,
    operator: str = "alice",
    action: str = "a",
    detail: dict | None = None,
) -> ChainLink:
    ts = "2026-12-31T00:00:00.000000Z"
    d = detail if detail is not None else {"k": 1}
    h = compute_entry_hash(
        audit_id=audit_id,
        created_at=ts,
        operator=operator,
        action=action,
        target="t",
        detail=d,
        prev_hash=prev_hash,
    )
    return ChainLink(
        audit_id=audit_id,
        created_at=ts,
        operator=operator,
        action=action,
        target="t",
        detail=d,
        prev_hash=prev_hash,
        entry_hash=h,
    )


def test_canonical_payload_contract_is_exact_json() -> None:
    """钉死 canonical_payload 的每个键名与序列化参数。

    存活体来源：`XXaudit_idXX`、删除 `sort_keys`、`ensure_ascii=True` 等。
    这些改的都是**散列输入的字节** —— 任何一处变了都会让写入侧与校验侧
    算出不同散列。
    """
    from thinkback.domain.audit_chain import canonical_payload

    payload = canonical_payload(
        audit_id="id-1",
        created_at="2026-12-31T00:00:00.000000Z",
        operator="操作员甲",
        action="govern.erase",
        target="mem/1",
        detail={"说明": "已删除"},
        prev_hash="ab" * 32,
    )
    assert payload == (
        '{"action":"govern.erase","audit_id":"id-1",'
        '"created_at":"2026-12-31T00:00:00.000000Z","detail":{"说明":"已删除"},'
        '"operator":"操作员甲","prev_hash":"' + "ab" * 32 + '","target":"mem/1"}'
    )


def test_chinese_detail_hash_uses_utf8_and_not_ascii_escape() -> None:
    """中文 detail 的散列必须等价于 UTF-8 原文（`ensure_ascii` 不能变 True）。"""
    import hashlib

    from thinkback.domain.audit_chain import _DOMAIN, _SEPARATOR, canonical_payload

    common = {
        "audit_id": "x",
        "created_at": "2026-12-31T00:00:00.000000Z",
        "operator": "张三",
        "action": "govern.erase",
        "target": "记忆/甲",
        "prev_hash": GENESIS_PREV_HASH,
    }
    payload = canonical_payload(**common, detail={"原因": "重复"})
    assert "原因" in payload
    assert "\\u539f" not in payload

    expected = hashlib.sha256(
        _DOMAIN.encode("utf-8") + _SEPARATOR.encode("utf-8") + payload.encode("utf-8")
    ).hexdigest()
    assert compute_entry_hash(**common, detail={"原因": "重复"}) == expected


def test_non_json_native_values_in_detail_do_not_crash_hashing() -> None:
    """detail 里出现 datetime / UUID 时仍必须算得出散列（兜底 repr）。"""
    from uuid import uuid4

    h = compute_entry_hash(
        audit_id="x",
        created_at="2026-12-31T00:00:00.000000Z",
        operator="op",
        action="act",
        target="t",
        detail={"when": datetime(2026, 1, 1, tzinfo=UTC), "id": uuid4()},
        prev_hash=GENESIS_PREV_HASH,
    )
    assert len(h) == 64


def test_non_json_native_values_are_distinct_in_hash_input() -> None:
    """两个不同的非 JSON 值必须散列成**不同**的值。

    杀掉 `repr(value)` → `repr(None)` 的变异体：那样写的话，detail 里任何
    datetime / UUID 都会被当成 `None` 处理 —— 改了一条审计里的时间戳，
    散列纹丝不动，篡改就查不出来。
    """
    common = {
        "audit_id": "x",
        "created_at": "2026-12-31T00:00:00.000000Z",
        "operator": "op",
        "action": "act",
        "target": "t",
        "prev_hash": GENESIS_PREV_HASH,
    }
    h1 = compute_entry_hash(**common, detail={"when": datetime(2026, 1, 1, tzinfo=UTC)})
    h2 = compute_entry_hash(**common, detail={"when": datetime(2026, 6, 1, tzinfo=UTC)})
    assert h1 != h2

    from uuid import UUID

    u1 = compute_entry_hash(**common, detail={"id": UUID(int=1)})
    u2 = compute_entry_hash(**common, detail={"id": UUID(int=2)})
    assert u1 != u2


def test_format_timestamp_converts_non_utc_timezones_and_treats_naive_as_utc() -> None:
    """非 UTC 时区必须**换算**到 UTC（不是替换 tzinfo 标签）；naive 按 UTC 解释。"""
    from datetime import timedelta, timezone

    cst = timezone(timedelta(hours=8))
    assert format_timestamp(datetime(2026, 1, 1, 8, 30, 15, 123, tzinfo=cst)) == (
        "2026-01-01T00:30:15.000123Z"
    )
    assert format_timestamp(datetime(2026, 1, 1, 8, 30)) == "2026-01-01T08:30:00.000000Z"
    assert format_timestamp("2026-01-01T00:00:00.000000Z") == "2026-01-01T00:00:00.000000Z"


def test_hash_mismatch_break_is_a_chain_break_on_the_tampered_entry() -> None:
    """`ChainBreak` 不能被替换成 `None`；报错归属必须是出事的那一条。"""
    a = _link("first")
    b = _link("second", prev_hash=a.entry_hash)
    broken_b = replace(b, operator="mallory")
    result = verify_chain([a, broken_b])

    assert result.tampered
    assert len(result.breaks) == 1
    br = result.breaks[0]
    assert isinstance(br, ChainBreak)
    assert br.kind == "hash_mismatch"
    assert br.audit_id == "second"
    assert br.detail
    assert result.checked == 2


def test_genesis_mismatch_break_is_a_chain_break_on_the_first_entry() -> None:
    g = _link("first", prev_hash="f" * 64)
    res = verify_chain([g])
    gb = [b for b in res.breaks if b.kind == "genesis_mismatch"]
    assert len(gb) == 1
    assert isinstance(gb[0], ChainBreak)
    assert gb[0].audit_id == "first"
    assert gb[0].detail


def test_prev_mismatch_break_reports_the_offending_entry() -> None:
    """中间断链：报错的 audit_id 是「prev 对不上」的那条。"""
    a = _link("a")
    b = _link("b", prev_hash="0" * 64)
    res = verify_chain([a, b])
    assert [x.kind for x in res.breaks] == ["prev_mismatch"]
    assert isinstance(res.breaks[0], ChainBreak)
    assert res.breaks[0].audit_id == "b"
    assert res.breaks[0].detail


def test_anchor_signature_branch_requires_all_three_inputs_and_anchors_on_last_entry() -> None:
    """签名校验：三个参数缺一不可；断点挂在末条；返回体带回原锚签名与链头。"""
    a = _link("only")
    secret = b"k" * 32
    good_sig = sign_anchor(a.entry_hash, secret=secret)
    bad_sig = "0" * 64

    ok = verify_chain(
        [a], anchor_head=a.entry_hash, anchor_signature=good_sig, anchor_secret=secret
    )
    assert ok.ok is True
    assert ok.breaks == ()
    assert ok.head_hash == a.entry_hash
    assert ok.anchor_signature == good_sig

    bad = verify_chain(
        [a], anchor_head=a.entry_hash, anchor_signature=bad_sig, anchor_secret=secret
    )
    assert bad.ok is False
    assert len(bad.breaks) == 1
    br = bad.breaks[0]
    assert isinstance(br, ChainBreak)
    assert br.kind == "anchor_mismatch"
    assert br.audit_id == "only"
    assert br.detail
    assert bad.head_hash == a.entry_hash

    # 空链 + 坏签名：audit_id 应为空串，不能因为 links[-1] 越界抛异常
    empty_bad = verify_chain([], anchor_head="h", anchor_signature=bad_sig, anchor_secret=secret)
    assert any(b.kind == "anchor_mismatch" and b.audit_id == "" for b in empty_bad.breaks)
    assert empty_bad.head_hash == GENESIS_PREV_HASH

    # 参数给一半：一律**不做**签名校验、不抛异常
    for kwargs in (
        {"anchor_signature": bad_sig, "anchor_secret": secret},
        {"anchor_head": a.entry_hash, "anchor_secret": secret},
        {"anchor_head": a.entry_hash, "anchor_signature": bad_sig},
        {"anchor_signature": bad_sig},
        {"anchor_secret": secret},
    ):
        res = verify_chain([a], **kwargs)
        assert [b.kind for b in res.breaks if b.kind == "anchor_mismatch"] == [], kwargs


def test_head_hash_is_last_entry_and_rewritten_chain_against_anchor_is_reported() -> None:
    """链头取末条；链自洽但与锚不符时，报 chain_head_mismatch 并给出结构化断点。"""
    a = _link("a")
    b = _link("b", prev_hash=a.entry_hash)
    res = verify_chain([a, b])
    assert res.head_hash == b.entry_hash

    other = compute_entry_hash(
        audit_id="z",
        created_at="2026-12-31T00:00:00.000000Z",
        operator="o",
        action="a",
        target="t",
        detail={},
        prev_hash="",
    )
    anchored = verify_chain([a, b], anchor_head=other)
    assert anchored.tampered
    assert [x.kind for x in anchored.breaks] == ["chain_head_mismatch"]
    assert isinstance(anchored.breaks[0], ChainBreak)
    assert anchored.breaks[0].audit_id == "b"
    assert anchored.breaks[0].detail
