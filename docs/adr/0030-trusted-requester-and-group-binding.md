# 可信请求者与组：准入身份必须由接入层绑定

**Status:** implemented
**验收测试:** `tests/unit/test_trusted_user_binding.py`; `tests/unit/test_mcp_server.py`; `tests/unit/test_memory_grpc.py`; `tests/unit/test_memory_api_error_paths.py`

## 状态

已实现（见下方验证）。

## 背景

ADR-0022 的准入层用 `requester_id` 与 `group_ids` 计算可见受众，但请求体里的身份来自调用方。只检查非空只能防止漏传，不能防止冒用。`TRUSTED_USER_HEADER` 只绑定记忆归属者 `user_id`；它既不认证请求者，也不证明组成员关系。

归属者与请求者不能强行相等：家庭医生可以请求患者的记忆。安全边界必须分别表达“请求替谁读”和“谁有权限读”。

## 决定

1. HTTP/gRPC 增加可选 `TRUSTED_REQUESTER_HEADER` 与 `TRUSTED_GROUPS_HEADER`。请求者头非空时启用绑定，两个头必须同时配置；受信请求者头与受信组头都必须由网关显式注入，组头缺失按拒绝处理（空组用空字符串表示），请求者按原值精确比较。
2. 网关负责认证，剥离客户端同名头，并注入请求者与组。Thinkback 校验显式自报的身份与受信值一致，不静默覆盖，也不声称自己完成了外部认证。组是集合，顺序不影响结果。HTTP 身份校验在幂等缓存与限流之前执行；gRPC 同理，伪造身份不得重放正文或消耗被冒名者的额度。
3. 绑定只作用于 `/v2/memory/recall` 与 gRPC `Recall`。健康探针、管理面和其他业务方法不因该绑定改变；管理面仍由 NetworkPolicy 保护。
4. MCP 通过启动参数 `--requester-id`、`--group-ids` 或对应环境变量绑定进程身份。助手可以省略 `requester`，服务采用绑定身份；显式提供不同的身份时报错。
5. HTTP/gRPC 绑定启用时缺少 `requester` 直接拒绝，不进入引擎；MCP 省略时由部署方绑定值提供身份。未配置绑定时，准入层开启且缺请求者仍走 ADR-0022 的 fail-closed。身份绑定不能替代准入判定。
6. 默认不绑定，保留内网 D10 的兼容行为。要跨不可信调用方提供隔离，必须同时配置可信来源；仅开启准入层不构成认证。

## 代价

- 部署方必须配置可信网关、正确的组来源与请求签名边界；错误组映射会导致真实越权。
- 只核对客户端显式字段不能消除网关、MCP HTTP 客户端或管理面的信任责任。
- `Requester.attributes` 属于自定义准入层输入，当前不受该绑定保护；使用它做安全判定的部署必须另设可信传递契约。
- 当前组头是逗号分隔文本，不引入签名令牌或组目录。要支持任意身份字符或动态目录，应在新 ADR 中扩展，而不是把 JSON 塞进同名头。

## 验证

- HTTP/gRPC/MCP 分别拒绝伪造请求者与伪造组。
- 合法代理请求成功，证明没有错误地要求请求者等于归属者。
- 组顺序不影响匹配；空组与缺失受信请求者/组头有明确拒绝行为。
- `requester` 中的字符串组、非字符串元素、未知字段在 HTTP 与 MCP 面被拒绝。
- 任务查询 GET tasks / gRPC GetTask / MCP get_operation 按调用方 user 与 namespace 校验任务归属，跨归属返回不存在。
- 配置只给一半时启动失败；未配置时保持兼容。
- 健康探针不受 `TRUSTED_USER_HEADER` 影响；路径前缀相似的非业务路由不被拦截。
