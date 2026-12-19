"""真实栈门禁的检查契约守卫：门禁的检查项与地板不得静默漂移。

``tests/script/gate_real.py`` 的检查项和地板是**硬编码在脚本里的**。
这带来一个和用例基线同源的漏洞：门禁少了一项检查、地板被调低，
**没有任何地方会红** —— 门禁照样全绿，只是它守护的东西变少了。

真实栈门禁平时只在 nightly / 手动触发时跑（要真 Milvus + 可达的
LLM/embedding endpoint + 可写的 PG），所以「它一直绿」几乎不能说明
「它还在检查该检查的东西」。

这个守卫走**静态分析**：用 AST 读出 ``gate_real.py`` 里所有 ``record()``
调用的名字与地板，跟入库的 ``tests/eval/gate_real_checks.json`` 比对。
不需要真实栈、不需要凭据，因此在每个 PR 的阻断路径上都能跑。

三件事会被拦下：

1. **少了一项检查** —— 门禁不再检查某件事了；
2. **多了没登记的检查** —— 新加的检查没写进契约，地板无人把关；
3. **地板被调低** —— 把地板从 0.66 改成 0.6，门禁就放水了。地板**只许升
   不许降**；要降必须是一次显式的、有理由的动作 —— 改这个文件，
   并在提交里说明为什么。

用法：
    python tests/eval/check_gate_contract.py
    python tests/eval/check_gate_contract.py --check-gate   # 顺带核对门禁报告

退出码：0 = 契约一致；1 = 漂移。
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_SCRIPT = REPO_ROOT / "tests" / "script" / "gate_real.py"
CONTRACT_PATH = REPO_ROOT / "tests" / "eval" / "gate_real_checks.json"


class ContractError(Exception):
    """契约本身不可信 —— 判失败，绝不放行。"""


def _module_constants(tree: ast.Module) -> dict[str, Any]:
    """模块顶层的常量赋值（``FLOOR_COVERAGE = 0.66`` 这类）。"""
    constants: dict[str, Any] = {}
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        if not isinstance(node.targets[0], ast.Name):
            continue
        try:
            constants[node.targets[0].id] = ast.literal_eval(node.value)
        except (ValueError, SyntaxError):
            # 表达式形式的（如 1 - 0.3）不是字面量 —— 记下来，交给地板比较
            # 时按「无法静态求值」处理。
            constants[node.targets[0].id] = None
    return constants


def _floor_of(node: ast.expr, constants: dict[str, Any]) -> float | str | None:
    """求 ``record(...)`` 的 floor 参数。

    返回 float 是常量地板；返回 ``"dynamic"`` 表示地板随运行时而定
    （``floor=float(first_count)`` 这类）；返回 None 表示没给地板。
    """
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.Name):
        value = constants.get(node.id)
        if isinstance(value, (int, float)):
            return float(value)
        return "dynamic"
    if isinstance(node, ast.Call):
        return "dynamic"
    return None


def extract_checks(script_path: Path) -> dict[str, dict[str, Any]]:
    """从门禁脚本里读出所有 ``record()`` 调用。

    返回 ``{检查名: {"floor": ..., "blocking": bool}}``。
    """
    source = script_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(script_path))
    constants = _module_constants(tree)

    checks: dict[str, dict[str, Any]] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not (isinstance(func, ast.Name) and func.id == "record"):
            continue
        if not node.args:
            continue
        try:
            name = ast.literal_eval(node.args[0])
        except (ValueError, SyntaxError):
            continue
        if not isinstance(name, str):
            continue

        keywords = {kw.arg: kw.value for kw in node.keywords}
        floor_node = keywords.get("floor")
        floor = _floor_of(floor_node, constants) if floor_node is not None else None

        blocking = True
        if "blocking" in keywords:
            try:
                blocking = bool(ast.literal_eval(keywords["blocking"]))
            except (ValueError, SyntaxError):
                blocking = True

        checks[name] = {"floor": floor, "blocking": blocking}
    return checks


def load_contract(path: Path) -> dict[str, dict[str, Any]]:
    """读入契约文件；任何不可信之处都抛 ContractError。"""
    if not path.is_file():
        raise ContractError(f"契约文件不存在：{path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ContractError(f"契约文件不可读或不是合法 JSON：{path}（{exc}）") from exc
    if not isinstance(payload, dict):
        raise ContractError(f"契约格式不对（顶层应是对象）：{path}")

    checks = payload.get("checks")
    if not isinstance(checks, dict) or not checks:
        raise ContractError(f"契约缺少 checks 键或它是空的：{path} —— 空契约等于没有守卫")

    for name, spec in checks.items():
        if not isinstance(spec, dict) or "floor" not in spec:
            raise ContractError(f"契约里 {name!r} 缺少 floor 或格式不对：{path}")
    return checks


def compare(actual: dict[str, dict[str, Any]], contract: dict[str, dict[str, Any]]) -> list[str]:
    """比对门禁脚本与契约，返回违规列表（空 = 一致）。"""
    violations: list[str] = []

    missing = sorted(set(contract) - set(actual))
    for name in missing:
        violations.append(f"门禁少了检查 {name!r} —— 它不再守护这件事了")

    extra = sorted(set(actual) - set(contract))
    for name in extra:
        violations.append(
            f"门禁多了未登记的检查 {name!r} —— 把它登记进 {CONTRACT_PATH.name}，并写明地板是多少"
        )

    for name in sorted(set(contract) & set(actual)):
        want = contract[name]["floor"]
        got = actual[name]["floor"]
        if want == "dynamic" or got == "dynamic":
            # 动态地板：契约要求动态，实现必须是动态（反过来也一样）。
            if (want == "dynamic") != (got == "dynamic"):
                violations.append(f"{name!r} 的地板类型不一致：契约 {want!r}，实现 {got!r}")
            continue
        if want is None or got is None:
            if want != got:
                violations.append(f"{name!r} 的地板不一致：契约 {want!r}，实现 {got!r}")
            continue
        if got < want:
            violations.append(
                f"{name!r} 的地板被调低了：契约 {want}，实现 {got} —— "
                "地板只许升不许降；要降请显式改契约文件并说明理由"
            )
    return violations


def check_report(report_path: Path, contract: dict[str, dict[str, Any]]) -> list[str]:
    """核对一份门禁报告：检查项齐全，且每项都没低于契约地板。"""
    try:
        payload = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ContractError(f"报告不可读或不是合法 JSON：{report_path}（{exc}）") from exc

    checks = payload.get("checks")
    if not isinstance(checks, list):
        raise ContractError(f"报告缺少 checks 列表：{report_path}")

    reported = {
        item.get("name"): item
        for item in checks
        if isinstance(item, dict) and isinstance(item.get("name"), str)
    }

    violations: list[str] = []
    for name in sorted(set(contract) - set(reported)):
        violations.append(f"报告里没有检查 {name!r} —— 门禁这次没跑它")
    for name in sorted(set(contract) & set(reported)):
        item = reported[name]
        if not item.get("passed", False):
            violations.append(f"检查 {name!r} 未通过：{item.get('detail', '')}")
    return violations


def main() -> int:
    parser = argparse.ArgumentParser(description="校验真实栈门禁的检查契约")
    parser.add_argument(
        "--check-gate",
        metavar="REPORT",
        default=None,
        help="额外核对一份门禁报告（docs/memory/report/real/gate-*.json）",
    )
    args = parser.parse_args()

    try:
        contract = load_contract(CONTRACT_PATH)
        actual = extract_checks(GATE_SCRIPT)
    except ContractError as exc:
        print(f"门禁契约校验失败：{exc}", file=sys.stderr)
        return 1

    if not actual:
        print(
            "门禁契约校验失败：没能从 gate_real.py 里读出任何 record() 调用 —— "
            "脚本结构变了？契约守卫需要跟着更新",
            file=sys.stderr,
        )
        return 1

    violations = compare(actual, contract)

    if args.check_gate:
        report_path = Path(args.check_gate)
        if not report_path.is_file():
            print(f"门禁报告不存在：{report_path}", file=sys.stderr)
            return 1
        try:
            violations.extend(check_report(report_path, contract))
        except ContractError as exc:
            print(f"门禁契约校验失败：{exc}", file=sys.stderr)
            return 1

    if violations:
        print(
            f"真实栈门禁的检查契约与实现不一致（{len(violations)} 项）：",
            file=sys.stderr,
        )
        for item in violations:
            print(f"  - {item}", file=sys.stderr)
        print(
            "\n门禁的检查项与地板是入库的契约（tests/eval/gate_real_checks.json）。\n"
            "少一项检查 = 不再守护那件事；地板调低 = 门禁放水。\n"
            "要改门禁行为，就改契约文件并说明理由 —— 别只改脚本。",
            file=sys.stderr,
        )
        return 1

    print(f"门禁契约一致：{len(contract)} 项检查与地板与实现相符")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
