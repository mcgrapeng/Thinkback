"""ADR 状态与验收测试映射的契约测试。

确保 docs/adr/*.md 的 Status 字段使用统一枚举，并且每条 ADR 都给出验收测试
映射；README 索引覆盖全部 ADR 且计数与文件一致。
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

ALLOWED_STATUSES = {
    "proposed",
    "accepted",
    "implemented",
    "partially implemented",
    "superseded",
}
REPO_ROOT = Path(__file__).resolve().parents[2]
ADR_DIR = REPO_ROOT / "docs" / "adr"


def _adr_files() -> list[Path]:
    return sorted(path for path in ADR_DIR.glob("00*.md") if re.match(r"^\d{4}-", path.name))


def test_every_adr_has_allowed_status_and_verification_mapping() -> None:
    files = _adr_files()
    # 编号必须是从 0001 开始的**连续**序列。写死个数（如「30 份」）会让
    # 每加一条 ADR 都得改这个断言 —— 于是「改测试」变成加 ADR 的固定成本，
    # 而改断言这件事本身没人看。连续性断言的强度不低于写死个数：它照样能
    # 抓到编号跳号（0001、0003 缺 0002）与重复编号。
    numbers = [int(path.name[:4]) for path in files]
    assert numbers == list(range(1, len(numbers) + 1)), (
        f"ADR 编号必须是 0001 起的连续序列，实际 {numbers}"
    )

    missing: list[str] = []
    invalid: list[str] = []
    for path in files:
        text = path.read_text(encoding="utf-8")
        status = re.search(r"^\*\*Status:\*\*\s*(.+?)\s*$", text, re.MULTILINE)
        mapping = re.search(r"^\*\*验收测试:\*\*\s*(.+)\s*$", text, re.MULTILINE)
        if status is None:
            missing.append(f"{path.name}: missing **Status:**")
        elif status.group(1).strip() not in ALLOWED_STATUSES:
            invalid.append(f"{path.name}: {status.group(1).strip()!r}")
        if mapping is None or not mapping.group(1).strip():
            missing.append(f"{path.name}: missing **验收测试:**")

    assert not missing, "\n".join(missing)
    assert not invalid, "invalid ADR status values:\n" + "\n".join(invalid)


def test_readme_counts_match_adr_status_files() -> None:
    counts = Counter()
    for path in _adr_files():
        text = path.read_text(encoding="utf-8")
        status = re.search(r"^\*\*Status:\*\*\s*(.+?)\s*$", text, re.MULTILINE)
        assert status is not None
        counts[status.group(1).strip()] += 1

    readme = (ADR_DIR / "README.md").read_text(encoding="utf-8")
    assert f"`implemented` {counts['implemented']} 条" in readme
    assert f"`partially implemented` {counts['partially implemented']} 条" in readme
    assert f"`accepted` {counts['accepted']} 条" in readme
    for path in _adr_files():
        number = path.name[:4]
        assert f"| {number} |" in readme, f"README mapping missing ADR-{number}"
