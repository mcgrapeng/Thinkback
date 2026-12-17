# SDK Examples

Client examples for the Thinkback memory service. For the HTTP contract itself see
[the API reference](API.md); the gRPC contract lives in `proto/memory.proto`.

The business surface needs no API key, no scope, and no tenant header — Thinkback runs on an
internal network and the network is the trust boundary. Two headers are still worth sending:

| Header | Value |
| --- | --- |
| `Idempotency-Key` | `idem_001` — replay-safe writes (24h cache) |
| `X-Trace-Id` | `trace_001` — correlates your logs with the service logs |

Request bodies are the service's own Pydantic schemas (`thinkback.memory.schemas`). Unknown
fields are rejected, so removed fields such as `intent` must not be sent.

Local development runs the API on `http://127.0.0.1:7002` (`make dev`); in Docker and
Kubernetes it listens on `:8000`.

---

## Python

```python
import httpx

client = httpx.Client(base_url="http://127.0.0.1:7002", timeout=30.0)

# Append one source event (triggers the L1/L2/L3 pipeline)
response = client.post(
    "/v2/memory/events",
    headers={"Idempotency-Key": "idem-001"},
    json={
        "request_id": "req-001",
        "user_id": "alice",
        "session_id": "support-001",
        "event": {
            "event_id": "event-001",
            "source": "chat_round",
            "role": "user",
            "payload": "I prefer dark mode and vim keybindings.",
            "occurred_at": "2026-01-15T10:00:00Z",
        },
        # 可见性标签（ADR-0022）：不传 = 未打标，准入开启时对所有人不可见。
        # 不要企图直接写 metadata 的 acl_* 键 —— 服务层会剔除它们。
        "access_grant": {
            "visibility": "private",
            "owner_id": "alice",
            "redact": False,
        },
    },
)
print(response.json()["task_id"])  # track async L3 extraction

# Recall relevant memories
result = client.post(
    "/v2/memory/recall",
    json={
        "user_id": "alice",
        "session_id": "support-002",
        "query": "What UI preferences does this user have?",
        "l3_limit": 5,
    },
).json()
if result["degraded"]:
    print("degraded:", result["degradation_reasons"])
for item in result["items"]:
    print(f"[{item['layer']}] {item['content']}")

# 准入开启时：带 requester，并按 suggested_action 决定怎么回
result = client.post(
    "/v2/memory/recall",
    json={
        "user_id": "alice",
        "session_id": "support-002",
        "query": "What UI preferences does this user have?",
        "l3_limit": 5,
        "requester": {"requester_id": "alice", "group_ids": ["team-a"]},
    },
).json()

action = result["suggested_action"]
if action == "refuse":
    # 无权访问：正文**不得**复述受保护内容（含否定句复述）
    print("我无法提供该信息，因为请求者没有访问权限。")
elif action == "no_memory":
    print("我没有对应的记忆。")
elif action == "answer_redacted":
    # 可见但明细受限：只给高层摘要
    print(f"[{len(result['items'])} 条高层摘要]")
else:
    for item in result["items"]:
        print(f"[{item['layer']}] {item['content']}")

if result["filtered_out"]:
    print(f"另有 {result['filtered_out']} 条因准入被挡（只含条数，不含内容）")
```

## TypeScript

```typescript
const base = process.env.THINKBACK_API_URL ?? "http://127.0.0.1:7002";

// Append a memory round
const appended = await fetch(`${base}/v2/memory/events`, {
  method: "POST",
  headers: { "Content-Type": "application/json", "Idempotency-Key": "idem-001" },
  body: JSON.stringify({
    request_id: "req-001",
    user_id: "alice",
    session_id: "support-001",
    event: {
      event_id: "event-001",
      source: "chat_round",
      role: "user",
      payload: "I prefer dark mode and vim keybindings.",
      occurred_at: "2026-01-15T10:00:00Z",
    },
  }),
});

// Recall with degradation detection
const result = await fetch(`${base}/v2/memory/recall`, {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({
    user_id: "alice",
    session_id: "support-002",
    query: "What UI preferences does this user have?",
    l3_limit: 5,
  }),
}).then((res) => res.json());

if (result.degraded) {
  console.warn("Memory service degraded:", result.degradation_reasons);
}
for (const item of result.items) {
  console.log(`[${item.layer}] ${item.content}`);
}
```

## cURL

```bash
curl -X POST http://127.0.0.1:7002/v2/memory/recall \
  -H "Content-Type: application/json" \
  -H "X-Trace-Id: trace-001" \
  -d '{
    "user_id": "u_8421",
    "session_id": "s_001",
    "query": "用户偏好什么编辑器?",
    "l3_limit": 5
  }'
```
