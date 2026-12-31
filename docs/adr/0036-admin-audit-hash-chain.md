# ADR-0036：治理审计账本加哈希链与库外锚定

**Status:** accepted
**验收测试:** `tests/unit/test_audit_chain.py`; `tests/unit/test_repository_contract.py`

## 背景

Thinkback 卖「可核验」。这件事今天只做了一半：

- **记忆擦除**可核验 —— 逐位置散列 + 离线独立核验器（`thinkback-verify-erase`，
  ADR-0024）。
- **治理记录本身**不可核验 —— 审计表是「应用级追加，无哈希链、无签名」
  （README 自述）。

具体缺口：`ins_admin_audit` 只有 `audit_id / created_at / operator / action /
target / detail` 六列，没有任何完整性凭据。**改库之后可以把审计记录重算成
看起来没被动过的样子**，而核验者没有任何办法发现。

一个能核验擦除、却不能核验「谁在什么时候删了什么」的系统，在治理叙事上
是**自相矛盾**的：擦除证明说的是「这条记忆已经不在了」，但如果审计记录
本身可以被无声改写，那「谁下的删除指令」同样可以无声改写。

本条补的就是这后半截。

## 决定

### 1. 审计条目进哈希链

`ins_admin_audit` 加两列：

| 列 | 含义 |
| --- | --- |
| `prev_hash` | 上一条的 `entry_hash`（首条为空串） |
| `entry_hash` | 本条内容的散列 |

散列覆盖**规范化的条目内容 + `prev_hash`**。规范化用
`json.dumps(sort_keys=True, separators=(",", ":"), ensure_ascii=False)` ——
键序固定、无多余空白、非 ASCII 不转义（转义会让中文明细在不同链上算出
不同散列）。

域分隔符 `thinkback/admin-audit/v1` + `\x1f` 分隔 + 长度前缀，确保审计链的
散列**不可能**与仓库里其它散列（擦除证明的盐化散列）撞上。

实现见 `src/thinkback/domain/audit_chain.py`。

### 2. 链头锚定在库外

链本身防的是「**局部**改」：改一条就得把后面全部重算。攻击者能做这件事。

挡住整链重算的是**锚**：链头用 **HMAC-SHA256** 签名，写进**库外**的 JSONL
文件（`MEMORY_AUDIT_ANCHOR_FILE`）。改库重算链 ⇒ 新的链头 ⇒ 签名对不上
（除非拿到密钥）。

锚**逐行追加**而不是覆盖 —— 覆盖会让旧锚消失，「链头在某个时刻变过」这件事
本身就读不出来了。

实现见 `src/thinkback/domain/audit_anchor.py`。

### 3. 核验器把「核不了」与「核过了」分开

新增 `thinkback-verify-audit`（CLI）与 `GET /admin/api/audit/verify`（API）。

结论分三段，**分开报**：

| 段 | 需要什么 | 回答什么问题 |
| --- | --- | --- |
| `chain_self_consistent` | 只要库 | 哪一条被改过 / 被删过 |
| `anchored` | 锚文件 + 密钥 | 整条链有没有被换过 |
| `status` | — | `verified` / `tampered` / `unverifiable` |

**无锚时 `status` 是 `unverifiable`，不是 `verified`。** 一条自身自洽的链
挡不住「改库后整链重算」，所以「无锚」时**没有**「没被整链替换」的证据
强度。CLI 退出码因此是 **2**（无法核验），不是 0。

这与擦除核验器「扫不了就说扫不了」是同一纪律。

### 4. 链的推进必须串行

「读链头 → 算散列 → 写行」三步之间若被另一个写者插进来，两条记录会拿到
**同一个** `prev_hash` —— 链分叉。

PG 侧用**事务级 advisory lock**（`pg_advisory_xact_lock`）串行化：锁随事务
结束自动释放，进程崩溃不留死锁。SQLite 无 advisory lock，但其写事务本身
串行，且测试是单线程的 —— 同一条路径同样安全。

拿不到锁时**不静默降级成无链写入**：那等于「审计写了但链断了」，核验器会
报断裂而运维看到的是「没报错」。异常直接抛给调用方的 best-effort 包装。

### 5. 历史行不参与链

升级前写入的行 `entry_hash` 为空，**不给它们伪造散列**。理由：它们的规范
形式已不可复现（明细里的浮点表示、键序都可能与当时不同）。**给历史行伪造
一个散列比不给更糟** —— 伪造的散列会让校验器报「链身自洽」，而那段历史
根本没有被保护。

链的**起点**因此是第一条**有散列**的记录，不是表里的第一行。

## 代价

- **锚文件是新的运维对象**：要放在数据库之外（共享卷 / 对象存储 / 另一台
  机器），密钥放在另一个位置。不配锚的话，链仍能查单条篡改，但核验器会
  一直报 `unverifiable`。
- **HMAC 密钥不进仓库、不进数据库**。轮换时必须保留旧密钥一段时间，否则
  旧锚全部验不过。
- **每次审计写都锚一次** ⇒ 锚文件随审计量线性增长。当前实现是追加整行，
  没有做轮转 —— 运维需要自己配 logrotate 或定期归档。
- **审计写入被串行化**。审计是低频操作（治理台操作 + 保留期作业），代价
  可接受；但若将来有高频审计写入，这会成为瓶颈。
- **本条不改变「审计写失败不阻断治理操作」这条既有口径**（`api/admin.py`
  的 `_audit` 是 best-effort）。锚定失败只记 warning，不影响审计本身写没
  写成功。

## 验收测试

- 链自洽：三条审计写成一条链，首条 `prev` 为空，每条接上一条。 →
  `tests/unit/test_audit_chain.py`
- 篡改可见：改明细 / 改操作人 ⇒ `hash_mismatch`；删中间一条 ⇒
  `prev_mismatch`。**测试直接改存储**（内存实现绕过 frozen dataclass，SQL
  实现直接 UPDATE）—— 早先的写法改的是读出来的副本，篡改测试**假绿**。
- 整链重算：重算后链身仍自洽（`ok is True`），但与锚不符 ⇒
  `chain_head_mismatch`。**这条是本 ADR 存在的理由**，必须单独钉。
- 无锚 ⇒ `unverifiable`（不是 `verified`）。有锚且签名对上 ⇒ `verified`。
- 锚追加不覆盖；锚覆盖「到它那条为止」的链；无密钥拒绝锚定。
- 两个仓储实现（内存 / SQLAlchemy）跑同一组断言 —— 口径必须一致。

## 实测与变异审计（2026-12-31）

### 端到端实测抓出的真缺陷（单测没抓到，CLI 实测抓到）

**密钥解码两边不一致 ⇒ 误报篡改。** 配置路径用 `secret.encode("utf-8")`，
环境变量路径（`load_secret_from_env`）会「若是合法 hex 就 hex 解码」。
同一句 32 字符的 hex 串，一条路径得 32 字节、另一条得 16 字节 ⇒ 两边
算出的 HMAC 不同 ⇒ **审计一条没改却报 `tampered`**。
**修法**：统一 `parse_secret` —— 不做编码猜测，只认显式前缀
`hex:` / `base64:`，其余按 UTF-8 原文；两条路径都调它。

### 读码复核补的边界（变异审计驱动）

以下边界由变异体 diff 暴露（原代码已有部分防护，但测试没断言到，变异体因此存活）：

- **空链 + 锚参数齐全**：原代码已写 `links[-1].audit_id if links else ""`，
  但测试没覆盖空链 ⇒ 把三元条件改反的变异体存活。现已补空链断言。
- **签名校验三个参数（head / signature / secret）必须齐全才验**：缺任一个
  应**跳过**而不是抛异常（例如只配了密钥没配锚路径）。`and` 改 `or` 的
  变异体原先存活，已补「参数给一半」的五种组合断言。
- **断点归属到具体记录**：`hash_mismatch` / `prev_mismatch` /
  `genesis_mismatch` / `anchor_mismatch` 的 `audit_id` 必须指向出事的那条，
  原先只断言 `tampered` 导致 `links[-1]` 改 `links[+1]`/`links[-2]` 存活。

### 变异审计（`audit_chain.py` 纳入 `only_mutate`）

`audit_chain.py` 纳入 `pyproject.toml` 的 `only_mutate`，测试文件同步加入
`pytest_add_cli_args_test_selection`。

第一轮 199 个变异体存活 84 个（42.2%）。逐条看 diff 后确认：**主要不是文案
问题，而是测试断言太浅** —— 早期断言只写 `assert res.tampered`（等价于
`bool(breaks)`），于是以下变异体全都存活：

- `ChainBreak(...)` 整段变成 `None`（`breaks` 非空即判真，但里面装的是
  `None` ⇒ API 序列化 500）；
- `audit_id=link.audit_id` 变成 `None` / `links[+1]` / `links[-2]`；
- 签名校验条件 `and` 改 `or`（参数给一半时抛 `TypeError`）；
- `ensure_ascii=False` 改 `True`（中文 detail 散列改变）；
- 非 UTC 时区的 `astimezone` 被替换或跳过；
- `_json_default` 兜底删除（detail 含 datetime 时抛异常）；
- `repr(value)` → `repr(None)`（不同非原生值散列成同一个值）。

**修法**：补一组钉死 `breaks` 类型、`kind`、归属 `audit_id`、条数、`head_hash`、
`anchor_signature` 以及规范化字节（中文 UTF-8 原文、精确 JSON 串、非原生值
互异）的测试。存活降到 **14 个**。

剩余 14 个**全部是等价变异或报错文案**（`utf-8`→`UTF-8`、
`ensure_ascii`→`None`、naive datetime 的 `replace(tzinfo=None)`、循环内被
覆盖的初值、`[:16]`→`[:17]` 的预览位数与文案前后缀），已逐条写明理由登记在
`tests/eval/mutation_survivors.json`，`_scope` 同步更新为 29 个文件。

## 与其它 ADR 的关系

- **ADR-0020**（擦除证明）：不变。本条把同一套「可核验」纪律延伸到审计侧。
- **ADR-0024**（独立核验器）：本条新增的 `thinkback-verify-audit` 与
  `thinkback-verify-erase` 是同一套纪律的两个实例（不启动服务、不信服务
  自报结论、三态退出码）。
- **ADR-0034**（不竞争能力榜）：不变。本条不引入任何能力分数。
