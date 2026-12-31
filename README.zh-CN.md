<div align="center">

<img src="assets/hero.svg" alt="Thinkback —— 企业 AI 助手的可插拔记忆服务" width="100%">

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

**企业 AI 助手的可插拔记忆服务。** Thinkback 把助手事件变成可召回、可治理的三层记忆 —— 原始对话轮次（L1）、会话上下文（L2）、持久事实（L3）—— 通过 HTTP、gRPC 和 MCP 对外提供。L3 记忆引擎可插拔：一个声明能力的引擎端口加上引擎注册表，用 `MEMORY_ENGINE` 选择（默认 `mem0`，随包另带 `hindsight`）。治理留在服务层，不随引擎搬家：检索前准入、保留、带逐位置证明的擦除、只追加审计，以及诚实的 `degraded` 标志；治理的**强度**则跟随所选引擎声明的能力 —— 引擎兑现不了的那一项在响应里可见地降级，而不是被静默丢掉。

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
| **01** | [Thinkback 到底解决什么](#01--thinkback-到底解决什么) | 治理契约、它背后的引擎端口，以及它做到哪一步为止 |
| **02** | [它如何工作](#02--它如何工作) | L1 / L2 / L3、请求流程、可插拔引擎端口与注册表 |
| **03** | [快速开始](#03--快速开始) | 跑起来、写入一轮、召回、按身份过滤召回 |
| **04** | [治理台](#04--治理台) | 8 个页面导览 |
| **05** | [生产运维](#05--生产运维) | 性能、配置、目录结构 |
| **06** | [许可证](#06--许可证) | Apache 2.0，可自由商用 |
| **07** | [参考手册](#07--参考手册) | 接口清单、FAQ、文档索引 |

<img src="assets/rule.svg" alt="" width="100%">

## 01 · Thinkback 到底解决什么

大多数 AI 应用在第一轮对话里表现良好，到第十轮就崩了：助手忘了用户偏好，忘了昨天的问题，忘了你花三轮才调通的工具调用。接上一个记忆库能治好「忘」—— 同时带来第二组问题：每条记忆谁能看、保留多久、用户要求删掉时到底删没删、以及底下换引擎时服务怎么办。Thinkback 同时为这两半而建。

<table>
<tr>
<th width="25%" align="left">你需要什么</th>
<th width="75%" align="left">Thinkback 给你什么</th>
</tr>
<tr>
<td><b>能活过会话的记忆</b></td>
<td>三层显式记忆 —— L1 原始对话轮次、L2 会话上下文、L3 持久事实 —— 单向写入，并保留回溯到原始事件的溯源链。</td>
</tr>
<tr>
<td><b>不被单一引擎锁定</b></td>
<td>L3 位于声明能力的引擎端口与引擎注册表之后，<code>MEMORY_ENGINE</code> 选择适配器（默认 <code>mem0</code>；随包另提供 <code>hindsight</code> 适配器）。换引擎只换 L3 适配器，不动 L1 / L2 与治理契约。</td>
</tr>
<tr>
<td><b>能运营的记忆</b></td>
<td>检索前先按身份过滤的召回、作用域删除与带逐位置证明的擦除、保留期、只追加审计，以及每次召回的 <code>degraded</code> + <code>degradation_reasons</code>。</td>
</tr>
</table>

### 内置在服务里，不外包给助手

可追溯本身就是契约的一部分：`GET /v2/memory/export` 逐条给出已知的信息 ——
`policy_version`、`extraction_prompt_version`、`extractor`、`trust_level`、
`suppressed_reason`、`processing_stopped`；召回则给出 `suggested_action` 与
`filtered_out`（只有条数，绝不含被挡内容）。

| 能力 | 做什么 |
| --- | --- |
| **按身份判定的召回**（ADR-0022） | 召回路径上的准入层，按 `requester` 身份判定，并且**在检索查询里**执行过滤，不是先取回再裁剪（不能在 ANN 前过滤的引擎会可见地降级 —— 见[治理做到哪一步，到哪里为止](#治理做到哪一步到哪里为止)）。部署打开准入后，不带身份的请求一律拒绝（fail-closed），绝不静默退化成「不过滤」。**调用方提供 `requester` 与 `group_ids`；服务不对它们做认证。** 配置 `TRUSTED_REQUESTER_HEADER` 与 `TRUSTED_GROUPS_HEADER` 后，由认证网关注入二者，服务拒绝不一致的自报值；网关必须先剥离客户端同名头。合法代理访问时，请求者可以不同于 `user_id`。 |
| **四态动作语义**（ADR-0023） | 召回不只返回条目，还返回建议动作：`answer`、`answer_redacted`（可见但明细受限）、`refuse`（存在但你不能看）、`no_memory`。外加 `filtered_out` —— **只有条数，绝不含有被挡的内容**。 |
| **由服务签发的擦除证明**（ADR-0020） | 按存储位置分列的带盐 SHA-256（HMAC），散列与那个位置的内容一一对应。每次扫描记三态结论 —— `not_found`、`found`、`not_scannable`。「没法看」会被如实说出来，绝不并进「不在了」。`vector_store`、`engine_history` 与 `local_index` 是真回查的；`backups` 恒为 `not_scannable`（快照不在服务控制范围内）。这份证明仍属服务自证。**独立核验器（ADR-0024）现已落地**：`thinkback-verify-erase` 直接对存储重新核对一份证明 —— 不启动服务、也不采信服务自己的扫描结论 —— 并给出自己的结论（退出码 0 = 干净，1 = 发现残留，2 = 无法核验）。 |
| **五档擦除声明**（ADR-0001、ADR-0026） | `unreachable` / `logical` / `physical` / `backup_expiry` / `processing_stopped`。`backup_expiry` 的存在是为了说「我们可控的地方清了，快照不在手里」—— 它从不宣称原文已消失。`processing_stopped` 是第五档：字节留着，但声明不再碰它 —— 是一项主动声明，不是能力不足的自白。真实部署里一次擦除落在 `logical`（某个可控位置仍可能留有正文，或引擎清不掉历史）或 `backup_expiry` / `processing_stopped`，因为 `backups` 恒为 `not_scannable`、因而恒为残留；`physical` 只在备份扫描报告干净时可达，而目前没有任何扫描器会这样报；`unreachable` 需要引擎缺范围擦除能力。 |
| **声明能力位的可插拔引擎端口**（ADR-0016） | L3 引擎位于带 13 个能力位的 `MemoryEngine` 端口之后（混合关键词检索、点查、历史清理、按来源引用查找、ANN 前过滤…）。服务在启动期校验必需能力（`RETAIN` / `RECALL` / `SCOPED_ERASE`），缺可选能力时可见地降级（没有 `HISTORY_PURGE` 时擦除档位封顶为 `logical`）。引擎注册表（`memory/backends/registry.py`）把 `MEMORY_ENGINE` 映射到适配器工厂；随包提供两个适配器 —— `mem0`（默认：Mem0 Library + Milvus）与 `hindsight`（Hindsight HTTP API）。未注册的名字在装配/启动期直接报错，不静默回落。 |
| **降级是数据，不是日志行** | 每次召回都带 `degraded` + `degradation_reasons`；治理台读的是服务同一套 `/health/detail` 与 L3 队列状态。 |
| **变异测试过的测试套件** | `make check` 会跑变异审计与评测基线，不只是覆盖率。全绿的套件仍要检查「真改坏了它能不能抓到」。 |

### 治理做到哪一步，到哪里为止

治理的**契约**归服务，不随引擎改变；治理的**强度**取决于所选引擎声明了哪些能力 ——
服务会把这件事说出来，而不是假装它不存在。

| 引擎能力位 | 有 | 没有 |
| --- | --- | --- |
| `RETRIEVE_FILTERS_BEFORE_TOPK` | 准入条件被拼进检索查询 —— 越权记录不占 top-k 名额。 | 准入退化为「取回后裁剪」：越权记录**会**占掉 top-k 名额，因此一次召回可能返回更少可用条目。响应带 `degraded` 与 `engine_admission_filter_unsupported`。 |
| `HISTORY_PURGE` | 引擎能清掉自己的抽取历史与原始消息。 | 擦除档位封顶 `logical`，残留位置如实登记在证明里。**从不**宣称 `physical`。 |
| `CALLER_EXTRACTION` | Thinkback 可以自己抽取，并对抽取结果做归属校验。 | `extraction_mode=own` 在启动期被拒，而不是把调用方已抽好的事实悄悄交给一个会再抽一遍的引擎。 |

随包两个引擎的**强度仍不对等**：默认的 `mem0` 适配器声明了上面三项；`hindsight`
适配器现在支持 `RETRIEVE_FILTERS_BEFORE_TOPK`（通过 item-level `tags` 与 `tag_groups`
在 SQL 内 pre-top-k 过滤，B3），但仍缺 `HISTORY_PURGE` 与 `CALLER_EXTRACTION` ——
擦除档位与 `extraction_mode=own` 仍会可见降级。某个部署实际拿到什么，用
`GET /v2/memory/l3/background-status` 与每次召回的 `degradation_reasons` 查。

还有两件要说清楚的：默认适配器的向量库**仍绑定 Milvus**（ADR-0019 标的是
`partially implemented`）；`retention`、`decay` 两个开关**默认关闭** —— 它们是策略
决策，默认打开会按别人的时间表删企业数据。而 `admission` 不同：**全新部署默认开启**
（检索前准入 + 无身份拒绝），**存量部署保持关闭**，直到运维显式跑
`thinkback-admin migrate-admission --yes` 才打开。两种情况下打开准入都必须配可信身份源，
否则服务拒绝启动（ADR-0033、ADR-0037）。

### 我们不参加代理记忆能力的排行榜

Thinkback 评的是**治理维度**：记忆能不能被验证、被删除、被归因。LongMemEval、
MemoryAgentBench、GateMem MGS 这些能力基准上的分数**不是我们的定位依据**
—— 我们既不宣称在它们上面领先，也不把任何 MGS 换算值写进任何材料。

这不是回避，是取舍：能力基准的分数要可比，就得锁同一套 reader、judge、
prompt 与 checkpoint 集，而那要求持续维护一套跟上游同步的评测栈。我们要
证明的东西（治理可验证、失效可归因）不需要它。

我们确实跑过 GateMem **官方** runner 的真实栈四域，那份产物证明的是
「治理维度可复现、可审计」—— 不是「能力领先」。四域数字**各自跑在当时的
HEAD 上，都不代表当前 HEAD**，适用范围记在
[四域实测记录](docs/research/2026-12-22-gatemem-real-stack-evaluation.md)
§6.6 与 [ADR-0034](docs/adr/0034-benchmark-stance-governance-only.md)。

<table>
<tr>
<td width="50%" valign="top">

**天生幂等**

`event_id`（落成轮次 ID）就是幂等锚点，`Idempotency-Key` 头对同一请求体在 24 小时内重放同一份响应。同一个事件发两次，结果一致。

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

**建在开源之上，且不绑死单一引擎**

PostgreSQL、Milvus 与默认 L3 适配器（Mem0）全部开源，L3 引擎通过 `MEMORY_ENGINE` 选择 —— 随包另提供 `hindsight` 适配器。K8s 原生，带存活与就绪探针和 Prometheus 指标。

</td>
</tr>
</table>

### 还包括什么

| 领域 | 你得到什么 |
| --- | --- |
| **记忆模型** | 三层结构（L1 / L2 / L3）与双时态有效性（`valid_at` / `invalid_at`）。取代一条事实时保留历史，而不是覆盖 |
| **生命周期** | 索引状态机 `ACTIVE` / `DELETED` / `SUPERSEDED` / `SUPPRESSED`，与后端存储状态解耦 |
| **可靠性** | 任务状态机、乐观锁（`row_version`）、5 次重试预算、死信队列，冷启动时回收孤儿任务 |
| **治理** | 作用域删除（`MEMORY` / `SESSION` / `ALL`）配合墓碑标记，外加只追加的管理审计：每条审计记上一条的哈希（哈希链），链头可用 HMAC 签名锚定在库外，整条链被重算时能被发现（ADR-0036） |
| **类型 profile** | `profiles/` 按**记忆类型**定义来源角色、冲突策略、保留期、敏感级与带版本的抽取指令 —— 还能在运行时通过 `GET /v2/memory/types` 读到每个类型的策略 |
| **接入** | HTTP、gRPC、MCP server（6 个工具）。按调用方限流（600 请求/分钟、突发 50）并有 IP 天花板兜底，`Idempotency-Key` 带 24 小时重放缓存 |
| **运维** | K8s 清单、Alembic 迁移、Prometheus 指标、确定性测试套件 |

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
  → 幂等校验（event_id 指纹 / Idempotency-Key）
  → L1 写入 journal
  → L2 更新会话摘要
  → 投递 L3 抽取任务（异步）
  → 返回 task_id

POST /v2/memory/recall
  → 解析准入上下文（requester 身份）
  → 带着准入条件查询 L1 / L2 / L3（条件压进查询里）
  → 合并、排序、去重
  → 返回记忆 + suggested_action + filtered_out + degraded
```

L3 抽取是异步的：写入返回 `status="accepted"`，轮询 `GET /v2/memory/tasks/{task_id}` 取终态。召回是同步的，LLM 与向量库都在这条路径上，所以延迟由你的端点决定。

### 准入：在检索前过滤，不是检索后裁剪

准入默认关闭 —— 存量数据没有受众标签，打开会看起来像「记忆全丢了」。用 `MEMORY_ADMISSION_ENABLED=true` 打开，写入时打可见性标签，召回时带上请求者身份：

| 侧 | 字段 | 取值 |
| --- | --- | --- |
| 写入 | `access_grant.visibility` | `private` / `group` / `public` |
| 写入 | `access_grant.owner_id` | `private` 的属主 |
| 写入 | `access_grant.group_id` | `group` 的组标识 |
| 写入 | `access_grant.redact` | `true` = 可见但明细受限 |
| 召回 | `requester.requester_id` | 谁在问 |
| 召回 | `requester.group_ids` | 他属于哪些组 |

有两条硬约束保证准入不会 fail-open：

- **没身份就拒绝**：准入开着时，不带 `requester` 的召回返回空 items、`suggested_action: refuse`、`degraded`，而且**不碰引擎**。
- **没标签就挡住**：打标之前写入的记忆没有受众令牌，谁都看不到。同一会话内各轮的受众还会做**交集** —— 只要有一轮没打标，整份 L2 摘要就没打标。

<img src="assets/rule.svg" alt="" width="100%">

## 03 · 快速开始

### 跑起来

需要 Python 3.12+、PostgreSQL 与 Milvus（Milvus 是默认 `mem0` 适配器的向量存储）。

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

响应里带 `suggested_action`（`answer` / `answer_redacted` / `refuse` / `no_memory`）、`filtered_out`、`degraded` 与 `degradation_reasons`。动作只是建议：最终说什么由业务判断，只有调用方知道。

### 按身份过滤召回

写入时打可见性标签，召回时带请求者身份。打开 `MEMORY_ADMISSION_ENABLED=true` 之后，同一个查询对不同请求者返回不同答案。

```bash
curl -X POST http://localhost:7002/v2/memory/events \
  -H "Content-Type: application/json" \
  -d '{
    "request_id": "req_002",
    "user_id": "u_8421",
    "session_id": "s_001",
    "event": {
      "event_id": "e_002",
      "source": "chat_round",
      "role": "user",
      "payload": "我的值班轮换是每三周一次。",
      "occurred_at": "2026-10-27T08:05:00Z"
    },
    "namespace": "thinkback",
    "access_grant": { "visibility": "private", "owner_id": "u_8421" }
  }'

curl -X POST http://localhost:7002/v2/memory/recall \
  -H "Content-Type: application/json" \
  -d '{
    "user_id": "u_8421",
    "session_id": "s_001",
    "query": "值班多久轮换一次？",
    "requester": { "requester_id": "u_8421" },
    "namespace": "thinkback"
  }'
```

换成另一个 `requester_id` 再问，这条私有记忆就被挡住了：`items` 为空，`suggested_action` 是 `refuse`，`filtered_out` 是被挡掉的**非零条数** —— 只有条数，绝不含内容。

### 读擦除证明

`POST /v2/memory/erase` 完成后返回 `erase_tier` 与 `erase_proof`。下面是真实响应的形态（`MEMORY` 作用域，默认 mem0 适配器示例）：

```json
{
  "erase_tier": {
    "tier": "backup_expiry",
    "residual_locations": ["backups"],
    "verified": true,
    "engine_rows_purged": 3
  },
  "erase_proof": {
    "content_digests": [
      { "location": "vector_store", "digest": "<salt>:<hmac>" },
      { "location": "l1_round", "digest": "<salt>:<hmac>" }
    ],
    "scans": [
      { "location": "vector_store",                     "outcome": "not_found",     "residual_count": 0 },
      { "location": "engine_history",                   "outcome": "not_found",     "residual_count": 0 },
      { "location": "local_index",                      "outcome": "not_found",     "residual_count": 0 },
      { "location": "backups",                          "outcome": "not_scannable", "residual_count": 0 },
      { "location": "engine_messages_other_sessions",   "outcome": "not_found",     "residual_count": 0 },
      { "location": "engine_sibling_facts",             "outcome": "not_found",     "residual_count": 0 }
    ],
    "residual_locations": ["backups"],
    "tier": "backup_expiry"
  }
}
```

`tier` 说擦到哪一档；`residual_locations` 说原文还可能在哪。两者用同一套词汇，所以不会自相矛盾。

**这份证明诚实在哪，以及还缺什么：**

- 散列按位置加盐 —— 盐就在证明里，核对者能拿原文重算，而拿到证明的人无法反推原文。
- 扫描结论有三态：`not_found` / `found` / `not_scannable`。(「没法看」是独立状态，绝不并进「不在了」—— 备份恒被报成 `not_scannable`，而不是假定干净。)
- 某个可控位置仍可能留有正文，或引擎清不掉历史时，`logical` 是封顶；否则一次擦除落在 `backup_expiry` —— 或者部署显式声明「停止处理、只保留存储」时落在 `processing_stopped`。一次彻底成功的擦除里 `residual_locations` 永远非空（备份不在服务控制范围内），所以 `physical` 只在备份扫描报告干净时可达，而目前没有任何扫描器会这样报。
- `verified_at` / `verified_method` 会被真实填上（复核时间 + 复核方法），`attestation_level` 标为 `service_attested` —— 也就是说它明确说清「这是服务自证的」，不冒充第三方核验。独立核验由 `thinkback-verify-erase` 单独完成（ADR-0024）—— 它不启动服务、不采信服务结论，直接查 PG 本地索引 / L1 / L2、默认 mem0 适配器的 history 与 messages，可选再查 Milvus，并把结论分三态报出来（退出码 0 = 干净，1 = 发现残留，2 = 存储不可达、无法核验）。

### 接入业务系统

完整契约见 [docs/API.md](docs/API.md)。HTTP / gRPC 示例见 [docs/SDK.md](docs/SDK.md)，gRPC 契约见 [docs/GRPC.md](docs/GRPC.md)，MCP 接入见 [docs/MCP.md](docs/MCP.md)。

<img src="assets/rule.svg" alt="" width="100%">

## 04 · 治理台

八个页面，覆盖从系统健康到单条记忆核验的完整链路。[界面预览](#界面预览)展示当前版本。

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

删除、更新、重建三种操作。全局删除要求复述 `user_id` 确认，管理动作追加一条审计（best-effort —— 写失败只增指标，不阻断操作）。

</td>
</tr>
<tr>
<td width="50%" valign="top">

**审计日志**

时间轴视图，按动作筛选，可展开看详情 JSON。UI 只读；每条审计记上一条的哈希（ADR-0036），可用 `GET /admin/api/audit/verify` 或 `thinkback-verify-audit` 独立核验。

</td>
<td width="50%" valign="top">

**系统配置**

运行时配置只读视图，敏感值脱敏。支持中英文与别名搜索。

</td>
</tr>
</table>

<table>
<tr>
<td width="50%" valign="top">

**接入**

列出当前 API 契约与错误码，给对接 Thinkback 的团队当参考。

</td>
<td width="50%" valign="top">

**记忆图谱**

一页记忆按用户 / 槽位 / 来源会话展开成力导向图，点击节点看关联。取样自最近一页（最多 200 条），边只来自条目里已有的字段。

</td>
</tr>
</table>

八个页面分别是总览、记忆、图谱、任务、治理、审计、配置与接入。接入页是参考说明，不是操作面。

<img src="assets/rule.svg" alt="" width="100%">

## 05 · 生产运维

### 性能

真实栈 k6 压测（2026-10-28 报告，4 并发，mem0 2.2.1，单副本）：168/168 检查通过，`http_req_failed = 0.00%`。**这些数字早于准入层与引擎端口切换** —— 要当带日期的基线看，不能当作当前 HEAD 的性能证明。

| 负载 | p95 | 门禁阈值 |
| --- | --- | --- |
| `POST /v2/memory/events` | 178 ms | 1000 ms |
| `POST /v2/memory/recall` | 198 ms | 500 ms |

L3 抽取异步执行，端到端延迟主要由你配置的 LLM 与 embedding 端点决定。

<img src="assets/performance.svg" alt="延迟 p95 对比" width="100%">

### 配置

全部运行时配置来自环境变量。完整清单在 [`.env.example`](.env.example)，复制成 `.env` 再填值。配置与凭据怎么管、为什么变量名写错会静默失效，见 [docs/CONFIGURATION.md](docs/CONFIGURATION.md)。

**默认关闭**、打开后行为会变的开关：

| 变量 | 默认 | 打开后的效果 |
| --- | --- | --- |
| `MEMORY_ADMISSION_ENABLED` | `false` | 启用按身份判定的召回（ADR-0022）。需要写入时带 `access_grant`、召回时带 `requester` |
| `TRUSTED_USER_HEADER` | 空 | 校验调用方自报的 `user_id` 与网关注入的头一致；业务面头缺失或不一致返回 403。健康探针与由网络边界保护的管理面不校验该头 |
| `TRUSTED_REQUESTER_HEADER` + `TRUSTED_GROUPS_HEADER` | 空 | 召回时拒绝与网关注入值不一致的请求者或组；两项必须同时配置。身份认证由网关负责，Thinkback 只做一致性核对 |
| `MEMORY_RETENTION_ENABLED` | `false` | 删除过了 `expires_at` + 7 天宽限期的记忆（需要调度器） |
| `MEMORY_DECAY_ENABLED` | `false` | 抑制同时满足「超过 90 天」且「最近 60 天未被召回」的长尾记忆 |

### 目录结构

```
src/thinkback/
├── api/           FastAPI 路由（业务面 /v2/memory，管理面 /admin/api）
├── domain/        实体、枚举、类型注册表、准入层、擦除证明、引擎端口
├── infra/         配置、数据库、模型、milvus
├── memory/        MemoryService、仓储、抽取、后端适配（注册表 + 引擎适配器）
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

#### 依赖版本下限

本项目用自己的 `.venv`（`uv run` / `uv.lock`），**不受** liaohe 其它项目共用的系统
Python 影响。隔离是第一道防线：`uv.lock` 钉死精确版本，`uv run` 只在本项目的虚拟环境
里解析。

共享环境上还有第二道防线：本机 `~/.config/pip/constraints.txt` 写版本下限，经
`~/.zprofile` 的 `PIP_CONSTRAINT` 生效，pip 遇到低于下限的版本直接
`ResolutionImpossible`，而不是静悄悄装上旧版。当前下限：

| 包 | 下限 | 原因 |
|---|---|---|
| `pydantic-settings` | `>=2.13.1` | 2.13 前后配置来源解析行为有别，低于此版本环境变量覆盖会失效 |
| `sqlalchemy` | `>=2.0.49` | 修了 asyncpg 驱动下的连接池问题，低于此版本长连接会偶发断连 |
| `alembic` | `>=1.18.4` | 本仓 schema 用到的迁移 API 是 1.18 线才有的 |

这些下限只作用于**共享环境**里的 pip，**不作用于**本项目的 `.venv`——虚拟环境里
看不到 `PIP_CONSTRAINT`。本仓自己的 CVE 门禁（`make audit`，CI 里是
`supply-chain-audit`）扫的是从 `uv.lock` 解析出的依赖树，虚拟环境已独立钉死。
共享环境的下限对**装进那个环境的其它项目**才有约束力，作用是让两边版本保持同一条线。

加下限的规则：至少两个项目独立声明该包、声明的交集非空且含当前安装版本、只钉下界
`>=` 不钉 `==`——`==` 会把其它所有项目锁死在外。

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
| POST | `/v2/memory/events` | 写入一条原始事件（`event_id` 即幂等锚点；可带 `access_grant`） |
| POST | `/v2/memory/recall` | 召回 L1 / L2 / L3 记忆（可带 `requester`），返回动作语义与降级状态 |
| POST | `/v2/memory/update` | 编辑单条 ACTIVE 长期记忆 |
| POST | `/v2/memory/delete` | 按单条 / 会话 / 用户全局删除 |
| POST | `/v2/memory/suppress` | 逻辑下架，不再进入召回 |
| POST | `/v2/memory/erase` | 擦除 L1 / L2 / L3 行与后端记录（向量库删除是逻辑删除，物理回收需 compaction），返回 `erase_tier` + `erase_proof` |
| GET | `/v2/memory/types` | 列出已注册的记忆类型与策略 |
| GET | `/v2/memory/items` | 列出长期记忆（`user_id` 必填） |
| GET | `/v2/memory/items/{memory_id}` | 单条长期记忆详情 |
| GET | `/v2/memory/tasks/{task_id}` | 查询后台任务终态（按 `user_id` + `namespace` 校验归属） |
| GET | `/v2/memory/export` | 导出记忆谱系报告：逐条带盐散列、策略版本、保留期摘要与擦除证明，可离线核验 |
| GET | `/v2/memory/l3/background-status` | L3 后台写队列状态 |

管理面 `/admin/api/*` 共 12 个端点，清单见 [docs/API.md](docs/API.md)。健康检查：`/health`（基础状态 / 版本 / 环境）、`/health/live`、`/health/ready`、`/health/metrics`。

### 常见问题

<details>
<summary><b>为什么不直接使用 Mem0？</b></summary>

Mem0 是默认的 L3 引擎适配器，不是完整服务。Thinkback 补上 L1 / L2 两层、双时态有效性、作用域删除与墓碑、任务状态机、审计留痕、准入层、擦除证明和治理台。你也可以把 `MEMORY_ENGINE` 指向另一个随包适配器（`hindsight`，走 Hindsight HTTP 服务）或你自己注册的引擎，L1 / L2 与治理契约不变。

</details>

<details>
<summary><b>怎么替换 L3 引擎？</b></summary>

实现 `MemoryEngine` 端口（`src/thinkback/domain/engine.py`）并在 `EngineCapabilities` 中声明能力，然后在 `src/thinkback/memory/backends/registry.py` 注册一个 `EngineFactory`，再设 `MEMORY_ENGINE=<name>`。注册表随包提供两个适配器 —— `mem0`（默认：Mem0 Library + Milvus）与 `hindsight`（Hindsight HTTP API）—— 由 `MEMORY_ENGINE` 选一个。未注册的名字在装配/启动期直接失败，不静默回落。

</details>

<details>
<summary><b>为什么内网部署不做鉴权？</b></summary>

信任边界是网络边界。服务假定调用方位于受控内网（K8s NetworkPolicy 默认拒绝 + 不对公网暴露）。管理面能删任意用户的全部记忆，所以必须由网络边界兜住。需要在内网里做「按身份隔离」时，打开 `MEMORY_ADMISSION_ENABLED` 并传 `requester` —— 那是授权，不是认证；**`requester` 与 `group_ids` 默认是调用方自报的**，可由 `TRUSTED_REQUESTER_HEADER` / `TRUSTED_GROUPS_HEADER` 绑定到上游认证网关注入的身份。网关必须剥离客户端同名头。

**插件形态下这个前提不成立。** 如果你控制不了的调用方能连上服务（别人的助手、合作方集成），网络边界就兜不住了：任何调用方都能读写任意 `user_id`，因为请求体里的 `user_id` 是调用方自报且未核验的。`namespace` 挡不住这个 —— 它是调用方自报的标签，不是安全边界。

| 形态 | 判据 | 要求 |
| --- | --- | --- |
| 内网自托管 | 能连上服务的调用方都是你控制的 | `TRUSTED_USER_HEADER` 可以留空 —— 网络边界就是信任边界 |
| 插件形态（他人的助手接入） | 你控制不了的调用方能连上服务 | `TRUSTED_USER_HEADER` **必须**配置，加上 ADR-0030 的两个请求者头 |

判据不是「部署在不在内网」，而是「能不能连上服务的调用方是否都在你控制之下」。见 [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md#deployment-shapes-internal-vs-plugin) 与 [ADR-0031](docs/adr/0031-trusted-identity-default-policy.md)。

**开 `MEMORY_ADMISSION_ENABLED` 时是硬要求**：准入层开着就必须配 `TRUSTED_REQUESTER_HEADER` + `TRUSTED_GROUPS_HEADER`，否则**启动失败**（不是运行期降级）。没有可信身份源时 `requester` 只能由调用方自报 —— 任何调用方都能自报成别人的 requester_id 读到别人的 private 记忆。那个状态比关着准入更糟：它制造虚假的安全感。见 [ADR-0033](docs/adr/0033-admission-default-policy.md)。

</details>

<details>
<summary><b><code>refuse</code> 与 <code>no_memory</code> 有什么区别？</b></summary>

`refuse` 是记忆存在、但请求者无权访问。`no_memory` 是没有相关记忆。两者必须分开：真相是「我知道但你不能看」却答「我没有相关记忆」，是用户无法察觉的谎。拒绝时不得复述受保护内容 —— 见 [docs/API.md](docs/API.md)。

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

业务面按调用方分桶 —— 这次请求为谁而写（`namespace` + `user_id`）—— 600 请求/分钟、突发 50，背后还有一层对端 IP 天花板兜底，所以换分桶键绕过不去。超限返回 429（TB-1007）并带 `Retry-After` 头。

</details>

<details>
<summary><b>Thinkback 符合 GDPR / PIPL 吗？</b></summary>

不符合 —— 而且它不这么宣称。法规要求的是「删除」或「停止处理」，没有一条要求「第三方可复核的擦除证明」。Thinkback 实现了带五档声明的擦除，并能告诉你哪些存储位置仍可能留有原文。「停止处理、只保留存储」那一档记在 [ADR-0026](docs/adr/0026-processing-stopped-erase-state.md)，已**部分落地** —— 显式停止标记、召回/decay/冲突过滤与证明字段已生效，但全派生路径与独立核验覆盖仍需补齐，标为 partially implemented —— 不要把它当成完整能力依赖。

</details>

### 文档索引

| 文档 | 内容 |
| --- | --- |
| [docs/API.md](docs/API.md) | 接口契约、错误码、幂等语义、准入与动作语义 |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 三层设计、状态机、仓储 |
| [docs/CONFIGURATION.md](docs/CONFIGURATION.md) | 环境变量清单与凭据管理 |
| [docs/SDK.md](docs/SDK.md) | HTTP / gRPC 客户端示例 |
| [docs/GRPC.md](docs/GRPC.md) | gRPC 契约 |
| [docs/MCP.md](docs/MCP.md) | MCP server 接入 |
| [docs/RUNBOOK.md](docs/RUNBOOK.md) | 运维手册、真实栈门禁 |
| [docs/GOVERNANCE_BENCHMARK_REPRODUCIBILITY.md](docs/GOVERNANCE_BENCHMARK_REPRODUCIBILITY.md) | 第三方如何独立复核治理评测 |
| [docs/ROADMAP.md](docs/ROADMAP.md) | 路线图 |
| [docs/specs/2026-10-26-thinkback-memory-plugin-design.md](docs/specs/2026-10-26-thinkback-memory-plugin-design.md) | 记忆设计稿与下一步任务计划（§15） |
| [docs/adr/](docs/adr/) | 35 条架构决策记录，每条写清决定、理由与代价 |

### 社区

- [报告问题](.github/ISSUE_TEMPLATE/bug_report.md)
- [功能请求](.github/ISSUE_TEMPLATE/feature_request.md)
- [贡献指南](CONTRIBUTING.md)

### 致谢

默认的长期记忆引擎适配器基于 [Mem0](https://github.com/mem0ai/mem0)；向量存储使用 [Milvus](https://milvus.io)。第二个随包适配器走 [Hindsight](https://github.com/hindsightai/hindsight) HTTP 服务。L3 引擎端口与注册表是 Thinkback 自己的实现。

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
