"""mem0 的 ``session_scope`` 键拼法 —— **权威定义只有这一处**。

**为什么单独成文件**（B4，ADR-0019 §1 的「引擎形状不外泄」）

这个键是 mem0 的**内部形状**：``mem0.memory.main._build_session_scope`` 的
口径（键按字母序 ``agent_id → run_id → user_id``，我们不传 ``run_id``）。
它此前在两处各写一份：

- ``Mem0LibraryMemoryBackend._mem0_session_scope``（服务侧删引擎历史时用）
- ``memory/erase_scanner.py::mem0_session_scope``（**独立核验器**扫
  SQLite 时用）

两份「复刻」意味着**改一处忘一处 ⇒ 独立核验扫不到残留，而服务那边
真的删了**（或反过来）—— 那种不一致会让核验结论随实现漂移，正是
ADR-0024 要防的事。

**为什么不放 mem0 包里**：独立核验器的设计前提是「**不启动服务进程、
不信任服务生成的结论**」（``cli/verify_erase.py`` 的 docstring）。
它确实可以在同一个仓库里 import mem0 适配器（仓库本来就依赖 mem0），
但那会让核验器在 import 期拉进 mem0 的客户端栈 —— 核验器的作用恰恰是
「在没有服务的地方也能查」。所以抽成一个**零依赖的纯函数模块**：
服务侧与核验器都从它取，谁都不拖谁。

**口径必须与 mem0 2.2.1 一致**：键按字母序 ``agent_id → run_id → user_id``
（``run_id`` 我们不传），值做百分号 / ``&`` / ``=`` 转义。
"""

from __future__ import annotations


def mem0_session_scope(user_id: str, agent_id: str) -> str:
    """mem0 的 session scope 键（与 mem0 2.2.1 的 ``_build_session_scope`` 同口径）。

    键按字母序：agent_id → run_id → user_id（``run_id`` 不传）。
    """

    values = {"agent_id": agent_id, "user_id": user_id}

    def escape(value: str) -> str:
        return value.replace("%", "%25").replace("&", "%26").replace("=", "%3D")

    return "&".join(
        f"{key}={escape(str(values[key]))}"
        for key in ("agent_id", "run_id", "user_id")
        if values.get(key)
    )


__all__ = ["mem0_session_scope"]
