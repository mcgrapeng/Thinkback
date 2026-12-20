"""k8s 清单校验脚本自身的单元测试。

脚本在 CI 里跑，但它是「门禁的门禁」—— 如果脚本自己有 bug，CI 会一直
报绿。所以这里直接测它的判定逻辑，不依赖真实的 k8s 集群。
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from tests.script import validate_k8s_manifests as validator

_K8S_DIR = Path("k8s")
_ENV_EXAMPLE = Path(".env.example")


def _has_kubeconform() -> bool:
    return shutil.which("kubeconform") is not None


def _has_kubectl() -> bool:
    return shutil.which("kubectl") is not None


# 清单校验需要 kubectl（渲染）与 kubeconform（schema 校验）。这两个工具不是
# 单元测试套件的依赖 —— 只有 k8s-manifests 那个 CI job 会装它们。
#
# 所以：工具不在时**跳过**相关用例，而不是让它们红。CI 的 k8s job 会真跑
# 这些检查（那才是门禁）；单元测试套件负责的是逻辑本身。
needs_k8s_tools = pytest.mark.skipif(
    not (_has_kubectl() and _has_kubeconform()),
    reason="需要 kubectl 与 kubeconform（由 CI 的 k8s-manifests job 提供）",
)


def _write_manifests(tmp_path: Path, deployment_extra: str = "") -> Path:
    """抄一份 k8s 清单到临时目录，可选地注入 deployment 的额外片段。"""
    target = tmp_path / "k8s"
    shutil.copytree(_K8S_DIR, target)
    deployment = target / "deployment-api.yaml"
    deployment.write_text(
        deployment.read_text(encoding="utf-8") + deployment_extra,
        encoding="utf-8",
    )
    return target


@needs_k8s_tools
def test_the_real_manifests_pass_validation() -> None:
    """仓库里真实的清单必须过 —— 否则门禁从第一天起就是红的。"""
    result = validator.validate(_K8S_DIR, _ENV_EXAMPLE)

    assert result["ok"], f"真实清单没通过校验：{result['failures']}"
    assert result["resources"] > 0, "渲染出了 0 个资源"
    assert "Deployment" in result["kinds"]
    assert "ConfigMap" in result["kinds"]


@needs_k8s_tools
def test_a_broken_env_var_name_is_reported() -> None:
    """configmap 里的变量名不存在时必须报出来。

    这是踩过的坑：``MEMORY_BACKEND_MAX_CONCURRENT_CALLS`` 这个名字并不存在，
    容器照常启动、只是限流静默失效。
    """
    tmp_path = Path("/tmp") / "tb-k8s-drift-test"
    shutil.rmtree(tmp_path, ignore_errors=True)
    manifests = _write_manifests(tmp_path)
    configmap = manifests / "configmap.yaml"
    configmap.write_text(
        configmap.read_text(encoding="utf-8").replace(
            "MEMORY_BACKEND_MAX_CONCURRENT_WRITES",
            "MEMORY_BACKEND_MAX_CONCURRENT_CALLS",
        ),
        encoding="utf-8",
    )

    result = validator.validate(manifests, _ENV_EXAMPLE)

    assert not result["ok"], "变量名不存在却没报错"
    assert result["env_failures"], "没有归类到 env_failures"
    assert "MEMORY_BACKEND_MAX_CONCURRENT_CALLS" in result["failures"][0]


@needs_k8s_tools
def test_a_render_failure_is_reported_not_raised() -> None:
    """渲染失败要变成一条可读的失败，不是抛栈。"""
    tmp_path = Path("/tmp") / "tb-k8s-render-fail"
    shutil.rmtree(tmp_path, ignore_errors=True)
    broken = tmp_path / "k8s"
    broken.mkdir(parents=True)
    (broken / "kustomization.yaml").write_text(
        "resources:\n  - does-not-exist.yaml\n",
        encoding="utf-8",
    )

    result = validator.validate(broken, _ENV_EXAMPLE)

    assert not result["ok"]
    assert result["render_failures"], "渲染失败没有被记录"


@pytest.mark.skipif(not _has_kubeconform(), reason="需要 kubeconform")
@needs_k8s_tools
def test_an_invalid_schema_is_reported(tmp_path: Path) -> None:
    """schema 不合法的资源必须被抓出来。"""
    manifests = _write_manifests(tmp_path, deployment_extra="\n")
    deployment = manifests / "deployment-api.yaml"
    deployment.write_text(
        deployment.read_text(encoding="utf-8").replace(
            "replicas: 1",
            'replicas: "two"',
        ),
        encoding="utf-8",
    )

    result = validator.validate(manifests, _ENV_EXAMPLE)

    assert not result["ok"], "schema 非法却没报错"
    assert result["schema_failures"], "没有归类到 schema_failures"


@needs_k8s_tools
def test_the_cli_writes_a_report(tmp_path: Path) -> None:
    """CLI 要能出 JSON 报告（夜间 job 会留档）。"""
    report = tmp_path / "k8s-report.json"
    completed = subprocess.run(  # noqa: S603
        [
            sys.executable,
            "tests/script/validate_k8s_manifests.py",
            "--report",
            str(report),
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert report.is_file(), "报告文件没生成"
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["report_type"] == "k8s_manifest_validation"
    assert payload["ok"] is True


def test_the_env_example_keys_are_read_from_the_real_file() -> None:
    """.env.example 的键解析要认注释、空行与带引号的值。"""
    tmp_path = Path("/tmp") / "tb-env-example-test"
    shutil.rmtree(tmp_path, ignore_errors=True)
    tmp_path.mkdir(parents=True)
    sample = tmp_path / ".env.example"
    sample.write_text(
        "# 注释\n"
        "\n"
        "MEMORY_LLM_MODEL=qwen-plus-latest\n"
        'MEMORY_LLM_KEY="quoted-value"\n'
        "not_an_env_var\n"
        "lower_case=1\n",
        encoding="utf-8",
    )

    keys = validator._env_example_keys(sample)

    assert "MEMORY_LLM_MODEL" in keys
    assert "MEMORY_LLM_KEY" in keys
    assert "not_an_env_var" not in keys
    assert "lower_case" not in keys


def test_the_configmap_scan_only_covers_our_own_prefixes() -> None:
    """postgres / hindsight 的变量名不在 .env.example 里，不该被当成漂移。"""
    docs = [
        {
            "kind": "ConfigMap",
            "data": {
                "MEMORY_LLM_MODEL": "x",
                "POSTGRES_HOST": "y",
                "HINDSIGHT_API_PORT": "8888",
            },
        }
    ]

    keys = validator._configmap_env_keys(docs)

    assert keys == {"MEMORY_LLM_MODEL"}, "把随附服务的变量名也算进来了"


@needs_k8s_tools
def test_the_rendered_manifests_are_valid_yaml() -> None:
    """渲染结果必须是可解析的 YAML —— 解析不了时门禁要报出来而不是崩。"""
    rendered, failures = validator._render(_K8S_DIR)

    assert not failures, f"渲染失败：{failures}"
    docs = [doc for doc in yaml.safe_load_all(rendered) if doc]
    assert docs, "渲染结果里没有文档"


def test_the_subprocesses_have_a_timeout() -> None:
    """外部工具必须有超时上限。

    kubeconform 在 cwd 建不出 schema 缓存目录时会一直卡在读 stdin 上 ——
    没有超时的话，整个 CI job 无限期挂住，门禁自己变成负担。
    """
    assert validator._SUBPROCESS_TIMEOUT > 0, "子进程没有超时上限"
    assert validator._SUBPROCESS_TIMEOUT <= 300, "超时太长，卡住时要等太久"


@needs_k8s_tools
def test_the_subprocesses_do_not_run_from_a_temporary_directory(tmp_path: Path) -> None:
    """子进程不能在临时目录里跑。

    kubeconform 把 schema 缓存目录建在 cwd 下，在 /tmp/... 里它建不出来时
    会卡在读 stdin 上。这条断言守住 cwd 用仓库根。
    """
    manifests = _write_manifests(tmp_path)

    # 渲染在临时目录的清单上，但 cwd 是仓库根 —— 所以它必须能正常返回。
    rendered, failures = validator._render(manifests)

    assert not failures, f"渲染失败：{failures}"
    assert rendered.strip(), "渲染结果为空"


@needs_k8s_tools
def test_the_vendored_schemas_cover_every_kind_in_the_manifests() -> None:
    """vendored 的 schema 必须覆盖清单里出现的每一种 kind。

    少一个 kind，kubeconform 就会去网络上下载 —— 而 GitHub 的 CDN 连接
    经常卡在 SYN_SENT，表现为校验步骤无限期挂住。
    """
    schema_dir = _K8S_DIR / "schemas" / validator._K8S_VERSION
    assert schema_dir.is_dir(), f"没有 vendored 的 schema 目录：{schema_dir}"

    vendored = {p.stem for p in schema_dir.glob("*.json")}
    assert vendored, "vendored 的 schema 目录是空的"

    rendered, failures = validator._render(_K8S_DIR)
    assert not failures, f"渲染失败：{failures}"

    kinds = {str(doc.get("kind")) for doc in yaml.safe_load_all(rendered) if doc}
    # kubeconform 用小写 kind 找文件（模板里的 {{ .ResourceKind }} 已小写化），
    # 所以这里也按小写比。
    missing = sorted(kind.lower() for kind in kinds if kind.lower() not in vendored)
    assert not missing, f"这些 kind 没有 vendored 的 schema：{missing}"


def test_the_schema_location_points_at_the_vendored_directory() -> None:
    """校验必须用 vendored 的 schema，而不是默认去网络下载。"""
    location = validator._schema_location(_K8S_DIR)

    assert location is not None, "没找到 vendored 的 schema 目录"
    assert validator._K8S_VERSION in location, "schema 目录没有带版本号"
    assert "{{ .ResourceKind }}" in location, "schema 模板不对，kubeconform 找不到文件"


def test_a_missing_kubeconform_is_an_error_not_a_silent_pass(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """kubeconform 没装时必须报错，不能当成「校验通过」。"""
    monkeypatch.setattr(validator.shutil, "which", lambda _name: None)

    failures = validator._validate_schema("kind: ConfigMap\n", manifests_dir=_K8S_DIR)

    assert failures, "缺 kubeconform 却当成通过了"
    assert "kubeconform" in failures[0]
