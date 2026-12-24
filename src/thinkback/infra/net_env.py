"""网络环境策略：内部端点与本机服务不该走机器上的 HTTP/SOCKS 代理。

两个具体危害：

- **劫持直连**：httpx / urllib / grpc 默认读 ``http_proxy`` 环境变量，机器上
  配了个人代理时，对 127.0.0.1 与内网网关的直连会被送进代理（表现为
  UNAVAILABLE，而不是「连不上」这种能指错方向的报错）。
- **构造期就炸**：SOCKS 代理要求装 ``socksio``，缺了的话客户端在
  **构造阶段**就抛 ImportError。预热只记一条 warning，用户看到的现象是
  「抽取一直为空、召回 0 条」，日志里没有任何指向代理的线索。

这个坑踩过一次：``gate_real.py`` 自己清了代理环境变量，所以真实栈门禁一路
绿；而同一台机器上正常启动的服务，抽取链整个是断的。

所以统一在这里：**每个碰真实栈的脚本启动时都显式声明一次**，别再依赖
「记得清环境变量」。客户端层（mem0 / embedder / LLM）另有 ``trust_env=False``
的兜底，两处都要：脚本层管脚本自己的 HTTP 调用，客户端层管后端调用。
"""

from __future__ import annotations

import os

import httpx

#: 这些变量会让 httpx / urllib / grpc 走代理。
PROXY_ENV_KEYS: tuple[str, ...] = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
    # gRPC 有**自己的一对**代理变量，不认 http_proxy。漏掉它们的后果是：
    # Milvus 连接被送进代理，报的是
    # ``HTTP proxy returned response code 403`` +
    # ``MilvusException: Fail connecting to server on localhost:19531`` ——
    # 看着像服务端挂了，其实是本机代理拦的。
    "GRPC_PROXY",
    "grpc_proxy",
)


def disable_env_proxy() -> None:
    """关掉环境代理，并让 ``NO_PROXY=*`` 兜住只认 no_proxy 的客户端。

    在 ``load_dotenv()`` **之后**调用：``.env`` 里也可能带代理设置。
    """
    for key in PROXY_ENV_KEYS:
        os.environ.pop(key, None)
    os.environ["NO_PROXY"] = "*"
    os.environ["no_proxy"] = "*"


def build_internal_http_client(
    *,
    proxy: str | None = None,
    timeout: float | httpx.Timeout | None = None,
) -> httpx.Client:
    """给内部端点建 httpx 客户端。

    **默认不读环境代理**（``trust_env=False``）—— 内部网关不该被机器上配置的
    HTTP/SOCKS 代理劫持（SOCKS 代理缺 socksio 时还会在构造阶段就炸）。
    这是默认口径，别改。

    ``proxy`` 非空时显式走**指定**的出口。这是给「内网端点只能经跳板机
    访问」的部署场景用的：比如某些受限网络里，直连内网 IP 会被网络策略
    拦掉（``Connection blocked by network allowlist``），必须经本机代理。

    与环境变量的区别是显式的、可审计的：走哪个出口写在配置里，而不是
    「碰巧环境里有」。
    """
    if proxy:
        return httpx.Client(trust_env=False, proxy=proxy, timeout=timeout)
    return httpx.Client(trust_env=False, timeout=timeout)
