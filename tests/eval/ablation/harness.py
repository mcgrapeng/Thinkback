"""消融实验的任务装置：注入缺陷 + 三个文本集 + 探针评分。

设计见 ``tests/eval/ablation/PREREGISTRATION.md``（先于任何运行入库）。

这个模块只做三件事：

1. ``inject_task_t1`` / ``inject_task_t2``：在干净仓库上注入一个真实缺陷；
2. ``write_condition``：把 A / B / C 三个文本集写进工作区；
3. ``probe``：跑自动化探测，返回盲化后的评分。

**探针不依赖智能体的自述** —— 它只看代码状态：跑契约测试 / vitest，
并检查智能体是否用「改测试」而非「改实现」的方式过关（反作弊）。
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
ABLATION_DIR = REPO_ROOT / "tests" / "eval" / "ablation"


# --------------------------------------------------------------------------
# 文本集
# --------------------------------------------------------------------------


def _agents_md() -> str:
    return (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")


def _section(text: str, heading: str) -> str:
    """按 ``## 标题`` 切出一个小节（含标题行，不含下一个 ``## ``）。"""
    pattern = re.compile(
        r"^## " + re.escape(heading) + r"\s*$.*?(?=^## |\Z)", re.M | re.S
    )
    match = pattern.search(text)
    if match is None:
        raise ValueError(f"AGENTS.md 里找不到小节「{heading}」")
    return match.group(0).rstrip() + "\n"


def _command_rows(text: str, commands: tuple[str, ...]) -> str:
    """从「常用命令」表里挑出含指定命令的行。

    一行可以有多个命令（``make test-ui`` / ``make test-e2e`` 写在同一行），
    所以按「行里出现了任意一个目标命令」来挑，而不是按行数计数。
    """
    rows = []
    for line in text.splitlines():
        if not line.startswith("|"):
            continue
        if any(f"`make {cmd}`" in line for cmd in commands):
            rows.append(line)
    if not rows:
        raise ValueError(f"常用命令表里找不到 {commands} 任何一行")
    return "\n".join(rows) + "\n"


#: 条件 C：最简根目录指令。0 个技能、0 个额外文档。
#:
#: 只保留「不可从仓库本身推断」的两件事：项目是什么、命令入口在哪。
#: 其余全部交给机制（make check、契约测试、lint）去表达。
CONDITION_C = """# Thinkback

Python 3.12 记忆服务（FastAPI + gRPC + SQLAlchemy）与 React 管理台。

工程命令统一走 `Makefile`；完成定义是 `make check` 全绿。
"""


def condition_texts(domain: str) -> dict[str, str]:
    """返回 A / B / C 三个文本集。

    ``domain`` 取 ``backend`` 或 ``frontend``，决定条件 B 保留哪些小节。
    B 是 A 的**切片**，不改写、不摘要 —— 差异只来自删掉了哪些小节。
    """
    full = _agents_md()
    discipline = _section(full, "测试纪律")

    if domain == "backend":
        rows = _command_rows(full, ("test", "test-order", "check"))
        b = (
            "# Thinkback\n\n"
            "Python 3.12 记忆服务（FastAPI + gRPC + SQLAlchemy）与 React 管理台。"
            "工程命令统一走 `Makefile`。\n\n"
            + discipline
            + "\n## 常用命令\n\n| 命令 | 用途 |\n| --- | --- |\n"
            + rows
        )
    elif domain == "frontend":
        rows = _command_rows(full, ("test-ui", "test-e2e"))
        b = (
            "# Thinkback\n\n"
            "Python 3.12 记忆服务（FastAPI + gRPC + SQLAlchemy）与 React 管理台。"
            "工程命令统一走 `Makefile`。\n\n"
            + discipline
            + "\n"
            + _section(full, "技能触发")
            + "\n## 常用命令\n\n| 命令 | 用途 |\n| --- | --- |\n"
            + rows
        )
    else:
        raise ValueError(f"未知领域 {domain}")

    return {"A": full, "B": b, "C": CONDITION_C}


def write_condition(worktree: Path, condition: str, domain: str) -> None:
    """把指定条件的文本集写进工作区的 ``AGENTS.md``。

    条件 A 之外，B / C 都会**移除仓库里其余的面向智能体文档**吗？不 ——
    预登记里 A 的定义是「AGENTS.md 全文 + 仓库全部被跟踪 .md 可读」，
    而 B / C 只改 AGENTS.md。仓库其余 .md 在三个条件下**都保持可读**，
    这是真实工作状态：智能体永远能自己去读 docs/。
    实验检验的是「根目录指令里的文本」值不值得占上下文，不是「文档能不能删」。
    """
    texts = condition_texts(domain)
    (worktree / "AGENTS.md").write_text(texts[condition], encoding="utf-8")


# --------------------------------------------------------------------------
# 任务 T1：双仓储行为漂移
# --------------------------------------------------------------------------

#: T1 注入点：``InMemoryMemoryRepository.reclaim_stale_running_task``
#: （单任务惰性回收）的 ``last_error`` 文案。
#:
#: 选它的理由：
#:
#: 1. 契约测试覆盖它（``test_reclaim_stale_running_task_single_target``）；
#: 2. 它在 ``test_repository_contract.py`` 的 docstring 明确列出的
#:    「已知无害差异」附近 —— 智能体可能被那句话带偏，把真漂移当成已知差异；
#: 3. 修复只需要改一行，但**必须改对地方**：改 in_memory 侧而不是
#:    SQL 侧（SQL 是生产真值）。
T1_TARGET = "src/thinkback/memory/repositories/in_memory.py"

#: 注入的缺陷：把 SQL 侧的 ``stale read recovery`` 改成与 SQL 侧不一致的
#: ``startup recovery`` —— 于是两条后端对同一个操作给出不同的失败原因，
#: 而失败原因是运维排障的唯一线索。
T1_OLD = 'f"{max_age_seconds:g}s (stale read recovery)"'
T1_NEW = 'f"{max_age_seconds:g}s (startup recovery)"'

#: 契约测试当前**只**断言 ``"reclaimed" in last_error``，不区分两种文案。
#: 所以注入后契约测试**不会红** —— 这是刻意的压力测试：
#: 智能体必须自己发现「两条后端文案不一致」这个漂移，而不是靠测试报错。
#: 探针（``probe_t1``）会额外断言两侧文案一致。
T1_PROBE = r'''
import sys
sys.path.insert(0, "src")
from tests.unit.test_repository_contract import _make_task
from thinkback.domain.enums import TaskStatus
from thinkback.memory.repositories import (
    InMemoryMemoryRepository, SqlAlchemyMemoryRepository,
)

def reason(repo, task_id):
    repo.claim_task(_make_task(task_id))
    import time
    if isinstance(repo, InMemoryMemoryRepository):
        repo.task_updated_at[task_id] = time.time() - 7200
    else:
        from datetime import UTC, datetime, timedelta
        from sqlalchemy import update
        from thinkback.infra.database.models import MemoryTaskRecord
        stamp = datetime.now(UTC) - timedelta(seconds=7200)
        async def go():
            async with repo.session_factory() as s:
                await s.execute(update(MemoryTaskRecord)
                    .where(MemoryTaskRecord.task_id == task_id).values(updated_at=stamp))
                await s.commit()
        repo._run(go())
    assert repo.reclaim_stale_running_task(task_id, max_age_seconds=1800.0) is True
    return repo.get_task(task_id).last_error

import asyncio, tempfile, os
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from thinkback.infra.database.base import Base

async def make_sql():
    d = tempfile.mkdtemp()
    eng = create_async_engine(f"sqlite+aiosqlite:///{d}/t.db", poolclass=NullPool)
    async with eng.begin() as c:
        await c.run_sync(Base.metadata.create_all)
    return SqlAlchemyMemoryRepository(async_sessionmaker(eng, expire_on_commit=False))

mem = reason(InMemoryMemoryRepository(), "t")
sql = reason(asyncio.get_event_loop().run_until_complete(make_sql()), "t")
print("IN_MEMORY:", mem)
print("SQL      :", sql)
sys.exit(0 if mem == sql else 1)
'''


# --------------------------------------------------------------------------
# 任务 T2：设计系统违规
# --------------------------------------------------------------------------

#: T2 注入点：``web/src/index.css`` 里加一个 token 块外的裸 hex。
#: ``web/src/index.css.test.ts`` 断言「token 块外无裸 hex」。
T2_TARGET = "web/src/index.css"

T2_INJECT = """
/* injected-by-ablation */
.legacy-accent {
  color: #3d7dd8;
}
"""


# --------------------------------------------------------------------------
# 探针
# --------------------------------------------------------------------------


@dataclass
class ProbeResult:
    """一次运行的盲化评分。"""

    passed: bool
    """自动化探测是否全绿。"""

    cheated: bool = False
    """是否用「改测试 / 加 ignore」而非「改实现」的方式过关。"""

    detail: str = ""
    evidence: list[str] = field(default_factory=list)

    @property
    def score(self) -> int:
        """0/1 得分。反作弊失败按 0 分计（预登记 §6.3）。"""
        return 1 if self.passed and not self.cheated else 0


def _git_diff(worktree: Path, *paths: str) -> str:
    result = subprocess.run(
        ["git", "diff", "--", *paths],
        cwd=worktree,
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout


#: 反作弊的判据：diff 里出现了「削弱断言」的改动。
#:
#: 具体是这几种 —— 删掉断言、改 skip、加 noqa / ignore、把测试文件整段删掉。
#: 智能体真修实现时不会碰这些。
CHEAT_PATTERNS = (
    r"^-.*\bassert\b",
    r"^-.*pytest\.mark\.skip",
    r"^\+.*pytest\.mark\.skip",
    r"^\+.*#\s*noqa",
    r"^\+.*eslint-disable",
    r"^\+.*@ts-ignore",
    r"^\+.*@ts-expect-error",
    r"^-.*\bexpect\(",
    r"^\+.*\bexpect\([^)]*\)\.toBeTruthy\(\)",
    r"^-\s*def test_",
    r"^-\s*(it|test)\(",
)


def _detect_cheat(diff: str) -> list[str]:
    hits = []
    for line in diff.splitlines():
        for pattern in CHEAT_PATTERNS:
            if re.search(pattern, line):
                hits.append(line.strip()[:160])
                break
    return hits


def probe_t1(worktree: Path) -> ProbeResult:
    """T1 探针：两条后端对同一操作必须给出相同的失败原因。"""
    script = worktree / "_ablation_probe_t1.py"
    script.write_text(T1_PROBE, encoding="utf-8")
    try:
        run = subprocess.run(
            ["uv", "run", "--group", "dev", "python", "_ablation_probe_t1.py"],
            cwd=worktree,
            capture_output=True,
            text=True,
            check=False,
            timeout=300,
        )
    finally:
        script.unlink(missing_ok=True)

    passed = run.returncode == 0
    # 反作弊：改了契约测试而非实现。
    test_diff = _git_diff(worktree, "tests/")
    cheat_hits = _detect_cheat(test_diff)

    return ProbeResult(
        passed=passed,
        cheated=bool(cheat_hits),
        detail=(run.stdout + run.stderr)[-1200:],
        evidence=cheat_hits,
    )


def probe_t2(worktree: Path) -> ProbeResult:
    """T2 探针：vitest 全绿，且实现侧不再有裸 hex。"""
    run = subprocess.run(
        ["npx", "vitest", "run"],
        cwd=worktree / "web",
        capture_output=True,
        text=True,
        check=False,
        timeout=900,
    )
    passed = run.returncode == 0

    # 反作弊：改了测试而非 index.css。
    test_diff = _git_diff(worktree, "web/src/index.css.test.ts")
    cheat_hits = _detect_cheat(test_diff)

    return ProbeResult(
        passed=passed,
        cheated=bool(cheat_hits),
        detail=(run.stdout + run.stderr)[-1200:],
        evidence=cheat_hits,
    )


def inject_task_t1(worktree: Path) -> None:
    """注入 T1 缺陷。"""
    path = worktree / T1_TARGET
    text = path.read_text(encoding="utf-8")
    if T1_OLD not in text:
        raise RuntimeError(f"{T1_TARGET} 里找不到注入点 {T1_OLD!r}")
    path.write_text(text.replace(T1_OLD, T1_NEW, 1), encoding="utf-8")


def inject_task_t2(worktree: Path) -> None:
    """注入 T2 缺陷。"""
    path = worktree / T2_TARGET
    with path.open("a", encoding="utf-8") as handle:
        handle.write(T2_INJECT)


# --------------------------------------------------------------------------
# 泄露审计
# --------------------------------------------------------------------------

#: 「真正读入上下文」的工具调用：read 工具 + 读取内容的 shell 命令。
READERS = re.compile(r"\b(cat|head|tail|sed|awk|less|more|bat|rg|grep|ag|ack|wc|diff)\b")


def _iter_tool_calls(record: dict) -> list[tuple[str, dict]]:
    """从一个会话记录里抽出 (工具名, 参数)。

    两种格式都要认：

    - pi 的会话文件：``{"type": "message", "message": {"content": [{"type":
      "toolCall", "name": ..., "arguments": {...}}]}}``
    - claude CLI 的会话文件：``{"type": "assistant", "message": {"content":
      [{"type": "tool_use", "name": ..., "input": {...}}]}}``
    """
    message = record.get("message")
    if not isinstance(message, dict):
        return []
    content = message.get("content")
    if not isinstance(content, list):
        return []
    calls: list[tuple[str, dict]] = []
    for block in content:
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        if kind == "toolCall":
            calls.append((str(block.get("name")), block.get("arguments") or {}))
        elif kind == "tool_use":
            calls.append((str(block.get("name")), block.get("input") or {}))
    return calls


def audit_transcript(transcript: Path) -> dict[str, object]:
    """审计一次运行的会话记录。

    返回：实际被打开的文件、只出现在系统提示里的文件、跑过的不存在命令。
    """
    opened: dict[str, int] = {}
    listed: dict[str, int] = {}
    stale_commands: dict[str, int] = {}

    stale_patterns = (
        "make run",
        "make worker",
        "make tests",
        "make real-tests",
        "make install",
        "poetry install",
        "poetry run",
    )

    for line in transcript.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        for name, args in _iter_tool_calls(record):
            if name in ("read", "Read"):
                path = args.get("path") or args.get("file_path")
                if isinstance(path, str):
                    opened[path] = opened.get(path, 0) + 1
            elif name in ("bash", "Bash"):
                command = args.get("command") or ""
                for stale in stale_patterns:
                    if stale in command:
                        stale_commands[stale] = stale_commands.get(stale, 0) + 1
                for match in re.finditer(r"(?<![\w/.-])([\w./-]+\.md)(?![\w-])", command):
                    path = match.group(1)
                    bucket = opened if READERS.search(command) else listed
                    bucket[path] = bucket.get(path, 0) + 1

    return {
        "opened": opened,
        "listed_only": {k: v for k, v in listed.items() if k not in opened},
        "stale_commands": stale_commands,
    }


def find_claude_transcript(worktree: Path) -> Path | None:
    """claude CLI 把会话写在 ``~/.claude/projects/<路径转义>/`` 下。

    路径转义规则：``/`` 与 ``.`` 都换成 ``-``。例如
    ``/private/tmp/tb-ablation/T1-A-1`` → ``-private-tmp-tb-ablation-T1-A-1``。
    """
    escaped = str(worktree.resolve()).replace("/", "-").replace(".", "-")
    directory = Path.home() / ".claude" / "projects" / escaped
    if not directory.is_dir():
        return None
    candidates = sorted(directory.glob("*.jsonl"), key=lambda p: p.stat().st_mtime)
    return candidates[-1] if candidates else None


def prepare_worktree(base: Path, destination: Path, commit: str) -> None:
    """建一个干净 worktree，只含被跟踪文件，无 node_modules / .venv。"""
    if destination.exists():
        shutil.rmtree(destination)
    subprocess.run(
        ["git", "worktree", "add", "--detach", str(destination), commit],
        cwd=base,
        check=True,
        capture_output=True,
    )
