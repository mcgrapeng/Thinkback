"""智能体文本的契约：``AGENTS.md`` 里每一条可机械核对的陈述都必须为真。

为什么要有这个文件
------------------
``AGENTS.md`` 是本仓库**唯一**被跟踪的智能体指令文件（没有 SKILL.md、没有
cursor 规则、没有 CLAUDE.md）。它占的上下文窗口很小，但它写的每一条事实
都可能让一个智能体跑一条不存在的命令、或者去读一个不存在的 skill —— 那种
失败是**静默**的：命令返回非零，智能体自己解释成「环境有问题」，而不是
「文档过期了」。

所以这里把 ``AGENTS.md`` 里**可机械核对**的陈述全部钉住：

1. 它提到的每个 ``make`` 目标都真的存在于 ``Makefile``；
2. 它提到的每个仓库文件都真的存在且被跟踪；
3. 它提到的每个 skill 都真的装在 ``~/.agents/skills``（不存在即失败 ——
   写着一个装不上的 skill 名，智能体会白跑一趟去找它）；
4. 它声称的「完成定义」与 ``Makefile`` 的 ``check`` 目标**逐项一致**
   （写「完成 = X + Y」而 ``check`` 只跑 X，等于给了一个假的完成信号）。

不可机械核对的部分（判断性内容）不在本文件管辖范围内 —— 那些靠消融实验
证明值不值得留，不靠断言。
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
AGENTS_MD = REPO_ROOT / "AGENTS.md"
MAKEFILE = REPO_ROOT / "Makefile"

#: skill 的安装根目录。``AGENTS.md`` 的技能触发表引用的是本机全局 skill 库，
#: 不在仓库内 —— 所以这条检查在没装全局 skill 库的机器上（如 CI）跳过。
SKILLS_ROOT = Path.home() / ".agents" / "skills"


def _agents_text() -> str:
    return AGENTS_MD.read_text(encoding="utf-8")


def _makefile_targets() -> set[str]:
    return set(
        re.findall(r"^([a-zA-Z][a-zA-Z0-9_-]*):", MAKEFILE.read_text(encoding="utf-8"), re.M)
    )


def test_agents_md_exists_and_is_tracked() -> None:
    """``AGENTS.md`` 必须在，且必须进版本库 —— 它是唯一的智能体指令入口。"""
    assert AGENTS_MD.is_file()
    result = subprocess.run(
        ["git", "ls-files", "--error-unmatch", "AGENTS.md"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, "AGENTS.md 没进版本库"


def test_agents_md_has_no_stale_make_targets() -> None:
    """``AGENTS.md`` 提到的每个 ``make`` 目标都必须真的存在。

    写一个不存在的目标 = 智能体照着跑，然后拿到 ``make: *** No rule to make
    target``。它无法区分「文档过期」和「环境坏了」，通常会开始乱试别的命令。

    精简后的 AGENTS.md 可能一个目标都不提（``make check`` 一句带过）——
    那是允许的；这条只管「提了的目标必须存在」。
    """
    claimed = set(re.findall(r"`make ([a-zA-Z0-9_-]+)`", _agents_text()))
    missing = sorted(claimed - _makefile_targets())
    assert missing == [], f"AGENTS.md 写了不存在的 make 目标：{missing}"


def test_agents_md_referenced_files_exist() -> None:
    """``AGENTS.md`` 提到的每个仓库文件都必须存在。

    「契约用例看 X，服务级用例看 Y」这类指路，写错了会让智能体去读一个不存在
    的文件，然后自己编一个模式出来。

    精简后的 AGENTS.md 可能不提任何文件 —— 那也是允许的。
    """
    text = _agents_text()
    referenced = set(re.findall(r"`((?:tests|src|docs|web|script)/[\w./-]+\.\w+)`", text))
    referenced |= set(re.findall(r"`(pyproject\.toml|Makefile|AGENTS\.md)`", text))
    missing = sorted(p for p in referenced if not (REPO_ROOT / p).is_file())
    assert missing == [], f"AGENTS.md 引用了不存在的文件：{missing}"


def test_agents_md_referenced_skills_are_installed() -> None:
    """``AGENTS.md`` 的技能触发表里，每个 skill 都必须真的装得上。

    写一个不存在的 skill 名 = 智能体按表去 ``~/.agents/skills`` 找，找不到，
    然后要么放弃这条约束、要么自己编一套做法。两种都比不写这一行更糟。

    消融实验后这张表已从 AGENTS.md 删除（18 次运行里它从未被用到）。
    所以这条只管「如果表又回来了，里面的名字必须装得上」；表不存在时直接过。

    **CI 里没有全局 skill 库，但这条在 CI 里应当直接过而不是 skip。** 理由：
    表不存在时没有可校验的对象（见上一段），通过与跳过对 CI 的保护力是同一份
    （都保护不了「表里写了装不上的名字」，因为表本身不存在）。

    而「跳过」在基线门禁里不是免费的 —— ``check_pytest_baseline.py`` 只把
    **真的跑起来**的用例写进基线：一条被 skip 的用例留在基线里，门禁会判
    「基线里的用例没真的跑」而失败（这正是 CI 上 ``pytest (no real deps)``
    长期红的原因之一）。

    真正需要 skip 的只有一种情况：**表存在，但本机没有 skill 库** —— 那时
    「名字装不装得上」本机判不了，只能跳过。
    """
    text = _agents_text()
    # 技能触发表是 ``| 分支 | `skill` |`` 形式的两列表格。
    skills = set(re.findall(r"\|\s*[^|]+\|\s*`([a-z0-9][a-z0-9-]+)`\s*\|", text))
    if not skills:
        return  # 表已删（消融实验结论），无可校验
    if not SKILLS_ROOT.is_dir():
        pytest.skip(f"没有全局 skill 库 {SKILLS_ROOT}，无法校验表里的名字装不装得上")

    missing = sorted(s for s in skills if not (SKILLS_ROOT / s).is_dir())
    assert missing == [], (
        f"AGENTS.md 让智能体去读这些 skill，但它们没装：{missing}。"
        f"要么装上，要么从表里删掉 —— 写一个装不上的名字只会让智能体白跑一趟。"
    )


def test_agents_md_definition_of_done_matches_makefile_check() -> None:
    """``AGENTS.md`` 若列出了完成定义，必须与 ``Makefile`` 的 ``check`` 逐项一致。

    文档说「完成 = A + B + C」而 ``check`` 只跑 A + B，是**假的完成信号**：
    智能体跑完 ``make check`` 报告「全绿」，而 C 从来没跑过。

    消融实验后 AGENTS.md 只剩一句「完成定义是 ``make check`` 全绿」，
    没有展开清单 —— 那是允许的，因为展开的清单就是上一轮实测漂移的来源
    （文档写了 5 项，check 实际跑 8 项）。这条只在文档**展开**了清单时生效。
    """
    text = _agents_text()
    claimed_match = re.search(r"完成定义：`make check` 全绿（([^）]+)）", text)
    if claimed_match is None:
        return  # 未展开清单，无可校验

    makefile = MAKEFILE.read_text(encoding="utf-8")
    match = re.search(r"^check:\s*(.+)$", makefile, re.M)
    assert match, "Makefile 里找不到 check 目标"
    actual = set(match.group(1).split())
    claimed = {part.strip() for part in re.split(r"\s*\+\s*", claimed_match.group(1))}

    assert claimed == actual, (
        f"AGENTS.md 声称的完成定义 {sorted(claimed)} 与 Makefile 的 check "
        f"{sorted(actual)} 不一致。"
        f"文档多写了 {sorted(claimed - actual)}，少写了 {sorted(actual - claimed)}。"
        f"完成定义以 Makefile 为准 —— 文档只是它的镜像。"
    )
