"""仓库文档的契约：文档里每一条**可机械核对**的陈述都必须与代码一致。

为什么要有这个文件
------------------
过时文档的代价不是「读起来旧」，而是**它会让智能体执行错的东西**：

- ``docs/memory/Thinkback记忆服务开发手册.md``（已删除）写 ``poetry install``
  与 ``make run`` / ``make worker`` / ``make tests`` / ``make real-tests`` /
  ``make install``。仓库用 uv，没有 poetry；这五个 ``make`` 目标**都不存在**。
  智能体照着跑，拿到 ``make: *** No rule to make target``，它分不清「文档过期」
  和「环境坏了」，通常会开始乱试别的命令。
- ``docs/memory/Thinkback记忆服务技术栈选型.md``（已删除）把 Redis + Celery
  写成「当前选型」，而 ``pyproject.toml`` 的依赖里没有它们、``src/`` 里没有
  一行 import。智能体读它会以为有 Celery worker 要起。
- ``docs/GRPC.md`` 说默认端口 50051，``Settings.grpc_port`` 的默认值是
  50052，``ARCHITECTURE.md`` 说的是 50052。三份文档两个答案。

这些**全部**可以机械核对，所以全部钉住：文档说 make 目标 → 目标必须存在；
文档说技术选型 → 依赖里必须有；文档说默认端口 → 默认值必须对得上。

不可机械核对的部分（架构取舍、为什么这么设计）不在管辖范围内 —— 那些是
判断性内容，值不值得留由消融实验决定，不靠断言。
"""

from __future__ import annotations

import os
import re
import subprocess
import tomllib
from pathlib import Path

import pytest

from thinkback.infra.config import Settings

REPO_ROOT = Path(__file__).resolve().parents[2]
MAKEFILE = REPO_ROOT / "Makefile"

#: 声称了 ``make`` 目标、且这些目标**必须**存在的文档。
#:
#: 只覆盖「操作手册」类文档（会被人照着执行命令的）。README / 设计稿里的
#: ``make xxx`` 出现在散文句子里（"make every ..." 这种英文短语也会被正则
#: 命中），不属于可执行指令，不纳入。
_COMMAND_DOCS = (
    "AGENTS.md",
    "CONTRIBUTING.md",
    "docs/RUNBOOK.md",
    "docs/DEPLOYMENT.md",
)

#: ``make <target>`` 里跟的不是目标名的英文虚词 —— 正则会把散文里的
#: "make every ..." 误判成目标。
_NOT_TARGETS = frozenset({"the", "every", "sure", "a", "an", "it", "this", "that", "no", "s"})


def _makefile_targets() -> set[str]:
    return set(
        re.findall(r"^([a-zA-Z][a-zA-Z0-9_-]*):", MAKEFILE.read_text(encoding="utf-8"), re.M)
    )


def _claimed_make_targets(text: str) -> set[str]:
    """文档里以「可执行指令」形式出现的 ``make <target>``。

    只认代码块 / 行内代码 / 表格里的写法 —— 散文句子里的 "make" 是英文动词。
    """
    claimed: set[str] = set()
    for raw in re.findall(r"`make ([a-z][a-z0-9-]+)`", text):
        claimed.add(raw)
    for raw in re.findall(r"^\s*make ([a-z][a-z0-9-]+)", text, re.M):
        claimed.add(raw)
    for raw in re.findall(r"\bmake ([a-z][a-z0-9-]+)", text):
        if raw not in _NOT_TARGETS:
            claimed.add(raw)
    return claimed


@pytest.mark.parametrize("doc", _COMMAND_DOCS)
def test_command_docs_only_reference_existing_make_targets(doc: str) -> None:
    """操作手册里写的每个 ``make`` 目标都必须真的存在。

    写一个不存在的目标 = 智能体照着跑、拿到 ``No rule to make target``、
    然后开始猜别的命令。这类文档是「照着执行」的，错了就是直接的执行失败。
    """
    path = REPO_ROOT / doc
    assert path.is_file(), f"{doc} 不存在"
    claimed = _claimed_make_targets(path.read_text(encoding="utf-8"))
    missing = sorted(claimed - _makefile_targets())
    assert missing == [], (
        f"{doc} 写了不存在的 make 目标：{missing}。"
        f"照着跑会拿到 `make: *** No rule to make target`。"
        f"要么补目标，要么改文档 —— 文档是命令的镜像，不是愿望清单。"
    )


def test_no_document_claims_a_dependency_the_project_does_not_have() -> None:
    """文档不能把**没有的**依赖写成「当前选型」。

    这条的真实来历：``docs/memory/Thinkback记忆服务技术栈选型.md``（已删除）
    把 Redis + Celery 写成当前选型，而 ``pyproject.toml`` 的依赖里两个都没有、
    ``src/`` 里没有一行 import。智能体读它会以为有个 Celery worker 要起，
    去找 broker、起进程、调配置 —— 全是无中生有。

    守卫留着，扫的是**任何**被跟踪文档：只要文档里把某个组件写成选型，
    那个组件就必须在依赖清单或源码里真的存在。
    """
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    declared = " ".join(pyproject["project"]["dependencies"]).lower()
    source = "\n".join(
        p.read_text(encoding="utf-8", errors="replace") for p in (REPO_ROOT / "src").rglob("*.py")
    ).lower()

    # 组件名 → 对应的 import / 依赖关键字。
    components = (
        ("Redis", ("redis",)),
        ("Celery", ("celery",)),
        ("Kafka", ("kafka",)),
        ("RabbitMQ", ("rabbitmq", "pika", "kombu")),
        ("Elasticsearch", ("elasticsearch",)),
        ("MongoDB", ("mongo",)),
    )

    tracked = [
        t
        for t in subprocess.run(
            ["git", "ls-files", "-z", "*.md"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        ).stdout.split("\0")
        if t
    ]

    violations: dict[str, list[str]] = {}
    for doc in tracked:
        path = REPO_ROOT / doc
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for component, needles in components:
            if component not in text:
                continue
            # 只当文档把它写成「选型 / 依赖 / 需要」时才判；提一句历史
            # （“已移除 Redis”）不算。
            claims = re.search(
                rf"(?:选型|依赖|需要|使用|采用|基于)[^\n]{{0,40}}{re.escape(component)}"
                rf"|{re.escape(component)}[^\n]{{0,40}}(?:选型|依赖|作为 ?broker|作为 ?backend)",
                text,
            )
            if claims is None:
                continue
            # 否定句不算声称：“无 Redis / Celery 依赖”、“不引入 Celery”、
            # “Celery 已移除”。取匹配位置前 12 个字符看有没有否定词。
            head = text[max(0, claims.start() - 12) : claims.end()]
            if re.search(r"(无|不|未|非|已移除|已删除|去掉|移除|没有)", head):
                continue
            if any(n in declared for n in needles) or any(n in source for n in needles):
                continue
            violations.setdefault(doc, []).append(component)

    assert violations == {}, (
        f"这些文档把不存在的依赖写成了选型：{violations}。"
        f"pyproject 的依赖里没有、src/ 里也没有一行 import —— "
        f"智能体会以为要起对应的服务。补依赖，或者改文档。"
    )


def test_grpc_default_port_is_stated_consistently() -> None:
    """所有声称 gRPC 默认端口的文档必须与**代码默认值**一致。

    实测漂移：``ARCHITECTURE.md`` 写 50052，其余（代码默认、.env.example、
    k8s service、GRPC.md）全是 50051。50052 是某台开发机的 ``.env`` 覆盖值
    —— 文档抄了本机配置而不是默认值。

    判据必须读**纯代码默认值**：``Settings()`` 会读本机 ``.env``，
    拿它当默认值会让这条测试在本机与 CI 上给出不同答案。
    """
    from thinkback.infra import config as config_module

    # 读纯代码默认值：清掉本机 .env 与已导入的环境变量，否则这条测试在
    # 本机（.env 里 GRPC_PORT=50052）与 CI（没有 .env）上给出不同答案。
    saved_config = dict(config_module.Settings.model_config)
    saved_env = os.environ.pop("GRPC_PORT", None)
    try:
        config_module.Settings.model_config["env_file"] = None
        actual = config_module.Settings().grpc_port
    finally:
        config_module.Settings.model_config.clear()
        config_module.Settings.model_config.update(saved_config)
        if saved_env is not None:
            os.environ["GRPC_PORT"] = saved_env

    doc_claims: dict[str, set[int]] = {}
    for doc in ("docs/GRPC.md", "docs/ARCHITECTURE.md"):
        path = REPO_ROOT / doc
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        # 只认「默认 5005x」「默认端口 ... 5005x」这类显式声称默认值的写法。
        found = set()
        for match in re.finditer(r"默认(?:端口|值)?[^\n\d]{0,12}(5005\d)", text):
            found.add(int(match.group(1)))
        for match in re.finditer(r"GRPC_PORT\s*=\s*(5005\d)", text):
            found.add(int(match.group(1)))
        if found:
            doc_claims[doc] = found

    assert doc_claims, "没有任何文档声称 gRPC 默认端口？GRPC.md / ARCHITECTURE.md 都被删了？"
    wrong = {doc: sorted(ports) for doc, ports in doc_claims.items() if ports != {actual}}
    assert wrong == {}, (
        f"gRPC 默认端口：代码是 {actual}，这些文档说的是 {wrong}。"
        f"文档声称的默认值必须等于 Settings 的**代码默认值** —— "
        f"否则照文档连不上，或者反过来掩盖了本机 .env 的覆盖。"
    )


def test_documented_environment_variable_names_are_recognized() -> None:
    """文档里以 ``XXX=值`` 形式给出的环境变量必须被 ``Settings`` 或工具链认领。

    ``.env.example`` 与 k8s ConfigMap 已有专门契约（``test_env_centralization_
    contract.py``）。这条覆盖**其余文档**里散落的 ``VAR=value`` 片段 ——
    那些同样会被照着抄进 ``.env``，写错名字同样静默失效。
    """
    from tests.unit.test_env_centralization_contract import _ALIASES, _TOOLCHAIN_VARS

    known = {name.upper() for name in Settings.model_fields} | _ALIASES | _TOOLCHAIN_VARS

    unknown: dict[str, list[str]] = {}
    for path in sorted((REPO_ROOT / "docs").rglob("*.md")):
        if "report" in path.parts:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        # 只认 **shell 代码块**里独立成行的 ``VAR=value``（照着抄的写法）。
        #
        # 必须区分语言：``python`` / ``json`` / ``yaml`` 代码块里的大写赋值
        # 是代码，不是环境变量（``NAMESPACE_PATTERN = re.compile(...)``）。
        # ``yaml`` 块要排掉 —— k8s 清单里的 ``name: value`` 也不是环境变量。
        in_shell = False
        for line in text.splitlines():
            stripped = line.lstrip()
            if stripped.startswith("```"):
                if in_shell:
                    in_shell = False
                else:
                    language = stripped[3:].strip().lower()
                    in_shell = language in ("", "bash", "sh", "shell", "zsh", "console")
                continue
            if not in_shell:
                continue
            match = re.match(r"^([A-Z][A-Z0-9_]{3,})\s*=\s*\S", line)
            if match is None:
                continue
            name = match.group(1)
            if name not in known:
                unknown.setdefault(str(path.relative_to(REPO_ROOT)), []).append(name)

    assert unknown == {}, (
        f"这些文档里的环境变量名服务不认（抄进 .env 会静默失效）：{unknown}。"
        f"要么加进 Settings，要么加进 _TOOLCHAIN_VARS，要么改文档。"
    )


def test_referenced_repo_files_in_command_docs_exist() -> None:
    """操作手册里引用的仓库文件必须存在。

    「详见 ``tests/unit/test_xxx.py``」指到一个不存在的文件，智能体会自己
    推断那个文件「应该」长什么样，然后照推断的模式写新测试。
    """
    missing: dict[str, list[str]] = {}
    for doc in _COMMAND_DOCS:
        path = REPO_ROOT / doc
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        refs = set(re.findall(r"`((?:tests|src|docs|web|script|profiles)/[\w./-]+\.\w+)`", text))
        gone = sorted(r for r in refs if not (REPO_ROOT / r).is_file())
        if gone:
            missing[doc] = gone
    assert missing == {}, f"这些操作手册引用了不存在的文件：{missing}"


def test_no_tracked_markdown_links_to_a_deleted_file() -> None:
    """被跟踪的 ``.md`` 不得链接到仓库里不存在的文件。

    这条是删文档时踩到的真实问题：删掉 5 份描述旧系统（Poetry / Redis /
    Celery / v1 契约）的文档后，``k8s/README.md``、``ARCHITECTURE.md``、
    ``DEPLOYMENT.md`` 与两个脚本的 docstring 仍然指向它们。死链不会报错
    —— 读者（和智能体）点过去只拿到 404，然后自己猜那段内容说了什么。

    判据是 Markdown 链接目标 ``[文本](路径)`` 里的**仓库相对路径**，
    不含 http(s) / 锚点 / 邮件。指向 ``docs/report/`` 等 gitignore 目录的
    链接不计入（那些文件本地存在但不入库）。
    """
    tracked = [
        t
        for t in subprocess.run(
            ["git", "ls-files", "-z", "*.md"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        ).stdout.split("\0")
        if t
    ]

    broken: dict[str, list[str]] = {}
    for doc in tracked:
        path = REPO_ROOT / doc
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for label, target in re.findall(r"\[([^\]]*)\]\(([^)]+)\)", text):
            target = target.strip()
            if not target or target.startswith(("http://", "https://", "#", "mailto:")):
                continue
            # 去掉锚点与查询串。
            target = target.split("#", 1)[0].split("?", 1)[0]
            if not target or target.startswith("/"):
                continue
            resolved = (path.parent / target).resolve()
            if resolved.exists():
                continue
            # gitignore 的目录（docs/report、docs/memory/report）不算死链。
            try:
                relative = resolved.relative_to(REPO_ROOT)
            except ValueError:
                continue
            ignored = (
                subprocess.run(
                    ["git", "check-ignore", "-q", str(relative)],
                    cwd=REPO_ROOT,
                    check=False,
                ).returncode
                == 0
            )
            if ignored:
                continue
            broken.setdefault(doc, []).append(f"[{label}]({target})")

    assert broken == {}, (
        f"这些文档链接到了不存在的文件：{broken}。"
        f"删文档时必须同步修链接 —— 死链不会报错，只会让读者和智能体自己猜。"
    )


def test_no_tracked_source_docstring_points_at_a_deleted_doc() -> None:
    """源码 docstring / 注释里不得指向已删除的文档。

    与上一条同源，只是换了个载体：删文档时 ``src/`` 与 ``tests/script/``
    里的「详见 XXX 文档 §0」同样会变成死链，而源码里的死链比 Markdown
    里的更难发现。
    """
    stale = (
        "Thinkback记忆三层架构",
        "Thinkback记忆服务开发手册",
        "Thinkback记忆服务技术栈选型",
        "Thinkback记忆服务部署与运维交付文档",
        "Thinkback记忆服务数据库迁移指南",
    )
    hits: dict[str, list[str]] = {}
    for pattern in ("src/**/*.py", "tests/**/*.py", "script/**/*.py"):
        for path in sorted(REPO_ROOT.glob(pattern)):
            if "__pycache__" in path.parts:
                continue
            # 本文件自己就在列举这些名字；跳过它。
            if path.name == "test_doc_drift_contract.py":
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            for needle in stale:
                if needle in text:
                    hits.setdefault(str(path.relative_to(REPO_ROOT)), []).append(needle)
    assert hits == {}, f"这些源码文件还指向已删除的文档：{hits}"


def test_every_tracked_markdown_is_either_code_data_or_documented() -> None:
    """被跟踪的 ``.md`` 必须能被归类 —— 要么是运行时数据，要么有理由存在。

    这条不是删文档，是**防新增无主文档**：仓库里已经有一批历史计划/规格
    （``docs/plans``、``docs/specs``），它们是归档，不进智能体的常规上下文。
    新增一份 ``.md`` 时它必须落在这几个已知位置之一，否则这条会红，迫使
    写的人先想清楚「这份文本是给谁看的、能不能用机制替代」。
    """
    tracked = [
        t
        for t in subprocess.run(
            ["git", "ls-files", "-z", "*.md"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        ).stdout.split("\0")
        if t
    ]
    allowed_prefixes = (
        # 运行时数据：抽取指令，被 profiles/*.json 引用并由代码加载。
        "profiles/prompts/",
        # 智能体指令入口。
        "AGENTS.md",
        "CONTEXT.md",
        "DESIGN.md",
        # 人读的文档。
        "README",
        "CHANGELOG.md",
        "CONTRIBUTING.md",
        "docs/",
        "k8s/",
        ".github/",
        # 实验预登记：先于数据入库的判据，不进智能体常规上下文。
        "tests/eval/ablation/",
    )
    unclassified = sorted(t for t in tracked if not t.startswith(allowed_prefixes))
    assert unclassified == [], (
        f"这些 .md 不在已知的文档位置里：{unclassified}。"
        f"新增文档前先确认它是运行时数据、给人读的、还是给智能体的指令 —— "
        f"给智能体的那类要尽量换成测试或 lint 规则。"
    )
