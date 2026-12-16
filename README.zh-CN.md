<div align="center">

<img src="assets/hero.svg" alt="Thinkback —— 面向 AI 会话的自托管记忆服务" width="100%">

<p>
  <a href="#03--快速开始"><img src="https://img.shields.io/badge/快速开始-0C1222?style=for-the-badge&color=3B6FD4" alt="快速开始"></a>
  <a href="https://github.com/mcgrapeng/thinkback/issues"><img src="https://img.shields.io/badge/问题反馈-0C1222?style=for-the-badge&color=162032" alt="问题反馈"></a>
  <a href="README.md"><img src="https://img.shields.io/badge/English-0C1222?style=for-the-badge&color=162032" alt="English"></a>
</p>

<p>
  <img src="https://img.shields.io/badge/license-Apache_2.0-0C1222?style=flat-square&labelColor=0C1222" alt="Apache 2.0">
  <img src="https://img.shields.io/badge/python-3.12%2B-3B6FD4?style=flat-square&logo=python&logoColor=white" alt="Python 3.12+">
  <img src="https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/React-19-3B6FD4?style=flat-square&logo=react&logoColor=white" alt="React 19">
  <img src="https://img.shields.io/badge/types-mypy%20strict-3B6FD4?style=flat-square" alt="mypy strict">
  <a href="https://github.com/mcgrapeng/thinkback/stargazers"><img src="https://img.shields.io/github/stars/mcgrapeng/thinkback?style=social" alt="GitHub stars"></a>
</p>

[English](README.md) · **简体中文**

**自托管的 AI 会话记忆服务。三层显式记忆，一套幂等 API。**

```bash
git clone https://github.com/mcgrapeng/thinkback.git && cd thinkback && make dev
```

API 在 `:7002`，治理台在 `:7001`。端口被占用时自动顺延。

[文档](docs/) · [更新日志](CHANGELOG.md) · [路线图](docs/ROADMAP.md) · [报告问题](.github/ISSUE_TEMPLATE/bug_report.md) · [功能请求](.github/ISSUE_TEMPLATE/feature_request.md)

</div>

## 界面预览

<img src="assets/screenshots/01-overview.png" alt="深色主题的 Thinkback 治理台，展示有效记忆、24 小时趋势、系统脉搏和需关注任务" width="100%">

<sub>系统健康、记忆索引与失败任务集中在一屏。截图使用治理台内置的演示数据。</sub>

**记忆可以追溯。** 打开一条长期事实，查看生成它的对话轮次；匹配的文本会在 journal 原文中高亮。

<img src="assets/screenshots/02-memories-detail.png" alt="记忆详情抽屉，展示一条长期偏好及其来源对话，匹配文本已高亮" width="100%">

<details>
<summary>更多界面</summary>

**检索与对比记忆。** 按用户、范围和生命周期状态筛选，选择两条记忆并排对比。

<img src="assets/screenshots/02-memories-list.png" alt="带搜索、生命周期筛选和记忆列表的记忆浏览器" width="100%">

**跟踪后台任务。** 展开失败任务，查看请求 ID、作用域、重试次数、结果 JSON 和错误详情。

<img src="assets/screenshots/03-tasks-expanded.png" alt="任务监控页，一条失败任务已展开并显示详情" width="100%">

**需要确认的治理操作。** 删除、更新与重建共用一套带审计的幂等任务流程。

<img src="assets/screenshots/04-govern-delete.png" alt="治理操作台的删除记忆表单" width="100%">

<img src="assets/screenshots/04-govern-update.png" alt="治理操作台的更新记忆表单" width="100%">

**审计与配置。** 查看操作时间轴，以及敏感值脱敏后的只读配置。

<img src="assets/screenshots/05-audit.png" alt="记录删除、更新和重建操作的审计时间轴" width="100%">

<img src="assets/screenshots/06-config.png" alt="按类别分组的只读系统配置，敏感值已脱敏" width="100%">

**浅色主题，同一套界面。** 主题选择会保留到下次访问。

<img src="assets/screenshots/01-overview-light.png" alt="浅色主题的 Thinkback 总览页" width="100%">

**移动端。** 导航收进抽屉，列表换成卡片。治理操作在移动端禁用，只允许查看。

<img src="assets/screenshots/08-mobile.png" alt="移动端 Thinkback 总览页" width="50%">

</details>

---

## 目录

| | 章节 | 内容 |
| --- | --- | --- |
| **01** | [60 秒看懂 Thinkback](#01--60-秒看懂-thinkback) | 它是什么，你能得到什么 |
| **02** | [它如何工作](#02--它如何工作) | L1 / L2 / L3、请求流程 |
| **03** | [快速开始](#03--快速开始) | 跑起来、写入一轮、召回 |
| **04** | [治理台](#04--治理台) | 7 个页面导览 |
| **05** | [生产运维](#05--生产运维) | 性能、配置、目录结构 |
| **06** | [许可证](#06--许可证) | Apache 2.0，可自由商用 |
| **07** | [参考手册](#07--参考手册) | 接口清单、FAQ、文档索引 |

<img src="assets/rule.svg" alt="" width="100%">

## 01 · 60 秒看懂 Thinkback

大多数 AI 应用在第一轮对话里表现良好，到第十轮就崩了：助手忘了用户偏好，忘了昨天的问题，忘了你花三轮才调通的工具调用。

Thinkback 是让 AI 应用的记忆**可被验证**的那一层，做成一个你自己运行的服务。它把三种记忆放在显式且互相独立的层里，通过一套 HTTP / gRPC API 暴露。长期记忆引擎基于 [Mem0](https://github.com/mem0ai/mem0)，存储用 PostgreSQL 与 Milvus。

它不是「又一个记忆库」。它补的是记忆系统通常给不了你的东西：**一条事实从哪里来、哪一版策略生成了它、是否还在保留期内，以及擦除之后原文是否真的不在了。**

<table>
<tr>
<td width="50%" valign="top">

**三层互不打架**

短期上下文、运行中的会话摘要、长期事实各归各层。不跨层写入，不会被意外覆盖。

</td>
<td width="50%" valign="top">

**天生幂等**

`journal_id` 与 `request_id` 指纹让每次写入都可安全重放。同一个 round 发两次，结果一致。

</td>
</tr>
<tr>
<td width="50%" valign="top">

**诚实的失败**

LLM 或向量库不可用时，响应带上 `degraded=true` 与 `degradation_reasons`。不会把半截答案伪装成完整结果。

</td>
<td width="50%" valign="top">

**HTTP 与 gRPC 同一套 schema**

Pydantic 模型是唯一事实来源。协议随你选，`mypy --strict` 全链路类型安全。

</td>
</tr>
<tr>
<td width="50%" valign="top">

**能用的治理台**

React 19 控制台：查看每条记忆、重放每个任务、按需吊销或取代，配 ⌘K 命令面板与完整键盘导航。

</td>
<td width="50%" valign="top">

**你自己掌控**

Postgres + Milvus + Mem0 全部开源。K8s 原生，带存活与就绪探针和 Prometheus 指标。

</td>
</tr>
</table>

### 还包括什么

| 领域 | 你得到什么 |
| --- | --- |
| **记忆模型** | 三层结构（L1 / L2 / L3）与双时态有效性。取代一条事实时保留历史，而不是覆盖 |
| **生命周期** | 索引状态机 `ACTIVE` / `DELETED` / `SUPERSEDED` / `SUPPRESSED`，与后端存储状态解耦 |
| **可靠性** | 任务状态机、乐观锁、重试预算、死信队列，冷启动时回收孤儿任务 |
| **治理** | 作用域删除（`MEMORY` / `SESSION` / `ALL`）配合墓碑标记，外加完整审计 |
| **接入** | 内网部署的 HTTP / gRPC 接口面：业务面免鉴权、按调用方限流、`Idempotency-Key` 幂等 |
| **类型 profile** | `profiles/` 里按 namespace 定义准入、保留期与 TTL |
| **运维** | K8s 清单、Helm chart、Alembic 迁移、Prometheus 指标、确定性测试套件 |

<img src="assets/rule.svg" alt="" width="100%">

## 02 · 它如何工作

### 三层记忆，单向流动

<table>
<tr>
<td width="33%" valign="top">

**L1 · 短期上下文**

原始对话轮次（journal）。原样保存，按会话与轮次寻址，是所有上层记忆的溯源锚点。

</td>
<td width="33%" valign="top">

**L2 · 会话摘要**

运行中的浓缩摘要。随对话推进滚动更新，给模型快速理解上下文用。

</td>
<td width="33%" valign="top">

**L3 · 长期事实**

从对话中抽取的持久事实与偏好。写入向量索引，跨会话可召回。

</td>
</tr>
</table>

写入单向向下：L1 落盘后触发 L2 更新，L2 就绪后触发 L3 抽取。删除也按层传播，并且留下墓碑，所以擦除之后同一轮次不能重写。

<img src="assets/architecture.svg" alt="Thinkback 架构图" width="100%">

### 请求流程

```
POST /v2/memory/events
  → 幂等校验（event_id 指纹）
  → L1 写入 journal
  → L2 更新会话摘要
  → 投递 L3 抽取任务（异步）
  → 返回 task_id

POST /v2/memory/recall
  → 并行查询 L1 / L2 / L3
  → 合并、排序、去重
  → 返回记忆 + degraded 状态
```

L3 抽取是异步的：写入返回 `status="accepted"`，轮询 `GET /v2/memory/tasks/{task_id}` 取终态。召回是同步的，LLM 与向量库都在这条路径上，所以延迟由你的端点决定。

<img src="assets/rule.svg" alt="" width="100%">

## 03 · 快速开始

### 跑起来

需要 Python 3.12+、PostgreSQL 与 Milvus。

```bash
make dev          # API 在 :7002，治理台在 :7001
```

```bash
curl http://localhost:7002/health/ready
```

### 写入一轮记忆

```bash
curl -X POST http://localhost:7002/v2/memory/events \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: idem_001" \
  -d '{
    "request_id": "req_001",
    "user_id": "u_8421",
    "session_id": "s_001",
    "event": {
      "event_id": "e_001",
      "source": "chat_round",
      "role": "user",
      "payload": "我平时用 Neovim 写 Python。",
      "occurred_at": "2026-10-27T08:00:00Z"
    },
    "namespace": "thinkback"
  }'
```

`event_id` 是幂等锚点，必须全局唯一。异步模式下返回 `status="accepted"`，用返回的 `task_id` 轮询终态。

### 召回相关记忆

```bash
curl -X POST http://localhost:7002/v2/memory/recall \
  -H "Content-Type: application/json" \
  -d '{
    "user_id": "u_8421",
    "session_id": "s_001",
    "query": "用户偏好什么编辑器？",
    "l3_limit": 5,
    "namespace": "thinkback"
  }'
```

响应里带 `degraded` 与 `degradation_reasons`：任一依赖不可用时你会知道是哪一层降级了。

### 接入业务系统

完整契约见 [docs/API.md](docs/API.md)。SDK 用法见 [docs/SDK.md](docs/SDK.md)，MCP 接入见 [docs/MCP.md](docs/MCP.md)。

<img src="assets/rule.svg" alt="" width="100%">

## 04 · 治理台

七个页面，覆盖从系统健康到单条记忆核验的完整链路。[界面预览](#界面预览)展示当前版本。

<table>
<tr>
<td width="50%" valign="top">

**总览**

有效记忆数、失败任务、L3 队列水位一屏可见。30 秒自动刷新，带 24 小时趋势与 5 分钟吞吐热力图。

</td>
<td width="50%" valign="top">

**记忆浏览器**

按用户与状态检索，点开看来源反链：这条记忆是从哪几轮对话抽出来的，原文高亮对照。可并排对比两条。

</td>
</tr>
<tr>
<td width="50%" valign="top">

**任务监控**

运行中、失败、死信分栏。展开看错误详情与结果 JSON，重试次数与死信阈值一目了然。

</td>
<td width="50%" valign="top">

**治理操作**

删除、更新、重建三种操作。全局删除要求复述 `user_id` 确认，所有操作留审计。

</td>
</tr>
<tr>
<td width="50%" valign="top">

**审计日志**

时间轴视图，按动作筛选，可展开看详情 JSON。只读，不可篡改。

</td>
<td width="50%" valign="top">

**系统配置**

运行时配置只读视图，敏感值脱敏。支持中英文与别名搜索。

</td>
</tr>
</table>

接入页列出当前 API 契约与错误码，作为对接参考。

<img src="assets/rule.svg" alt="" width="100%">

## 05 · 生产运维

### 性能

真实栈 + 4 并发，k6 压测，168/168 检查通过，`http_req_failed = 0.00%`。

| 负载 | p95 | 门禁阈值 |
| --- | --- | --- |
| `POST /v2/memory/events` | 178 ms | 1000 ms |
| `POST /v2/memory/recall` | 198 ms | 500 ms |

数据来自 [生产就绪报告](docs/report/2026-10-28-thinkback-production-readiness.md)。L3 抽取异步执行，端到端延迟主要由你配置的 LLM 与 embedding 端点决定。

<img src="assets/performance.svg" alt="延迟 p95 对比" width="100%">

### 配置

全部运行时配置来自环境变量。完整清单在 [`.env.example`](.env.example)，复制成 `.env` 再填值。配置与凭据怎么管、为什么变量名写错会静默失效，见 [docs/CONFIGURATION.md](docs/CONFIGURATION.md)。

### 目录结构

```
src/thinkback/
├── api/           FastAPI 路由（业务面 /v2/memory，管理面 /admin/api）
├── domain/        实体、枚举、记忆类型注册表
├── infra/         配置、数据库、模型
├── memory/        MemoryService、仓储、抽取
├── mcp/           MCP server
└── rpc/           gRPC 生成代码
web/               React 19 治理台
k8s/               Kustomize 清单
profiles/          按 namespace 的记忆类型 profile
```

### 开发

```bash
make test          # 确定性单元/集成套件
make test-ui       # 前端组件测试（vitest）
make test-e2e      # Playwright 端到端冒烟（含 axe a11y 扫描）
make check         # 完成定义：format + lint + typecheck + test + mutation + eval
```

运维手册见 [docs/RUNBOOK.md](docs/RUNBOOK.md)，架构说明见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

<img src="assets/rule.svg" alt="" width="100%">

## 06 · 许可证

[Apache License 2.0](LICENSE)。

可自由使用、修改、分发，包括商业用途。唯一要求是保留版权声明与免责声明。

Apache 2.0 还包含一条明确的专利授权：贡献者就其贡献授予使用者专利许可，使用者若对项目发起专利诉讼则该授权终止。这条对采用方和贡献方都是保护。

<img src="assets/rule.svg" alt="" width="100%">

## 07 · 参考手册

### 接口一览

业务面 `/v2/memory/*`，内网直连，免调用方鉴权：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/v2/memory/events` | 写入一条原始事件（`event_id` 即幂等锚点） |
| POST | `/v2/memory/recall` | 召回 L1 / L2 / L3 记忆，返回降级状态 |
| POST | `/v2/memory/update` | 编辑单条 ACTIVE 长期记忆 |
| POST | `/v2/memory/delete` | 按单条 / 会话 / 用户全局删除 |
| POST | `/v2/memory/suppress` | 逻辑下架，不再进入召回 |
| POST | `/v2/memory/erase` | 物理擦除 L1 / L2 / L3 与后端向量 |
| GET | `/v2/memory/types` | 列出已注册的记忆类型与策略 |
| GET | `/v2/memory/items` | 列出长期记忆（`user_id` 必填） |
| GET | `/v2/memory/items/{memory_id}` | 单条长期记忆详情 |
| GET | `/v2/memory/tasks/{task_id}` | 查询后台任务终态 |
| GET | `/v2/memory/l3/background-status` | L3 后台写队列状态 |

管理面 `/admin/api/*` 共 12 个端点，清单见 [docs/API.md](docs/API.md)。

### 常见问题

<details>
<summary><b>为什么不直接使用 Mem0？</b></summary>

Mem0 是 L3 引擎，不是完整服务。Thinkback 补上 L1 / L2 两层、双时态有效性、作用域删除与墓碑、任务状态机、审计留痕和治理台。

</details>

<details>
<summary><b>为什么内网部署不做鉴权？</b></summary>

信任边界是网络边界。服务假定调用方位于受控内网（K8s NetworkPolicy 默认拒绝 + 不对公网暴露）。管理面能删任意用户的全部记忆，所以必须由网络边界兜住。

</details>

<details>
<summary><b>写入返回 <code>accepted</code> 后记忆还没生效？</b></summary>

L3 抽取是异步的。轮询 `GET /v2/memory/tasks/{task_id}` 取终态，或把 `memory_l3_write_mode` 设为 `sync` 改成同步写入。

</details>

<details>
<summary><b>擦除后能重放同一轮次吗？</b></summary>

不能。某轮被 `erase` 物理擦除后，重放同一 `round_id` 返回 409（TB-1005）。必须换一个新的 `round_id`。

</details>

<details>
<summary><b>限流怎么算？</b></summary>

业务面按客户端 IP 分桶：600 请求/分钟、突发 50。超限返回 429（TB-1007）并带 `Retry-After` 头。

</details>

### 文档索引

| 文档 | 内容 |
| --- | --- |
| [docs/API.md](docs/API.md) | 接口契约、错误码、幂等语义 |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 三层设计、状态机、仓储 |
| [docs/CONFIGURATION.md](docs/CONFIGURATION.md) | 环境变量清单与凭据管理 |
| [docs/SDK.md](docs/SDK.md) | SDK 用法 |
| [docs/MCP.md](docs/MCP.md) | MCP server 接入 |
| [docs/RUNBOOK.md](docs/RUNBOOK.md) | 运维手册、真实栈门禁 |
| [docs/ROADMAP.md](docs/ROADMAP.md) | 路线图 |
| [docs/adr/](docs/adr/) | 27 条架构决策记录，每条写清决定、理由与代价 |

### 社区

- [报告问题](.github/ISSUE_TEMPLATE/bug_report.md)
- [功能请求](.github/ISSUE_TEMPLATE/feature_request.md)
- [贡献指南](CONTRIBUTING.md)

### 致谢

长期记忆引擎基于 [Mem0](https://github.com/mem0ai/mem0)。向量存储基于 [Milvus](https://milvus.io)。

## Star 历史

<div align="center">

<a href="https://star-history.com/#mcgrapeng/thinkback&Date">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=mcgrapeng/thinkback&type=Date&theme=dark">
    <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/svg?repos=mcgrapeng/thinkback&type=Date">
    <img alt="Thinkback 的 Star 历史" src="https://api.star-history.com/svg?repos=mcgrapeng/thinkback&type=Date" width="100%">
  </picture>
</a>

</div>

---

<div align="center">

[Apache License 2.0](LICENSE) © Thinkback contributors

<br>

[问题反馈](https://github.com/mcgrapeng/thinkback/issues) · [版本发布](https://github.com/mcgrapeng/thinkback/releases) · [English](README.md)

</div>
