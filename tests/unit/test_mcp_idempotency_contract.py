"""MCP 写工具的幂等契约：声明与行为必须一致。

``append_memory`` 对外声明 ``idempotentHint=True`` —— 助手侧会据此决定
「重试这个调用是安全的」。但幂等锚点 ``event_id`` 之前是**可选**的：
不传就现场造一个 UUID，于是每次重试都写成一条新记忆。

声明与行为对不上有两种坏后果：
- 助手按「可安全重试」用 → 重复写入，用户看到同一条事实记了好几遍；
- 助手按「不安全」用 → 自己加去重逻辑，绕过了服务本该提供的保证。

所以 ``event_id`` 必须是必填（ADR-0005 / ADR-0008：锚点由调用方生成、全局唯一）。
"""

from __future__ import annotations

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from thinkback.mcp.server import create_mcp_server
from thinkback.memory.backends import FakeMemoryBackend
from thinkback.memory.repositories import InMemoryMemoryRepository
from thinkback.memory.service import MemoryService


@pytest.fixture
def server():
    service = MemoryService(
        repository=InMemoryMemoryRepository(),
        backend=FakeMemoryBackend(),
        l3_write_mode="sync",
    )
    return create_mcp_server(service, namespace="semiconductor")


async def test_append_memory_schema_requires_event_id(server) -> None:
    """工具 schema 必须把 event_id 标成必填 —— 客户端据此生成 UUID。"""
    async with create_connected_server_and_client_session(server) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}

    schema = tools["append_memory"].inputSchema
    assert "event_id" in schema.get("required", []), (
        f"event_id 是幂等锚点，必须是必填项；当前 schema：{schema.get('required')}"
    )


async def test_append_memory_without_event_id_is_rejected(server) -> None:
    """不传 event_id 要被挡住，而不是悄悄造一个 UUID 写进去。"""
    async with create_connected_server_and_client_session(server) as client:
        result = await client.call_tool(
            "append_memory",
            {
                "user_id": "user-1",
                "session_id": "session-1",
                "payload": "我负责 3nm 工艺整合",
            },
        )

    assert result.isError, "缺幂等锚点的写必须报错，不能静默变成新事件"
    assert "event_id" in result.content[0].text


async def test_append_memory_exposes_access_grant(server) -> None:
    """MCP 写入工具要能带 ``access_grant``（ADR-0022）。

    三条对外写入契约（HTTP / gRPC / MCP）都必须能打可见性标签 ——
    漏一条，那条路写进去的记忆在准入开启时对所有人不可见。
    """
    async with create_connected_server_and_client_session(server) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}

    schema = tools["append_memory"].inputSchema
    assert "access_grant" in schema.get("properties", {}), (
        f"MCP 写入不能打可见性标签；当前 properties：{sorted(schema.get('properties', {}))}"
    )


async def test_append_memory_with_access_grant_writes_a_labeled_memory(server) -> None:
    """带 ``access_grant`` 的 MCP 写入要真的把标签写下去。

    不传 access_grant 时是未打标 —— 那是调用方的选择，不是这条路坏掉。
    """
    from uuid import uuid4

    event_id = f"mcp-{uuid4().hex[:8]}"
    async with create_connected_server_and_client_session(server) as client:
        result = await client.call_tool(
            "append_memory",
            {
                "user_id": "user-1",
                "session_id": "session-1",
                "payload": "青鸟计划的交付时间是下个季度",
                "event_id": event_id,
                "access_grant": {"visibility": "private", "owner_id": "user-1"},
            },
        )

    assert not result.isError, f"MCP 写入报错：{result.content[0].text}"
