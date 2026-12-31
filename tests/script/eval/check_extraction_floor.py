"""确定性抽取回归集的地板守卫（规格 §2.3 第 2 步）。

跑 ``tests/eval/extraction_regression.py`` 的回归集，把实测指标与
``tests/eval/extraction_floor.json`` 的地板比对。

**为什么要有这层**：B5 第 1 步接 rerank、第 3 步把 own 抽取切成默认 ——
这两步都会动召回质量。没有可比的断言，改完只能靠「感觉好像没变」。

**失败语义**：低于地板 ⇒ 退出码 1（红）。**不是 warning** ——
一个能被忽略的门槛不是门槛。

用法：
    uv run python tests/script/eval/check_extraction_floor.py
    uv run python tests/script/eval/check_extraction_floor.py --json

退出码：0=达标；1=低于地板；2=输入错误。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "tests" / "eval"))

FLOOR_PATH = REPO_ROOT / "tests" / "eval" / "extraction_floor.json"


def _load_floor(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    floors = payload.get("floors")
    if not isinstance(floors, dict) or not floors:
        raise ValueError(f"floor file has no floors: {path}")
    return floors


def _load_regression_module() -> Any:
    """按路径加载回归集运行器（它不在包的 import 路径上）。"""

    import importlib.util

    module_path = REPO_ROOT / "tests" / "eval" / "extraction_regression.py"
    spec = importlib.util.spec_from_file_location("extraction_regression", module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load the extraction regression runner: {module_path}")
    module = importlib.util.module_from_spec(spec)
    # 必须先注册进 sys.modules：dataclass 解析字段类型时会回查
    # ``sys.modules[cls.__module__]``，没注册会报「NoneType has no __dict__」。
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def check(floor_path: Path = FLOOR_PATH) -> tuple[bool, list[str], dict[str, Any]]:
    """返回 ``(达标, 违规说明, 实测指标)``。"""

    floors = _load_floor(floor_path)
    metrics, case_failures = _load_regression_module().run_regression()
    measured = metrics.to_dict()

    violations: list[str] = []
    for failure in case_failures:
        violations.append(f"用例失败：{failure}")

    def _at_least(name: str) -> float | None:
        value = floors.get(name)
        return float(value) if isinstance(value, int | float) else None

    def _at_most(name: str) -> float | None:
        value = floors.get(name)
        return float(value) if isinstance(value, int | float) else None

    for name in (
        "candidate_match_rate",
        "payload_parse_rate",
        "chinese_retention_rate",
        "role_filter_rate",
    ):
        floor = _at_least(name)
        if floor is None:
            continue
        actual = float(measured.get(name, 0.0))
        if actual < floor:
            violations.append(f"{name}: 实测 {actual} < 地板 {floor}")

    empty_floor = _at_most("empty_rate")
    if empty_floor is not None:
        actual = float(measured.get("empty_rate", 0.0))
        if actual > empty_floor:
            violations.append(f"empty_rate: 实测 {actual} > 地板 {empty_floor}")

    dropped_floor = _at_most("dropped_total_max")
    if dropped_floor is not None:
        actual = float(measured.get("dropped_total", 0.0))
        if actual > dropped_floor:
            violations.append(f"dropped_total: 实测 {actual} > 地板 {dropped_floor}")

    return (not violations), violations, measured


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="确定性抽取回归集地板守卫")
    parser.add_argument("--floor", default=str(FLOOR_PATH), help="地板文件路径")
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    args = parser.parse_args(argv)

    try:
        ok, violations, measured = check(Path(args.floor))
    except Exception as exc:  # noqa: BLE001 - 输入错误与地板不达标要分开
        print(f"cannot evaluate the extraction floor: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(
            json.dumps(
                {"ok": ok, "measured": measured, "violations": violations},
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        status = "PASS" if ok else "FAIL"
        print(f"extraction regression floor: {status}")
        for key, value in measured.items():
            print(f"  {key}: {value}")
        for violation in violations:
            print(f"  VIOLATION: {violation}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
