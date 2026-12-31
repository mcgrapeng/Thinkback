# 准入层与受信身份的默认策略：准入开着却没有可信来源，比关着更危险

**Status:** implemented
**验收测试:** `tests/unit/test_admission_default_policy.py`; `tests/unit/test_recall_admission_e2e.py`; `tests/unit/test_trusted_user_binding.py`; `tests/unit/test_access_grant_migration.py`

> **本条已被 [ADR-0037](0037-admission-default-bootstrap-policy.md) 部分修订。**
> 不变的是 §1 的约束（开准入 ⇒ 必须配可信身份源 ⇒ 启动失败）。
> 被修订的是**默认取值与取值来源**：「准入默认关」改为
> **「全新部署默认开、存量升级保持关，由运维显式切换」**，
> 判据用 `alembic_version`（全新库 vs 存量库），不再依赖人工声明部署形态。
> 下面 §1/§2 中「默认关」「判定不了存量 vs 新部署」的表述保留原样以便追溯，
> 但**已不是现行口径** —— 现行口径见 ADR-0037 与 `infra/admission_policy.py`。

本条裁决 spec §15 任务 3 的「两条路择一」：**A（新部署档默认开准入 + 插件形态必须配可信身份源）**
与 **B（仅改文档不翻默认）**。结论是 **A 的收窄版**——采纳 A 的「默认开」与
「插件形态必须配可信身份源」，但**不引入「部署档」这个新概念**（理由见 §3）。

同时补上 spec §15 任务 3 的另两项：旧数据 `access_grant` 迁移路径，以及端到端用例。

## 背景

ADR-0022 落地了准入层（`requester → 可召回集合` 的 fail-closed 判定），
ADR-0030 落地了受信身份绑定（`TRUSTED_REQUESTER_HEADER` / `TRUSTED_GROUPS_HEADER`）。
两者都在，但**默认都关**，且**彼此之间没有任何约束**：

```python
# src/thinkback/infra/config.py
memory_admission_enabled: bool = False
trusted_user_header: str = ""
trusted_requester_header: str = ""
trusted_groups_header: str = ""
```

`Settings` 里没有任何一条校验说「准入开着就必须有可信身份源」。

### 现状的问题不是「准入默认关」

spec §15 任务 3 把它写成「默认开 vs 默认关」的取舍，但**默认关本身不是问题**。
真正的问题是**可以配出一个既没有安全性、又不诚实的状态**：

```
MEMORY_ADMISSION_ENABLED=true      # 准入层装着
TRUSTED_REQUESTER_HEADER=         # 但没有可信身份源
```

这个配置下，**请求者身份完全由调用方自报**。实测（`domain/admission.py` 的
`DefaultAdmissionLayer` 直接调用）：

```python
layer = DefaultAdmissionLayer()
# 攻击者自报 requester_id=victim
layer.admit(
    requester=Requester(requester_id="victim", group_ids=frozenset()),
    candidates=[("m2", {"acl_audience": "user:victim"})],
)
# → admitted_ids = frozenset({'m2'})    ← 读到了别人的 private 记忆
```

原因在 `src/thinkback/api/trusted_user.py:135`：只有 `trusted_requester_header`
非空时才走 `bind_requester` 校验；没配时 `requester` 直接来自请求体
（`payload.get("requester")`），没人校验它。

**这个状态比「准入关着」更糟**，理由有三：

1. **它制造虚假的安全感**。运维看到「准入层已开启」会以为隔离生效了。
   ADR-0022 §背景引的 OWASP LLM08 场景（多租户上下文泄漏）在配置上看起来
   被解决了，实际上请求者身份仍可任意伪造 —— 比「明知没开」更难发现。
2. **它让人以为「开了准入就安全了」**。而真实边界是网络边界（D10）+ 网关
   注入的可信头。**准入层是「授权判定」，不是「认证」**——混淆这两者正是
   ADR-0030 开头警告的那件事。
3. **它让数据处于半迁移状态**。准入层开着 ⇒ 无标签记忆 fail-closed 不可见；
   但身份可伪造 ⇒ 有标签的记忆也可能被越权读。两头都不对。

### 存量数据是真障碍

`DefaultAdmissionLayer._is_visible` 的口径是「没有令牌 ⇒ 挡住（fail-closed）」。
所以开准入层 ⇒ **所有升级前写入的、没带 `access_grant` 的记忆全部不可见**。
这正是 `memory_admission_enabled` 默认关的原因（config.py 的注释已写明：
「存量库直接打开会看起来像『记忆全丢了』」）。

但这个障碍**只对存量数据成立**，对新部署不成立 —— 新部署从第一天起就能带标签。

## 决定

### 1. 准入层与可信身份源绑定：开准入就必须有可信来源

新增配置校验（`Settings` 的 `model_validator`）：

```
MEMORY_ADMISSION_ENABLED=true  ⇒  必须配 TRUSTED_REQUESTER_HEADER + TRUSTED_GROUPS_HEADER
```

**为什么要求的是 requester 头而不是 user 头**：`TRUSTED_USER_HEADER` 绑定的是
记忆**归属者**（`user_id`，ADR-0030 §背景：归属者与请求者不能强行相等，
家庭医生可以请求患者的记忆）。准入判定用的是 **requester** —— 没有可信
requester 源，准入判定就建立在自报身份上，等于没判定。

`TRUSTED_REQUESTER_HEADER` 与 `TRUSTED_GROUPS_HEADER` 必须成对（已有校验，
`config.py:305`）。本条把「成对」升级为「准入开着时必须成对且非空」。

**存量部署不受影响**：`MEMORY_ADMISSION_ENABLED` 默认仍是 `false`，默认关闭
时不要求任何可信头 —— 既有部署升级后行为不变。

### 2. 不引入「部署档」概念 —— 那是 ADR-0031 的分档，本条不重复发明

spec 任务 3 提的「新部署档」被**否决**。理由：

- **ADR-0031 已经定了分档**（内网自托管 / 插件形态），且明确说「真正的
  强制手段（启动时校验部署形态、拒绝无网关注入的插件形态部署）需要
  部署形态的显式声明，**那是另一条 ADR 的事**」。
  本条就是那条 ADR —— 但它**不重复发明分档**，而是把「插件形态必须配」
  从**文档口径**（ADR-0031 §2）落成**机器可校验的约束**（本条 §1）。

  换句话说：ADR-0031 的两档判据（「能不能连上服务的调用方是否都在你
  控制之下」）是**人读的**；本条 §1 的约束是**机器读的**，判据是
  「准入层开没开」—— 那是个**配置事实**，不需要人声明部署形态。

- **「插件形态」没有机器可读的判据**（ADR-0031 §代价 自己写的）。
  要做启动期强校验，就必须有一个机器能读的东西。而「准入层开着」
  就是那个东西：**开准入 = 你在做多主体隔离 = 你需要一个可信身份源**。
  这个映射不需要新配置项。

- **判定不了「存量 vs 新部署」**。服务启动时无法可靠地知道「库里有没有
  未打标的记忆」：这需要扫全表，且并发写入会让答案在扫描后失效。做成
  启动期检查就是一个新的启动阻塞点与新的失败模式。

所以配置形态是**一个开关 + 一条约束**，不是两套档位：

```bash
# 存量部署（默认，不变）—— ADR-0031 的「内网自托管」档
MEMORY_ADMISSION_ENABLED=false

# ADR-0031 的「插件形态」档：准入开着 ⇒ 必须配可信身份源
MEMORY_ADMISSION_ENABLED=true
TRUSTED_USER_HEADER=X-User-Id              # 归属者绑定（可选但建议）
TRUSTED_REQUESTER_HEADER=X-Requester-Id     # 准入判定的前提
TRUSTED_GROUPS_HEADER=X-Group-Ids           # 与上一条成对
```

**与 ADR-0031 的关系**：ADR-0031 说「插件形态**必须**配」但那是**文档
要求**（不配不会失败，只是有安全缺口）；本条把它变成**配置约束**（不配
就启动失败）。这不是推翻 ADR-0031 —— 是把它 §代价 里点名的「真正的强制
手段」落地。

**为什么这条约束值得落**：ADR-0031 §代价的第一条是「要读部署文档的人才
知道要配」。本条把那个「要读文档」变成「不配就起不来」—— **安全缺口的
默认提示从文档变成启动失败**。而这**不违反** ADR-0031 §1 的「不改默认
值会让现有内网部署升级后立刻全 403」：准入默认仍是关，内网部署升级后
行为不变。

### 3. 旧数据 `access_grant` 迁移路径

开准入层前必须先把存量记忆打上标签，否则它们全部不可见（fail-closed）。
迁移路径**按数据所在的存储位置分三条**，因为「一条记忆」在 Thinkback 里有
三份，各有自己的标签载体：

| 位置 | 标签载体 | 迁移方式 |
| --- | --- | --- |
| 本地索引（L3 `MemoryRecord`） | `metadata` JSON 里的 `acl_audience` 键 | `alembic` 迁移 `20261228_0033` 回填 |
| L1 轮次（`ins_summary_round_journal`） | `request_metadata` JSON 里的 `acl_audience` 键 | 同上 |
| L2 摘要（`ins_current_summary`） | `acl_audience` 列（ADR-0017 迁移已加） | 同上 |
| 引擎侧（L3 向量库 / Milvus / Hindsight） | 记忆正文的 metadata `acl_audience` | **尚未实现**，见 §3.1 |

**回填的默认受众是 `user:<memory_owner>`（private）** —— 这是 fail-closed
方向的选择：一条无标签的记忆，先只给它属主看。理由与 ADR-0017 迁移里
「已有行取空串」的判断一致（宁可在刷新前少给，也不能先把内容给出去），
差别是那里取空串（谁都看不到），这里取属主（属主能看到）——
因为属主可见是**不损失任何东西**的最保守选择，而「谁都看不到」会让
属主自己的记忆也消失，那不是保守、那是数据丢失。

**已带标签的行不动** —— 升级前就有 `access_grant` 的记忆（ADR-0022 落地
后写入的），它们的标签是**调用方的真实意图**，回填成 private 会把它们从
public 降级 —— 那是权限收紧，不是迁移。

**数据库侧的三张表已实现**（`alembic/versions/20261228_0033_backfill_access_grant.py`，
SQL 在真实 PostgreSQL 上验过：无标签行被补、已带标签行不动、`metadata` 为
NULL 的行被正确处理、重跑幂等）。

**回填范围 = 全部存量数据，不限 `memory_status`**。已删除 / 已被取代的行
不在召回路径上（`recall` 只返回 ACTIVE 索引行），补标签对它们的可见性
没有收益 —— 但那不是不补的理由：它们的原文仍占着引擎侧，且标签补齐后
元数据是自洽的。更要紧的是**口径必须与迁移一致** —— 运行时脚本
（`scripts/backfill_access_grant.py`）列待补行时用的
`list_memories_for_backfill()` 若只列 ACTIVE，就会出现「迁移已经补过了、
脚本还说有 N 条待补」这种对不上的状态，运维没法判断到底补没补完。

#### 3.1 引擎侧回填：**端口缺一个能力**，尚未实现

引擎侧那部分**做不了**，原因在端口层面而不是实现层面：

`MemoryEngine` 端口（ADR-0016）的方法里，`update(memory_id, data, scope)`
改的是**正文**，不是 metadata：

- mem0 适配器 → `backend.update(memory_id, data)` → Milvus 的 text 字段；
- Hindsight 适配器 → `PATCH /memories/{id}` 的 `{"text": ...}`。

上游两个引擎的 HTTP/SDK 面都**没有「只改 metadata」**的入口
（Hindsight 的 PATCH 接受 `text` / `state` / `reason`，不接受 metadata）。
所以「给引擎侧记录补一个 metadata 键」这件事，用现有端口**做不到**。

**为什么不用别的方式凑**：

- 直连 Milvus 改 metadata ⇒ 绑死 mem0 形状，换引擎时静默失效
  （ADR-0016 立这条端口就是为了避免这个）。
- 删了重写 ⇒ 丢掉原记录 ID（回执与擦除对账靠 ID），且 Hindsight 的
  重写会重算 embedding 并删除派生 observation —— 副作用远超「补个标签」。

**要真正完成，需要给端口加一个能力**（§未决）：

- 端口加 `update_metadata(memory_id, metadata, scope)`，或
- 加一个可选能力位 `METADATA_UPDATE`，各引擎适配器各自声明支持与否，
  不支持的引擎在迁移脚本里**明确跳过并报出来**。

在那之前，`scripts/backfill_access_grant.py` 的行为是：**统计清楚有多少条
需要补、报出来，然后明确拒绝执行**（退出码 2），而不是假装成功。

### 4. 端到端用例

见 §验收测试。

## 代价

- **存量部署升级后必须显式决定**：要么继续 `MEMORY_ADMISSION_ENABLED=false`，
  要么先跑迁移再打开。**没有第三条路** —— 约束会让「开了但没可信源」这个
  配置在启动期就失败（这是有意的：fail-visible 优于静默不安全）。
- **迁移脚本要覆盖三处存储**，其中引擎侧那部分依赖引擎能力
  （`SOURCE_REF_LOOKUP` / `update`），mem0 与 Hindsight 的实现不同。
  Hindsight 的 `update` 会重算 embedding 并删除派生 observation —— 回填
  标签会顺带触发这些副作用，需要评估。
- **本条不改变「服务不认证调用方」这条边界**。网关认证、剥离客户端同名头、
  注入受信值，是**部署方的责任**（ADR-0030 §代价）。Thinkback 只做
  「自报值与受信值一致」的校验，不声称自己完成了外部认证。
- **`TRUSTED_USER_HEADER` 仍是可选的**：它绑的是归属者，与准入判定无关。
  准入开着但归属者不绑定时，调用方仍可写任意 `user_id` 的记忆 ——
  这是 D10 内网信任模型的既有口径，本条不改。

## 验收测试

- 准入开着但没有可信 requester/groups 头 ⇒ **启动失败**（不是运行期降级）。
  → `tests/unit/test_admission_default_policy.py`
- 可信头只配一半 ⇒ 启动失败（既有行为，不退化）。
- 存量默认（准入关）⇒ 行为不变：无 `requester` 的召回照常返回记忆，
  不会被拒。→ `tests/unit/test_admission_default_policy.py`
- 准入开着且可信源齐备时：无 `requester` 的召回返回
  `refuse + degraded` 且**不触达引擎**（既有 `test_no_requester_is_fail_closed_not_admission_off` 覆盖）。
- 错身份拒绝、跨组过滤、`answer_redacted` 可见但受限、`filtered_out` 只计数
  —— 既有 `test_recall_admission_e2e.py` 覆盖，不新增重复用例。
- 回填路径：只补没有标签的、补成属主可见、已带标签的不动、幂等。
  → `tests/unit/test_access_grant_migration.py`（迁移的形状与意图）
  + `tests/unit/test_repository_contract.py`（仓储方法，两个实现同一口径）。
- **引擎侧回填**：`scripts/backfill_access_grant.py` 明确拒绝执行并报出
  需要补的条数 —— 这是「扫不了就说扫不了」在迁移路径上的同一纪律。
  **且「全部查失败」不能报成「不用补」**：引擎不可达时每条
  `point_lookup` 都抛异常，待补计数停在 0 —— 那不是「已带标签」，
  是「一条都没查成」。出口码必须是 2（无法核验），不是 0。
  → `tests/unit/test_access_grant_migration.py`

## 与其它 ADR 的关系

- **ADR-0022**（准入层是领域逻辑）：不变。本条只定**默认策略**。
- **ADR-0030**（可信请求者与组绑定）：不变，且是本条 §1 的前置 ——
  没有 ADR-0030 的绑定机制，§1 的约束无法执行。
- **ADR-0010 / ADR-0017** 的「已有行取保守值」口径：本条的回填默认值
  （`user:<owner>`）与之同向，但更宽松一档（属主可见）。
- **ADR-0016**（引擎中立端口）：不变。本条 §3.1 记录的是**该端口的一处
  缺口**（缺 metadata 写能力），补它是后续工作，不是本条推翻它。

## 未决

- **引擎侧回填需要端口加能力**（§3.1）：`update_metadata()` 方法，或
  `METADATA_UPDATE` 能力位 + 各适配器各自实现。在那之前开准入层必须
  先确认引擎侧存量数据已带标签。
- **回填脚本的幂等与断点续跑**：标签回填是数据迁移，长表时需要分批与
  进度记录。本条只定「回填到哪个受众、怎么回填」，具体脚本形态在实现时定。
- **L2 摘要的回填口径**：摘要是聚合产物，多轮受众取交集（ADR-0022 §4）。
  存量摘要没有各轮受众，回填时只能取 `user:<owner>`，而**它聚合的各轮可能
  本来可见性不同** —— 回填后摘要对属主可见，但摘要内容可能包含别组的
  轮次。这是聚合产物的固有损失，需要在迁移说明里写清楚。
