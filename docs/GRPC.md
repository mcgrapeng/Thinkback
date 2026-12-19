# gRPC API

thinkback 提供了基于 gRPC 的记忆服务接口，与 HTTP API 并行运行。

## 端口

- **HTTP API**: 8000 (FastAPI + uvicorn)
- **gRPC API**: 50051 (默认，可通过环境变量配置)

## 启用/禁用

通过环境变量控制：

```bash
GRPC_ENABLED=true   # 默认开启
GRPC_PORT=50051     # 默认端口
GRPC_MAX_WORKERS=8  # 线程池大小
```

## 受信调用方身份（可选，D1）

配置 `TRUSTED_USER_HEADER=x-user-id` 后（gRPC metadata 键一律小写），业务方法
要求 metadata 里带该键，且请求自报的 `user_id` 必须与之完全一致；缺失或不一致
返回 `PERMISSION_DENIED`。不配置（默认）则 user_id 由调用方自报，信任边界是
网络边界（D10）。语义与 HTTP 面、MCP 面一致，见 [API.md](API.md)。

召回准入的请求者与组另有可选绑定（ADR-0030）：同时设置
`TRUSTED_REQUESTER_HEADER` 与 `TRUSTED_GROUPS_HEADER`，网关剥离客户端同名 metadata
后注入认证身份。`Recall` 必须携带一致的 `requester`；缺失或冒用请求者、组均返回
`PERMISSION_DENIED`，且不进入引擎。组用逗号分隔，空串表示空组；合法代理的
`requester_id` 可以不同于 `user_id`。Thinkback 不认证网关，也不查询组目录。

## Proto 定义

Proto 文件位于 `proto/memory.proto`，定义了 12 个核心 RPC：

- `AppendEvent` - 写入一条原始事件（v2 契约，与 HTTP `/v2/memory/events` 同形）
- `Recall` - 召回记忆
- `Delete` - 删除记忆
- `Suppress` - 下架记忆（不可召回，保留原文与墓碑）
- `Erase` - 物理擦除记忆（各层原文消失）
- `ListMemories` - 列出可管理记忆
- `GetMemory` - 查询单条记忆
- `UpdateMemory` - 编辑记忆
- `Rebuild` - 重建 L2/L3
- `GetTask` - 查询后台任务（请求必须带 `user_id` 与 `namespace`，只返回归属该用户与作用域的任务，否则 `NOT_FOUND`）
- `GetL3BackgroundStatus` - L3 队列状态
- `ListMemoryTypes` - 已注册的记忆类型清单（与 HTTP `/v2/memory/types` 同形）

## 生成客户端

### Python

```bash
python -m grpc_tools.protoc \
  -I proto \
  --python_out=. \
  --grpc_python_out=. \
  proto/memory.proto
```

### Go

```bash
protoc -I proto \
  --go_out=. --go_opt=paths=source_relative \
  --go-grpc_out=. --go-grpc_opt=paths=source_relative \
  proto/memory.proto
```

### 其他语言

参考 [gRPC 官方文档](https://grpc.io/docs/languages/)

## 客户端示例

### Python

```python
import grpc
from thinkback.rpc import memory_pb2, memory_pb2_grpc

channel = grpc.insecure_channel("localhost:50051")
stub = memory_pb2_grpc.MemoryServiceStub(channel)

# AppendEvent：一次一条原始事件，event_id 同时是幂等锚点
response = stub.AppendEvent(
    memory_pb2.AppendEventRequest(
        request_id="req-1",
        user_id="user-1",
        session_id="session-1",
        event=memory_pb2.SourceEvent(
            event_id="event-1",
            source="chat_round",
            role=memory_pb2.MESSAGE_ROLE_USER,
            payload="hello",
            occurred_at="2026-01-01T00:00:00Z",
        ),
    )
)
print(response.status, response.task_id)

# Recall
response = stub.Recall(
    memory_pb2.RecallRequest(
        user_id="user-1",
        session_id="session-1",
        query="hello",
        intent=memory_pb2.RECALL_INTENT_CHAT,
        l3_limit=5,
    )
)
for item in response.items:
    print(f"{item.layer}: {item.content}")
```

### 准入与四态动作语义（ADR-0022 / ADR-0023）

`RecallResponse` 带两个准入相关的字段：

| Field | Meaning |
| --- | --- |
| `suggested_action` | 建议的作答动作：`answer` / `answer_redacted` / `refuse` / `no_memory` |
| `filtered_out` | 因准入被挡掉的条数（只含条数，不含内容） |

`suggested_action` 是**建议**，不是裁决：Thinkback 说「这次该怎么回」，
最终由调用方决定。`refuse`（无权访问）与 `no_memory`（没有记忆）不能混同。

请求侧可带 `optional Requester requester = 9`（`requester_id` / `group_ids` /
`attributes`）声明请求者身份。**准入层启用时不带 `requester` 一律拒绝**
（空 `items` + `refuse` + `degraded`），不退化成「不过滤」。

写入侧的可见性标签走 `optional AccessGrant access_grant = 9`
（`visibility` / `owner_id` / `group_id` / `redact`）。它落成引擎 metadata 的
顶层标量（`acl_audience` / `acl_visibility` / `acl_redact`）—— **不能**直接写
metadata：那些 ACL 键会被服务层剔除（那是绕过校验的路径）。
准入层由部署开关 `MEMORY_ADMISSION_ENABLED` 控制，默认关闭。
详见 `docs/API.md` 的对应小节。

### grpcurl (调试工具)

服务启用了 gRPC 反射，可使用 `grpcurl` 探索：

```bash
# 列出服务
grpcurl -plaintext localhost:50051 list

# 列出方法
grpcurl -plaintext localhost:50051 list memory.MemoryService

# 查看方法定义
grpcurl -plaintext localhost:50051 describe memory.MemoryService.Recall

# 调用接口
grpcurl -plaintext -d '{
  "user_id": "u1",
  "session_id": "s1",
  "query": "tests",
  "intent": "RECALL_INTENT_CHAT",
  "l3_limit": 5
}' localhost:50051 memory.MemoryService/Recall
```

## 错误码映射

gRPC 错误码与 HTTP 状态码的对应关系：

| 场景 | gRPC Code | HTTP Status |
|------|-----------|-------------|
| fail-closed (隐私拒绝) | PERMISSION_DENIED | 403 |
| operation_id conflict | ABORTED | 409 |
| memory/task not found | NOT_FOUND | 404 |
| 队列满/超时 | UNAVAILABLE | 503 |
| 后端错误 | INTERNAL | 502 |
| 参数错误 | INVALID_ARGUMENT | 400 |

## 部署

### Kubernetes

gRPC 端口已在 `k8s/service.yaml` 和 `k8s/deployment-api.yaml` 中配置：

```yaml
ports:
  - name: http
    port: 8000
  - name: grpc
    port: 50051
```

### Docker Compose

```yaml
services:
  thinkback:
    ports:
      - "8000:8000"
      - "50051:50051"
```

### 健康检查

gRPC 不提供探针接口。Kubernetes 探针继续使用 HTTP `/health/live` 和 `/health/ready`。

如需 gRPC 健康检查，可使用 [grpc-health-probe](https://github.com/grpc-ecosystem/grpc-health-probe)（需单独实现 `grpc.health.v1.Health` 服务）。

## 开发

### 重新生成 proto stubs

```bash
make proto-gen
```

### 运行测试

```bash
pytest tests/unit/test_memory_grpc.py -v
```

## 性能对比

gRPC 相比 HTTP+JSON：

- **序列化** — protobuf 比 JSON 更紧凑（~30-50% 体积）
- **HTTP/2** — 支持多路复用、流式、头部压缩
- **类型安全** — 编译期类型检查
- **适用场景** — 微服务间高频调用、流式处理、强类型客户端

HTTP+JSON 优势：

- **调试友好** — curl/浏览器直接可用
- **生态成熟** — OpenAPI/Swagger 文档、网关支持更好
- **适用场景** — 公开 API、第三方集成、前端直接调用

建议：

- **服务间调用** — 优先 gRPC
- **外部集成/前端** — 优先 HTTP
