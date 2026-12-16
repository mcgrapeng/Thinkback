# 记忆系统技术组件开源件调研（Thinkback）

**日期**：2026-12-16　**访问日期**：本文所有本地核实项均为 2026-12-16 读取；引用既有审计文档的数据保留其原始测量日期（2026-11-01 / 2026-12-14 / 2026-12-15），并逐条标出。

---

## 0. 摘要（直接回答）

**结论：Thinkback 现在不该引入一批新的开源依赖，而该做三件事——(a) 修两处已被一手源码证伪的既有 ADR 事实，(b) 只引入一个组件（OPA），(c) 明确拒绝两个类别（机器遗忘、证据链即插即用）。**

1. **最大的一处发现**：ADR-0019 断言「mem0 的 BM25 只在 Milvus / Qdrant / Weaviate 三个后端实现，pgvector / elasticsearch / chroma 为 0」——**这个结论是错的**。读 Thinkback venv 里实际安装的 `mem0ai==2.2.1` 源码，`pgvector.py`、`elasticsearch.py`、`opensearch.py` **都实现了 `keyword_search()`**，共 6 个后端有词法通道。ADR-0019 的原始 grep（搜字面量 `bm25|sparse`）是准确的，但 **PG 用的是 FTS 不是 BM25、ES 用的是 `match` 不是 BM25，所以 grep 漏了它们**。这直接改变了「pgvector 没有 BM25、选 pgvector 召回会退化」这一前提。
2. **但「pgvector 因此就够用」仍然不成立**——原因不同：PG 的 `'simple'` 分词配置**不切中文**，Milvus 的 `chinese` analyzer 切中文。ADR-0004 的中文 BM25 诉求**仍然只有 Milvus 满足**。省掉 Milvus 的收益（少一个容器）远小于中文召回退化的代价。
3. ~~**唯一值得引入的组件：OPA（Open Policy Agent）**。~~ **【已被 ADR-0022 否决】**——准入判定改自研（准入是领域逻辑，不是通用策略；且 OPA 无官方 Python SDK，decision log 缓冲区会丢最旧事件，拿它当 ADR-0020 的证据链与「可独立复核」相悖）。本条保留原调研结论作为决策轨迹。它是本次调研中**唯一同时解决两个类别**的候选：(1) 「关系/角色 → 可召回集合」的准入判定（GateMem A 项），(3) 决策日志（decision log）——而 decision log 恰好是 ADR-0020 要求的「可被第三方独立验证」的判定证据的现成载体。Apache-2.0，Rego 能直接返回集合。
4. **明确拒绝两个类别**：
   - **机器遗忘（machine unlearning）**：整个候选集都作用在**模型参数**上，与 Thinkback 的粒度不匹配。Thinkback 的「事实（可重建）/ 原始事件（权威）」二分使得擦除是**删除 + 复核**问题，不是**模型更新**问题。这个类别既没有可用的 OSS 件，也**不该自研**。
   - **「可证明的擦除」组件**：没有现成的 drop-in 件。本仓库 8 份审计已一手证实：mem0 / Hindsight / memU / MemOS / supermemory / claude-mem / OpenViking **无一例外**都做不到物理擦除（SQLite 空闲页、Milvus compaction 前索引项、备份快照、git 历史）。可证明的擦除只能**组装**：哈希链日志 + 每存储位置扫描器 + 独立核验步骤。
5. **身份与访问控制**：fastapi-users 解决**认证**（谁），**不解决**「关系/角色 → 可召回集合」的**授权**。后者是 PDP 的活。Keycloak / Zitadel / ory 是 IdP，太重；casbin 能做但表达能力弱于 OPA；OPA 最合适。

---

## 1. 方法与证据纪律（重要：请先读这一节）

### 1.1 本次运行的工具限制（必须声明）

**本次调研没有 `web_search`、没有 `source_check`、没有 Bash/gh CLI。** 上级会话确认这是工具集限制而非配置失误。Read 工具**只能读本地文件系统**，不支持 URL（已实测 `https://api.github.com/...`、`http://example.com`、`raw.githubusercontent.com/...` 三种形式全部被解析为 cwd 下的路径并返回 ENOENT）。

因此：

- **任务要求的 `gh api repos/OWNER/REPO`（stars / pushed_at）本次无法执行。** 凡未经本地一手证据核实的项目，其 stars / 最近 push / LICENSE **一律标 `未核`**，并附上可直接执行的核实命令（见 §9.4）。
- **本文不提供任何未经核实的数字。** 模型先验知识（如「Keycloak 是 Apache-2.0」）标为 `先验·未核`，仅作筛选起点，不作依据。

### 1.2 实际使用的三类证据

| 证据类型 | 内容 | 可信度 |
| --- | --- | --- |
| **[SRC-本地]** | 直接读 Thinkback venv 内已安装的 `mem0ai==2.2.1` 源码、`LICENSE` 文件本体；直接读 Thinkback 自身源码与 ADR | **最高**。一手、可复现、就是生产实际跑的那份代码 |
| **[SRC-审计]** | 本仓库 `docs/research/` 下 8 份既有审计文档中**用 `gh api` 实测**的 stars / `pushed_at` / LICENSE（测量日 2026-11-01、12-14、12-15） | **高**。是历史一手测量，但**已过期 1–2 天**，且仅覆盖 10 个记忆类项目 |
| **[先验·未核]** | 模型对未被审计项目的知识 | **低**。只用于排候选顺序，不用于任何结论 |

### 1.3 判定口径

| 口径 | 定义 |
| --- | --- |
| **完全开源** | LICENSE 文件本体是 OSI 认可许可（Apache-2.0 / MIT / BSD / MPL-2.0）；**排除** open-core（有商业版且治理相关能力在商业区）、引擎闭源、per-directory 例外造成混协议的、源码不公开的托管服务 |
| **高 star** | ≥ 1000（未核实者按此口径待查） |
| **活跃** | 最近 push 在 2026-06-16 之后（6 个月内） |
| **copyleft 标注** | AGPL-3.0 单独列出——它是开源，但有网络条款义务 |

> **许可证核对纪律**：本仓库既有审计已两次示范 API 字段误报——`NevaMind-AI/memU` 的 `license.spdx_id` 是 `NOASSERTION`，但 `LICENSE.txt` 文件本体是 Apache-2.0（`memu-architecture-audit.md` §7.1）。**因此本文的许可证判定一律以文件本体为准**，API 字段只作交叉参考。

---

## 2. 组件类别 1：身份与访问控制

### 2.1 先厘清 GateMem A 项的真实形状

Thinkback 现在的隔离形状（`docs/API.md`「Authentication」节已写明）：网络边界是信任边界；可选 `TRUSTED_USER_HEADER` 绑定「调用方可以代表哪个 user_id」；可选 `MEMORY_ALLOWED_NAMESPACES` 做部署级 namespace 钉死；**namespace 本身不提供安全隔离**。

「关系/角色 → 可召回集合」的真实需求**不是**「逐条记忆做 ACL 检查」，而是：

> **返回一个谓词或集合**：给定调用方身份与关系，返回「本次召回允许纳入的 scope / namespace / memory_type / 可见性标签集合」，然后把它作为检索过滤条件传下去。

原因是 Thinkback 的召回是「向量检索 + 过滤」，不是「逐条对象鉴权」。**能返回集合的 PDP 才契合**；只回答「允许/拒绝」的引擎无法表达「可召回集合」。

### 2.2 候选对比表

| 项目 | stars | 最近 push | 许可证 | 关键能力 | 与 Thinkback 契合度 | 集成成本 | 满足「完全开源+高star+活跃」？ |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **OPA / Styra** (open-policy-agent/opa) | 未核 | 未核 | 先验·未核：Apache-2.0 | Rego 策略即代码；**决策可返回任意 JSON（即可返回集合）**；内置 decision log（`--decision-log`，含输入/结果/决策 ID） | **最高**：唯一能同时满足「返回可召回集合」+「提供判定证据链」的组件；Rego 可写「类型 → 保留期/擦除/分类/冲突」的可执行绑定 | **中**。Go 二进制或 sidecar + HTTP 调用；需处理 Rego 编译失败这一新失败模式 | 待核（命令见 §9.4） |
| **Cerbos** (cerbos/cerbos) | 未核 | 未核 | 先验·未核：Apache-2.0 | PDP 风格；`Who Can` / `Effective Permissions` 查询，可批量返回主体可访问的资源集 | **高**（同样是「返回集合」形状） | **中**。同样是 Go sidecar；概念模型比 OPA 重 | 待核 |
| **Casbin / pycasbin** (casbin/pycasbin) | 未核 | 未核 | 先验·未核：Apache-2.0 | RBAC/ABAC 访问控制模型 + matcher；Python 原生（`pip install casbin`） | **中**：能做「角色 → 资源」，但**不擅长表达「集合」**——需要用 resourceGrouping 或前缀模型硬凑 | **低**。纯 Python 库，无新增部署单元 | 待核 |
| **fastapi-users** (fastapi/fastapi-users) | 未核 | 未核 | 先验·未核：MIT | 用户/组织模型、UUID、密码哈希、OAuth2 客户端、依赖注入 | **中低**：解决**认证**（谁在调），**不解决**授权（能召回什么集合）。Thinkback 现有 `TRUSTED_USER_HEADER` 已覆盖最小身份绑定 | **低**。FastAPI 原生集成 | 待核 |
| **Keycloak** | 未核 | 未核 | 先验·未核：**Apache-2.0**（任务前提「LGPL」有误，Keycloak 实为 Apache-2.0） | 完整 IdP：OIDC/SAML/LDAP/社交登录、MFA、组织/角色 | **低**：JVM + 独立数据库，重；对 Thinkback「网络即信任边界」的当前形态是过度设计 | **高**。新增 JVM 服务 + 迁移 + 运维 | 待核 |
| **Zitadel** | 未核 | 未核 | **AGPL-3.0 + per-directory 例外**（`LICENSING.md`：`proto/`、`apps/docs/` 为 Apache-2.0，`apps/login/` 等为 MIT） | 云原生 IdP，OIDC/SAML，Go 实现，事件溯源 | **低**：同上，且更重 | **高** | **已核许可证**；按 AGPL 排除 |
| **ory / Hydra** | 未核 | 未核 | 先验·未核：Apache-2.0 | OAuth2/OIDC 授权服务器 | **低**：只做认证协议，授权判定仍需另配 PDP | **中高** | 待核 |
| **authlib** | 未核 | 未核 | 先验·未核：BSD-3 | OAuth1/2 client、OIDC、JWT、JWK | **低**：底层协议库，不提供判定语义 | **低** | 待核 |
| **python-jose / PyJWT** | 未核 | 未核 | 先验·未核：MIT / MIT | JWT 编解码与验证 | **中低**：若走 OIDC，验签层通常由 IdP SDK 或 OPA 侧承担 | **低** | 待核 |

### 2.3 关键判断

- **认证 vs 授权必须分开看**。任务把 fastapi-users / authlib / PyJWT 与 casbin / OPA / cerbos 并列，但它们分属两层：前者回答「调用方是谁」，后者回答「调用方能召回什么」。**GateMem A 项属于后者**，因此 fastapi-users 这一组**不是 A 项的答案**。
- **Casbin 的形状不匹配**。Casbin 的核心谓词是 `allow(subject, action, object)`；「可召回集合」要表达成「角色 R 可召回 namespace N 下的全部 type T 且 classification ≤ C 的记忆」，在 Casbin 里要塞进 matcher 字符串里硬拼，且**集合语义要靠 resourceGrouping 二次建模**。能做，但表达力与可读性都劣于 Rego。
- **OPA 的独有价值是 decision log**。这是本次调研最值得注意的耦合：**准入判定日志 = 判定证据链**。ADR-0020 要求「证明可被第三方独立验证」「核对者不需要信任 Thinkback」；OPA 的 decision log 记录每次判定的输入、策略版本、决策结果与决策 ID——正好是「哪次调用、按哪版策略、判成什么」的可核对记录。而 Thinkback 现有的「策略版本随每条记忆留存」（ADR-0009）目前**只覆盖记忆，不覆盖判定**。
- **不要同时上 OPA 和 Cerbos**。两者定位重叠，选一个。选 OPA 的理由是 decision log + Rego 表达力 + 单一二进制无外部依赖（无数据库）。

---

## 3. 组件类别 2：策略引擎 / 规则（ADR-0021）

### 3.1 Thinkback 现状（决定性前提）

`src/thinkback/domain/memory_types.py` 里的 `MemoryTypeSpec` **已经是**一个类型化的、可执行的策略绑定：

```
name / extractor / source_roles / conflict / retention / ttl_days /
classification / review_required / recall_budget /
extraction_prompt / extraction_prompt_text / extraction_prompt_version / description
```

配套的 `MemoryTypeRegistry` 是**严格校验、fail-visible** 的：未知字段拒绝、缺失必填拒绝、非法取值拒绝（见文件头注释与 `_TYPE_FIELDS` / `_REQUIRED_TYPE_FIELDS` / `_RECALL_FIELDS` 三个白名单常量）。

**这意味着 ADR-0021 真正要回答的不是「策略引擎放哪」，而是「这个绑定是否需要被非 Python 的策略语言表达」。** 这是个更窄、也更可判定的问题。

### 3.2 候选对比表

| 项目 | stars | 最近 push | 许可证 | 关键能力 | 与 Thinkback 契合度 | 集成成本 | 满足口径？ |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **OPA / Rego** | 未核 | 未核 | 先验·未核：Apache-2.0 | 策略即数据（Rego）+ 决策日志 + 版本化 bundle | **高**（若同时做准入判定，则一套组件两用） | 中。需新增 sidecar；Rego 编译错误是新的运行期失败模式 | 待核 |
| **jsonlogic** | 未核 | 未核 | 先验·未核：MIT | 纯 JSON 表达布尔规则，跨语言一致 | **中高**：规则形态与 `MemoryTypeSpec` 的「条件 → 动作」绑定天然吻合；**不引入新部署单元、不引入新语言** | **低**。一个纯 Python 库 | 待核 |
| **casbin** | 未核 | 未核 | 先验·未核：Apache-2.0 | 访问控制模型 + matcher | **低**：ACL 形状与「类型 → 保留期」不是一类问题 | 低 | 待核 |
| **cerbos** | 未核 | 未核 | 先验·未核：Apache-2.0 | PDP + 策略单元 + 测试框架 | **中**：策略单元的**测试框架**（策略即代码、可单测）值得借鉴；但它是授权形状 | 中 | 待核 |
| **durable_rules** | 未核 | 未核 | 先验·未核：MIT | 持久化规则执行（DB 支撑的规则 + 事件驱动） | **低**：它是**工作流编排**引擎（Durable Execution），不是策略判定器。用它承载「类型 → 保留期」是把判定变成作业，语义错位 | 中高（需 DB 支撑） | 待核 |
| **langchain 的 policy 模块** | — | — | — | **不存在这样的模块** | 候选清单本身有误 | — | 不适用 |
| **json-schema / pydantic**（清单未列，但相关） | — | — | MIT | 已在用 | **高**：`MemoryTypeSpec` 已是 pydantic/dataclass 级强类型 | **零**（已有） | 已在用 |

### 3.3 关键判断

- **`durable_rules` 是范畴错误**。它是持久化规则执行（durable execution）——「规则触发后要跑一串步骤，且中断后能续」。而 Thinkback 要的是「给一个类型，查出它的保留期/擦除方式/冲突策略」——一次**纯函数式查表**。把查表做成作业流，会把一个同步判定变成异步状态机，**与 Thinkback 的同步判定契约（类型注册表在写入路径上被立即消费）冲突**。
- **langchain 没有 policy 模块**。候选清单里的这一项不存在，应剔除。
- **对 ADR-0021 的建议结论**：
  - **不要**为了「可裁决」把 `MemoryTypeSpec` 外迁到外部策略引擎。理由：(a) 当前绑定已是强类型 + fail-visible；(b) 外迁会引入新部署单元与新失败模式（Rego 编译错 / 策略文件缺失）；(c) Thinkback 的策略**必须**在写入路径上同步生效，异步策略服务会引入「策略未就绪时写什么」的未定义态。
  - **如果** ADR-0021 真正要解决的是「**判定要留证**」，那 OPA 的 decision log 是现成答案，且与类别 1 的准入判定共用一套组件——**一份组件解决两个 ADR 的诉求**。
  - **如果要「可裁决」指的是「绑定关系可用数据表达并可被非 Python 方修改」**，则 **jsonlogic** 是成本最低的中间档：纯 Python 库、无新部署、规则仍是数据。

---

## 4. 组件类别 3：审计与合规（可证明的擦除）

### 4.1 本次调研最重要的一手发现：没有现成的「可证明擦除」组件

本仓库 8 份审计已逐层拆过这个问题的**每一层**，结论高度一致：

| 残留面 | 一手证据 | 出处 |
| --- | --- | --- |
| SQLite 原始字节 | 写入→DELETE→**不** VACUUM，原始字节**仍包含**原文；`auto_vacuum=INCREMENTAL` 从未被触发（`incremental_vacuum` 零命中） | `claude-mem-architecture-audit.md` §3.3(a) |
| 备份快照 | 快照是全库 `VACUUM INTO` 物理拷贝；删除路径**不联动清理**；默认保留 7 份日快照（备份默认关闭，启用后适用） | 同上 §3.3(b) |
| Postgres | 只有普通 `DELETE`，tuple 在 `VACUUM FULL` 前仍在 heap 页 | 同上 §3.3(c) |
| 向量索引 | 已删向量在 vacuum / compaction 前仍可从索引页读出（Hindsight 与 mem0+Milvus 同性质） | `hindsight-engine-audit.md` §4.5 |
| 引擎侧 trace | Hindsight `llm_requests` 默认开、存原文、**单条删除不清理** | 同上 §4.3(c) |
| git 历史 | OpenViking 的 `rm` 后原文仍在 git object store，`show_blob_raw` 可读回 | `openviking-architecture-audit.md` §1.2(c) |
| OVPack 备份 | 备份默认含向量快照，**擦除流程完全不碰它** | 同上 §1.2(d) |
| 软删可召回 | supermemory 的 `include.forgotten` 一个 flag 让已忘记的记忆重新出现在结果里 | `supermemory-architecture-audit.md` §反差 3 |
| 引擎侧残留 | mem0 的 `delete_all()` 把原始消息留在 history DB `messages` 表（issue #7452） | `2026-11-01-memory-oss-landscape.md` §1.3 |

**结论：ADR-0020 的第三档（物理擦除）+ 第四档（备份过期）没有任何开源件能直接提供。** 可证明的擦除必须**组装**成三件套：

1. **证据链载体**（哈希链 / 不可篡改日志）→ immudb 或 OTel→持久化 sink；
2. **每存储位置的扫描器** → Thinkback 自己的 `VectorStoreAdmin`（ADR-0019 已定义这个端口）+ 各存储的原生能力（PG `VACUUM FULL`、SQLite `VACUUM`、Milvus compaction）；
3. **独立核验步骤** → ADR-0020 §3 已定义：散列 + 扫描结果 + 复核时刻与方法。

### 4.2 候选对比表

| 项目 | stars | 最近 push | 许可证 | 关键能力 | 与 Thinkback 契合度 | 集成成本 | 满足口径？ |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **OpenTelemetry** (open-telemetry/opentelemetry-spec + 各语言实现) | 未核 | 未核 | 先验·未核：Apache-2.0 | 厂商中立的可观测性标准：trace / metric / log；**audit log span** 是社区常见模式 | **中**：是**传输层与结构化载体**，不是**不可篡改存储**。trace 可采样、保留期短、不防篡改——**单独用无法满足 ADR-0020** | **低**。已有 `loguru` 结构化日志 + OTEL SDK 可加 | 待核 |
| **OPA decision log** | 同 OPA 行 | 同上 | 同上 | 每次判定的输入 / 策略 / 结果 / 决策 ID，结构化 JSON 行 | **高**：这是**判定**证据链（准入 + 策略绑定），与 ADR-0020 §3「可复算的量」直接对应 | **零增量**（若已引入 OPA） | 随 OPA |
| **immudb** (codenotary/immudb) | 未核 | **未归档**（`archived=false`，`pushed_at=2026-12-15`，9065★） | **BUSL-1.1**（`LICENSE` 文件本体：Business Source License 1.1，Change Date 4 年后转 Apache-2.0；v1.5.0 曾是 Apache-2.0） | 不可变数据库，内置 Merkle 树 / 可验证哈希链 / 事务证明 | **高（若活跃）**：最接近「不可篡改日志」的现成件 | **中**。独立服务 + 客户端 | **已否决（BUSL-1.1）**——见下 |
| **OPA + 自建哈希链** | — | — | — | decision log 落 PG 表，追加式 + 逐行哈希 | **中高**：可自己实现哈希链，但**这正是「自己造轮子」** | 低 | — |
| **auditd** (Linux) | 未核 | 未核 | 先验·未核：GPL-2.0 | 内核级审计日志 | **低**：系统调用级，捕获不到业务语义（擦除范围/数量/档位/操作人） | 中（需部署配置） | 待核 |
| **HashiCorp Vault** | 未核 | 未核 | 先验·未核：BUSL-1.1（**非 OSI 认可**，见下） | 密钥管理、动态凭据、审计日志 | **低**：Vault 的审计是「谁取了哪个密钥」，不是记忆治理 | 高 | **先验·未核：BUSL 非 OSI 开源** |
| **meltano** | 未核 | 未核 | 先验·未核：MIT | ETL 编排 | **低**：数据管道编排器，不是审计证据载体 | 中 | 待核 |
| **evidence.dev** | 未核 | 未核 | 先验·未核：AGPL-3.0 + 商业托管版 | CI/测试证据留存与对比 | **低–中**：open-core（托管版是商业产品），且其「证据」是**测试证据**，不是**删除证据** | 中 | **先验·未核：open-core** |

### 4.3 关键判断

- **OTel 不能独立承担「可证明」**。它的价值在别处：把 Thinkback 的擦除/抑制/写入事件变成结构化 span，汇入企业既有可观测栈。**它是管道，不是证据库**。把它当「可证明的擦除」的实现是误用。
- **immudb 的决定性风险是许可证，不是活跃度**（已核实）：`LICENSE` 文件本体是 **BUSL-1.1**，按本调研 §1.3「只认 OSI 批准」的口径，**它不是完全开源，直接排除**（与 Vault 同理，参见 §9.2）。它并未归档（9065★、`pushed_at=2026-12-15`），所以原先「若已归档则放弃」的问法问错了轴。「不可篡改日志」这一格需要重新填（候选：自建哈希链 + PG，或 Trillian / Rekor 类的追加式日志）。
- **Vault 的许可证是 BUSL-1.1**，按任务给定的口径（「OSI 认可」）**不算完全开源**——即便其新版本已转 BUSL。这一格建议直接排除，除非团队接受 BUSL 的使用限制。
- **GateMem A 项 + 审计的合并收益**：若引入 OPA，「谁以什么身份、按哪版策略、被允许召回什么、判成了什么」这一整条链**自动留痕**，且带决策 ID 可与 Thinkback 的 `event_id` 关联。这是本次调研中**投入产出比最高**的一项。

---

## 5. 组件类别 4：机器遗忘 / 隐私删除

### 5.1 先说结论：这一整个类别应当被排除，且理由不是「找不到好的」

**机器遗忘（machine unlearning）的作用对象是模型参数**。TOFU、deslib、py-unlearn、Microsoft 的 unlearning 库、TOFU 论文的代码——全部在这一层。

**Thinkback 的记忆条目不是模型参数。** Thinkback 的数据模型（`CONTEXT.md`）明确二分：

- **原始事件 (Source Event)**：落库后不可改写，是唯一权威来源；
- **事实 (Memory Record)**：派生结果，**可以重建**。

这意味着「忘掉一条记忆」在 Thinkback 里的正确语义是：**从每个存储位置物理删除该事实的原文 + 留痕 + 复核**——这是**删除工程 + 验证工程**，不是**参数手术**。引入机器遗忘库会带来的是：一次昂贵的模型重训练/微调、无法保证「这一条精确被遗忘」的个体级保证（TOFU 类方法给的是近似保证），而且**换来的东西与需求不匹配**。

**更重要的是**：本仓库 8 份审计已证明，**这个领域的所有真实系统（含头部商业产品）都做不到物理擦除**（§4.1 表）。这说明「记忆条目级遗忘」不是一个被解决的问题，而是一个被**回避**的问题——回避的方式就是软删 + 不宣称。Thinkback 把它做成**可分档、可核验的契约**，这才是差异化。

### 5.2 候选对比表

| 项目 | stars | 最近 push | 许可证 | 关键能力 | 与 Thinkback 契合度 | 集成成本 | 满足口径？ |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **TOFU** (locuslab/TOFU) | 未核 | 未核 | 先验·未核：MIT | 概念性「遗忘」微调方法（研究代码） | **极低**：作用于模型参数，非记忆条目；且为研究原型 | **极高**（需 GPU 训练） | 待核 |
| **deslib** (scikit-learn-contrib/deslib) | 未核 | 未核 | 先验·未核：BSD-3 | **动态集成选择 (DCS)** —— 从多个分类器中动态选最优组合 | **不适用。候选清单有误：这是集成学习库，与遗忘无关** | — | **范畴错误** |
| **py-unlearn** | 未核 | 未核 | 先验·未核：未核 | 参数级遗忘的研究实现 | **极低** | 高 | 待核（大概率不满足活跃度） |
| **scrub / scrubadub** (LeapBeyond/scrubadub) | **436** | **停更于 2023-09-01**（`pushed_at`），最后发布 2.0.1 亦为 2023-09-01 | **Apache-2.0**（仓库 `LICENSE` 文件本体；⚠️ PyPI 元数据的 `license` 字段写的是 MIT，与仓库不一致） | **PII 清洗**：从文本中识别并移除姓名/电话/信用卡等 | **中低**：与「擦除」无关，但与 **ADR-0002 写入前分类闸**相关——可作为「RESTRICTED 内容不落 L1 原文」的检测器补充 | 低（纯 Python 库） | **不推荐**（停更 3 年 3 个月 + 低于 1000★ 口径） |
| **canine** (云端服务) | — | — | — | 托管的机器遗忘 API | **不可用**：源码不公开的托管服务，违反「完全开源」 | — | **排除（闭源服务）** |
| **Microsoft unlearning 库** | 未核 | 未核 | 先验·未核：MIT | 研究用遗忘实现 | **极低** | 高 | 待核 |

### 5.3 关键判断

- **`deslib` 与 `scrubadub` 是候选清单里的范畴错误**，前者与遗忘无关，后者与擦除无关但与**分类闸**相关（值得单独看，见 §14 的后续研究建议）。
- **本类别建议：全部不引入，也不自研。** 理由是 Thinkback 的四档擦除（ADR-0001）已经是正确抽象，而 ADR-0020 定义的「可证明」要求的三个组成（哈希链证据 / 每位置扫描器 / 独立核验）中，**没有一个属于机器遗忘**。
- **唯一从本类别捞出来的东西**：如果要把 scrubadub 之类的 PII 检测器接进 ADR-0002 的写入前分类闸，那是**类别 2（策略）的数据源**问题，不是本类别问题。

---

## 6. 组件类别 5：评测

### 6.1 Thinkback 现有的评测资产（一手核实）

这是本次调研里 Thinkback **已经很强**的一块。先把已有能力列清，避免重复引入：

| 已有能力 | 位置 | 证据 |
| --- | --- | --- |
| 单测 / 集成 / 属性测试 | `pytest`、`pytest-asyncio`、`hypothesis`（dev 依赖） | `pyproject.toml` `[dependency-groups].dev` |
| 变异测试审计 | `mutmut>=3.8.0` + `tests/eval/refresh_mutation_stats.py` + `check_mutation_survivors.py` | `pyproject.toml` `[tool.mutmut]`、`Makefile` `mutation-audit` |
| API 模糊测试 | `schemathesis>=4.30.1` | `Makefile` `test-fuzz`（审计层，不进 check） |
| E2E | `playwright>=1.49.0` + `web/` vitest | `Makefile` `test-e2e` / `test-ui` |
| 供应链 CVE 门禁 | `pip-audit>=2.10.1` | `Makefile` `audit` |
| **自包含评测 + 基线门禁** | `tests/script/run_self_contained_evaluation.py` + `tests/script/eval/check_baseline.py` + `tests/eval/baseline.json` | 已核实：`baseline.json` 含 `min_total_pass_rate: 1.0`、11 个分类的 `min_pass_rate_by_category` 全部 1.0、20 条 `required_cases` 钉住必有用例名单 |
| 真实栈门禁 | `tests/script/gate_real.py`（不进 CI） | `Makefile` `gate-real` |
| 机器级共享 LLM 闸门 | `~/.agents/testkit/` 的 `eval-gate`（底层是 **promptfoo**） | `~/.agents/skills/ai-testing-system/SKILL.md`：「闸门逻辑只有这一份，项目里只写 `promptfooconfig.yaml` 和 `baseline.json`」 |

### 6.2 GateMem 这类「agent / memory 行为评测」的现成件

**核心一手发现（来自 OpenViking 审计 §4.2）**：

> 「Thinkback 的组织评测有一个 Thinkback 必须自己做的关键前提：它用不可变 `[Fnn]` marker 让 grader **确定性判定**「事实没丢没重复」。**Thinkback 若要评测「记忆治理」，必须建立等价的可判定标记体系**——因为「擦除后还在不在」「保留期到了删没删」这类问题，**LLM judge 是判不准的**（判"某条记忆是否已被擦除"需要的是**确定性检查**，不是语义判断）。」

**这条直接否掉了 deepeval / ragas / promptfoo 的 LLM-judge 路线作为 GateMem A/B 的主判据**——它们判的是语义质量，判不了「原文还在不在」「档位对不对」。

于是本类别分成两条**互不替代**的线：

| 线 | 判什么 | 该用什么 |
| --- | --- | --- |
| **确定性治理断言**（擦除后残留、档位、幂等、保留期到期、抑制不复活） | 「事实是否成立」 | **Thinkback 现有的确定性 harness**（`run_self_contained_evaluation.py` + `check_baseline.py` + `baseline.json`）。这是对的工具，已经有了 |
| **语义质量**（召回是否答对、上下文是否够用） | 「答案好不好」 | 需要一个带基线的评测框架 |

### 6.3 候选对比表

| 项目 | stars | 最近 push | 许可证 | 关键能力 | 与 Thinkback 契合度 | 集成成本 | 满足口径？ |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **promptfoo** | 未核 | 未核 | 先验·未核：MIT（**需核实是否有商业版功能边界**） | 声明式 prompt/模型评测，YAML 配置 + JSON 结果；**本机 `eval-gate` 的底层** | **高**（语义质量线）：机器已装、跨项目共享闸门已定义、Thinkback 只需写 `promptfooconfig.yaml` + `baseline.json` | **低**（闸门逻辑不用重写） | 待核 |
| **inspect-ai** (UK AISI) | 未核 | 未核 | 先验·未核：MIT | agent 行为评测：sandbox、solver、scorer、transcript；**专为 agent 评测设计** | **中高**（若 GateMem 要评「agent 用了记忆之后行为对不对」） | 中。需理解 solver/scorer 模型 | 待核 |
| **deepeval** | 未核 | 未核 | 先验·未核：Apache-2.0 | LLM-as-judge 指标库（答案相关性、忠实度等） | **中低**：LLM-judge 为主，判不了确定性治理断言 | 中 | 待核 |
| **ragas** | 未核 | 未核 | 先验·未核：Apache-2.0 | RAG 指标（faithfulness / answer relevancy / context precision） | **低–中**：RAG 导向；Thinkback 的召回是多层（L1/L2/L3）且有硬过滤，RAG 指标口径不完全对得上 | 中 | 待核 |
| **memorybench** (supermemoryai/memorybench) | **342** | **2026-12-15** | **MIT**（`memorybench` 仓库根 LICENSE） | 跨系统对比评测框架：sha256 锁定的 protocol pin、`dev_unit_keys`（明确列出哪些题被用于调参）、`judge_runs`、机器可读的 `deviations()` 数组 | **高（作为方法论范本）**：它的「协议 pin + 调参题显式披露 + 偏离机器可读」正是 Thinkback 跨后端召回一致性评测（ADR-0019 要求）应该抄的 | 低（借鉴，不依赖） | **是**（342 stars 略低于 1000 阈值，但许可与活跃度满足） |
| **mlflow** | 未核 | 未核 | 先验·未核：Apache-2.0 | 实验跟踪 + 评估 | **低**：重，Thinkback 已有 baseline 机制，不需要实验管理 | 高 | 待核 |
| **weave** (wandb) | 未核 | 未核 | 先验·未核：**混合**（客户端开源、服务商业） | LLM 应用追踪 + 评估 | **低**：服务侧商业化，自托管不合 | — | **排除（open-core）** |
| **traceloop** | 未核 | 未核 | 先验·未核：Apache-2.0 | 基于 OTel 的 LLM 追踪 | **中**：与类别 3 的 OTel 同一套；可把召回/抽取打点 | 低 | 待核 |
| **agent-evals** | 未核 | 未核 | 未核 | 名称指向多个不同仓库 | **低**：需先定位具体仓库 | — | 待核 |
| **OpenAI evals** | 未核 | 未核 | 先验·未核：MIT | 模型评测框架 | **低**：绑定 OpenAI 生态 | 中 | 待核 |
| **pytest / hypothesis** | — | — | MIT | — | **已在用**（dev 依赖），质量足够 | 零 | 已在用 |

### 6.4 关键判断

- **语义质量线：用 promptfoo + 机器级 `eval-gate`。** 不引入 deepeval / ragas 的理由不是它们不好，而是：(a) 机器级闸门已经统一用 promptfoo，**再引入第二套评测框架会分裂基线**（全局规则明确要求「不要在各项目里重写闸门逻辑」）；(b) 它们的判据是 LLM-judge，与 Thinkback 的治理断言不同轴。
- **治理断言线：Thinkback 现有 harness 就是正确工具**，且做得比多数开源件严谨——`baseline.json` 里 `required_cases` 钉住必有用例名单，防的是「删用例让通过率看起来回升」。这一条**应当保留并扩展，而不是换成任何外部框架**。
- **inspect-ai 的价值在 GateMem 的「agent 行为」侧**：如果评测对象是「agent 在拿到记忆后行为是否正确」（而不只是「记忆内容对不对」），inspect-ai 的 solver/scorer/transcript 模型比 promptfoo 贴合。但建议**先不用**——先把现有 harness 补齐 GateMem 的确定性断言，语义质量线走 promptfoo。
- **memorybench 值得抄的是方法论不是代码**：它的 protocol pin（sha256 锁定评测脚本与数据集版本）、`dev_unit_keys`（显式披露调参题）、`deviations()`（机器可读的偏离说明）——正好对应 ADR-0019 要求的「跨后端召回一致性评测」，且能解决 supermemory 审计里暴露的那个真问题：**三个互不相同的数字都声称是同一个 benchmark 的第一**。

---

## 7. 组件类别 6：向量库（跨后端）与「pgvector 够不够」

### 7.1 一手核实：mem0 2.2.1 的后端词法通道全景

读 Thinkback venv 内实际安装的 `mem0ai==2.2.1`（`mem0ai-2.2.1.dist-info/METADATA` 确认 `Version: 2.2.1`），逐个后端读 `keyword_search`：

| 后端 | `keyword_search` 实现？ | 实现方式 | 位置 |
| --- | --- | --- | --- |
| **milvus** | **有** | 服务端 BM25 Function → `sparse` 稀疏向量 → `anns_field="sparse"` 检索 | `mem0/vector_stores/milvus.py` |
| **qdrant** | **有** | 客户端 fastembed 稀疏编码 → `using="bm25"` 稀疏检索 | `mem0/vector_stores/qdrant.py` |
| **weaviate** | **有** | Weaviate 原生 `collection.query.bm25()` | `mem0/vector_stores/weaviate.py` |
| **pgvector** | **有** ⭐ | **PostgreSQL FTS**：`to_tsvector('simple', payload->>'text_lemmatized') @@ plainto_tsquery('simple', %s)` + `ts_rank_cd` 打分；`create_col` 里建了对应 GIN 索引 | `mem0/vector_stores/pgvector.py` |
| **elasticsearch** | **有** ⭐ | `multi_match` over `metadata.data` + `metadata.text_lemmatized` | `mem0/vector_stores/elasticsearch.py` |
| **opensearch** | **有** ⭐ | `multi_match` over `payload.data` + `payload.text_lemmatized` | `mem0/vector_stores/opensearch.py` |
| **chroma** | 无 | 继承基类默认 `return None` | `mem0/vector_stores/chroma.py`（全文已读，无该方法） |
| **langchain** | 无 | 同上 | `mem0/vector_stores/langchain.py`（全文已读，无该方法） |
| 其余 17 个（azure_ai_search / azure_mysql / pinecone / mongodb / redis / valkey / databricks / vertex_ai_vector_search / supabase / faiss / s3_vectors / baidu / cassandra / neptune / turbopuffer / oracledb 等） | **未核** | 基类默认返回 `None`（`mem0/vector_stores/base.py`），但未逐个打开确认是否有 override | — |

**并且**：`mem0/memory/main.py` 的 `_search_vector_store` **无条件调用** `self.vector_store.keyword_search(...)`（`query=query_lemmatized, top_k=internal_limit, filters=filters`），拿到结果后经 `normalize_bm25`（sigmoid 归一到 [0,1]）进入 `score_and_rank` 的 `bm25_score` 分量。即：**只要后端实现了 `keyword_search`，混合检索就会自动发生**。

**对照 ADR-0019 的原文**：

> 「mem0 的 BM25 只在 **Milvus / Qdrant / Weaviate** 三个后端实现（`mem0/vector_stores/{milvus,qdrant,weaviate}.py` 命中 `bm25|sparse`；pgvector / elasticsearch / chroma 为 0）」

**这个结论错了**：pgvector、elasticsearch、opensearch 都有 `keyword_search` 实现，只是它们的代码里不出现字面量 `bm25` 或 `sparse`（PG 用 `ts_rank_cd`，ES/OS 用 `match`），所以 ADR-0019 当时那条 grep 漏掉了它们。

**这个修正的影响（很大）**：ADR-0019 的分档表把 pgvector 标为「**部分支持**：纯向量检索，BM25 降级为语义单路」，并据此写下「**pgvector 用户的召回会退化**」「**选 pgvector 时启动期打日志 + 健康检查详情里标注「无 BM25 分路」**」这条硬要求。这条硬要求**基于一个错误前提**。

### 7.2 但「pgvector 因此够用」仍然不成立——理由完全不同

| 维度 | Milvus（现状） | pgvector（候选） | 判定 |
| --- | --- | --- | --- |
| 词法通道 | ✅ 服务端 BM25 Function | ✅ **有**（PG FTS） | **平手**（原以为是 Milvus 独占） |
| **中文分词** | ✅ **`chinese` analyzer（ICU/jieba），Thinkback 已预建集合** | ❌ **`'simple'` 配置不切中文**——整句变一个 token | **Milvus 完胜。这一条决定性** |
| 分析器可换 | ❌ Milvus 不允许原地改（`analyzer_params does not allow update`），换语言要重建集合 | ✅ 改 PG 配置即可 | pgvector 优 |
| 过滤能力 | metadata JSON 表达式 | `payload->>` JSONB 表达式 + 索引 | 平手 |
| 运维成本 | **多一个容器** | **零新增**（Thinkback 已用 PG） | pgvector 优 |
| 与 Thinkback 现状的耦合 | ADR-0007 预建集合 + ADR-0019 镜像迁移机制都基于 Milvus 特性 | 需要重写 `infra/milvus_collection.py`（525 行）里的大部分 | Milvus 优 |

**结论**：**不要因为「省一个 Milvus 容器」而切 pgvector。** ADR-0004 的中文 BM25 硬诉求只有 Milvus 的 `chinese` analyzer 满足，而这是 Thinkback 已经在跑、并且**已经踩过坑修好**（`infra/milvus_collection.py` 的模块 docstring 明确记着「mem0 2.2.1 把 `text` 字段硬编码成不带 `analyzer_params` 的分析器（服务端默认 standard），中文整句被当成一个词，BM25 对中文查询恒为 0」——这正是 ADR-0007 存在的理由）。

**正确顺序**是：先修 ADR-0019 的事实错误（它误导了分档与部署期告警逻辑），再把「pgvector + PGroonga」当作**二档后端**推进——但前提是 PGroonga 的中文分词质量先在同一份语料上与 Milvus `chinese` analyzer 做对比评测（ADR-0019 已经要求跨后端召回一致性评测，正好复用）。

### 7.3 「用哪个现成的向量库抽象层」

**答案：不要引入新的抽象层，用 mem0 自己的。**

- mem0 2.2.1 的 `mem0/utils/factory.py` `VectorStoreFactory.provider_to_class` 已列出 **25 个 provider**（qdrant / chroma / pgvector / milvus / upstash_vector / azure_ai_search / azure_mysql / pinecone / mongodb / redis / valkey / databricks / elasticsearch / vertex_ai_vector_search / opensearch / supabase / weaviate / faiss / langchain / s3_vectors / baidu / cassandra / neptune / turbopuffer / oracledb）。**跨后端抽象已经存在且是生产在用的那一套。**
- ADR-0019 §1 的判断是对的：**抽象应落在「向量存储」层而非「引擎」层**，且 Thinkback **不**应在服务层做向量库适配器（那会与 ADR-0016 的能力声明打架）。Thinkback 只需把 `infra/` 的**运维动作**（建集合 / 镜像迁移 / 就绪探针）抽成 `VectorStoreAdmin` 端口——**每个后端一个实现**，而不是引入一个第三方「统一向量库」库。

**候选对比表**：

| 项目 | stars | 最近 push | 许可证 | 关键能力 | 与 Thinkback 契合度 | 集成成本 | 满足口径？ |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **mem0 自带 `VectorStoreFactory`** | 70,468（2026-12-14 审计实测） | — | **Apache-2.0**（LICENSE 文件本体已读，`mem0ai-2.2.1.dist-info/licenses/LICENSE` 首行为标准 Apache-2.0 全文，版权行 `Copyright [2023] [Taranjeet Singh]`） | 25 后端统一工厂 + `VectorStoreBase` 协议（含 `keyword_search` 默认 None 的降级契约） | **最高**：已在用，且 Thinkback 的引擎端口（ADR-0016）正是围着它设计的 | **零**（已在用） | **是** |
| **vecs** (supabase/vecs) | 未核 | 未核 | 先验·未核：Apache-2.0 | 轻量 Python 抽象层 | **低**：只覆盖 PG（pgvector）+ Supabase，对 Thinkback 的多后端需求太窄；且与 mem0 已有抽象重叠 | 中 | 待核 |
| **langchain-vectorstores** | 未核 | 未核 | 先验·未核：MIT | LangChain 生态的向量库抽象 | **低**：把 Thinkback 绑进 LangChain 生态；且 mem0 的 `langchain` provider 只是把 LangChain 当**一个**后端用，不是抽象层本身 | 中 | 待核 |
| **llama-index vector store 抽象** | 未核 | 未核 | 先验·未核：MIT | LlamaIndex 的 `VectorStore` 接口 | **低**：同上，且 LlamaIndex 抽象面向 RAG 索引构建，不是「运行时多后端检索 + BM25 语义分档」 | 中高 | 待核 |
| **qdrant-client** | 未核 | 未核 | 先验·未核：Apache-2.0 | Qdrant 官方客户端 | **中高**（作为**后端**而非抽象）：mem0 对它的支持最完整（含 fastembed BM25），是 ADR-0019 表里的一等支持 | 中（新增服务） | 待核 |
| **pgvector** | 未核 | 未核 | 先验·未核：**PostgreSQL License**（宽松） | PG 向量扩展 + 本次新发现：mem0 侧有 FTS 词法通道 | **中高**：省一个容器；但中文分词需额外扩展，且 `'simple'` 不满足 ADR-0004 | 中（需重写 `infra/milvus_collection.py` 大部分 + 换分词方案） | 待核 |
| **chromadb** | 未核 | 未核 | 先验·未核：Apache-2.0 | 本地嵌入式向量库 | **低**：mem0 侧无词法通道；且与 Thinkback 已有 PG 存储重叠 | 中 | 待核 |
| **milvus-sdk (pymilvus)** | — | — | **Apache-2.0**（`pymilvus/__init__.py` 文件头逐字为 Apache-2.0 全文，`Copyright (C) 2019-2021 Zilliz`） | Milvus 官方 Python SDK | **已在用**（`pymilvus>=3.0.0,<4`），中文 analyzer 满足 ADR-0004 | 零 | 已在用 |

### 7.4 一手核实：可选依赖的实际安装状态（决定集成成本的真值）

`mem0ai-2.2.1.dist-info/METADATA` 把这些放在 **`extras`** 而非基础依赖：`elasticsearch<9.0.0`、`opensearch-py>=2.0.0`、`fastembed>=0.3.1`、`langchain-community` 等。**Thinkback 的 `pyproject.toml` 没有装任何 `mem0ai[...]` extra。**

逐个查 Thinkback venv 的 `site-packages`：

| 依赖 | 是否已装 | 后果 |
| --- | --- | --- |
| **spacy** | ❌ **未装** | `mem0/utils/spacy_models.py` 的 `get_nlp_lemma()` 返回 `None` → `lemmatize_for_bm25` **原样返回文本**（英文无词形归一）；`get_nlp_full()` 返回 `None` → `extract_entities` **返回 `[]`** → **entity boost 通道整条失效**。这与 ADR-0004 的记录吻合：「entity matching 依赖英文模型，对中文垂类没有收益」 |
| **fastembed** | ❌ **未装** | `mem0/vector_stores/qdrant.py` 的 `_get_bm25_encoder()` 捕获 ImportError 并置 `_bm25_encoder = False` → **`keyword_search` 直接返回 `None` → Qdrant 的 BM25 分路整个不生效**（除非装 `mem0ai[extras]`） |
| **elasticsearch / opensearch / weaviate** | ❌ **未装** | 对应 provider 在构造时 `raise ImportError`，后端不可用 |
| **pymilvus** | ✅ 已装 | Milvus 后端可用 |
| **qdrant-client** | ✅ 已装（mem0 基础依赖 `qdrant-client>=1.12.0`） | Qdrant 客户端可用，但 **BM25 稀疏编码器缺席** |

**这条对 §7.1 的结论有一个重要限定**：「6 个后端有词法通道」是**代码能力**；**在 Thinkback 当前的实际依赖下，只有 Milvus 一条词法通道真正通电**——因为只有 Milvus 的词法通道不依赖任何可选 extra。

**这反而让 §7.2 的结论更稳**：换 pgvector 得到的 PG FTS 通道是**真实可用**的（PG 客户端 `psycopg` 由 mem0 的 pgvector provider 在 ImportError 时给出明确报错，不依赖 extra），而 Qdrant 路径**必须补装 fastembed** 才能有 BM25。

**同时暴露一条独立的待办**：Thinkback 当前**没有** entity boost（spaCy 未装），而 `mem0/utils/scoring.py` 的 `score_and_rank` 里 `ENTITY_BOOST_WEIGHT = 0.5`、参与 `max_possible` 的分母计算——即**能力位在、依赖不在**。ADR-0016 的「能力声明如实」原则要求这类差异在部署期可见。

---

## 8. 组件类别 7：中文 / 多语言检索

### 8.1 现状（一手核实）

- Milvus 侧：`infra/milvus_collection.py` `DEFAULT_ANALYZER_TYPE = "chinese"`，注释明确：「Milvus 2.6 内置的中文分析器（服务端按 jieba 分词）。`jieba` 与 `multilingual` 这两个名字在 2.6.15 上会被服务端拒绝（tokenizer 创建失败），所以用 `chinese`」——**这是踩过坑的记录，很可靠**。
- ADR-0018 已定三条轴：抽取保持源语言 / 检索分词集合级绑定 / 内容判定按语言分派。**分词器是集合 schema 的一部分，换语言要重建集合**。
- **缺口**：ADR-0018 明写日语「本阶段不做」，英文策略「要从零写」。

### 8.2 候选对比表

| 项目 | stars | 最近 push | 许可证 | 关键能力 | 与 Thinkback 契合度 | 集成成本 | 满足口径？ |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **PGroonga** | 未核 | 未核 | 先验·未核：**PostgreSQL License**（宽松） | PostgreSQL 扩展，内建基于 Groonga 的全文检索，**原生 CJK 分词**（无需外部分词器） | **高**（若成立）：是「在 PG 内部做中文 BM25」的最直接答案，可与 pgvector 同库共存 → 直接回应「能不能省掉 Milvus」 | **中**：需编译安装扩展（PG 版本兼容性是真实运维成本），且需改 mem0 里硬编码的 `'simple'` 配置 | **待核：stars / push / LICENSE / PG18 兼容性 / 编译安装成本全部未核** |
| **zhparser** | 未核 | 未核 | 先验·未核：未核（常见为 PostgreSQL License） | PG 扩展，绑定中文分词器（libpinyin 等） | **中**（若有 PG 扩展） | 中高（编译 + 依赖分词库） | **待核，且特别需核实维护状态——此类扩展常多年未更新** |
| **pg_jieba** | 未核 | 未核 | 先验·未核：未核 | PG 扩展，jieba 分词 | **中低**：jieba 词典可更新，但 PG 扩展维护常停滞 | 中高 | **待核，维护状态是决定性因素** |
| **jieba**（纯 Python） | 未核 | 未核 | 先验·未核：MIT | 纯 Python 中文分词，词典可自定义 | **中高（作为应用层预处理）**：可用来在写入前把中文切成空格分隔的 token，存入独立列，再让 PG FTS 走 `'simple'`——**不需要任何 PG 扩展** | **低**（纯 Python 库）。但需绕过 mem0 内部对 `text_lemmatized` 的覆写 | 待核 |
| **HanLP** | 未核 | 未核 | 先验·未核：**Apache-2.0** | 工业级中文 NLP 工具包（分词/词性/命名实体） | **低–中**：能力强但重；且 ADR-0004 已确认 entity matching 对中文垂类无收益 | 中（模型下载 + 体积） | 待核 |
| **pkuseg / thulac** | 未核 | 未核 | 先验·未核：MIT / 未核 | 中文分词器 | **低**：pkuseg/thulac 主要面向分词，不解决检索层分词绑定 | 低 | 待核 |
| **Stanza** (Stanford) | 未核 | 未核 | 先验·未核：Apache-2.0 | 多语言 NLP 管道 | **低–中**：多语言轴上价值高，但 ADR-0018 明确「本阶段不做日语」 | 中高（模型） | 待核 |
| **Meilisearch** | 未核 | 未核 | 先验·未核：MIT（**需核实是否有商业版边界**） | 搜索引擎，**内置 CJK 分词**，中文全文检索质量好 | **低–中**：是**另一个存储引擎**，与 PG/Milvus 体系并列，会引入第三套数据栈 | 高（新增服务 + 数据双写） | 待核 |
| **OpenSearch**（IK / hanlp 插件） | 未核 | 未核 | 先验·未核：Apache-2.0 | 全文检索引擎 + 中文分词插件 | **低**：同上，第三套数据栈 | 高 | 待核（另：mem0 的 opensearch provider 已有 `keyword_search`，见 §7.1；但 opensearch-py 未装） |
| **Elasticsearch** | 未核 | 未核 | **三重许可**（默认：AGPL-3.0-only / SSPL v1 / Elastic License 2.0；`x-pack` 仅 ELv2） | 全文检索 + 中文分词 | **低**：同上 | 高 | **先验·未核：许可非 OSI 开源，需特别核实** |
| **zilliz** | — | — | — | Milvus 的托管云服务 | **低**：托管服务，非自托管 | — | **排除（商业托管）** |

### 8.3 关键判断

- **「在 PG 内部做中文 BM25」有三条路，成本递增**：
  1. **纯应用层**：用 jieba 在写入前把中文切成空格分隔 token 存进专列，PG FTS 走 `'simple'`。**不需要任何 PG 扩展**，成本最低。障碍：mem0 在 `_create_memory` 里**无条件覆写** `new_metadata["text_lemmatized"] = lemmatize_for_bm25(data)`，调用方无法注入自己的分词结果——除非改 mem0 源码或子类化 `PGVector`。**这属于 ADR-0001 已承认的那类「绑定引擎内部结构」的耦合**，必须同样遵守 fail-visible 纪律。
  2. **PGroonga**：真正的 PG 内建中文全文检索。若 stars/活跃度/PG18 兼容性核实通过，这是最干净的答案——**一个 PG 库同时提供向量（pgvector）与中文全文（PGroonga）**，Milvus 依赖可真正去掉。**核实项最多，建议优先核。**
  3. **zhparser / pg_jieba**：PG 扩展路线，但**维护状态是决定性因素**——此类扩展常多年未更新且与 PG 大版本不兼容。
- **Meilisearch / OpenSearch / Elasticsearch 的共同问题是「第三套数据栈」**。Thinkback 已有 PG（业务 + 索引 + 任务表）+ Milvus（向量）。再加一套搜索引擎意味着双写、一致性、备份、擦除扫描（ADR-0020 要求「各存储位置扫描结果」）全部要重做一遍。**这是「自己造轮子」的另一种形式——把擦除面从 2 个扩到 3 个。**
- **Elasticsearch 的许可需特别核实**：先验是 Elastic 双许可（SSPL + Elastic License），**按任务口径不算 OSI 开源**。

---

## 9. 「不满足完全开源 + 高 star + 活跃」的候选与被排除项

### 9.1 已被一手证据排除（可直接下结论）

| 项目 | 排除理由 | 证据 |
| --- | --- | --- |
| **supermemory** | **引擎闭源**。仓库里没有任何一行记忆引擎/存储层源码；自托管交付物是 270–311 MB 预编译二进制，官方文档写明构建自「separate, **non-public codebase**」。开源的只有 SDK / 集成 / MCP server / 文档 | `supermemory-architecture-audit.md` §1.4、§反差 1 |
| **claude-mem** | **open-core**：`docs/ip-boundary.md:22-42` 把 **DLP/policy engine、Enterprise RBAC、SSO/SAML/SCIM、Enterprise audit log UI、Admin dashboard、Team/org memory sync** 列为 "Reserved commercial/private areas"，不在 Apache-2.0 实现内。**这恰好是 Thinkback 的全部核心能力项。** | `claude-mem-architecture-audit.md` §0 |
| **OpenViking** | **AGPL-3.0 + per-directory 例外**（`sdk/`、`crates/ov_cli/`、`crates/ragfs/`、`agent-plugins/`、`examples/` = Apache-2.0；另两处 MIT）。copyleft 义务 + 混协议，**不适合内嵌**。唯一干净集成点是 Apache-2.0 的 `openviking-sdk`（纯 HTTP 客户端，零 copyleft） | `openviking-architecture-audit.md` §3.1–3.3 |
| **canine**（机器遗忘云服务） | 源码不公开的托管服务 | 任务候选清单自述 |
| **weave / wandb** | 托管服务端商业化，客户端开源 | 先验·未核 |
| **memU** | Apache-2.0 本身干净，但**定位不匹配**：它是「agent 记忆接入套件」，7 个 coding agent 适配器占 16,264 行，**治理层结构性空白**（无幂等锚点、无策略版本、无类型注册表、无审计账本、无保留期）。审计结论：**互补而非竞争**——若要用，形态是「Thinkback 作为 memU 的后端引擎」 | `memu-architecture-audit.md` §8.2、§8.4 |
| **MemOS** | Apache-2.0 干净、活跃（2026-12-14 pushed），但**引擎比 mem0 弱**（自报 LoCoMo 88.83 vs mem0 92.5），且 `tree.py:410` 把删除失败吞成 warning，**直接击穿四档擦除承诺**。审计结论：**借鉴设计、不 Fork** | `memos-fork-audit.md` §0、§8 |
| **Hindsight** | MIT、活跃，但**默认把记忆原文写进 `llm_requests`**，且**单条删除路径不清理它**（`memory_engine.py:12356-12519` 全文无 `llm_requests` 引用）。可作引擎（ADR-0017 已定部署基线），**但不是本次要引入的组件** | `hindsight-engine-audit.md` §4.3(c) |
| **Zep / Graphiti** | OSS 侧**无鉴权、无授权、无审计**（参考服务器 README 明说，PR 不在 scope）。`getzep/zep` 现为 examples 仓库，CE 已弃用 | `2026-11-01-memory-oss-landscape.md` §2.7 |

### 9.2 因**许可类型**被排除（先验·未核，需二次确认）

| 项目 | 理由 |
| --- | --- |
| **HashiCorp Vault** | 先验：BUSL-1.1，**非 OSI 认可** → 按口径不算完全开源 |
| **Elasticsearch** | **三重许可** AGPL-3.0-only / SSPL v1 / Elastic License 2.0；`x-pack` 仅 ELv2 —— 非 OSI |
| **auditd** | 先验：GPL-2.0 —— 是 OSI 认可但 copyleft，且**能力不匹配**（系统调用级审计捕获不到业务语义） |

### 9.3 因**范畴错误**被排除

| 项目 | 理由 |
| --- | --- |
| **deslib** | 动态集成选择库，与机器遗忘无关 |
| **scrubadub** | PII 清洗，与擦除无关（但与 ADR-0002 写入前分类闸相关，可另行评估）；⚠️ 已核：436★ / 停更 2023-09-01 / 仓库名是 `LeapBeyond/scrubadub`（原引 `decalage2/scrubadub` 已 404） |
| **langchain 的 policy 模块** | 不存在这样的模块 |
| **durable_rules** | 持久化规则执行（工作流编排），不是策略判定器 |

### 9.4 未核实清单（含精确核实命令）

以下项目的 **stars / 最近 push / LICENSE 本次全部无法核实**。逐条给出命令：

```bash
# 通用：stars / pushed_at / archived / 默认分支
gh api repos/OWNER/REPO --jq '"stars=\(.stargazers_count) pushed=\(.pushed_at[0:10]) archived=\(.archived) branch=\(.default_branch) license=\(.license.spdx_id)"'

# LICENSE 文件本体（API 字段会误报，必须读文件）
gh api repos/OWNER/REPO/contents/LICENSE --jq .content | base64 -d | head -20
gh api repos/OWNER/REPO/license --jq '.path'      # 确认有多个 LICENSE 时逐个读

# 最近提交时间
gh api repos/OWNER/REPO/commits?per_page=1 --jq '.[0].commit.author.date'

# per-directory 例外 / CLA
gh api repos/OWNER/REPO/git/trees/HEAD?recursive=1 --jq '.tree[].path' | grep -iE 'LICENSE|COPYING|CLA|enterprise|ee/|commercial'

# 分类 1
gh api repos/open-policy-agent/opa        # 或 cerbos/cerbos, casbin/pycasbin, fastapi/fastapi-users
gh api repos/keycloak/keycloak
gh api repos/zitadel/zitadel
gh api repos/ory/hydra
gh api repos/lepture/authlib
gh api repos/jpadilla/pyjwt
gh api repos/mpdavis/python-jose

# 分类 2
gh api repos/boidoliu/jsonlogic
gh api repos/jdornelas/durable_rules

# 分类 3
gh api repos/open-telemetry/opentelemetry-python     # 或 opentelemetry-spec
gh api repos/codenotary/immudb      # 重点看 archived 与 pushed_at
gh api repos/hashicorp/vault        # 重点看 LICENSE 是否为 BUSL
gh api repos/evidence-dev/evidence   # 重点看 LICENSE 与商业版边界
gh api repos/meltano/meltano

# 分类 5
gh api repos/promptfoo/promptfoo
gh api repos/UKGovernmentBEIS/inspect_ai
gh api repos/confident-ai/deepeval
gh api repos/explodinggradients/ragas
gh api repos/mlflow/mlflow
gh api repos/traceloop/traceloop-python
gh api repos/openai/evals
gh api repos/AgentOps-AI/agent-evals   # 需先定位具体仓库

# 分类 6
gh api repos/supabase/vecs
gh api repos/langchain-ai/langchain
gh api repos/run-llama/llama_index
gh api repos/qdrant/qdrant-client
gh api repos/pgvector/pgvector
gh api repos/chroma-core/chroma
gh api repos/milvus-io/milvus

# 分类 7（**优先级最高**）
gh api repos/PGroonga/pgroonga        # stars / pushed_at / LICENSE / archived
gh api repos/amutu/zhparser
gh api repos/lciftery/pg_jieba
gh api repos/fxsjy/jieba
gh api repos/hankcs/HanLP
gh api repos/THU-KEG/THUOCL
gh api repos/stanfordnlp/stanza
gh api repos/meilisearch/meilisearch
gh api repos/opensearch-project/OpenSearch
gh api repos/elastic/elasticsearch
```

**PGroonga 的额外核实项**（本次特别要求）：

```bash
gh api repos/PGroonga/pgroonga/releases --jq '.[0:6][] | "\(.tag_name)\t\(.published_at[0:10])"'
# PG 18 支持：看 releases body 与 docs 里声明的 supported PG versions
gh api repos/PGroonga/pgroonga/contents/doc --jq '.[].name'
# 编译安装成本：看 INSTALL / 需要的系统依赖（libgroonga、gcc、postgresql-server-dev-NN）
gh api repos/PGroonga/pgroonga/contents/INSTALL.md --jq .content | base64 -d | head -60
# 与 Thinkback 现有 PG 大版本对齐：先确认本机 PG 版本
```

---

## 10. 最终建议：Thinkback 该组合哪些开源件

### 10.1 建议组合表（按 价值 / 集成成本 / 依赖风险 排序）

| # | 组件 | 类别 | 价值 | 集成成本 | 依赖风险 | 建议 |
| --- | --- | --- | --- | --- | --- | --- |
| **1** | **修正 ADR-0019 的事实错误**（不引入任何依赖） | 6 | **高**——它当前误导了分档表、部署期「无 BM25 分路」告警、以及「pgvector 召回退化」的部署决策 | **极低**——改 ADR 文本 + 改 `infra/readiness.py` 的告警条件 | **零** | **立即做** |
| **2** | **OPA**（open-policy-agent/opa） | 1 + 2 + 3 | **高**——唯一同时提供「返回可召回集合的判定」+「判定证据链（decision log）」的组件；Rego 还能承载「类型 → 保留期/擦除/分类/冲突」的可执行绑定 | **中**——Go 二进制 sidecar + HTTP；需处理 Rego 编译失败这一新失败模式 | **中**——新增一个进程；但无外部数据库依赖 | **建议引入，先做 GateMem A 项**。落地前须完成 §9.4 的 stars/push/LICENSE 核实 |
| **3** | **promptfoo + 机器级 `eval-gate`** | 5 | **中高**——语义质量线的标准解；跨项目共享闸门已就位，Thinkback 只需写两个配置文件 | **低**——闸门逻辑零重写 | **低**——机器已装 | **建议采用**（先核实 §9.4） |
| **4** | **memorybench 的评测方法论**（借鉴，不依赖） | 5 | **中高**——protocol pin（sha256 锁版本）+ 调参题显式披露 + 偏离机器可读；直接对应 ADR-0019 要求的跨后端一致性评测 | **极低**——不引入依赖，只抄做法 | **零** | **建议借鉴**。已审计（`supermemory-architecture-audit.md`），**非已有的依赖**；MIT，343 stars，2026-12-16 活跃 |
| **5** | **OpenTelemetry**（仅作为结构化审计事件的传输层） | 3 | **中**——把擦除/抑制/写入事件汇入企业既有可观测栈 | **低**——已有 loguru 结构化日志 | **低** | **可选**。**明确不要**当「可证明擦除」的实现 |
| **6** | **PGroonga**（若核实通过） | 7 | **中高（条件性）**——是「PG 内建中文全文检索」的答案，若质量达标则可真正去掉 Milvus 依赖 | **中**——编译安装扩展 + 改 mem0 硬编码的 `'simple'` 配置 | **中–高**——PG 扩展与 PG 大版本耦合；上游维护活跃度未核 | **先核实再决定**。核实清单见 §9.4，**优先核** |
| **7** | ~~**scrubadub**~~ | 4 → 2 | **中**——PII 检测器，可补强 ADR-0002 写入前分类闸 | **低** | **低** | **不推荐**（已核：436★ < 1000★ 口径，且停更 3 年 3 个月）。先在 ADR-0002 里确认「RESTRICTED 不落 L1 原文」缺的是检测器还是规则 |
| **8** | ~~**immudb**~~ | 3 | — | **中** | **高——BUSL-1.1，非 OSI 开源** | **已否决**（许可证，不是活跃度）；改走「自建哈希链 + PG」 |
| **9** | **fastapi-users** | 1 | **低–中**——认证层补充；Thinkback 的 `TRUSTED_USER_HEADER` 已覆盖最小身份绑定 | **低** | **低** | **暂不引入**。等真正要做 OIDC/多租户时再评估 |
| **10** | **casbin / cerbos** | 1 | **中**（若不选 OPA） | 中 | 中 | **与 OPA 二选一**，不并列 |

### 10.2 明确**不要**引入（附理由）

| 不引入 | 理由 |
| --- | --- |
| **任何机器遗忘库**（TOFU / py-unlearn / MS unlearning） | 作用对象是模型参数，与「记忆条目」粒度不匹配；Thinkback 的「事实可重建 / 原始事件权威」二分使擦除是删除 + 复核问题。**既无可用件，也不该自研** |
| **supermemory / claude-mem / OpenViking 核心** | 引擎闭源 / open-core / AGPL 混协议——三个都恰好卡在 Thinkback 需要的治理能力上 |
| **Meilisearch / OpenSearch / Elasticsearch** | 第三套数据栈 = 擦除面从 2 个扩到 3 个（ADR-0020 要求逐位置扫描）。且 ES 许可非 OSI |
| **vecs / llama-index 抽象** | 与 mem0 已有的 25 后端工厂重叠；会与 ADR-0016 的引擎能力声明打架 |
| **durable_rules / langchain policy** | 范畴错误 |
| **Keycloak / Zitadel / ory** | 对「网络即信任边界」的当前形态过度设计 |
| **evidence.dev 作为擦除证据链** | 它的「证据」是测试证据，不是删除证据；且 open-core |

### 10.3 三条必须写进 ADR 的「不做什么」

1. **不追求「记忆条目级机器遗忘」**——把 ADR-0001 的四档做实（每档可复核、可对外声明），比引入任何遗忘库都更有价值，且是别人没做的地方。
2. **不把策略绑定外迁到独立策略引擎**——除非 GateMem A 的准入判定确实需要 OPA；那时 OPA 是**判定器**，不是**绑定存储**。`MemoryTypeSpec` 仍是绑定的事实来源。
3. **不为「省一个容器」切 pgvector**——先补跨后端召回一致性评测（用 memorybench 的方法论），再让数据决定。

---

## 11. 矛盾与冲突（未静默消解）

| # | 矛盾 | 处理 |
| --- | --- | --- |
| **1** | **ADR-0019 说 pgvector 无 BM25；实测 mem0 2.2.1 的 `pgvector.py` 有 `keyword_search()`** | 判定：ADR-0019 **结论错误**，其 grep 方法有盲区（搜字面量 `bm25|sparse` 漏掉用 FTS / `match` 实现的）。**必须修正 ADR-0019**，并连带修正「选 pgvector 时启动期标注无 BM25 分路」这条硬要求。 |
| **2** | **ADR-0004 说中文 BM25 是硬需求；ADR-0019 说 pgvector 无 BM25** | 两条都部分成立但不矛盾：pgvector **有**词法通道，但 `'simple'` 不切中文。**ADR-0004 的结论（必须中文分词）不变**。 |
| **3** | **ADR-0019 说「抽象应落在向量存储层，不在引擎层」；任务问「用哪个现成的抽象层」** | 判定：不引入第三方抽象，用 mem0 自带的 `VectorStoreFactory`（25 后端，已在用）。Thinkback 只在 `infra/` 做 `VectorStoreAdmin` 端口。 |
| **4** | **本仓库既有审计说 mem0 BM25「只在三个后端」**（`2026-11-01-memory-oss-landscape.md` §1.4 与 ADR-0019 同源） | 同 #1，该文档的对应表述也需修正。**注意**：该 landscape 文档自己也标注「实测」，但这次的实测推翻了它——说明**当时的 grep 结论被写成了实测事实**，这是个应当纠正的证据纪律问题。 |
| **5** | **任务前提「Keycloak 是 LGPL」** | 先验·未核：Keycloak 实为 **Apache-2.0**。前提本身有误，且无论如何都因「重」被排除，结论不变。 |
| **6** | **任务前提「OPA Python 实现是否活跃」** | 需区分两件事：OPA **本体是 Go**；Python 侧有 `opa-python-client`（HTTP 客户端）。**若引入，走 sidecar + HTTP，不存在「OPA 的 Python 实现」这条路线**。 |
| **7** | **本报告 §0 摘要 #3 与 §10.1 #2 把 OPA 列为「唯一值得引入的组件」；ADR-0022 却否决了 OPA**（同一 commit 落地，两份文档互不引用） | 判定：**ADR-0022 优先**——准入判定是**领域逻辑**（谁能看到谁的记忆随时间变化），不是通用策略；OPA 无官方 Python SDK；且 OPA 的 `decision_logs` 缓冲区满时**丢最旧事件**（非持久），拿它当 ADR-0020 的证据链与「可独立复核」相悖。本报告 §0 与 §10.1 的结论**已被 ADR-0022 推翻**，保留原文作为决策轨迹。 |
| **8** | **本报告把 immudb 列为「条件性推荐」，§10.1 #8 的唯一判据问「是否 archived」** | 已核：**决定性的是许可证不是活跃度**——`LICENSE` 是 **BUSL-1.1**（非 OSI 开源），且它并未归档（9065★ / 2026-12-15）。已按许可证排除。 |

---

## 12. 未核事项（汇总）

1. **§9.4 列出的全部 stars / 最近 push / LICENSE**，本次无一核实（工具限制）。这是本文最大的局限。
2. **17 个未逐个打开的 mem0 向量库后端**是否 override 了 `keyword_search`（基类默认返回 `None`，但未逐个确认）。
3. **PGroonga 的 PG 18 兼容性、编译安装成本、中文分词质量**——全部未核。这是「能否去掉 Milvus」的关键未知量。
4. **zhparser / pg_jieba 的维护状态与 PG 大版本兼容性**——未核。
5. **OPA 的 decision log 能否直接承载 Thinkback 的「操作人」字段**——OPA 决策日志记录的是策略输入/输出，调用方身份通常作为 input 的一部分；具体建模未核。
6. **OPA 在高并发下的延迟与部署形态**（sidecar vs 每 Pod 一份）——未核。
7. **immudb 是否已归档**——未核，且是 §10.1 第 8 项的决定性未知量。
8. **Elasticsearch / Vault 的当前许可证版本**——先验·未核。

---

## 13. Sources

### Kept（一手，可复现）

| 来源 | 为什么重要 |
| --- | --- |
| `.venv/lib/python3.12/site-packages/mem0/vector_stores/pgvector.py` | **本次最关键的一手证据**：`keyword_search()` 用 PG FTS 实现；`create_col()` 建对应 GIN 索引 |
| `.venv/.../mem0/vector_stores/{milvus,qdrant,weaviate,elasticsearch,opensearch,chroma,langchain,base}.py` | 后端词法通道全景；`base.py` 的默认 `return None` 降级契约 |
| `.venv/.../mem0/memory/main.py`（`_search_vector_store`、`_create_memory`） | `keyword_search` 被无条件调用；`text_lemmatized` 的写入来源与覆写行为 |
| `.venv/.../mem0/utils/{lemmatization,scoring,spacy_models,entity_extraction}.py` | 无 spaCy 时的降级语义；BM25 sigmoid 归一；score 融合公式 |
| `.venv/.../mem0ai-2.2.1.dist-info/licenses/LICENSE` | **LICENSE 文件本体**：标准 Apache-2.0 全文，`Copyright [2023] [Taranjeet Singh]` |
| `.venv/.../mem0ai-2.2.1.dist-info/METADATA` | 版本 2.2.1 确认；`License-Expression: Apache-2.0`；**`elasticsearch`/`opensearch-py`/`fastembed`/`langchain` 在 `extras` 里，基础依赖里没有** |
| `.venv/.../pymilvus/__init__.py` | pymilvus 的 LICENSE 文件头逐字为 Apache-2.0，`Copyright (C) 2019-2021 Zilliz` |
| `pyproject.toml` | **spaCy 与 fastembed 均不在依赖里** → 二者在生产环境缺席 |
| `src/thinkback/domain/memory_types.py` | `MemoryTypeSpec` 15 字段绑定 + 严格校验白名单（ADR-0021 的现状基线） |
| `src/thinkback/infra/milvus_collection.py` | `DEFAULT_ANALYZER_TYPE = "chinese"`；mem0 自建集合中文 BM25 恒为 0 的根因（ADR-0007 存在的理由） |
| `src/thinkback/memory/backends/mem0_library.py` | `provider: "milvus"` 硬编码；`purge_history` 对 mem0 私有表的定向 DELETE 与 fail-visible 纪律 |
| `docs/adr/0001 / 0002 / 0004 / 0009 / 0010 / 0012 / 0015 / 0016 / 0018 / 0019 / 0020` | 四档擦除、服务端分类权、中文 BM25、策略版本、保留期三段、抽取指令版本化、诚实失败、引擎可插拔、三轴多语言、向量库可插拔、可证明契约 |
| `docs/API.md` | 当前鉴权形态：网络边界 + 可选 `TRUSTED_USER_HEADER` + 可选 `MEMORY_ALLOWED_NAMESPACES` |
| `docs/research/` 8 份审计 | `gh api` 实测的 stars / pushed_at / LICENSE（mem0 70,468、memU 14,674、MemOS 12,635、OpenViking 43,675、supermemory 32,214、claude-mem 122,959、memorybench 342 等，测量日 2026-11-01 / 12-14 / 12-15）；以及**每个对手在物理擦除上的具体失败点** |
| `Makefile` / `tests/eval/baseline.json` / `tests/script/eval/check_baseline.py` | 现有评测与门禁资产；`baseline.json` 的 `required_cases` 钉死机制 |
| `~/.agents/skills/ai-testing-system/SKILL.md` | 机器级 `eval-gate`（promptfoo 底座）与「不在各项目重写闸门」的规则 |

### Rejected / Deprioritized

| 来源 | 原因 |
| --- | --- |
| 各项目的 GitHub API / LICENSE 原文 | **本次无法访问**（无 web/Bash 工具，Read 不支持 URL）——已在 §9.4 给出全部核实命令 |
| `docs/research/openviking-architecture-audit.md` 的 benchmark 章节 | 与组件选型无关；其中的 benchmark 争议另文处理 |
| `docs/research/hindsight-engine-audit.md` 的 p95 延迟部分 | 该文档自述「未核」，且与组件选型无关 |
| 模型先验（Keycloak 许可、OPA 许可、immudb 状态等） | 未核实，一律标 `先验·未核`，不作结论依据 |

---

## 14. Next steps（最有用的后续调研，按优先级）

1. **【最高优先】跑 §9.4 的 `gh api` 批量核实**，补齐全部 stars / pushed_at / LICENSE / archived / per-directory 例外；重点：**PGroonga、immudb、OPA、promptfoo、Elasticsearch/Vault 许可**。
2. **【最高优先】核实 PGroonga 的 PG 18 支持与编译成本**，并在本机 PG 上做一个**中文 BM25 质量对比**（同一份 40 条垂类语料，Milvus `chinese` analyzer vs PGroonga，测词命中率）。这是「能否去掉 Milvus」的唯一决定性实验。注意复现 ADR-0004 记录的方法论：词命中 + 语义门放行条件。
3. **【高】核实 Thinkback 现有 PG 大版本**，并据此评估 zhparser / pg_jieba 的兼容性——如果 PGroonga 的编译成本过高，这两条是退路。
4. **【高】修 ADR-0019**：更正 BM25 后端矩阵（6 个而非 3 个）、更正 pgvector 分档、复核「选 pgvector 时标注无 BM25 分路」这条硬要求是否还有必要，并**同步修正 `docs/research/2026-11-01-memory-oss-landscape.md` §1.4 的对应表述**（它把一个 grep 结论写成了实测事实）。同时在 ADR 里记下**证据方法论的修正**：grep 字面量会漏掉用别的 API 实现的等价能力。
5. **【中】做 OPA 的最小可行性验证**：用 Rego 写一个「调用方身份 → 可召回的 namespace/type 集合」的策略，配一个 `decision log` 输出口，验证两件事：(a) 集合语义能否自然表达；(b) decision log 的字段能否承载 Thinkback 需要的「操作人 / 策略版本 / 判定结果」，并与 `event_id` 关联。
6. **【中】核实 `scrubadub` 是否值得接进 ADR-0002 的写入前分类闸**——先确认当前缺的是「检测器」还是「规则」，避免为不缺的东西加依赖。
7. **【中】检查 Thinkback 的 PII 分类闸现状**：`domain/classification.py` 的检测能力与 `scrubadub`/正则方案的差距，决定第 6 项是否成立。
8. **【中】核实 spaCy / fastembed 的取舍**：当前两者都未装，导致 mem0 的 **entity boost 分路整条失效**、`lemmatize_for_bm25` 不做词形归一。需判定这是「有意的降级」还是「漏装」——若要装，注意 `mem0ai[nlp]` / `mem0ai[extras]` 会引入模型下载与镜像体积，须纳入镜像与 CI 成本。
9. **【低】补一份「GateMem 确定性断言清单」**：把 `baseline.json` 的 `required_cases` 扩展到覆盖擦除残留扫描、档位正确性、保留期到期、抑制不复活、幂等重放——这是 ADR-0020 验证章节的直接落地，且**不需要任何新依赖**。

---

*本文由 researcher 子代理产出。所有标注 [SRC-本地] 的结论来自 2026-12-16 对 Thinkback 仓库与其 venv 内已安装依赖的一手读取；标注 [SRC-审计] 的数字来自本仓库既有审计文档中的 `gh api` 实测（原始测量日 2026-11-01 / 12-14 / 12-15），**未经本次独立复核**；标注 `未核` / `先验·未核` 的项目**不构成任何结论依据**，核实命令见 §9.4。*
