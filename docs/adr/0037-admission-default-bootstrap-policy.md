# 准入默认策略：新部署默认开、存量保持关（修订 ADR-0033 §1/§2）

**Status:** implemented
**验收测试:** `tests/unit/test_admission_policy_bootstrap.py`; `tests/unit/test_admission_default_policy.py`; `tests/unit/test_api_dependency_wiring.py`; `scripts/verify_b2_admission_policy_pg.py`

本条**修订** [ADR-0033](0033-admission-default-policy.md) 的「默认策略」部分
（§1 的约束本身不变、仍然有效），只改**默认取值**与**取值来源**。

## 背景

ADR-0033 定了两件事：

1. **开准入 ⇒ 必须配可信身份源**（`TRUSTED_REQUESTER_HEADER` +
   `TRUSTED_GROUPS_HEADER`），缺则**启动失败**。这一条**本条不改**。
2. **准入默认关**，理由是「存量库没有受众标签，打开会看起来像『记忆全丢了』」。

第 2 条的理由只对**存量库**成立。ADR-0033 §2 当时写下了一句现在读起来很刺眼的话：

> **「判定不了『存量 vs 新部署』。」**
> 「服务启动时无法可靠地知道『库里有没有未打标的记忆』」

这个判断**当时是对的，现在不对了** —— 因为它把问题问错了。它问的是「能不能扫全表知道
有没有未打标的记忆」（需要扫全表，且并发写入会让答案在扫描后失效），但真正要回答的是
另一个问题：

> **这个库是新建的，还是升级来的？**

这个问题**不需要扫任何业务表**，答案在数据库自己的元数据里：`alembic_version` 表。
全新库第一次迁移时它不存在或为空；存量库升级时它有旧 revision。这是**机器可读**的
事实，不需要人声明部署形态，也不需要新增「部署档」概念（ADR-0033 §2 明确拒绝那个概念）。

### 为什么默认必须改

规格 §3（Q6/Q19）要求：「默认即开检索前准入与无身份拒绝」——即定位里说的「治理优先」
必须在**默认部署**下成立，否则「治理优先」只是一句口号。

而 ADR-0033 的「默认关」造成了一个真实矛盾：

- 「定位说治理优先」与「装完即用拿到的是没有准入的服务」并存；
- 运维看到 `MEMORY_ADMISSION_ENABLED=false`（默认）不会意识到这是**有意的默认关闭**
  还是**忘了配** —— 两种情况的运维动作完全相反。

## 决定

### 1. 默认值来源：环境变量 > 数据库持久策略 > 回落默认

`memory_admission_enabled` 的类型从 `bool` 改成 `bool | None`，默认 `None`：

| 优先级 | 来源 | 语义 |
| --- | --- | --- |
| 1 | 环境变量 / 显式构造参数（`true` / `false`） | **永远最高优先**。运维在 k8s ConfigMap 里写的值不会被库里的旧行盖掉 |
| 2 | 数据库持久策略行（`ins_runtime_policy`，`policy_key='admission'`） | 没显式设置时的实际开关 |
| 3 | 库里读不到行（表还没建、迁移还没跑） | **回落 `True`**（fail-safe 方向） |

第 3 级的回落方向是**开**：库里还没有策略行 ⇒ 迁移可能还没跑 ⇒ 此时按「开」处理，
缺可信头就启动失败 —— 这是**要求人做决定**；按「关」处理则是**默默把隔离关掉**。
前者安全，后者不安全。

### 2. 新库 / 存量库的判据：`alembic_version`

**在跑 Alembic 之前**读一次 `alembic_version` 表：

- 表不存在或为空 ⇒ **全新库** ⇒ 迁移后写入 `enabled=True, source='bootstrap'`；
- 表存在且非空 ⇒ **存量库** ⇒ 迁移后写入 `enabled=False, source='upgrade'`。

判据落在**唯一迁移入口** `infra/database/migration.py::run_migrations_with_advisory_lock()`
里 —— `lifespan` 与 `k8s/job-migrate.yaml` 都走这一条路径，所以两个部署形态都正确。

**为什么不能只靠环境变量默认值**：`True` 会让存量库升级后（环境变量里没写
`MEMORY_ADMISSION_ENABLED`）撞上「开准入必须有可信头」直接起不来，违背「存量行为不变」；
`False` 又会让新库默认无准入。**两个方向都不可接受，所以必须有一层持久状态。**

**为什么不在迁移脚本里判**：Alembic 是**逐个迁移推进 `alembic_version`** 的 ——
等本条迁移执行时，`alembic_version` 早已被前面的迁移写成旧 head 了，
「全新库跑全部迁移」与「存量库只差最后一步」在那一刻看起来一模一样。
判据必须在**跑 Alembic 之前**取。

### 3. 只改 `source == 'bootstrap'` 的行

存量修正**只改迁移刚写的那一行**（`source='bootstrap'`）。运维用 CLI 打开后
（`source='cli'`），后续重启、迁移 Job 重跑**绝不能**把它关回去。

### 4. 可信头约束跟随有效值

ADR-0033 §1 的约束对**两个来源一视同仁**：

- 显式 `MEMORY_ADMISSION_ENABLED=true` ⇒ `Settings` 构造期失败（既有行为，不退化）；
- 持久策略为 `True` ⇒ **服务装配期**失败（`dependencies.get_memory_service()`）⇒
  `lifespan` 失败 ⇒ **进程起不来**。

两条路径都是「起不来」，不是「降级运行」—— 降级意味着服务看起来健康而隔离没生效。

### 5. 显式切换：`thinkback-admin migrate-admission`

一条命令 + 一份报告，四步：

1. **校验可信身份源已配**（环境变量或 `--trusted-requester-header` / `--trusted-groups-header`）；
   没有 ⇒ 退出码 2（无法核验）。
2. **核对 DB 侧未回填行数**：`list_memories_for_backfill` 只列 `acl_audience` 为空的行
   （不限 `memory_status`，与迁移 `20261228_0033` 口径一致）。**仍有未打标行 ⇒ 与迁移
   结果不一致 ⇒ 拒绝执行**，退出码 1。不代跑回填 —— 半迁移状态下开准入是事故。
3. **报告引擎侧未标注行数**：抽查本地索引的 L3 行，逐条 `point_lookup` 看引擎侧有没有
   `acl_audience`。**全部查询失败 ⇒ 退出码 2**（不是「0 条待补」——「一条都没查成」
   与「都已带标签」结论相反，ADR-0033 纪律）。
4. **`--yes` 才写库**：把策略行改成 `enabled=True, source='cli'`，并写一条治理审计
   （`admin.migrate_admission`）进审计哈希链。不加 `--yes` 只输出报告。

**关于引擎侧无标签的后果**（诚实口径）：引擎侧无标签的行在 pre-top-k 过滤下**不会被引擎
返回** —— 这是 fail-closed，**不会泄露**；代价是这些行暂时召不回来。授权判定的权威在
服务层与 PG（`domain/admission.py` + `service.py` 的逐条判定），引擎侧标签只是
**检索期优化的辅助**，不是权限来源。

## 代价

- **多一张表、多一层解析**：准入开关不再是纯环境变量，运维要理解「三个来源谁优先」。
  换来的是「默认行为符合定位」与「存量不被强翻默认」两者同时成立。
- **新部署必须配可信头才能起来**（默认开 ⇒ 缺头启动失败）。这是刻意的：内网自托管形态
  （ADR-0031 第一档）现在也要显式配两个头名。**这是本条最需要提前告知运维的代价。**
- **CLI 的 DB 一致性核对只覆盖三张本地表**：引擎侧无法核对（端口缺 metadata 写能力，
  ADR-0033 §3.1 未决），所以第 3 步是**报告**而不是**门禁**。
- **`alembic_version` 是判据的前提**：若有人手工 `alembic stamp` 到 head 而跳过迁移，
  判据会误判为存量库（此时准入保持关）。这是保守方向（不会误开隔离），可接受。

## 验收测试

- 显式 `true` / `false` 覆盖库里策略 ⇒ 解析结果取显式值。→ `test_admission_policy_bootstrap.py`
- 未显式设置 ⇒ 读库里的策略行；库里为 `True` 且缺可信头 ⇒ **失败**。→ 同上
- 库里没有行 ⇒ 回落 `True`（缺头则失败）。→ 同上
- 空字符串环境变量（ConfigMap 常见写法）⇒ 视为未设置。→ 同上
- 迁移 `20261231_0037` 建表并写 `bootstrap=True` 行；表已存在时不重复建。→ 同上
- 存量库（`alembic_version` 非空）⇒ 修正为 `enabled=False, source='upgrade'`；
  已被 CLI 改成 `source='cli'` 的行**不被冲掉**。→ 同上
- CLI：缺可信头 ⇒ 退出码 2；DB 侧未回填 ⇒ 退出码 1 且拒绝执行；引擎侧全失败 ⇒ 退出码 2；
  不加 `--yes` 只报告不写库；`--yes` 落库并写审计。→ 同上
- 显式 `true` 且缺可信头 ⇒ `Settings` 构造失败（既有行为不退化）。
  → `test_admission_default_policy.py`
- **真实 PostgreSQL 上的三条路径**（全新库 ⇒ `bootstrap/True`；存量库 ⇒
  `upgrade/False`；CLI 打开后重跑迁移 ⇒ `cli/True` 不被冲掉）
  → `scripts/verify_b2_admission_policy_pg.py`（在临时库上跑，跑完即删）

## 与其它 ADR 的关系

- **ADR-0033**：§1 的约束**不变**（开准入必须有可信身份源）；§2 的「默认关」与
  「判定不了存量 vs 新部署」被本条**修订**（判据改为 `alembic_version`，默认改为「新库开、
  存量关」）。§3.1 的引擎侧回填缺口**仍未决**，本条不碰。
- **ADR-0022 / ADR-0023**（准入层与分级可见）：不变。
- **ADR-0031**（部署分档）：本条**不引入新分档概念**，与 ADR-0033 §2 一致 ——
  判据是机器可读的配置事实，不是人声明的部署形态。
- **ADR-0036**（审计哈希链）：本条的策略切换写进同一条审计账本。
