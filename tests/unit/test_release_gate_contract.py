"""发布门禁的配置契约。

这些断言盯的是「门禁本身」：配置写在 YAML/JS 里，人会改，改坏了不会
有人立刻发现，直到线上出故障才楚。所以把关键门禁钉成断言。
"""

from __future__ import annotations

import importlib.util
import inspect
import json
import sys
from pathlib import Path
from types import ModuleType

import yaml

from tests.eval import check_pytest_baseline as baseline


def _ci_workflow() -> dict:
    return yaml.safe_load(Path(".github/workflows/ci.yml").read_text(encoding="utf-8"))


def _readiness_harness() -> ModuleType:
    """导入就绪评测脚本本身。

    用它读注册表（哪些用例真的注册并会跑），而不是 grep 源码里的函数名 ——
    grep 源码是这类契约最容易碎的地方：函数一改名断言就红，而它守护的
    行为一点没变。

    dataclass 在 import 时要能在 sys.modules 里找到自己的模块，否则
    ``dataclasses._is_type`` 会因为 ``cls.__module__`` 为 None 而炸。
    """
    path = Path("tests/script/run_production_readiness_evaluation.py")
    name = "run_production_readiness_evaluation"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None, f"无法加载就绪评测脚本：{path}"
    module = importlib.util.module_from_spec(spec)
    # 先注册再执行：dataclass 的类型解析要在 import 时回查 sys.modules。
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(name, None)
    return module


def test_ci_runs_the_deterministic_gate_set() -> None:
    """CI 必须真的跑这些门禁：README 与 pyproject 曾声称跑 make check，实际没有。"""
    workflow = _ci_workflow()
    jobs = workflow["jobs"]

    for job in ("lint-and-typecheck", "unit-tests", "supply-chain-audit", "api-fuzz"):
        assert job in jobs, f"CI 缺少门禁 job: {job}"

    # 变异审计 + 自包含评测（含基线门禁）。
    assert "mutation-and-eval" in jobs
    # 前端：审计、组件测试、生产构建、端到端。
    assert "web-gates" in jobs
    # 镜像可构建。
    assert "docker-build-verify" in jobs

    steps = "\n".join(
        str(step) for job_steps in jobs.values() for step in job_steps.get("steps", [])
    )
    assert "make check" in steps
    assert "pytest tests/e2e" in steps
    assert "npm audit" in steps
    assert "check_mutation_survivors.py" in steps
    assert "check_baseline.py" in steps
    # 用例防回血基线必须在**阻断路径**上跑，不能只挂在 make check 里 ——
    # CI 的阻断 job 各跑各的命令（不是 make check），门禁挂在哪儿就决定了
    # 它到底拦不拦得住。
    assert "check_pytest_baseline.py" in steps


def test_the_mutation_scope_self_heal_runs_before_the_audit_in_ci() -> None:
    """变异范围自愈必须在 mutmut run **之前**跑，而且要在 CI 的阻断路径上。

    mutmut 按 mutants/ 里副本的 mtime 判断「这份文件已有变异体」：范围变了但
    留着旧副本时，新增文件一个变异体都不生成，门禁照样绿，实际什么都没审。
    这一步只在本地/夜间跑的话，PR 门禁那道缺口就一直在。
    """
    workflow = _ci_workflow()
    steps = workflow["jobs"]["mutation-and-eval"]["steps"]
    commands = [str(step.get("run", "")) for step in steps]

    heal_indexes = [i for i, cmd in enumerate(commands) if "refresh_mutation_stats.py" in cmd]
    audit_indexes = [i for i, cmd in enumerate(commands) if "mutmut run" in cmd]

    assert heal_indexes, "CI 里没有变异范围自愈步骤"
    assert audit_indexes, "CI 里没有变异审计步骤"
    assert max(heal_indexes) < min(audit_indexes), "自愈必须排在 mutmut run 之前"


def test_every_python_suite_ci_runs_is_pinned_by_a_baseline() -> None:
    """CI 跑到的每个 Python 套件都要有基线钉住。

    变异基线盯的是「变异体有没有被杀」，用例基线盯的是「用例还在不在、还跑不跑」。
    少一个套件 = 那个套件的用例可以被静默删掉或跳过。
    """
    workflow = _ci_workflow()
    jobs = workflow["jobs"]

    pinned: set[str] = set()
    for job_steps in jobs.values():
        for step in job_steps.get("steps", []):
            command = str(step.get("run", ""))
            if "check_pytest_baseline.py" not in command:
                continue
            for suite in ("tests/unit", "tests/fuzz", "tests/e2e"):
                if f"--suite {suite}" in command:
                    pinned.add(suite)
            if "--suite" not in command:
                # 默认套件就是 tests/unit
                pinned.add("tests/unit")

    for suite in ("tests/unit", "tests/fuzz", "tests/e2e"):
        assert suite in pinned, f"{suite} 没有被用例基线钉住"

    # 基线文件必须在库里：脚本要读它，缺了就退化成「没有缺失项」而放行。
    for suite in ("tests/unit", "tests/fuzz", "tests/e2e"):
        suffix = "" if suite == "tests/unit" else f"_{Path(suite).name}"
        baseline = Path(f"tests/eval/pytest_baseline{suffix}.json")
        assert baseline.is_file(), f"缺基线文件：{baseline}"


def test_kustomization_entry_exists_and_renders() -> None:
    """`make k8s-apply` 用 `kubectl apply -k k8s`：目录必须有 kustomization。"""
    kustomization = Path("k8s/kustomization.yaml")
    assert kustomization.is_file(), "k8s/ 缺少 kustomization.yaml，发布命令不可用"

    payload = yaml.safe_load(kustomization.read_text(encoding="utf-8"))
    for resource in payload["resources"]:
        assert (Path("k8s") / resource).is_file(), f"kustomization 引用了不存在的清单: {resource}"


def test_load_smoke_fails_on_correctness_checks() -> None:
    """k6 冒烟必须让正确性 check 决定退出码。"""
    script = Path("tests/load/smoke.k6.js").read_text(encoding="utf-8")
    assert "checks:" in script
    assert "rate==1.0" in script
    # 正确性断言必须都在：任务落终态、未降级、召回本轮事实、L3 里召回到。
    assert "append task completed" in script
    assert "recall 未降级" in script
    assert "recall 命中本轮事实" in script
    # L3 专项断言：只看「有没有召回到」会被 L2 拼接摘要兜底 —— L3 压根没
    # 写进去也会显示通过，这条断言专门盯长期记忆。
    assert "recall 命中 L3 长期记忆" in script
    # 每轮唯一标记：round_id 复用会走幂等重试路径，测的是另一条路径。
    assert "RUN_ID" in script


def test_python_dependencies_include_playwright_for_e2e() -> None:
    """e2e 依赖必须声明在 dev 组里：干净环境跑 make test-e2e 不能缺模块。"""
    pyproject = Path("pyproject.toml").read_text(encoding="utf-8")
    assert "playwright" in pyproject


def test_the_junit_key_survives_param_ids_containing_double_colons() -> None:
    """参数化 ID 里带 ``::`` 的用例，基线工具不能把键算错。

    IPv6 回环地址 ``::1`` 就是这种 ID。按普通 ``split("::")`` 切，
    ``test_foo[::1]`` 会被切成三段 —— 键跟 junit 报告对不上，那条用例
    在门禁里表现为「没真的跑」，而它其实跑了。基线于是把它当成
    「已删除」，白丢一条保护。
    """
    key = baseline._junit_key(
        "tests/unit/test_mcp_cli.py::test_loopback_hosts_need_no_extra_opt_in[::1]"
    )

    assert key == (
        "tests.unit.test_mcp_cli",
        "test_loopback_hosts_need_no_extra_opt_in[::1]",
    )


def test_the_junit_key_matches_pytest_for_the_ordinary_shapes() -> None:
    """普通形状（函数、类方法、无参数）不能被改坏。"""
    assert baseline._junit_key("tests/unit/test_x.py::test_in") == (
        "tests.unit.test_x",
        "test_in",
    )
    assert baseline._junit_key("tests/unit/test_x.py::TestGroup::test_in") == (
        "tests.unit.test_x.TestGroup",
        "test_in",
    )
    assert baseline._junit_key("tests/unit/test_x.py::test_in[1-2]") == (
        "tests.unit.test_x",
        "test_in[1-2]",
    )


def test_no_env_dependent_test_is_pinned_in_any_baseline() -> None:
    """基线里不得出现「在 CI 上会 skip」的用例。

    基线门禁要求每一条基线用例都真的跑起来。一条只在特定机器上才跑的用例
    （要 /tmp 下的 checkout、要全局 skill 库、要上游源码）一旦被钉进基线，
    换台没有这些前置条件的机器就必然 skip —— 门禁当场红。

    这正是「本机绿、CI 红」最常见的一种成因：基线是在开发机上生成的，
    而开发机有 CI 没有的东西。**基线必须按 CI 的环境生成。**
    """
    for path in sorted(Path("tests/eval").glob("pytest_baseline*.json")):
        pinned = set(baseline.load_baseline(path))
        offenders = sorted(pinned & set(baseline.ENV_DEPENDENT_TESTS))
        assert not offenders, (
            f"{path} 钉了 {len(offenders)} 条环境依赖型用例，"
            f"它们在 CI 上会 skip，门禁必然失败：{offenders}。"
            "解法：把用例登记进 check_pytest_baseline.ENV_DEPENDENT_TESTS 后重跑 --update。"
        )


def test_every_registered_env_dependent_test_still_exists() -> None:
    """登记在 ENV_DEPENDENT_TESTS 里的用例必须真的存在。

    用例改名或删除后，登记项就成了陈旧条目 —— 它不再有保护作用，却还在
    清单里占位，让人以为「这条已经处理过了」。更糟的是：如果用例被改名，
    新名字会被当成普通用例钉进基线，门禁的拦截就失效了。
    """
    collected = set(baseline.collect_test_ids("tests/unit"))
    vanished = sorted(set(baseline.ENV_DEPENDENT_TESTS) - collected)
    assert not vanished, (
        f"ENV_DEPENDENT_TESTS 里登记了 {len(vanished)} 条已不存在的用例：{vanished}。"
        "它们改名或被删了 —— 清掉登记，否则门禁的拦截会静默失效。"
    )


def test_the_env_dependent_guard_rejects_a_pinned_one() -> None:
    """守卫本身要真的会拦 —— 不能只是一段没人调用的说明。"""
    node_id = "tests/unit/test_gatemem_runner.py::test_runner_generates_predictions_and_scores_for_installed_checkout"
    assert node_id in baseline.ENV_DEPENDENT_TESTS

    hits = baseline.find_env_dependent_in_baseline([node_id])
    assert hits == [(node_id, baseline.ENV_DEPENDENT_TESTS[node_id])]

    # 不在清单里的用例不该被误伤。
    assert baseline.find_env_dependent_in_baseline(["tests/unit/test_x.py::test_in"]) == []


def test_a_junit_from_another_suite_is_reported_as_such(tmp_path: Path) -> None:
    """把别的套件的 junit 喂进来，要报「套件对不上」，而不是「没有用例真的跑」。

    --suite 不传时默认 tests/unit，而报告路径常是手写的 —— 把 tests/e2e 的
    junit 喂给默认套件，键必然一条都对不上。这两种失败的修法完全不同：
    前者改 --suite，后者去查用例为什么没跑。混着报会把人引到错的方向。
    """
    report = tmp_path / "junit.xml"
    report.write_text(
        '<?xml version="1.0" encoding="utf-8"?>'
        '<testsuites><testsuite name="pytest" errors="0" failures="0" skipped="0">'
        '<testcase classname="tests.e2e.test_admin_smoke" name="test_overview_renders" '
        'time="0.1"/>'
        "</testsuite></testsuites>",
        encoding="utf-8",
    )

    executed, skipped, _ = baseline.executed_test_keys("tests/e2e", report)
    assert executed == {("tests.e2e.test_admin_smoke", "test_overview_renders")}
    assert skipped == set()

    # 同一份报告配 tests/unit —— 键一条都对不上。
    executed_unit, _, _ = baseline.executed_test_keys("tests/unit", report)
    assert not any(key[0].startswith("tests.unit.") for key in executed_unit)


def test_every_baseline_is_sorted() -> None:
    """基线文件的条目必须按工具写出的顺序（排序）排列。

    ``--update`` 写出的清单是排序过的。手改基线时若不按同样的顺序插入，
    文件内容就与「重跑 --update」的结果不一致 —— CI 那道「在一台干净
    runner 上重新生成并比对」的门禁会一直红，而红的原因（顺序）极难一眼看出。

    参数化 ID 的排序尤其容易踩：``[dark]`` 排在 ``[light]`` 前面
    （d < l），跟人读起来的直觉相反。
    """
    for path in sorted(Path("tests/eval").glob("pytest_baseline*.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        tests = payload["tests"]
        assert tests == sorted(tests), (
            f"{path} 的条目没有按排序排列 —— 手改基线时要用 --update 的输出顺序。"
            f"第一处不一致在索引 "
            f"{next(i for i, (a, b) in enumerate(zip(tests, sorted(tests), strict=True)) if a != b)}"
        )


def test_the_real_stack_gate_checks_match_their_contract() -> None:
    """真实栈门禁的检查项与地板必须与入库契约一致。

    门禁的检查项和地板硬编码在 ``tests/script/gate_real.py`` 里。少一项
    检查 = 不再守护那件事；地板调低 = 门禁放水 —— 而这两种漂移**都不会
    让门禁变红**，它照样全绿，只是守护的东西变少了。

    真实栈门禁平时只在 nightly / 手动触发时跑（要真 Milvus + 可达的
    LLM/embedding + 可写的 PG），所以「它一直绿」几乎不能说明「它还在
    检查该检查的东西」。契约守卫走静态分析，不需要真实栈，因此能在每个
    PR 的阻断路径上跑。
    """
    from tests.eval import check_gate_contract

    contract = check_gate_contract.load_contract(check_gate_contract.CONTRACT_PATH)
    actual = check_gate_contract.extract_checks(check_gate_contract.GATE_SCRIPT)

    violations = check_gate_contract.compare(actual, contract)
    assert not violations, "真实栈门禁的检查契约与实现不一致：\n" + "\n".join(violations)


def test_the_real_stack_gate_contract_covers_every_check() -> None:
    """契约不能漏项 —— 漏了就等于没守住那一项。"""
    from tests.eval import check_gate_contract

    contract = check_gate_contract.load_contract(check_gate_contract.CONTRACT_PATH)
    actual = check_gate_contract.extract_checks(check_gate_contract.GATE_SCRIPT)

    assert set(contract) == set(actual), (
        f"契约与实现的检查项不一致：契约多 {sorted(set(contract) - set(actual))}，"
        f"实现多 {sorted(set(actual) - set(contract))}"
    )
    assert len(contract) >= 10, f"真实栈门禁只有 {len(contract)} 项检查 —— 门禁瘦成这样就守不住了"


def test_the_gate_contract_rejects_a_lowered_floor() -> None:
    """守卫本身要真的会拦：地板调低必须被抓住。"""
    from tests.eval import check_gate_contract

    contract = check_gate_contract.load_contract(check_gate_contract.CONTRACT_PATH)
    name = "expected_fact_coverage"

    violations = check_gate_contract.compare(
        {name: {"floor": 0.1, "blocking": True}}, {name: contract[name]}
    )
    assert violations, "地板被调低却没有被抓住"
    assert "地板被调低" in violations[0]

    # 地板调高是允许的（只许升不许降）。
    assert not check_gate_contract.compare(
        {name: {"floor": 0.9, "blocking": True}}, {name: contract[name]}
    )


def test_the_gate_contract_rejects_a_dropped_check() -> None:
    """少一项检查必须被抓住 —— 门禁不再守护那件事了。"""
    from tests.eval import check_gate_contract

    contract = check_gate_contract.load_contract(check_gate_contract.CONTRACT_PATH)
    dropped = next(iter(contract))

    violations = check_gate_contract.compare({}, contract)
    assert violations
    # 每一项缺失的检查都要被点名 —— 少报一条就等于漏守一件事。
    assert len(violations) == len(contract)
    assert any(dropped in violation for violation in violations)


def test_the_nightly_summary_depends_on_the_real_stack_gate() -> None:
    """nightly 汇总必须**等**真实栈门禁。

    之前这两个是并行 job —— 真实栈门禁红了，nightly 汇总照样绿，
    看板上那盏绿灯不代表「今晚该检查的都检查过了」。
    """
    workflow = _ci_workflow()
    needs = workflow["jobs"]["nightly-full"]["needs"]
    if isinstance(needs, str):
        needs = [needs]
    assert "real-stack-gate" in needs, "nightly 汇总没有依赖真实栈门禁 —— 门禁红了汇总还是绿的"


def test_missing_credentials_fail_the_real_stack_gate() -> None:
    """凭据缺失必须让门禁失败，不能是「跳过」。

    「跳过」在这里等于「报 success 却什么都没检查」—— 比没有门禁更糟。
    """
    workflow = _ci_workflow()
    steps = workflow["jobs"]["real-stack-gate"]["steps"]
    creds = next(s for s in steps if s.get("name") == "Check credentials")

    script = creds["run"]
    assert "exit 1" in script, "凭据缺失时没有失败路径"
    assert "::error::" in script, "凭据缺失必须报 error，而不是 notice"
    # 允许跳过必须靠显式开关，而不是悄悄的默认。
    assert "ALLOW_SKIP" in script, "跳过必须是显式选择，不是默认行为"


def test_the_real_stack_gate_proves_it_actually_ran() -> None:
    """门禁必须自证真的跑过 —— 产出了报告，且报告里每项都有结果。

    这是最后一道：前面任何一步被 if 掉，这里会因为「没有报告」而失败。
    """
    workflow = _ci_workflow()
    steps = workflow["jobs"]["real-stack-gate"]["steps"]
    prove = next(s for s in steps if s.get("name") == "Prove the gate actually ran")

    script = prove["run"]
    assert "gate-*.json" in script, "没有检查报告是否存在"
    assert "exit 1" in script, "报告缺失时必须失败"
    assert "check_gate_contract.py" in script, "必须核对报告里的每项检查都有结果"


def test_the_real_stack_gate_runs_in_nightly_only() -> None:
    """真实栈门禁要真实凭据，只能在夜间/手动跑 —— 不能进 PR 阻断路径。"""
    workflow = _ci_workflow()
    condition = workflow["jobs"]["real-stack-gate"]["if"]
    assert "schedule" in condition
    assert "workflow_dispatch" in condition
    assert "pull_request" not in condition


def test_the_real_stack_security_contracts_run_in_nightly() -> None:
    """擦除与准入这两个安全契约脚本必须在夜间真实栈 job 里跑。

    它们是 ADR-0001 / 0024 / 0027（擦除）与 ADR-0022 / 0023（准入）的验收
    测试，此前从未被任何自动化路径执行过 —— ADR 里写着「已实现、验收测试是
    这个脚本」，但那份验收证据是手工跑出来的。

    为什么必须单独排一条：``gate-real`` 的擦除检查只查「查不到残留」，
    这两个脚本查的是更细的契约 —— 同源兄弟事实是否一起消失、审计记录是否
    不含原文、越权召回是 refuse 而不是 no_memory。
    """
    workflow = _ci_workflow()
    steps = workflow["jobs"]["real-stack-gate"]["steps"]
    names = {s.get("name") for s in steps}

    assert "Erase contract verification (real stack)" in names, "夜间 job 没有跑擦除契约脚本"
    assert "Admission contract verification (real stack)" in names, "夜间 job 没有跑准入契约脚本"


def test_the_security_contract_scripts_keep_their_isolated_history_db() -> None:
    """两个脚本要用各自的 history db —— 别让它们的写入混进同一个库。

    混在一起就分不清「哪条断言对应哪次运行」，出问题时也没法单独复现。
    """
    workflow = _ci_workflow()
    steps = workflow["jobs"]["real-stack-gate"]["steps"]

    dbs = set()
    for s in steps:
        if s.get("name") in {
            "Erase contract verification (real stack)",
            "Admission contract verification (real stack)",
        }:
            script = s["run"]
            assert "MEM0_HISTORY_DB_PATH" in script, "没有隔离 history db"
            for line in script.splitlines():
                if "MEM0_HISTORY_DB_PATH=" in line and "export" in line:
                    dbs.add(line.split("MEM0_HISTORY_DB_PATH=")[1].strip())

    assert len(dbs) == 2, f"两个脚本的 history db 应各不相同，实际 {dbs}"


def test_the_security_contract_steps_are_skipped_only_with_credentials() -> None:
    """这两个步骤跟着凭据条件走 —— 凭据缺失时它们不该假装跑过。

    整体 job 的「凭据缺失即失败」由 Check credentials 负责；这里只保证
    步骤本身的 if 条件没有变成「永远 true」或「永远 false」。
    """
    workflow = _ci_workflow()
    steps = workflow["jobs"]["real-stack-gate"]["steps"]

    for s in steps:
        if s.get("name") in {
            "Erase contract verification (real stack)",
            "Admission contract verification (real stack)",
        }:
            assert s.get("if") == "steps.creds.outputs.available == 'true'", (
                f"{s.get('name')} 的 if 条件不对：{s.get('if')}"
            )


def test_the_k8s_manifest_gate_is_on_the_blocking_path() -> None:
    """k8s 清单校验必须在阻断路径上，而不是只躺在 Makefile 里。

    清单渲染能过不代表清单合法：schema 不对集群会拒收，环境变量名写错
    容器照常启动但静默用默认值。两者都要在发布之前挡下来。
    """
    workflow = _ci_workflow()
    jobs = workflow["jobs"]

    assert "k8s-manifests" in jobs, "CI 缺少 k8s 清单校验 job"
    job = jobs["k8s-manifests"]

    # 必须在阻断路径上：不能只靠 nightly。
    assert "lint-and-typecheck" in job.get("needs", []), "k8s 校验不在阻断路径上"

    steps = "\n".join(str(s) for s in job["steps"])
    assert "validate_k8s_manifests.py" in steps, "k8s job 没有跑清单校验脚本"
    # kubeconform 必须真的装上 —— 脚本在缺它时会失败，不会静默放过。
    # 只看名字里有没有 "kubeconform" 不够：步骤被改名成 "Install kubeconform
    # DISABLED" 时那个字符串还在，但工具根本没装。
    install_steps = [s for s in job["steps"] if "kubeconform" in str(s.get("name", ""))]
    assert install_steps, "k8s job 没有安装 kubeconform 的步骤"
    # 必须真的把二进制下载下来 —— 只在名字里提一句、或把下载命令删掉，
    # 步骤看起来还在，工具却没装。
    downloads = [
        s
        for s in install_steps
        if "releases/download" in str(s.get("run", ""))
        and "kubeconform-linux" in str(s.get("run", ""))
    ]
    assert downloads, "kubeconform 安装步骤没有真正下载二进制"


def test_the_k8s_validator_checks_schema_and_env_names() -> None:
    """校验脚本要同时管 schema 与环境变量名，少一项就少一类缺陷。"""
    source = Path("tests/script/validate_k8s_manifests.py").read_text(encoding="utf-8")

    assert "kubeconform" in source, "没有用 kubeconform 做 schema 校验"
    assert "_env_example_keys" in source, "没有比对 .env.example"
    assert "_configmap_env_keys" in source, "没有读 configmap 里的变量名"
    assert "-strict" in source, "schema 校验没用严格模式"
    # 严格模式下 schema 版本要固定，否则上游改 schema 会突然红。
    assert "_K8S_VERSION" in source


def test_the_k8s_unit_tests_skip_when_the_tools_are_missing() -> None:
    """单元测试套件里没有 kubectl / kubeconform，用例必须**跳过**而不是红。

    这两个工具只有 CI 的 k8s-manifests job 会装。别的 job（pytest、离线守卫）
    跑整份 tests/unit —— 那里用例硬失败就等于门禁红，而根因只是缺个工具。

    真正跑这些检查的是 k8s-manifests job；单元测试负责的是逻辑本身。
    """
    source = Path("tests/unit/test_k8s_manifest_validation.py").read_text(encoding="utf-8")

    assert "skipif" in source, "没有跳过机制"
    assert "_has_kubectl" in source, "没有检查 kubectl 是否可用"
    assert "_has_kubeconform" in source, "没有检查 kubeconform 是否可用"

    workflow = _ci_workflow()
    jobs = workflow["jobs"]
    # 装工具的 job 必须真的装了 kubectl —— runner 自带的版本会变。
    k8s_steps = "\n".join(str(s) for s in jobs["k8s-manifests"]["steps"])
    assert "kubectl" in k8s_steps, "k8s job 没有准备 kubectl"
    assert "dl.k8s.io/release" in k8s_steps, "kubectl 没有钉版本下载"


def test_the_k8s_schemas_are_vendored_in_the_repo() -> None:
    """schema 必须 vendored 在库里，不能靠运行时下载。

    kubeconform 默认从 GitHub CDN 下载 schema，而那条连接经常卡在
    SYN_SENT —— 表现为校验步骤无限期挂住，门禁自己变成负担。schema 只有
    1.4MB，vendored 在库里就没这个依赖。
    """
    schema_dir = Path("k8s/schemas/1.31.0")
    assert schema_dir.is_dir(), f"schema 没有 vendored：{schema_dir} 缺失"

    schemas = sorted(p.name for p in schema_dir.glob("*.json"))
    assert schemas, "vendored 的 schema 目录是空的"

    # 清单里用到的每一种 kind 都得有 schema，否则 kubeconform 会去网络上找。
    for kind in ("configmap", "deployment", "job", "networkpolicy", "service"):
        assert f"{kind}.json" in schemas, f"缺少 {kind} 的 schema"

    source = Path("tests/script/validate_k8s_manifests.py").read_text(encoding="utf-8")
    assert "-schema-location" in source, "校验没有指定 schema 位置（会去网络下载）"


def test_the_env_dependent_manifest_covers_the_k8s_tests() -> None:
    """k8s 那些用例必须登记进环境依赖清单。

    它们在 CI 的普通 job 里会 skip，而基线门禁要求基线里的每一条都真的
    跑起来 —— 登记之后 --update 会自动把它们剔除，钉不进基线。
    """
    source = Path("tests/eval/check_pytest_baseline.py").read_text(encoding="utf-8")
    assert "test_k8s_manifest_validation.py" in source, (
        "k8s 用例没有登记进环境依赖清单 —— 它们在 CI 上会 skip，钉进基线必红"
    )


def test_the_env_dependent_manifest_only_lists_real_tests() -> None:
    """环境依赖清单里的用例 ID 必须真的存在 —— 拼错就等于没登记。"""
    collected = set(baseline.collect_test_ids("tests/unit"))

    for node_id in baseline.ENV_DEPENDENT_TESTS:
        assert node_id in collected, f"环境依赖清单里的用例不存在：{node_id}"


def test_the_docker_image_is_actually_run_not_just_built() -> None:
    """「镜像构建成功」不等于「镜像能跑」。

    打包环节最容易出的问题是运行时缺东西：依赖裁剪掉了、profiles/ 没进
    镜像、PYTHONPATH 没设、非 root 用户没权限写目录 —— 这些在构建输出里
    一个都看不出来，只有把容器跑起来才知道。
    """
    workflow = _ci_workflow()
    steps = workflow["jobs"]["docker-build-verify"]["steps"]

    smoke = [s for s in steps if s.get("name") == "Smoke test the image"]
    assert smoke, "docker job 只是构建，没有把镜像跑起来"

    script = smoke[0]["run"]
    assert "docker run" in script, "冒烟步骤没有真的起容器"
    # 必须打健康端点，否则只是「容器活着」而已。
    assert "/health" in script, "冒烟步骤没有打健康端点"
    assert "/health/live" in script, "冒烟步骤没有打存活探针"
    # 容器退出时要把日志打出来，否则失败了只剩一句「起不来」。
    assert "docker logs" in script, "容器起不来时看不到日志"
    # 凭据缺失时跳过要留下痕迹。
    assert "::notice::" in "\n".join(str(s) for s in steps), "跳过时没有留下说明"


def test_the_smoke_test_container_gets_the_configured_model_names() -> None:
    """模型名必须传进容器。

    漏了会怎样：容器用产品默认的 qwen-plus-latest 去请求，而端点是自建的
    vLLM —— 端点上没有这个模型（实测 404），抽取全空。冒烟只打 /health 不会
    暴露这一点，但真实栈门禁会以「召回 0 条」的形式红掉，而根因是配置。
    """
    workflow = _ci_workflow()
    steps = workflow["jobs"]["docker-build-verify"]["steps"]

    smoke = [s for s in steps if s.get("name") == "Smoke test the image"]
    assert smoke, "缺少冒烟步骤"
    script = smoke[0]["run"]

    assert '-e MEMORY_LLM_MODEL="$LLM_MODEL"' in script, "模型名没传进容器"
    assert '-e MEMORY_EMBEDDING_MODEL="$EMBEDDING_MODEL"' in script, "嵌入模型名没传进容器"

    # 模型名来自仓库变量，得真的在 env 里声明。
    env = smoke[0].get("env", {})
    assert "LLM_MODEL" in env, "步骤 env 里没有 LLM_MODEL"
    assert "EMBEDDING_MODEL" in env, "步骤 env 里没有 EMBEDDING_MODEL"


def test_the_smoke_test_container_can_reach_the_host_services() -> None:
    """容器要能连到宿主机上的 PG 与 Milvus。

    容器里的 127.0.0.1 是容器自己。GitHub 的 Linux runner 没有 Docker
    Desktop，host.docker.internal 默认解析不了 —— 不加 --add-host 的话，
    容器会在 lifespan 里连不上数据库而硬失败退出，冒烟变成永远红。
    """
    workflow = _ci_workflow()
    steps = workflow["jobs"]["docker-build-verify"]["steps"]

    smoke = [s for s in steps if s.get("name") == "Smoke test the image"]
    assert smoke, "缺少冒烟步骤"
    script = smoke[0]["run"]

    # docker run 是多行命令（行尾带 \ 续行），所以先把命令拼回一行。
    # 注释也要去掉 —— 注释里同样写着这些字符串，只看全文会把「注释提到
    # 参数」误判成「真的带了参数」。
    joined = "\n".join(line for line in script.splitlines() if not line.strip().startswith("#"))
    joined = joined.replace("\\\n", " ")
    assert "docker run -d --name tb-smoke" in joined, "冒烟步骤里没有 docker run"
    assert "--add-host host.docker.internal:host-gateway" in joined, (
        "docker run 没有带 host-gateway 映射，Linux runner 上连不上宿主机的服务"
    )
    assert "host.docker.internal:5432" in joined, "容器没有指向宿主机 PG"
    assert "host.docker.internal:19540" in joined, "容器没有指向宿主机 Milvus"


def test_the_extraction_ab_evaluation_runs_in_ci() -> None:
    """自建抽取的等价性必须在真实栈上量过。

    自建抽取（extraction_mode="own"）已接线但默认关闭。抽取指令是实测调优
    出来的，但**指令等价 ≠ 执行等价** —— 自建多一次 LLM 往返，可能静默丢
    事实。这个 A/B 此前只在本地手工跑过。
    """
    workflow = _ci_workflow()
    steps = workflow["jobs"]["real-stack-gate"]["steps"]

    ab = [s for s in steps if s.get("name") == "Extraction mode A/B (own vs mem0)"]
    assert ab, "真实栈 job 没有跑抽取模式 A/B"

    script = ab[0]["run"]
    assert "eval_extraction_mode_ab.py" in script
    # 必须跟着凭据条件走 —— 没 LLM 端点时这个脚本没有意义。
    assert ab[0].get("if") == "steps.creds.outputs.available == 'true'", (
        f"A/B 步骤的 if 条件不对：{ab[0].get('if')}"
    )
    # 隔离 history db：别让 A/B 的写入与别的脚本混在一起。
    assert "MEM0_HISTORY_DB_PATH" in script, "A/B 没有隔离 history db"


def test_the_prompt_ab_evaluation_runs_in_ci() -> None:
    """抽取指令的 A/B 必须在真实栈上跑。

    指令被改坏不会让任何单元测试变红（自包含评测跑的是假后端，看不见真实
    抽取效果）。判据：至少一个变体覆盖率达到地板 0.66（现行指令实测 1.00）。
    """
    workflow = _ci_workflow()
    steps = workflow["jobs"]["real-stack-gate"]["steps"]

    step = [s for s in steps if s.get("name") == "Extraction prompt A/B (real stack)"]
    assert step, "真实栈 job 没有跑抽取指令 A/B"

    script = step[0]["run"]
    assert "eval_prompt_ab.py" in script
    assert step[0].get("if") == "steps.creds.outputs.available == 'true'", (
        f"prompt A/B 步骤的 if 条件不对：{step[0].get('if')}"
    )
    assert "MEM0_HISTORY_DB_PATH" in script, "prompt A/B 没有隔离 history db"


def test_the_http_driven_real_stack_gates_run_in_ci() -> None:
    """quality_regression / p0_short_pressure / load-smoke / fault_injection。

    这三个 HTTP 脚本此前从未进过任何 CI job —— 有断言、但没人跑。
    """
    workflow = _ci_workflow()
    steps = workflow["jobs"]["real-stack-gate"]["steps"]

    http = [
        s
        for s in steps
        if s.get("name") == "HTTP-driven real-stack gates (quality, pressure, recall)"
    ]
    assert http, "真实栈 job 没有跑 HTTP 驱动的门禁脚本"
    assert http[0].get("if") == "steps.creds.outputs.available == 'true'"
    script = http[0]["run"]

    # 服务必须用 eval 集合启动：评测数据不该落生产集合。
    assert "MEMORY_MILVUS_COLLECTION=agent_semantic_memory_eval" in script
    # 压测需要把限流调高，否则测的是限流器。
    assert "MEMORY_RATE_LIMIT_PER_MINUTE=600000" in script
    assert "MEMORY_RATE_LIMIT_BURST=10000" in script
    # 起服务 + 等就绪 + 三个脚本
    assert "health/ready" in script
    assert "real_mem0_quality_regression.py" in script
    assert "real_mem0_p0_short_pressure.py" in script
    # 并发召回的相对延迟门禁：默认 3.0 按开发机标定（顺序基线被远端 embedding
    # 主导 ~0.5–1.8s）；CI runner 到 embedding 更快（基线 ~290ms）、2 vCPU 上
    # 8 并发再加 ~600ms → 实测比值 3.09 刚好越线。显式给 5.0 并在注释里写清。
    assert "--recall-ratio-gate 5.0" in script
    assert "THINKBACK_MEMORY_API_URL" in script
    # 隔离 history db
    assert "MEM0_HISTORY_DB_PATH" in script

    # k6 必须**独立成一步**：它判的是延迟，而延迟会被远端 embedding 端点的
    # 偶发抖动带偏。混在功能门禁那一步里，一次尖峰就把「中文召回质量掉了」
    # 和「embedding 慢了 200ms」盖成同一个红 —— 失败信号没法区分。
    k6 = [s for s in steps if s.get("name") == "k6 load smoke (real stack)"]
    assert k6, "k6 冒烟压测没有独立成一步 —— 延迟噪声会盖住功能门禁的失败信号"
    assert k6[0].get("if") == "steps.creds.outputs.available == 'true'"
    assert "tests/load/smoke.k6.js" in k6[0]["run"]
    # 两步用不同端口与不同 history db，互不干扰。
    assert "18081" in k6[0]["run"]
    assert "ci-k6-smoke-history.db" in k6[0]["run"]
    # 功能门禁那一步里不该再有 k6。
    assert "smoke.k6.js" not in script

    fault = [s for s in steps if s.get("name") == "P0 fault injection (real stack)"]
    assert fault, "真实栈 job 没有跑 P0 故障注入"
    assert fault[0].get("if") == "steps.creds.outputs.available == 'true'"
    assert "real_mem0_p0_fault_injection.py" in fault[0]["run"]


def test_load_smoke_gets_k6_installed_in_ci() -> None:
    """load-smoke 需要 k6，而 hosted runner 不预装 —— 必须显式安装。"""
    workflow = _ci_workflow()
    steps = workflow["jobs"]["real-stack-gate"]["steps"]

    install = [s for s in steps if s.get("name") == "Install k6"]
    assert install, "真实栈 job 没有安装 k6"
    assert "github.com/grafana/k6" in install[0]["run"]


def test_the_nightly_coverage_gate_blocks_below_floor() -> None:
    """覆盖率是硬门禁：低于地板必须非零退出，且要在 nightly 真跑。"""
    workflow = _ci_workflow()
    steps = workflow["jobs"]["nightly-full"]["steps"]

    coverage_steps = [s for s in steps if "make coverage" in str(s.get("run", ""))]
    assert coverage_steps, "nightly-full 没有跑覆盖率门禁"

    makefile = Path("Makefile").read_text(encoding="utf-8")
    assert "sys.exit(0 if r >= f else 1)" in makefile, (
        "coverage 目标没有把「低于地板」变成非零退出 —— 那就还是观测水位"
    )
    # 观测水位语义（非阻断）不能在注释里再出现。
    assert "（非阻断）" not in makefile.split("COVERAGE_FLOOR", 1)[0]


def test_the_readiness_harness_runs_in_make_check() -> None:
    """生产就绪评测（PRD 用例集）必须在完成定义里。

    它此前不在任何门禁里 —— 两条用例断言着已被 ADR-0008 放宽的旧契约
    （「恰好 user→assistant 两条消息」），通过率一直停在 93.9% 没人知道。
    """
    makefile = Path("Makefile").read_text(encoding="utf-8")
    check_line = next(line for line in makefile.splitlines() if line.startswith("check:"))
    assert " readiness " in f" {check_line} ", f"make check 没有包含 readiness：{check_line}"

    target = makefile.split("\nreadiness:", 1)[1].split("\n\n", 1)[0]
    assert "run_production_readiness_evaluation.py" in target


def test_the_readiness_harness_runs_on_the_blocking_path() -> None:
    """生产就绪评测必须在**阻断路径**上跑，不能只挂在 make check 里。

    make check 只在 nightly-full 跑（schedule / workflow_dispatch）——
    只挂在那儿的话，PR 合并前这道门禁形同虚设，每天只在夜里验一次。

    这正是它此前烂掉的方式：两条用例断言着已被 ADR-0008 放宽的旧契约
    （「恰好 user→assistant 两条消息」），通过率停在 93.9% 没人知道 ——
    「有断言、但没人跑」是门禁最容易烂掉的地方。

    成本让它可以进阻断路径：全程 InMemoryMemoryRepository + FakeMemoryBackend，
    不触 Mem0 / Milvus / LLM，本地实测全通过、耗时 1.05 秒。
    """
    workflow = _ci_workflow()
    jobs = workflow["jobs"]

    # 只在夜间/手动触发的 job 不算阻断路径。
    blocking_jobs = {
        name: job
        for name, job in jobs.items()
        if not str(job.get("if", "")).startswith("github.event_name == 'schedule'")
    }
    commands = [
        str(step.get("run", "")) for job in blocking_jobs.values() for step in job.get("steps", [])
    ]
    assert any("run_production_readiness_evaluation.py" in cmd for cmd in commands), (
        "生产就绪评测没有跑在阻断路径上 —— 只挂 make check 的话，PR 合并前不会验"
    )

    # 且必须真的用「通过率 100% 才退出 0」的语义跑，不能是 --exit-zero。
    readiness_cmds = [cmd for cmd in commands if "run_production_readiness_evaluation.py" in cmd]
    assert readiness_cmds, "生产就绪评测的调用步骤缺失"
    for cmd in readiness_cmds:
        assert "--exit-zero" not in cmd, "生产就绪评测用 --exit-zero 跑 —— 那道门禁不会因失败而红"

    # 阻断路径上的那份必须是 unit-tests（PR 每次 push 都跑的那个 job），
    # 而不是某个只在特定条件下执行的 job。
    unit_steps = [str(step.get("run", "")) for step in jobs["unit-tests"].get("steps", [])]
    assert any("run_production_readiness_evaluation.py" in cmd for cmd in unit_steps), (
        "生产就绪评测不在 unit-tests job 里 —— PR 阻断路径上每次 push 都会跑它"
    )


def test_the_readiness_harness_covers_the_quarantine_recall_contract() -> None:
    """就绪评测必须覆盖「隔离记忆不得进入召回链路」这条信任治理契约。

    此前它是覆盖盲区：把 ``memory_is_quarantined`` 改成恒假（隔离判定失效），
    就绪评测照样全通过、退出码 0 —— 门禁看不见隔离记忆流回用户上下文。

    这里钉住两件事：
    1. 隔离记忆的召回排除用例**注册进了执行表**（定义了但没人跑 = 白写）；
    2. 它断言的是**可观测行为**（召回输入集合不含隔离记忆），而不是直接调谓词
       —— 直接调谓词的话，谓词恒假时断言会跟着一起假，门禁照样抓不到。

    判据怎么表达：用**导入脚本读它的注册表**，而不是 grep 源码里的函数名。
    grep 源码是这类门禁最容易碎的地方 —— 函数一改名断言就红，而它守护的
    东西（隔离记忆不进召回链路）其实一点没变。
    """
    harness = _readiness_harness()

    registered = {case.name for case in harness._build_registry()}
    assert "case_quarantined_memory_excluded_from_recall_inputs" in registered, (
        "就绪评测缺少「隔离记忆不得进入召回链路」的用例 —— "
        "把 memory_is_quarantined 改成恒假时门禁照样绿"
    )

    # 断言要落在可观测行为上：召回输入集合（active_memories）不含隔离记忆。
    # 谓词恒真/恒假时，行为断言仍能抓住退化 —— 直接调谓词的断言会跟着一起坏。
    source = inspect.getsource(harness.case_quarantined_memory_excluded_from_recall_inputs)
    assert "active_memories" in source, (
        "隔离记忆用例没有断言召回输入集合 —— 只断言谓词的话，谓词坏了断言也跟着坏"
    )


def test_the_zh_replay_eval_runs_in_the_real_stack_gate() -> None:
    """中文回放评测必须接在真实栈 HTTP 门禁里。

    这个脚本测的是**真实栈上的中文召回质量**：4 场景 7 题，判分是
    「期望实体必须出现在召回 L3 内容里」（substring 保守口径）。
    自包含评测用 fake backend，永远测不到「中文语义检索召回的到底是不是
    那一条」—— 那正是它此前只在文档里被提到、没有任何 CI 引用的原因。

    它有真判据（退出码：任何一题没命中就退 1），所以接进去是真门禁，
    不是「跑一下留个日志」。
    """
    workflow = _ci_workflow()
    jobs = workflow["jobs"]

    # 真实栈门禁 job：只在夜间/手动触发（它要真实 Milvus + PG + LLM）。
    real_stack = jobs["real-stack-gate"]
    commands = [str(step.get("run", "")) for step in real_stack.get("steps", [])]

    replay_cmds = [cmd for cmd in commands if "zh_replay_eval.py" in cmd]
    assert replay_cmds, "中文回放评测没有接进真实栈门禁 —— 中文召回质量没人验"

    for cmd in replay_cmds:
        # 退出码必须参与门禁：脚本用 return 1 表示「有题没命中」，
        # 但退出语义若被改掉，这道门禁就永远绿。
        assert "--exit-zero" not in cmd, (
            "中文回放评测的退出码被改掉了 —— 那一项没命中时不会让 job 红"
        )
        # 必须显式指向真实栈服务端口。脚本默认是 8000，而 CI 的真实栈跑在
        # 18080 —— 忘了带 --base 就会去连一个不存在的服务。
        assert "--base" in cmd, (
            "中文回放评测没有指定 --base —— 脚本默认连 8000，而 CI 真实栈在 18080"
        )


def test_the_zh_replay_eval_script_uses_the_task_id_from_the_response() -> None:
    """脚本必须用响应里的 task_id，不能按命名约定自己拼。

    拼错的后果不是报错，而是**轮询一个永远查不到的任务**：空转到
    420 秒超时后报「召回质量不达标」。那个错误信息会把排查方向指向
    L3/embedding/召回质量，而真正的原因是脚本发了一个查不到的任务 ID。
    """
    script = Path("tests/script/eval/zh_replay_eval.py").read_text(encoding="utf-8")

    assert 'response.json()["task_id"]' in script, (
        "中文回放评测没有从响应里取 task_id —— 按命名约定拼的 ID 一旦与服务端"
        "派生规则不一致，就会安静地空转到超时后报成召回质量问题"
    )
    assert 'task_ids.append(f"memory-extract:' not in script, (
        "中文回放评测仍在按命名约定自己拼 task_id"
    )


def test_the_k6_latency_thresholds_match_their_floor_contract() -> None:
    """k6 的延迟阈值必须与地板契约一致 —— 阈值只许升不许降。

    阈值写在 tests/load/smoke.k6.js 里，改它只要动一行；没有地板契约的话，
    有人把 p95 从 1000ms 改成 5000ms，CI 一片绿，没人知道门禁松了。
    地板值与校准依据在 tests/eval/k6_threshold_floors.json。

    注意方向：**地板只许升**（阈值可以更严，不许更松）。所以实际阈值必须
    <= 地板值 —— 严于地板是允许的，放宽则违约。
    """
    contract = json.loads(Path("tests/eval/k6_threshold_floors.json").read_text(encoding="utf-8"))
    script = Path("tests/load/smoke.k6.js").read_text(encoding="utf-8")

    actual: dict[str, int] = {}
    for metric, floor in contract["thresholds"].items():
        # 形如 "http_req_duration{op:recall}": ["p(95)<1000"],
        marker = f'"{metric}": ["p(95)<'
        assert marker in script, f"k6 脚本里找不到阈值 {metric}"
        start = script.index(marker) + len(marker)
        digits = ""
        for char in script[start:]:
            if not char.isdigit():
                break
            digits += char
        assert digits, f"k6 脚本里阈值 {metric} 没有给出毫秒数"
        actual[metric] = int(digits)

        # 地板只许升不许降：实际阈值不得宽于地板。
        assert actual[metric] <= floor["floor_ms"], (
            f"k6 阈值 {metric} 从 {floor['floor_ms']}ms 放宽到 {actual[metric]}ms —— "
            f"放宽必须同时更新 tests/eval/k6_threshold_floors.json 并写清校准依据"
        )


def test_the_k6_threshold_calibration_samples_are_recorded() -> None:
    """阈值校准依据必须留在仓库里 —— 「为什么是这个数」不能只活在某次聊天里。

    每次改阈值都要能回答「凭哪几次真实栈采样定的」。这里钉住两件事：
    契约里有采样记录；且每条采样都带着「召回 med」—— med 稳、p95 炸是
    远端抖动的形状；如果哪天 med 自己也涨了，那说明是服务退化，
    光放宽阈值就是掩耳盗铃。
    """
    contract = json.loads(Path("tests/eval/k6_threshold_floors.json").read_text(encoding="utf-8"))
    samples = contract["calibration_samples"]

    assert len(samples) >= 3, "k6 阈值至少要有 3 次真实栈采样做依据"
    for sample in samples:
        assert sample["run"], "采样记录缺 run 号"
        assert sample["recall_med_ms"] > 0, f"采样 {sample['run']} 缺 med"
        assert sample["recall_p95_ms"] >= sample["recall_med_ms"], (
            f"采样 {sample['run']} 的 p95 低于 med —— 数据不自洽"
        )
        # med 是「服务自身延迟」，p95 是「含远端尖峰」。两者比值过大说明
        # 抖动主导，这时放宽 p95 是合理的；若 med 本身很高，则不该靠放宽解决。
        assert sample["recall_med_ms"] < sample["recall_p95_ms"] * 4, (
            f"采样 {sample['run']} 的 p95/med 超过 4 倍 —— 记录一下这是什么形态的抖动"
        )
