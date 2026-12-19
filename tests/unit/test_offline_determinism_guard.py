"""测试确定性守卫：``tests/unit`` 不得触网、不得连真实依赖。

为什么要有这个文件
------------------
``AGENTS.md`` 原来有一行文字：「测试确定性：无网络、无真实 LLM / Milvus /
Mem0，用 ``FakeMemoryBackend`` 与内存仓储。」

这句话是**愿望**，不是机制 —— 没有任何东西阻止某条新用例去连真实的
Milvus 或 LLM 端点。实测本套件当前确实零出网（唯一的连接是 gRPC 用例的
loopback），所以这条约束可以从文字升级成守卫。

守卫的做法：**真的跑一遍套件**，把 socket 的 connect / getaddrinfo 全部
拦下来。任何指向非 loopback 地址的连接尝试都会让这条用例失败。

为什么不用静态扫描：静态扫「``import requests``」这类模式会漏掉
``httpx``、``urllib``、``grpc.insecure_channel``、SQLAlchemy 引擎直连 PG
等一堆写法，而且误报一堆（导入了但没用）。运行时拦截是唯一可靠的判据。

代价：这条用例要把整个 ``tests/unit`` 跑一遍（约 2.5 分钟）。它是**审计层**，
不进 ``make check``（``check`` 里的 ``test`` 本身就会跑一遍套件，再跑一遍
等于翻倍）。放进 CI 的独立 job 与 ``make audit`` 同级。
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

#: 允许连接的目标：loopback 与本地 unix socket。
#:
#: gRPC 用例（``test_integration_contract.py``）会在 127.0.0.1 上起一个真实的
#: 临时 server 并连它 —— 那是本机回环，不出网，不影响确定性。
_ALLOWED_HOSTS = frozenset({"127.0.0.1", "::1", "localhost", "0.0.0.0", ""})

#: 把套件跑在子进程里的脚本。拦 socket 必须发生在**被测代码之前**，
#: 所以不能在本进程里 import pytest 再跑 —— 那样拦截会晚于收集期。
_PROBE = r"""
import socket
import sys

allowed = {"127.0.0.1", "::1", "localhost", "0.0.0.0", ""}
violations = []

_connect = socket.socket.connect
_connect_ex = socket.socket.connect_ex
_getaddrinfo = socket.getaddrinfo


def _host_of(address):
    if isinstance(address, tuple) and address:
        return str(address[0])
    return str(address)


def _is_local_unix_socket(address):
    # AF_UNIX addresses are filesystem paths / abstract names, not remote
    # endpoints.  Local IPC sockets (including harness daemon sockets) are
    # deterministic and explicitly allowed by the guard's contract.
    return isinstance(address, (str, bytes))


def guarded_connect(self, address):
    host = _host_of(address)
    if not _is_local_unix_socket(address) and host not in allowed:
        violations.append(("connect", host))
    return _connect(self, address)


def guarded_connect_ex(self, address):
    host = _host_of(address)
    if not _is_local_unix_socket(address) and host not in allowed:
        violations.append(("connect_ex", host))
    return _connect_ex(self, address)


def guarded_getaddrinfo(host, *args, **kwargs):
    name = "" if host is None else str(host)
    if name not in allowed:
        violations.append(("dns", name))
    return _getaddrinfo(host, *args, **kwargs)


socket.socket.connect = guarded_connect
socket.socket.connect_ex = guarded_connect_ex
socket.getaddrinfo = guarded_getaddrinfo

import pytest  # noqa: E402

code = pytest.main(
    [
        "tests/unit",
        "-q",
        "--no-header",
        "-p",
        "no:cacheprovider",
        # 本文件自己就在 tests/unit 里；跳过它，否则无限递归。
        "--deselect",
        "tests/unit/test_offline_determinism_guard.py",
    ]
)

print("VIOLATIONS=" + repr(sorted(set(violations))))
sys.exit(0 if code == 0 and not violations else 1)
"""


@pytest.mark.slow
def test_unit_suite_never_touches_the_network() -> None:
    """整个 ``tests/unit`` 套件不得有任何非 loopback 的网络连接。

    判据是运行时拦截，不是静态扫描 —— 「没有 import requests」证明不了
    「没有出网」，httpx / urllib / grpc / SQLAlchemy 都能绕开这类扫描。
    """
    # 探针写到临时目录，不落在仓库根：CI 里 ``ruff format --check .`` 与本用例
    # 的 job 是并行跑的（两者都只 needs lint-and-typecheck），探针落在仓库根会被
    # ruff 当成一个待格式化的源码文件扫到 —— 那个 job 随机红，而红的不是真缺陷。
    # cwd 仍是仓库根：套件要从仓库根跑，import 路径才对。
    with tempfile.TemporaryDirectory() as tmp:
        probe = Path(tmp) / "_offline_probe.py"
        probe.write_text(_PROBE, encoding="utf-8")
        result = subprocess.run(
            [sys.executable, str(probe)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
            timeout=1800,
        )

    assert result.returncode == 0, (
        "tests/unit 有出网行为或套件本身失败。\n"
        f"--- stdout 尾部 ---\n{result.stdout[-3000:]}\n"
        f"--- stderr 尾部 ---\n{result.stderr[-1500:]}"
    )
    assert "VIOLATIONS=[]" in result.stdout, result.stdout[-2000:]
