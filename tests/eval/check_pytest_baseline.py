"""pytest 套件的防回血基线：删用例、跳过用例都必须是个显式动作。

变异基线（``tests/eval/mutation_survivors.json``）盯的是「变异体有没有被杀掉」，
它看不见**用例本身被删或被跳过**。删掉一条用例，剩下的套件照样全绿 —— 门禁不会有
任何反应，而那条用例原本钉住的行为就此失去保护。

所以这里记一份用例清单，基线里的每一条都必须**真的跑了**：

- 用例不在了（删了、改名了、文件没了）→ 失败；
- 用例还在但被 ``skip`` / ``xfail`` 掉了 → 也失败。**收集到了不等于跑到了**：
  一条被跳过的用例等于没有保护，而它是静默的 —— 门禁必须当它不存在。

基线文件本身也要校验：空清单、缺 ``tests`` 键、``count`` 与实际条数不一致，
一律判失败。清单被弄坏时**不得**退化成「没有缺失项」而放行（fail-open）。

``--update`` 记的是**这次真的跑了**的用例，不是「收集到的」。收集到但被
skip / xfail 掉的用例不写进基线 —— 它没有保护价值，写进去只会让门禁永远
红着、而没有一条解除办法。删用例和 skip 用例于是有了同一个出口：
确认这些行为确实不再需要保护，再跑一次 ``--update``。

用法：
    python tests/eval/check_pytest_baseline.py                     # 校验（缺失即失败）
    python tests/eval/check_pytest_baseline.py --update            # 重新生成基线
    python tests/eval/check_pytest_baseline.py --suite tests/fuzz --baseline <路径>
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from defusedxml import ElementTree as ET

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SUITE = "tests/unit"
DEFAULT_BASELINE = REPO_ROOT / "tests" / "eval" / "pytest_baseline.json"

# 环境依赖型用例 —— 这些用例的通过与否取决于**运行环境**，不是代码。
#
# 基线门禁要求「基线里的每一条都真的跑起来」。一条用例只在特定环境下才跑
# （本机有 /tmp 下的 checkout、有全局 skill 库、有上游源码），那么它一旦被
# 写进基线，换到没有这些前置条件的机器上就会 skip —— 门禁立刻判「基线里的
# 用例没真的跑」而失败。
#
# 这就是 CI 上 ``pytest (no real deps)`` 长期红的成因：基线是在开发机生成的，
# 而开发机有 CI 没有的东西。**基线必须按 CI 的环境生成。**
#
# 这里的清单是**显式声明**：新增一条环境依赖型用例时，同步登记进来。
# 门禁会检查「基线里不得出现这些用例」—— 防止有人在本机跑一次 --update
# 就把它们顺手钉进基线。
#
# 一条用例要登记在这里，必须满足：CI 上它会 **skip**（而不是 pass）。
# 「CI 上没有 .env 却直接 pass」的用例（例如环境镜像契约）不属于这一类 ——
# 它的保护力在两种环境里是一致的。
#
# 登记标准是**实测**的：把前置条件移走再跑一次，确认它真的 skip。
# 只有「本机恰好有那个目录」是不够的判据 —— 曾经把
# test_agents_md_referenced_skills_are_installed 误登记进来，实测它
# 在没有 ~/.agents/skills 时是 **pass**（技能触发表已被消融删除，用例直接
# return），所以它不属于这一类，登记它反而会误伤基线。
ENV_DEPENDENT_TESTS: dict[str, str] = {
    "tests/unit/test_gatemem_runner.py::test_runner_generates_predictions_and_scores_for_installed_checkout": "需要 /tmp/gatemem 的 GateMem checkout；CI 上没有 → skip",
    "tests/unit/test_hindsight_deployment_contract.py::test_the_pinned_env_list_matches_the_upstream_source": "需要上游 hindsight 源码做清单漂移核对；CI 上没有 → skip",
    # k8s 清单校验的用例需要 kubectl 与 kubeconform。这两个工具只有 CI 的
    # k8s-manifests job 会装，别的 job（pytest、离线守卫）跑整份 tests/unit ——
    # 那里它们会 skip。钉进基线就等于要求「每台机器都装这两个工具」。
    "tests/unit/test_k8s_manifest_validation.py::test_the_real_manifests_pass_validation": "需要 kubectl 与 kubeconform；CI 的 k8s-manifests job 才装 → skip",
    "tests/unit/test_k8s_manifest_validation.py::test_a_broken_env_var_name_is_reported": "需要 kubectl 与 kubeconform；CI 的 k8s-manifests job 才装 → skip",
    "tests/unit/test_k8s_manifest_validation.py::test_a_render_failure_is_reported_not_raised": "需要 kubectl 与 kubeconform；CI 的 k8s-manifests job 才装 → skip",
    "tests/unit/test_k8s_manifest_validation.py::test_an_invalid_schema_is_reported": "需要 kubectl 与 kubeconform；CI 的 k8s-manifests job 才装 → skip",
    "tests/unit/test_k8s_manifest_validation.py::test_the_cli_writes_a_report": "需要 kubectl 与 kubeconform；CI 的 k8s-manifests job 才装 → skip",
    "tests/unit/test_k8s_manifest_validation.py::test_the_rendered_manifests_are_valid_yaml": "需要 kubectl 与 kubeconform；CI 的 k8s-manifests job 才装 → skip",
    "tests/unit/test_k8s_manifest_validation.py::test_the_subprocesses_do_not_run_from_a_temporary_directory": "需要 kubectl 与 kubeconform；CI 的 k8s-manifests job 才装 → skip",
    "tests/unit/test_k8s_manifest_validation.py::test_the_vendored_schemas_cover_every_kind_in_the_manifests": "需要 kubectl 与 kubeconform；CI 的 k8s-manifests job 才装 → skip",
}


class BaselineError(Exception):
    """基线本身不可信 —— 判失败，绝不放行。"""


def _run_pytest(suite: str, *extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            "uv",
            "run",
            "--group",
            "dev",
            "pytest",
            "-o",
            "addopts=",
            suite,
            *extra,
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def collect_test_ids(suite: str) -> list[str]:
    """收集该套件的用例 ID（``tests/unit/...::test_xxx``）。

    ``-o addopts=""`` 是必须的：项目 addopts 里的 ``-q`` 会让 ``--collect-only``
    只输出「每个文件几条」而不是用例 ID，基线就退化成「文件级计数」——
    少一条又补一条的替换删法就抓不到了。
    """
    result = _run_pytest(suite, "--collect-only", "-q")
    if result.returncode != 0:
        raise BaselineError(f"用例收集失败，退出码 {result.returncode}\n{result.stdout[-2000:]}")

    ids = []
    for line in result.stdout.splitlines():
        line = line.strip()
        # 收集输出形如 tests/unit/test_x.py::test_y[param]
        if line.startswith("tests/") and "::" in line:
            ids.append(line)
    if not ids:
        raise BaselineError(f"没有收集到任何用例（suite={suite}）")
    return sorted(set(ids))


def _junit_key(node_id: str) -> tuple[str, str]:
    """把 pytest 的用例 ID 转成 junit XML 里的 (classname, name)。

    规则与 pytest 自己的 ``_pytest.junitxml.mangle_test_address`` 一致：
    先按**第一个** ``[`` 切成「路径部分」与「参数部分」，路径部分再按
    ``::`` 切，参数部分原样挂回最后一段。

    不能直接 ``split("::")``：参数化 ID 里可以出现 ``::``（IPv6 的
    ``::1`` 就是）。那样切会把 ``test_foo[::1]`` 切成三段，键就算错了 ——
    那条用例永远对不上 junit 报告，在门禁里表现为「没真的跑」，而它
    其实跑了。基线会把它当成「已删除」，白丢一条保护。

    ``tests/unit/test_x.py::TestGroup::test_in`` -> (``tests.unit.test_x.TestGroup``, ``test_in``)
    """
    path, bracket, params = node_id.partition("[")
    parts = path.split("::")
    module = parts[0].replace(os.sep, ".")
    if module.endswith(".py"):
        module = module[: -len(".py")]
    parts[-1] += bracket + params
    if len(parts) == 1:
        return (module, "")
    classname = ".".join([module, *parts[1:-1]]) if len(parts) > 2 else module
    return (classname, parts[-1])


def find_env_dependent_in_baseline(baseline: list[str]) -> list[tuple[str, str]]:
    """返回基线里被登记为「环境依赖型」的用例及其原因。

    这些用例在 CI 上会 skip，而基线门禁要求基线里的每一条都真的跑起来 ——
    于是它们一旦进基线，CI 必红。查出来是为了让成因可读：不是「用例被删了」，
    是「基线是在开发机生成的，把本机才有的前置条件也钉了进去」。
    """
    hits: list[tuple[str, str]] = []
    for node_id in baseline:
        reason = ENV_DEPENDENT_TESTS.get(node_id)
        if reason is not None:
            hits.append((node_id, reason))
    return hits


def _report_env_dependent(hits: list[tuple[str, str]]) -> None:
    print(
        f"\n基线里钉了 {len(hits)} 条环境依赖型用例 —— 它们在 CI 上会 skip，基线门禁必然失败：",
        file=sys.stderr,
    )
    for node_id, reason in hits:
        print(f"  - {node_id}\n      {reason}", file=sys.stderr)
    print(
        "\n基线必须按 CI 的环境生成：CI 上没有的目录（/tmp 下的 checkout、"
        "全局 skill 库、上游源码）在本机可能有，\n把它们钉进基线就等于要求"
        "「每台机器都得有这些前置条件」。\n"
        "解法一：把这条用例登记进 check_pytest_baseline.py 的 "
        "ENV_DEPENDENT_TESTS，\n            然后重跑 --update 生成基线（它会自动剔除这些用例）。\n"
        "解法二：让这条用例在缺少前置条件时**直接 pass 而不是 skip** —— "
        "如果它保护的行为\n            在两种环境里意义一致。",
        file=sys.stderr,
    )


def load_baseline(path: Path) -> list[str]:
    """读取基线；任何不可信之处都抛 BaselineError（由调用方判失败）。"""
    if not path.is_file():
        raise BaselineError(f"基线文件不存在：{path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError) as exc:
        raise BaselineError(f"基线文件不可读或不是合法 JSON：{path}（{exc}）") from exc
    if not isinstance(payload, dict):
        raise BaselineError(f"基线格式不对（顶层应是对象）：{path}")

    tests = payload.get("tests")
    if not isinstance(tests, list):
        raise BaselineError(f"基线缺少 tests 键或类型不对：{path}")
    if not tests:
        raise BaselineError(f"基线是空的：{path} —— 空基线等于没有门禁")
    if not all(isinstance(item, str) and item.strip() for item in tests):
        raise BaselineError(f"基线里有空条目或非字符串条目：{path}")

    count = payload.get("count")
    if count is not None:
        try:
            declared = int(count)
        except (TypeError, ValueError) as exc:
            raise BaselineError(f"基线的 count 不是整数：{path}") from exc
        if declared != len(tests):
            raise BaselineError(
                f"基线内部不一致：count={declared}，实际 {len(tests)} 条 —— 基线被截断或手改过：{path}"
            )
    return sorted(set(tests))


def executed_test_keys(
    suite: str, junit_path: Path | None
) -> tuple[set[tuple[str, str]], set[tuple[str, str]], str]:
    """跑一遍该套件，返回（真的执行了的、skip 掉的）(classname, name) 集合。

    junit 里带 ``<skipped>`` 子元素的是被 skip / xfail 掉的 —— 收集到了但没跑，
    不算「有保护」。两者分开报：一个是「用例没了」，一个是「用例还在但没跑」，
    修法不一样。

    ``junit_path`` 给定时复用那份报告（CI 里与测试同一次跑），否则自己跑一遍。
    """
    if junit_path is not None:
        report = junit_path
    else:
        report = Path(tempfile.mkdtemp(prefix="pytest-baseline-")) / "junit.xml"
        result = _run_pytest(suite, "-q", f"--junitxml={report}")
        if result.returncode not in (0, 1):
            raise BaselineError(
                f"跑测试套件失败，退出码 {result.returncode}\n{result.stdout[-2000:]}"
            )
        if not report.is_file():
            raise BaselineError(f"没能生成 junit 报告：{report}")

    try:
        tree = ET.parse(report)
    except (ET.ParseError, OSError) as exc:
        raise BaselineError(f"junit 报告不可读：{report}（{exc}）") from exc

    executed: set[tuple[str, str]] = set()
    skipped: set[tuple[str, str]] = set()
    for case in tree.iter("testcase"):
        key = (case.get("classname", ""), case.get("name", ""))
        if case.find("skipped") is not None:
            # skip / xfail：收集到了但没跑。
            skipped.add(key)
            continue
        executed.add(key)
    if not executed:
        raise BaselineError(f"junit 报告里没有任何执行记录：{report}")
    return executed, skipped, str(report)


def write_baseline(path: Path, ids: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "note": "pytest 套件的防回血基线：删用例或跳过用例要连带更新本文件（显式动作）",
                "count": len(ids),
                "tests": ids,
            },
            ensure_ascii=False,
            indent=2,
            sort_keys=False,
        )
        + "\n",
        encoding="utf-8",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="校验 pytest 套件的防回血基线")
    parser.add_argument("--update", action="store_true", help="重新生成基线文件")
    parser.add_argument("--suite", default=DEFAULT_SUITE, help="要校验的套件（默认 tests/unit）")
    parser.add_argument("--baseline", default=None, help="基线文件路径（默认按套件推导）")
    parser.add_argument(
        "--junit", default=None, help="复用已有的 junit 报告（CI 里与测试同一次跑）"
    )
    args = parser.parse_args()

    baseline_path = (
        Path(args.baseline)
        if args.baseline
        else REPO_ROOT / "tests" / "eval" / f"pytest_baseline_{Path(args.suite).name}.json"
    )
    if args.baseline is None and args.suite == DEFAULT_SUITE:
        baseline_path = DEFAULT_BASELINE

    if args.update:
        try:
            collected = collect_test_ids(args.suite)
            executed, _, report_path = executed_test_keys(
                args.suite, Path(args.junit) if args.junit else None
            )
        except BaselineError as exc:
            print(f"基线更新失败：{exc}", file=sys.stderr)
            return 1
        kept = [node_id for node_id in collected if _junit_key(node_id) in executed]
        dropped = [node_id for node_id in collected if _junit_key(node_id) not in executed]
        # 环境依赖型用例即使本机跑过了，也不进基线：它在本机跑过只说明本机
        # 有那些前置条件，换台机器就会 skip —— 钉进去等于给 CI 埋雷。
        env_dropped = [node_id for node_id in kept if node_id in ENV_DEPENDENT_TESTS]
        kept = [node_id for node_id in kept if node_id not in ENV_DEPENDENT_TESTS]
        if not kept:
            # 「一条都没匹配上」几乎总是**套件与报告对不上**：
            # --suite 不传时默认 tests/unit，而报告路径是手写的 —— 把
            # tests/e2e 的 junit 喂给 tests/unit，键必然对不上。
            # 直接说「没有用例真的跑起来」会让人去查错的方向。
            report_modules = sorted(
                {
                    key[0].split(".")[1]
                    for key in executed
                    if key[0].startswith("tests.") and "." in key[0]
                }
            )
            if report_modules and args.suite not in report_modules:
                print(
                    f"基线更新失败：报告 {report_path} 里是别的套件的用例"
                    f"（{', '.join(report_modules)}），这次校验的是 {args.suite} —— "
                    f"两边的用例 ID 对不上。确认 --suite 传对了"
                    f"（应为 {args.suite}），或换一份属于该套件的 junit 报告。",
                    file=sys.stderr,
                )
                return 1
            print(
                f"基线更新失败：没有任何用例真的跑起来（报告 {report_path}）—— "
                "写出一份空基线等于取消门禁",
                file=sys.stderr,
            )
            return 1
        write_baseline(baseline_path, kept)
        print(f"基线已更新：{len(kept)} 条用例（{baseline_path}）")
        if env_dropped:
            # 这些用例本机真的跑了，但它们是环境依赖型 —— 本机跑得过只说明
            # 本机有那些前置条件（/tmp 下的 checkout、全局 skill 库、上游源码），
            # 换台机器就会 skip。钉进基线等于要求「每台机器都得有这些前置条件」。
            print(f"另有 {len(env_dropped)} 条环境依赖型用例已剔除（它们在 CI 上会 skip）：")
            for node_id in env_dropped:
                print(f"  - {node_id}\n      {ENV_DEPENDENT_TESTS[node_id]}")
        if dropped:
            # 这些用例被 skip / xfail 掉了 —— 它们没有保护价值，所以不进基线。
            # 点名出来，是因为「让一条用例不再受保护」应该是看得见的动作。
            print(f"另有 {len(dropped)} 条用例没真的跑，未纳入基线：")
            for node_id in dropped:
                print(f"  - {node_id}")
        return 0

    try:
        baseline = load_baseline(baseline_path)
        executed, skipped, report_path = executed_test_keys(
            args.suite, Path(args.junit) if args.junit else None
        )
    except BaselineError as exc:
        print(f"基线校验失败：{exc}", file=sys.stderr)
        return 1

    env_hits = find_env_dependent_in_baseline(baseline)
    if env_hits:
        # 这条检查**先于**「用例没真的跑」那条：环境依赖型用例在开发机上
        # 往往真的跑了，所以「没跑」那条不会触发 —— 但它们在 CI 上必然 skip，
        # 换台机器就红。这是「本机绿、CI 红」最常见的一种成因，必须当场拦下。
        _report_env_dependent(env_hits)
        return 1

    missing: list[str] = []
    not_run: list[str] = []
    for node_id in baseline:
        key = _junit_key(node_id)
        if key in executed:
            continue
        missing.append(node_id)
        if key in skipped:
            not_run.append(node_id)

    if missing:
        print(
            f"基线里的 {len(missing)} 条用例没有真的跑起来"
            f"（基线 {len(baseline)} 条，套件 {args.suite}，报告 {report_path}）：",
            file=sys.stderr,
        )
        for item in missing:
            reason = "被 skip/xfail" if item in not_run else "用例不在了"
            print(f"  - {item}  [{reason}]", file=sys.stderr)
        print(
            "\n删用例或把它 skip 掉都要连带更新基线："
            f"python tests/eval/check_pytest_baseline.py --suite {args.suite} --update\n"
            "确认这些行为确实不再需要保护，再更新。",
            file=sys.stderr,
        )
        return 1

    print(f"用例基线一致：{len(baseline)} 条全部执行（套件 {args.suite}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
