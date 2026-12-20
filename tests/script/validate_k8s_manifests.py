"""k8s 清单渲染 + schema 校验门禁。

为什么需要它：``make k8s-render`` 只把清单打印出来就算完事 —— 渲染能过
不代表清单合法。集群会拒收 schema 不对的资源，而那要等到部署那天才暴露。
这里把三件事挡在 PR 之前：

1. ``kubectl kustomize`` 能渲染出清单（kustomization 引用的文件都在）；
2. 每个资源都通过 kubeconform 的**严格** schema 校验；
3. thinkback 自有的环境变量名与 ``.env.example`` 一致 —— 名字写错时
   容器照常启动、只是静默用默认值，最难发现。

第 3 条是踩过的坑：configmap 里曾写着 ``MEMORY_BACKEND_MAX_CONCURRENT_CALLS``，
而真实字段是 ``MEMORY_BACKEND_MAX_CONCURRENT_CALLS_WRITES`` / ``_READS``，
于是限流静默失效。

退出码 0 = 清单可部署；非 0 = 清单有问题，不要发布。
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

# thinkback 自己拥有的环境变量前缀。postgres / hindsight 是随附服务的，
# 它们的变量名不在 .env.example 里，不归本门禁管。
_OWNED_PREFIXES = ("MEMORY_", "THINKBACK_", "APP_", "LOG_", "DEBUG")
_ENV_KEY = re.compile(r"^[A-Z_][A-Z0-9_]*=")

# kubeconform 用哪个 k8s 版本校验。选一个比目标集群老的版本：老版本的
# schema 更严格，新加的字段在老 schema 里会被拒。
_K8S_VERSION = "1.31.0"

# 子进程超时（秒）。渲染与校验都只该花几秒；不给上限的话，一旦外部工具
# 卡在读 stdin 上，整个 CI job 会无限期挂住 —— 门禁自己变成负担。
_SUBPROCESS_TIMEOUT = 120


def _run(command: list[str], *, cwd: Path) -> tuple[int, str, str]:
    """执行命令并返回 (退出码, stdout, stderr)。"""
    try:
        completed = subprocess.run(  # noqa: S603
            command,
            cwd=cwd,
            capture_output=True,
            text=True,
            check=False,
            timeout=_SUBPROCESS_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        return 124, "", f"{command[0]} 超过 {_SUBPROCESS_TIMEOUT} 秒没返回"
    return completed.returncode, completed.stdout, completed.stderr


def _render(manifests_dir: Path) -> tuple[str, list[str]]:
    """渲染清单，返回 (yaml 文本, 错误列表)。"""
    code, stdout, stderr = _run(
        ["kubectl", "kustomize", str(manifests_dir)],
        # cwd 用仓库根：清单路径已经是绝对/相对参数，不依赖 cwd；但工具的
        # 缓存目录会建在 cwd 下，用仓库根才不会被临时目录卡住。
        cwd=Path.cwd(),
    )
    if code != 0:
        return "", [f"kubectl kustomize 失败（退出码 {code}）：{stderr.strip()}"]
    return stdout, []


def _schema_location(manifests_dir: Path) -> str | None:
    """schema 存放位置。

    优先用仓库里 vendored 的 schema（``k8s/schemas/<版本>/``）：kubeconform
    默认从网络下载 schema，而 GitHub 的 CDN 连接经常卡在 SYN_SENT —— 表现
    是校验步骤无限期挂住，整个门禁变成负担。schema 只有 1.4MB，vendored
    在库里就没这个依赖。

    找不到 vendored 的 schema 时返回 None，让 kubeconform 走网络下载。
    """
    local_dir = manifests_dir / "schemas" / _K8S_VERSION
    if local_dir.is_dir() and any(local_dir.glob("*.json")):
        # 模板变量是 {{ .ResourceKind }}：kubeconform 按 kind 取文件名，
        # 所以本地目录里的文件名是 configmap.json / deployment.json …
        return str(local_dir / "{{ .ResourceKind }}.json")
    return None


def _validate_schema(rendered: str, *, manifests_dir: Path) -> list[str]:
    """kubeconform 需要从 stdin 读 YAML。"""
    binary = shutil.which("kubeconform")
    if binary is None:
        return ["kubeconform 未安装，schema 校验无法执行。装它：brew install kubeconform"]

    command = [
        binary,
        "-strict",
        "-summary",
        f"-kubernetes-version={_K8S_VERSION}",
    ]
    location = _schema_location(manifests_dir)
    if location is not None:
        command.extend(["-schema-location", location])
    command.append("-")

    try:
        completed = subprocess.run(  # noqa: S603
            command,
            # cwd 必须是仓库根，不能是清单所在目录：kubeconform 把 schema 缓存
            # 目录建在 cwd 下，临时目录（如 /tmp/...）里它建不出来时会一直卡在
            # 读 stdin 上 —— 表现为整个测试套件挂住。
            cwd=Path.cwd(),
            input=rendered,
            capture_output=True,
            text=True,
            check=False,
            timeout=_SUBPROCESS_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        return [f"kubeconform 超过 {_SUBPROCESS_TIMEOUT} 秒没返回"]
    if completed.returncode == 0:
        return []
    detail = (completed.stdout or completed.stderr).strip()
    return [f"kubeconform 校验失败（退出码 {completed.returncode}）：{detail}"]


def _env_example_keys(env_example: Path) -> set[str]:
    """读 .env.example 里的变量名。"""
    keys: set[str] = set()
    for line in env_example.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if _ENV_KEY.match(stripped):
            keys.add(stripped.split("=", 1)[0])
    return keys


def _configmap_env_keys(docs: list[dict[str, Any]]) -> set[str]:
    """取 configmap 里 thinkback 自有的环境变量名。"""
    keys: set[str] = set()
    for doc in docs:
        if doc.get("kind") != "ConfigMap":
            continue
        for key in doc.get("data") or {}:
            if key.startswith(_OWNED_PREFIXES):
                keys.add(key)
    return keys


def _parse_docs(rendered: str) -> list[dict[str, Any]]:
    """把渲染结果拆成文档列表。"""
    import yaml

    return [doc for doc in yaml.safe_load_all(rendered) if doc]


def validate(manifests_dir: Path, env_example: Path) -> dict[str, Any]:
    """跑全部三项检查，返回结构化结果。"""
    failures: list[str] = []

    rendered, render_failures = _render(manifests_dir)
    failures.extend(render_failures)

    docs: list[dict[str, Any]] = []
    schema_failures: list[str] = []
    env_failures: list[str] = []

    if rendered:
        try:
            docs = _parse_docs(rendered)
        except Exception as exc:  # noqa: BLE001
            failures.append(f"渲染结果不是合法 YAML：{exc}")
        else:
            schema_failures = _validate_schema(rendered, manifests_dir=manifests_dir)
            failures.extend(schema_failures)

            known = _env_example_keys(env_example)
            unknown = sorted(_configmap_env_keys(docs) - known)
            if unknown:
                env_failures = [
                    "configmap 里的这些变量名在 .env.example 里不存在，"
                    "部署后会静默用默认值：" + ", ".join(unknown)
                ]
                failures.extend(env_failures)

    return {
        "report_type": "k8s_manifest_validation",
        "k8s_version": _K8S_VERSION,
        "resources": len(docs),
        "kinds": sorted({str(doc.get("kind")) for doc in docs}),
        "render_failures": render_failures,
        "schema_failures": schema_failures,
        "env_failures": env_failures,
        "ok": not failures,
        "failures": failures,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifests", default="k8s", help="清单目录")
    parser.add_argument("--env-example", default=".env.example", help="环境变量样例")
    parser.add_argument("--report", default=None, help="把结果写到这个 JSON 路径")
    args = parser.parse_args()

    manifests_dir = Path(args.manifests)
    env_example = Path(args.env_example)

    if not manifests_dir.is_dir():
        print(f"清单目录不存在：{manifests_dir}", file=sys.stderr)
        return 2
    if not env_example.is_file():
        print(f"环境变量样例不存在：{env_example}", file=sys.stderr)
        return 2

    result = validate(manifests_dir, env_example)

    if args.report:
        Path(args.report).write_text(
            json.dumps(result, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    print(f"清单目录：{manifests_dir}｜k8s schema 版本 {_K8S_VERSION}")
    print(f"渲染出 {result['resources']} 个资源：{', '.join(result['kinds'])}")
    if result["ok"]:
        print("结论：清单可部署")
        return 0
    print("结论：清单有问题，不要发布")
    for failure in result["failures"]:
        print(f"  - {failure}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
