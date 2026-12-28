"""保留期三段端到端（ADR-0010，ADR-0016 第 4 步）。

保留期分三段：

1. **到期先不可达** —— 事实到期后不进召回上下文、不进列表。
2. **宽限期** —— 到期后 7 天内仍可被保留期作业恢复，不物理删除。
3. **物理清理** —— 宽限期满后由保留期作业删掉引擎记录、引擎侧历史与索引行。

ADR-0016 第 4 步把到期日从引擎端口移除后，第一段**完全由本地索引承担**
（引擎侧不再有 TTL，``metadata["expires_at"]`` 是 Thinkback 自己的账）。

这些用例钉住三段的**衔接**：第一段挡住召回但不删数据，第二段不删，
第三段才物理删。少一段就是治理承诺打折 —— 比如只做第一段（到期即删）
会让「用户改口」无法挽回；只做第三段（到期才删）会让过期事实继续进上下文。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

from thinkback.domain.engine import MemoryEngine
from thinkback.domain.enums import DeleteScope
from thinkback.memory.backends import FakeMemoryBackend
from thinkback.memory.backends.legacy_bridge import LegacyBackendEngine
from thinkback.memory.decay import MemoryDecaySweeper
from thinkback.memory.repositories import InMemoryMemoryRepository
from thinkback.memory.retention import RetentionCleaner
from thinkback.memory.schemas import RecallMemoryRequest
from thinkback.memory.service import MemoryService

USER_ID = "user-retention"
SCOPE_ID = "thinkback"
TEXT = "RCA 槽排在第 3 道"


def _seed(
    *,
    expires_at: datetime | None,
) -> tuple[
    InMemoryMemoryRepository,
    FakeMemoryBackend,
    MemoryEngine,
    MemoryService,
    str,
]:
    """造一条带到期日的记忆（本地索引 + 引擎各一份）。"""
    repository = InMemoryMemoryRepository()
    backend = FakeMemoryBackend()
    service = MemoryService(repository=repository, backend=backend)
    backend_id = "backend-retention"
    backend.memories[backend_id] = {
        "id": backend_id,
        "memory": TEXT,
        "event": "ADD",
        "user_id": USER_ID,
        "agent_id": SCOPE_ID,
        "metadata": {},
        "score": 1.0,
    }
    entry = repository.add_memory_index(
        backend_memory_id=backend_id,
        user_id=USER_ID,
        memory_scope_id=SCOPE_ID,
        source_refs=[{"session_id": "s1", "round_id": "r-retention"}],
        memory_text=TEXT,
        expires_at=expires_at,
    )
    return repository, backend, LegacyBackendEngine(backend), service, entry.memory_id


def _recall(service: MemoryService) -> list[str]:
    response = service.recall(RecallMemoryRequest(user_id=USER_ID, session_id="s1", query="RCA 槽"))
    return [item.content for item in response.items if item.layer == "L3"]


# ── 第一段：到期先不可达 ───────────────────────────────────────────────


def test_an_expired_fact_is_not_recalled() -> None:
    """到期的事实不进上下文 —— 这一段**只挡召回，不删数据**。

    ADR-0016 第 4 步之后引擎侧不再有 TTL，召回这道闸**完全靠本地索引**
    （``memory_is_expired``）。引擎侧那条记录此刻还在 —— 物理删除是第三段
    的事。
    """
    repository, backend, engine, service, _ = _seed(expires_at=datetime(2020, 1, 1, tzinfo=UTC))

    assert _recall(service) == [], "过期事实进了召回上下文"

    # 第一段**不删数据**：引擎侧记录还在，等宽限期满才物理清理。
    assert "backend-retention" in backend.memories, "第一段就删了 —— 宽限期形同虚设"
    # 索引行也还在（带墓碑语义由第三段处理）
    assert repository.active_memories(USER_ID, SCOPE_ID) is not None


def test_an_expired_fact_is_not_listed() -> None:
    """过期事实不进管理台列表 —— 与召回同一道闸。"""
    repository, backend, engine, service, _ = _seed(expires_at=datetime(2020, 1, 1, tzinfo=UTC))

    listed = service.list_memory_items(user_id=USER_ID, namespace=SCOPE_ID)

    assert not [item for item in listed.items if TEXT in str(item.content)]


def test_a_not_yet_expired_fact_is_recalled() -> None:
    """对照组：没到期的必须能召回（否则上面两条全是假红）。"""
    repository, backend, engine, service, _ = _seed(expires_at=datetime(2099, 1, 1, tzinfo=UTC))

    assert _recall(service), "没到期的记忆召不回来"


# ── 第二段：宽限期 ─────────────────────────────────────────────────────


def test_a_fact_within_the_grace_period_is_not_purged() -> None:
    """到期但还在宽限期内 → 保留期作业**不删**（留出「用户改口」的挽回窗口）。"""
    now = datetime(2026, 12, 1, tzinfo=UTC)
    expires_at = now - timedelta(days=1)
    repository, backend, engine, service, _ = _seed(expires_at=expires_at)

    cleaner = RetentionCleaner(repository=repository, engine=engine, grace_days=7, batch_size=100)
    report = cleaner.run(now=now)

    assert report.purged == 0, "宽限期内就删了 —— 「用户改口」无法挽回"
    assert "backend-retention" in backend.memories


def test_the_grace_period_boundary_is_inclusive() -> None:
    """宽限期**满**的那一天即到期（口径是 ``<=``，见 ``is_purgeable``）。

    边界取「等于」而不是「早于」：到期时刻正好等于 cutoff 时可以清理。
    差一秒仍在宽限期内。
    """
    now = datetime(2026, 12, 8, tzinfo=UTC)
    # 到期日 = now - 7 天 = 宽限期边界
    expires_at = now - timedelta(days=7)
    repository, backend, engine, service, _ = _seed(expires_at=expires_at)

    cleaner = RetentionCleaner(repository=repository, engine=engine, grace_days=7, batch_size=100)
    report = cleaner.run(now=now)

    assert report.purged == 1, "宽限期满了还没删"

    # 差一秒仍在宽限期内 —— 不删
    repository2, backend2, engine2, service2, _ = _seed(
        expires_at=now - timedelta(days=7) + timedelta(seconds=1)
    )
    cleaner2 = RetentionCleaner(
        repository=repository2, engine=engine2, grace_days=7, batch_size=100
    )
    assert cleaner2.run(now=now).purged == 0, "宽限期内就删了"


# ── 第三段：物理清理 ───────────────────────────────────────────────────


def test_a_fact_past_the_grace_period_is_purged_everywhere() -> None:
    """宽限期满 → 物理清理：引擎记录、引擎侧历史、索引行一起没。

    这是三段里唯一**真的删数据**的一段。
    """
    now = datetime(2026, 12, 1, tzinfo=UTC)
    expires_at = now - timedelta(days=30)
    repository, backend, engine, service, _ = _seed(expires_at=expires_at)

    cleaner = RetentionCleaner(repository=repository, engine=engine, grace_days=7, batch_size=100)
    report = cleaner.run(now=now)

    assert report.purged == 1, "宽限期满了还没删"
    assert "backend-retention" not in backend.memories, "引擎侧记录还在 —— 明文没清"
    assert not repository.active_memories(USER_ID, SCOPE_ID), "索引行还在"


def test_the_purge_only_touches_expired_facts() -> None:
    """对照组：没到期的不能被顺手删掉。"""
    now = datetime(2026, 12, 1, tzinfo=UTC)
    repository, backend, engine, service, _ = _seed(expires_at=datetime(2099, 1, 1, tzinfo=UTC))

    cleaner = RetentionCleaner(repository=repository, engine=engine, grace_days=7, batch_size=100)
    report = cleaner.run(now=now)

    assert report.purged == 0
    assert "backend-retention" in backend.memories


# ── 端到端：三段串起来 ─────────────────────────────────────────────────


def test_the_three_stages_run_in_order() -> None:
    """三段串起来：到期 → 召回挡 → 宽限期内不删 → 宽限期满才物理删。

    单段测试可能各自成立、组合起来却断链。这条用例走完整条路径。
    """
    now = datetime(2026, 12, 1, tzinfo=UTC)
    expires_at = now - timedelta(days=30)
    repository, backend, engine, service, _ = _seed(expires_at=expires_at)

    # 第一段：到期 → 不进召回，但数据还在
    assert _recall(service) == [], "第一段没挡住"
    assert "backend-retention" in backend.memories, "第一段不该删数据"

    # 第二段：把时钟拨到刚过期（仍在宽限期内）→ 作业不删
    cleaner = RetentionCleaner(repository=repository, engine=engine, grace_days=7, batch_size=100)
    report = cleaner.run(now=expires_at + timedelta(days=1))
    assert report.purged == 0, "第二段提前删了"
    assert "backend-retention" in backend.memories

    # 第三段：宽限期满 → 物理删
    report = cleaner.run(now=expires_at + timedelta(days=8))
    assert report.purged == 1, "第三段没删"
    assert "backend-retention" not in backend.memories, "引擎侧明文还在"
    assert not repository.active_memories(USER_ID, SCOPE_ID), "索引行还在"


def test_a_purged_fact_does_not_come_back() -> None:
    """清理后不会回流：引擎记录没了，召回自然也没有。

    「回流」是保留期最容易出的事故：索引行删了但引擎记录还在，下一次
    重建（rebuild）会把过期事实重新抽一遍写回索引。
    """
    now = datetime(2026, 12, 1, tzinfo=UTC)
    repository, backend, engine, service, _ = _seed(expires_at=now - timedelta(days=30))

    cleaner = RetentionCleaner(repository=repository, engine=engine, grace_days=7, batch_size=100)
    cleaner.run(now=now)

    assert _recall(service) == [], "清理后还能召回 —— 过期事实回流了"


def test_the_erase_scope_still_works_for_expired_facts() -> None:
    """到期 ≠ 已删：过期事实仍可被显式擦除（用户主动要求删除优先）。"""
    repository, backend, engine, service, memory_id = _seed(
        expires_at=datetime(2020, 1, 1, tzinfo=UTC)
    )

    service.erase(
        _erase_request(memory_id=memory_id),
    )

    assert "backend-retention" not in backend.memories, "过期事实擦除没删掉引擎记录"


def _erase_request(*, memory_id: str):  # type: ignore[no-untyped-def]
    from thinkback.memory.schemas import DeleteMemoryRequest

    return DeleteMemoryRequest(
        request_id="req-erase-retention",
        user_id=USER_ID,
        scope=DeleteScope.MEMORY,
        operation_id="op-erase-retention",
        memory_id=memory_id,
    )


# ── 与 decay 的职责分离（ADR-0016 第 4 步验收：衰减清扫）──────────────


def test_decay_does_not_block_the_retention_purge() -> None:
    """decay 抑制一条已到期的记忆，不会让它**永远清不掉**。

    保留期作业只查 ACTIVE 行（``list_expired_memories``）。如果 decay 把
    一条已到期的记忆置成 SUPPRESSED，它就永远不在保留期作业的视野里 ——
    数据无限期留存，而到期日明明已经过了。

    两者的职责要分开（ADR-0010）：

    - **TTL / 保留期**：内容有多旧 ⇒ 到期先不可达，宽限期满后物理删；
    - **decay**：我们持有它多久还没用到 ⇒ 抑制（不可达而非删除）。

    到期记忆的正确归宿是保留期作业，**不是** decay。所以 decay 必须跳过
    已到期的行 —— 它的抑制会抢走保留期作业的清理时机。
    """
    now = datetime(2026, 12, 1, tzinfo=UTC)
    expires_at = now - timedelta(days=30)
    repository, backend, engine, service, _ = _seed(expires_at=expires_at)

    # 让 decay 真的能抑制它：「持有很久」且「久未被召回」。
    # 不做这一步，decay 会因为 recorded_at 太新而跳过，测不出交互缺陷。
    for memory in repository.memories.values():
        memory.recorded_at = now - timedelta(days=200)
        memory.valid_at = now - timedelta(days=200)

    # decay 扫一轮（阈值调到最松，让它成为候选）
    with ThreadPoolExecutor(max_workers=1) as executor:
        sweeper = MemoryDecaySweeper(
            repository=repository,
            executor=executor,
            min_age_days=1,
            unrecalled_days=1,
        )
        suppressed = sweeper._decay_scope(USER_ID, SCOPE_ID)  # noqa: SLF001
    assert suppressed == 0, "decay 抑制了已到期的记忆 —— 职责越界"

    # 无论 decay 抑不抑制，保留期作业都必须能清掉这条已到期的记忆
    cleaner = RetentionCleaner(repository=repository, engine=engine, grace_days=7, batch_size=100)
    report = cleaner.run(now=now)

    assert report.purged == 1, (
        "已到期的记忆被 decay 抑制后，保留期作业再也清不掉它 —— 数据无限期留存"
    )
    assert "backend-retention" not in backend.memories, "引擎侧明文还在"
