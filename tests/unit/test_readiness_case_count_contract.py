"""就绪评测（readiness harness）的条数一致性契约。

用例条数散落在脚本注册表、CI 步骤名、Makefile 注释和 RUNBOOK 里。手工同步
过一次 —— 加了一条用例后 CI 步骤名仍写着旧条数。数字对不上时，人没法用
标签判断「这道门禁到底跑了几条」，标签反而成了误导。

这里把它钉住：CI 步骤名里写的条数必须等于脚本实际注册的条数。
"""

from pathlib import Path


def test_the_readiness_step_label_matches_the_actual_case_count() -> None:
    """CI 步骤名里写的用例条数必须等于实际注册的条数。

    「33 条 PRD 用例」这种硬编码在标签和注释里漂移过一次：加了隔离记忆
    那条（34 条）之后标签还写着 33。数字对不上时，人就没法用标签判断
    「这条门禁到底跑了几条」—— 标签失真时，唯一能查的就是脚本本身。
    """
    harness = Path("tests/script/run_production_readiness_evaluation.py").read_text(
        encoding="utf-8"
    )
    registry = harness.split("def _build_registry(", 1)[1].split("\ndef ", 1)[0]
    # 每个 Case(...) 算一条。
    actual_count = registry.count("Case(")

    workflow = Path(".github/workflows/ci.yml").read_text(encoding="utf-8")
    labels = [line for line in workflow.splitlines() if "Production readiness harness (" in line]
    assert labels, "CI 里找不到就绪评测的步骤名"

    for line in labels:
        assert "(" in line and ")" in line
        digits = "".join(ch for ch in line.split("(", 1)[1] if ch.isdigit())
        assert digits, f"就绪评测步骤名里没有用例条数：{line}"
        assert int(digits) == actual_count, (
            f"就绪评测步骤名写着 {digits} 条，实际注册了 {actual_count} 条 —— "
            f"标签失真时人没法用它判断门禁跑了多少条"
        )
