# 竞品访问控制与主动遗忘实现对照（OpenViking / claude-mem 实测）

调查日期：2026-12-16。
本地源码：`/tmp/research/openviking`（HEAD `04b54e8`，2026-12-16）、`/tmp/research/claude-mem`（HEAD `780b749`，2026-12-16）。

**这份文档补的是 `access-control-survey.md` 留下的两个「未核」**（该文件 §1.2 与 §5 明确写了
「claude-mem 的复合 FK + 触发器」「OpenViking 的 account/user/role + 文件树 ACL」两处没有一手源码，
不要拿它们做设计依据）。本文两处都给了 `文件:行号` 级证据，并在 §6 用**函数级实跑**复核了关键判断。

**证据标记**：
- **[SRC]** 直接读到的源码/文档事实，带 `文件:行号`
- **[RUN]** 本文在本地实跑 Python/命令得到的输出
- **[INF]** 本文推断（不是来源说的）
- **未核** = 没验证

---

## 0. 一页结论

| 维度 | OpenViking | claude-mem | Thinkback 可借鉴度 |
| --- | --- | --- | --- |
| 权限模型 | `read/write/manage` 三级 + inherit/restricted 继承边界（`storage/acl.py:31-51`） | 无 ACL，只有 `scopes`（`memories:read` / `memories:write`）+ `(team_id, project_id)` 绑定 | 权限**模型**借鉴 OpenViking；**隔离原语**借鉴 claude-mem |
| ACL 覆盖面 | **只覆盖 `viking://resources/`**（`storage/acl.py:294-295` 硬编码） | 无 | 已核实你先前审计的结论：**正确** |
| 默认是否生效 | **默认关**（`config/account_config.py:34-37` `enabled: RuntimeField(default=False)`） | 本地默认无鉴权（`settings:861` local API token 默认空） | 默认关是两家共同硬伤 |
| 检索时是否过滤 | **是**，`_tenant_filter` 把 `acl_filter(READ)` 拼进向量查询（`viking_vector_index_backend.py:4087,4100`） | **是**，但维度是 project 而非 requester（`SessionSearch.ts:487-494`） | OpenViking 的「检索时过滤」是最接近 GateMem A 的做法 |
| 双重过滤 | 有（检索过滤 + `read_visible` 的隐私脱敏 `fs_service.py:1398`） | 有（FTS/向量都带 project scope，且 hydrate 时**再过滤一次** `SearchOrchestrator.ts:176-199`） | claude-mem 的「hydrate 时再过滤」值得抄 |
| 主动遗忘 | `rm(recursive)`：**先删向量再删文件** + pathlock + 幂等（`_ops.py:326-466`） | 本地 `DELETE FROM ... WHERE id=?`（`DataRoutes.ts:567`）；PG 侧 `purgeProjectMemory` 单事务（`data-deletion.ts:35-54`） | claude-mem 的同步缓存失效（`ContextCacheService.ts:294-311`）值得抄 |
| 「删了但仍在上下文」 | **有风险**：目录 `.overview.md` 聚合了受限子节点的摘要，但 `acl_filter` 只按**目录 URI**判权限（§3.1，[INF] 待实测）；删单文件后父目录摘要按 `change_ratio` 阈值决定是否重算（§4.1） | **有风险**：`search_vectors` 有 DELETE 触发器、上下文缓存有同步失效（做得最好）；但 **`ServerV1Routes.ts`（SQLite server 运行时）一个 DELETE 端点都没有**（`grep -c app.delete` = 0），单条只读不删；PG 单条删不留 `agent_events`（§4.2） | 见 §4 |

**给 Thinkback 的最短路径**：拿 GateMem 的 A 项分数，**不需要 ACL 表**，只需要
「**召回时按当前 requester 过滤内容**」这一件事；但要做成「优质项目」级别，需要照抄
claude-mem 的「**检索过滤 + hydrate 时二次过滤**」双闸，以及 OpenViking 的
「**权限变更随索引记录物化、检索走标量过滤而非后置裁剪**」。

---

## 1. OpenViking 的访问控制

### 1.1 ACL 数据结构：[SRC] `openviking/storage/acl.py`

**三个枚举，名字相同但语义不同**（这是最容易读错的地方）：

```text
# openviking/storage/acl.py:31-51
class AclLevel(str, Enum):        # 权限等级
    READ = "read"; WRITE = "write"; MANAGE = "manage"
    def allows(self, action: AclAction) -> bool:
        required = _LEVEL_MASK[AclLevel(action.value)]
        return _LEVEL_MASK[self] & required == required

class AclAction(str, Enum):       # 被检查的动作（与 Level 同名但分开建模）
    READ = "read"; WRITE = "write"; MANAGE = "manage"

class AclMode(str, Enum):         # 节点是否参与继承
    NONE = "none"; INHERIT = "inherit"; RESTRICTED = "restricted"
```

- `_LEVEL_MASK = {READ: 1, WRITE: 3, MANAGE: 7}`（`acl.py:54-58`）——**位掩码**，WRITE 含 READ，MANAGE 含二者。
- Principal 只支持 `user:<id>` / `user:*` / `group:<id>`，**明确拒绝 `group:*`**
  （`acl.py:184-203`：`if identifier == "*": raise InvalidArgumentError("group:* is not supported")`）。
- 条目规范化：**同一 principal 只保留最高 level**（`acl.py:276-289` `_normalize_entries`）。

**存储格式（关键：ACL 不单独建表）** [SRC] `acl.py:104-135`：

ACL 是**挂在 context 记录上的原生标量字段**，不是独立 ACL collection：

| 字段 | 含义 | 编码 |
| --- | --- | --- |
| `acl_mode` | `none` / `inherit` / `restricted` | 字符串 |
| `acl_direct_grants` | 本节点直接授权 | `["{mask}:{principal}"]`，掩码 `1`/`3`/`7` |
| `acl_inherited_grants` | 父节点**当前有效**授权 | 同上 |

- 空授权存 `["none"]`（`acl.py:60` `EMPTY_ACL_GRANT = "none"`，`acl.py:120-122`）。
- **这就是它能做「检索时过滤」的根本原因**：ACL 是记录上的标量，可以直接变成向量库的
  `RawDSL` 过滤条件，不需要二次查表。**这是 Thinkback 最该抄的数据结构决定。**

### 1.2 继承/传播：`EffectiveAcl.from_permissions` [SRC] `acl.py:141-175`

```text
# acl.py:151-163
if mode != AclMode.RESTRICTED:
    mode = (AclMode.INHERIT
            if parent_mode != AclMode.NONE or not direct.empty or not inherited.empty
            else AclMode.NONE)
```

- `effective.permissions`（`acl.py:166-170`）：`RESTRICTED` 只用 `direct`，否则 `inherited ∪ direct`。
- 文档化的公式 [SRC] `docs/zh/concepts/15-acl.md:44-48`：
  ```
  effective(node) = direct(node) + (acl_mode(node) == "restricted" ? empty : inherited(node))
  ```
- `restricted` 节点**仍持续更新 inherited**，退出 restricted 立即恢复继承（文档 `15-acl.md:48,64`）。
- 根固定：`_RESOURCES_ROOT_ACL` = `user:* = manage`，不可改（`acl.py:177-182`；`set_acl` 在
  `acl.py:656-657` 拒绝 `uri_parts(uri) == ["resources"]`）。
- `ADMIN`/`ROOT` 在 resources 下有**隐式 manage**（`acl.py:306-307` `has_implicit_manage`），
  且隐式管理权不可被 ACL 删除（文档 `15-acl.md:19`）。

**传播是「物化写入」而不是「查询时递归」**：`resolve_many` 一次批量取全部祖先记录算有效值
（`acl.py:492-547`），`_apply_subtree` 把算好的 `acl_direct_grants`/`acl_inherited_grants`
**回写到子树的每条记录**（`acl.py:590-649`，写用 `_upsert_many_raw`）。
代价是「权限变更按索引更新进度生效，不保证强一致」——文档自己承认
（`docs/zh/concepts/15-acl.md:127`「读取采用索引返回的一份 ACL 快照…权限变更按索引更新进度生效，
不保证强一致」）。

### 1.3 检索时 ACL 是否生效？**生效**，但有三条摸不到的边界

**核心机制** [SRC] `openviking/storage/viking_vector_index_backend.py:4067-4113` `_tenant_filter`：

```text
# 4074-4077  两条全局旁路
if ctx.bypass_acl:  return Eq("account_id", ctx.account_id)
if ctx.role == Role.ROOT:  return None          # ← ROOT 完全不过滤

# 4082-4088  请求自己指定了 target 且在可见根内 → 只补 READ ACL
if scope is not None and self._targets_within_visible_roots(ctx, [scope]):
    if acl_enabled and is_acl_uri(scope) and ctx.role != Role.ADMIN:
        return And([account_filter, acl_filter(ctx, AclAction.READ)])
    return account_filter

# 4097-4113  默认路径：account + (其他可见根 OR (resources AND acl_filter(READ)))
shared_acl_filter = And([PathScope("uri", "viking://resources", depth=-1),
                         acl_filter(ctx, AclAction.READ)])
access_filters = [*(PathScope("uri", root, depth=-1) for root in visible_roots(ctx)
                    if not is_acl_uri(root)), shared_acl_filter]
if ctx.role == Role.ADMIN:                       # ← ADMIN 追加一条，绕过 ACL
    access_filters.append(PathScope("uri", "viking://resources", depth=-1))
return And([account_filter, Or(access_filters)])
```

**`acl_filter` 的实际输出（[RUN] 本地实跑）**：我在 `acl.py` 上直接调用 `acl_filter`
（stub 掉 `apscheduler` 让模块能 import）：

```
ctx = RequestContext(user=UserIdentifier('acct','bob'), role=Role.USER, group_ids=('engineering',))
principals    = ['group:engineering', 'user:*', 'user:bob']
tokens READ   = ['1:group:engineering','3:group:engineering','7:group:engineering',
                 '1:user:*','3:user:*','7:user:*','1:user:bob','3:user:bob','7:user:bob']
filter        = Or(
    RawDSL(must_not acl_mode in ['inherit','restricted']),            # 未受控记录直接放行
    RawDSL(must     acl_direct_grants in <tokens>),
    And([Eq(acl_mode,'inherit'), RawDSL(must acl_inherited_grants in <tokens>)]))
```

语义与文档一致（`docs/zh/concepts/15-acl.md:129`）：
- 未写 ACL 字段（缺失/`null`/`none`）的共享记录**放行**（按根目录默认全员授权）；
- `inherit` 节点匹配 `direct` **或** `inherited`；
- `restricted` 节点**只**匹配 `direct`。

**`_tenant_filter` 的实际输出（[RUN]）**：

```
USER     acl=False: And(account_id='acct', Or(PathScope('viking://resources',-1),
                                              PathScope('viking://agent',-1),
                                              PathScope('viking://user/bob',-1)))
USER     acl=True : And(account_id='acct', Or(PathScope('viking://agent',-1),
                                              PathScope('viking://user/bob',-1),
                                              And([PathScope('viking://resources',-1),
                                                   <acl_filter(READ)>])))
ADMIN    acl=True : （同 USER，但多一条 unrestricted 的 resources PathScope）
ROOT     acl=True : None                                      # ← 不做任何过滤
BYPASS   acl=True : Eq(account_id='acct')                      # ← 只有租户过滤
```

**拦截不到的地方（三条，都可复现）**：

1. **`query()` / `filter()` 在 backend 层不走 `_tenant_filter`。**
   [SRC] `viking_vector_index_backend.py:1948-1973`（`query`）与 `:2022-2041`（`filter`）
   直接 `return await backend.query(filter=filter, ...)`，**没有 merge tenant filter**；
   只有 `scroll`（`:2047-2067`）、`count`（`:2160-2175`）、`search_by_random`（`:1975-1997`）、
   `search_by_keywords`（`:2177-2200`）走 `_merge_filters(filter, self._tenant_filter(...))`。
   [RUN] 我用假 backend 记录入参实跑确认：
   ```
   filter  -> filter arg : None      ← 无 tenant/acl 过滤
   query   -> filter arg : None      ← 无 tenant/acl 过滤
   scroll  -> filter arg present? True
   count   -> filter arg present? True
   ```
   [INF] 这是**设计上有意**的：`query`/`filter` 是「调用方负责传过滤条件」的底层原语，带
   `ctx` 只是为了 `_get_backend_for_context(ctx)` 选 account 分库（`:1469-1471`
   `get_account_backend(ctx.account_id)`）。上层检索走的是 `search_in_tenant`
   （`:2322-2369`）和 `filter_in_tenant`（`:2417-2454`），这两个**自己**构造
   `_build_scope_filter`，所以**主检索路径是安全的**。但这意味着
   **任何新代码直接调 `query`/`filter` 都会静默绕过 ACL**——这是一个「靠约定守住的边界」。

2. **`bypass_acl=True` 在内部路径上到处都在用。** [SRC] 我 grep 到 40+ 处，其中与「返回给用户的内容」
   相关的最要紧两处：
   - `server/routers/search.py:309-311`：`search` 端点 `read_content=true` 时
     `service.fs.read_visible_many([...hits], ctx=ctx, bypass_acl=True)`；
   - `retrieve/context_assembler/tiers.py:155-160`：**上下文装配**在预取正文时
     `read_visible_many(..., bypass_acl=True)`。
   [INF] 两处的安全论证写在注释里：`tiers.py:154`
   「Candidates already passed retrieval acl_filter; batch via read_visible_many」——
   即**依赖检索阶段已经过滤过**，装配阶段不再重复鉴权。这本身合理，但它是**单点依赖**：
   一旦上层的 `acl_filter` 有洞（见 §3.1 的 overview 聚合），这里的 `bypass_acl` 就会忠实
   把越权正文端上来。

3. **`ADMIN` 在 `viking://resources` 下有一条无条件放行的 `PathScope`**
   （`viking_vector_index_backend.py:4111-4112`）。与 `has_implicit_manage`（`acl.py:306-307`）
   一致，是文档化的隐式管理权（`15-acl.md:15,19`）。**不是 bug，但它是「A 项会失分的口子」**
   如果 Thinkback 的 requester 概念里有管理员。

**写路径也有完整门禁** [SRC] `storage/viking_fs/_access.py`：
- `_ensure_access`（`:392-401`）→ `_ensure_access_many`（`:432-483`）→ `_can_access_many`；
- `_can_access_many`（`:339-390`）把「ACL 未开启 / 非 resources URI / watch task 控制 URI」
  直接走 `_is_accessible`（namespace 判定），只有「ACL 开启 + resources + 无隐式管理」才 `resolve_many`；
- `MANAGE` 动作额外挡：删命名空间根（`:469-477`）、写 `viking://temp`（`:479-483`）、
  删隐藏 peer（`:462-465`）；
- 递归删/移前用 `_ensure_descendant_access`（`:485-503`）经 `iter_denied_uris`
  （`acl.py:442-478`）查子树里不可读的节点，**但只对目录的 `MANAGE` 动作**（`_ops.py:435-436`）。

### 1.4 多租户模型与「当前请求者上下文怎么建」

**角色** [SRC] `openviking/server/identity.py:26-53`：`Role` 是 string 子类，内置
`ROOT` / `ADMIN` / `USER` / `GLOBAL`。**四个角色不是等级，是一张白名单表**：

```text
# identity.py:48-53
_TOKEN_ROLE_ALLOWLIST = {
    ROOT:   frozenset({ROOT, ADMIN, USER}),
    ADMIN:  frozenset({ADMIN, USER}),
    USER:   frozenset({USER}),
    GLOBAL: frozenset({GLOBAL}),   # ← 与 ADMIN/USER 正交，永不交叉
}
```
`Role.register()`（`:56-87`）支持插件自定义角色并显式声明 token 降级白名单；
`allows_token_role`（`:100-109`）直接查表。**「token 可降级但不能自定义升级」**是个干净的设计。

**`RequestContext`** [SRC] `identity.py:294-333`：
```text
@dataclass
class RequestContext:
    user: UserIdentifier          # (account_id, user_id) 两级
    role: Role
    group_ids: tuple[str, ...] = ()      # 服务端解析，调用方不能通过 header 传
    actor_peer_id: Optional[str] = None  # 只影响 peers 集合的视图，不改身份
    from_oauth: bool = False             # OTP/oauth 铸的 token 不许再铸
    api_key: Optional[str] = None
    bypass_acl: bool = False             # 后台 worker 维护派生内容用
    data_access: DataAccessScope | None  # 委托的 GLOBAL 只读访问
    @property account_id -> self.user.account_id
```
`__post_init__`（`:319-329`）强约束：`data_access` 只能配 `Role.GLOBAL` + `bypass_acl=False` +
`operation is AclAction.READ`，否则 `ValueError`。**把「委托访问」的非法组合挡在建对象时**。

**上下文怎么建** [SRC] `openviking/server/auth/__init__.py`：
- `resolve_identity`（`:180-202`）→ 交给 auth plugin；插件来自 `request.app.state.auth_plugin`。
- `get_request_context`（`:205-218`）→ `_build_request_context`（`:113-177`）：
  ```
  account_id = identity.account_id or "default"      # :122
  user_id    = identity.user_id    or "default"      # :123
  group_ids  = identity.group_ids or trusted_snapshot["group_ids"]
               → 否则 resolve_group_ids()            # :137-147
  ```
  身份删除进行中的 user 会被挡（`:167-171` `FailedPreconditionError`）。
- **认证插件**：`openviking/server/auth/plugins/api_key.py`、`.../trusted.py`
  （`get_request_context_checks` 在 `api_key.py:209`、`trusted.py:391`）。
- **OAuth / OTP**：`openviking/server/oauth/provider.py` 是 MCP SDK OAuth 2.1 的 Provider 适配；
  token 前缀 `ovat_`/`ovrt_`/`ovac_`（`provider.py:45-49`），授权码里**钉住身份**
  （`provider.py:63-72` `OVAuthorizationCode` 带 `account_id`/`user_id`/`role` +
  `authorizing_key_fp`），`from_oauth=True` 禁止再铸 OTP（`identity.py:310` 注释）。
  OTP 是 6 位 `display_code` 跨设备确认（`oauth/otp.py:21`）。
- **trusted 模式**：`X-OpenViking-Account` / `X-OpenViking-User` 由上游注入；
  `X-OpenViking-Role: root` 被拒绝（文档 `docs/zh/concepts/11-multi-tenant.md`，
  `X-OpenViking-Role: user|admin` 可断言且要求服务端已配 `root_api_key`）。

**三层边界** [SRC] `docs/zh/concepts/11-multi-tenant.md:80-90` 表格 +
`core/namespace.py:317-334` `is_accessible`：`ROOT` 全通过 → `scope ∈ {"", resources, agent, temp, queue}` 通过 →
`upload` 拒绝 → `user` 只在 `owner_user_id == ctx.user.user_id` 时通过。
可见根：`core/namespace.py:189-194` `visible_roots(ctx)`
= `[viking://resources, viking://agent, <自己的 user 根>]`（GLOBAL 委托时换成 `data_access.effective_targets`）。

### 1.5 被它自己承认的限制（核实你先前审计的结论）

**你的审计说对了：ACL 只覆盖 `viking://resources/`。** 三处硬证据：

1. `acl.py:294-295`：`def is_acl_uri(uri): return uri_parts(uri)[:1] == ["resources"]` —— **硬编码**。
2. `acl.py:298-304` `acl_ancestors`：非 resources 直接
   `raise InvalidArgumentError("ACL is only supported for viking://resources")`。
3. `docs/zh/concepts/15-acl.md:9-17`：
   > ACL 只作用于共享资源：`viking://resources/...`
   > `viking://user/{user_id}/resources/...` 是个人私有区，**不接受 ACL**。需要分享时，
   > 将资源移动到有权写入的共享目录，并继承该目录的 ACL。

**它自己承认的其他限制**：

| 限制 | 证据 |
| --- | --- |
| 账号级 `acl.enabled` **默认关闭**，关闭时 ACL 完全不参与鉴权 | `config/account_config.py:34-37` `enabled: RuntimeField(default=False)`；`docs/zh/concepts/15-acl.md:68-69,74-75` |
| ACL 与异步索引**不强一致**，允许同 URI 不同记录短暂版本不一致 | `docs/zh/concepts/15-acl.md:127`；`acl.py:394-397` `_effective_from_records` 注释「Read one ACL snapshot rather than combining grants from different versions」 |
| 检索 target URI **不要求可读** | `docs/zh/concepts/15-acl.md:131`「用户即使不能读取中间目录，也可以检索到深层单独授权给自己的文件」——[INF] 这与「ACL 是路径过滤不是遍历门禁」一致 |
| 复制/移动**不携带**源 ACL | `docs/zh/concepts/15-acl.md:105`「移入个人区时清空 ACL」 |
| 删除/移动**不逐个子节点检查**权限 | `docs/zh/concepts/15-acl.md:107` |
| 大小写不敏感文件系统上存在 **URI 别名绕过** | `docs/zh/api/12-acl.md:97`：`viking://resources/BOB-PRIVATE/.OVERVIEW.md` 可能命中 `bob-private/.overview.md` |
| 跨 account 分享**不支持** | `acl.py:255-259` `validate_principals` 抛 `InvalidArgumentError("cross-account ACL sharing is not supported")` |
| 只有 3 个动作（read/write/manage），**没有** list/share/admin/deny | `acl.py:41-44` |
| **不能显式 deny** | 无 deny 条目类型；`acl.py:276-289` 只取最高 level。要拒绝只能靠 `restricted` 切断继承 |

`docs/zh/concepts/15-acl.md:98` 一句总结它的模型定位：
> 服务端会先 canonicalize URI，再在同一个鉴权入口中依次执行 account/owner/actor peer 等硬边界、
> 开启时的有效 ACL 或关闭时的原有 namespace 规则，以及写入和删除的 namespace 防护。

**ACL 关掉时靠什么**：`visible_roots`（`namespace.py:189-194`）+ `is_accessible`
（`namespace.py:317-334`）——即**纯 URI 前缀**。`user` 前缀按 owner 隔离，`resources`/`agent`
全员可见。**这就是「ACL 默认关」时的实际安全水位：等于没有细粒度控制。**

---

## 2. claude-mem 的访问控制与隔离

### 2.1 复合 FK + 触发器——实现位置与覆盖面

**两套存储，两套隔离**（这是读 claude-mem 最容易搞混的地方：
`src/storage/sqlite/` 是本地单用户，`src/storage/postgres/` 是 Server Beta 多租户）。

**（a）Postgres / Server Beta —— 复合 FK 强制（真存储层约束）** [SRC] `src/storage/postgres/schema.ts`

```sql
-- schema.ts:274-278  projects 带 UNIQUE (id, team_id)  ← 让复合 FK 有靶子
CREATE TABLE IF NOT EXISTS projects (
  id TEXT PRIMARY KEY, team_id TEXT NOT NULL REFERENCES teams(id) ON DELETE CASCADE,
  ..., UNIQUE (id, team_id));

-- schema.ts:412  observations 的复合 FK
FOREIGN KEY (project_id, team_id) REFERENCES projects(id, team_id) ON DELETE CASCADE

-- schema.ts:341  server_sessions
FOREIGN KEY (project_id, team_id) REFERENCES projects(id, team_id) ON DELETE CASCADE

-- schema.ts:360  agent_events
UNIQUE (id, project_id, team_id),                                   -- ← 也是给下一级 FK 当靶子
FOREIGN KEY (project_id, team_id) REFERENCES projects(id, team_id) ON DELETE CASCADE

-- schema.ts:394  observation_generation_jobs 的双层复合 FK
FOREIGN KEY (agent_event_id, project_id, team_id) REFERENCES agent_events(id, project_id, team_id) ON DELETE CASCADE,
FOREIGN KEY (project_id, team_id) REFERENCES projects(id, team_id) ON DELETE CASCADE

-- schema.ts:306  api_keys：key 本身也要 (project, team) 同属
CHECK (project_id IS NULL OR team_id IS NOT NULL),
FOREIGN KEY (project_id, team_id) REFERENCES projects(id, team_id) ON DELETE CASCADE
```

**覆盖面**：`projects`（`:274`）、`api_keys`（`:290`）、`audit_log`（`:311`）、
`server_sessions`（`:326`）、`agent_events`（`:346`）、`observation_generation_jobs`（`:365`）、
`observations`（`:400`）、`observation_sources`（`:415` 经 `observation_id` 级联）、
`observation_embeddings`（`:564-568` 带 `project_id`/`team_id` 列）。
**每一张有业务数据的表都带 `(team_id, project_id)` 且经复合 FK 钉死。**
`observation_embeddings` 没有复合 FK（`:565` 只有 `REFERENCES observations(id)`），
靠 `ON DELETE CASCADE` 跟着 observations 走——[INF] 这是个小缺口：向量行自身的
`project_id`/`team_id` 列不受 FK 约束，插入时靠代码传对。

**（b）SQLite / 本地 —— 触发器强制** [SRC] `src/storage/sqlite/schema.ts:239-297`

SQLite 没有复合 FK 能力（可声明但没 `UNIQUE(id, team_id)` 的靶子），所以**改用 BEFORE 触发器**：

```sql
-- schema.ts:254-263  子表插入时必须与父 project 同属
CREATE TRIGGER IF NOT EXISTS trg_agent_events_session_project_insert
BEFORE INSERT ON agent_events
WHEN NEW.server_session_id IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM server_sessions
                  WHERE id = NEW.server_session_id AND project_id = NEW.project_id)
BEGIN SELECT RAISE(ABORT, 'agent_events server_session_id must belong to project_id'); END;

-- schema.ts:276-296  同样的两条（insert/update）给 memory_items
CREATE TRIGGER IF NOT EXISTS trg_memory_items_session_project_insert ...
CREATE TRIGGER IF NOT EXISTS trg_memory_items_session_project_update ...

-- schema.ts:240-252  父表不许在有子记录时换 project
CREATE TRIGGER IF NOT EXISTS trg_server_sessions_project_update
BEFORE UPDATE OF project_id ON server_sessions
WHEN EXISTS (SELECT 1 FROM agent_events WHERE server_session_id = OLD.id AND project_id <> NEW.project_id)
  OR EXISTS (SELECT 1 FROM memory_items    WHERE server_session_id = OLD.id AND project_id <> NEW.project_id)
BEGIN SELECT RAISE(ABORT, 'server_sessions project_id cannot change while children belong to the previous project'); END;
```
**覆盖**：`server_sessions` / `agent_events` / `memory_items` 三张表的
「session 与 project 必须同属」不变式。**注意 SQLite 侧没有 `team_id` 语义**——
`team_id` 只在 `teams`/`team_members`/`api_keys`/`audit_log` 上
（`sqlite/schema.ts:35-53,123-139`），**业务数据表（`memory_items`/`agent_events`/
`server_sessions`）完全没有 `team_id` 列** [SRC] `sqlite/schema.ts:55-109`。
[INF] 即：**本地部署的隔离维度只有 project，没有 team**。Server Beta 才是
`(team_id, project_id)` 双层。

**还有第三类触发器群**（不是隔离，是派生索引一致性）：
`memory_items_fts` 的 insert/update/delete（`sqlite/schema.ts:299-328`）、
`search_vectors` 的 revision 计数（`services/sqlite/search-vectors.ts:71-147`）、
`transcript_segments` 的「删会话/删 prompt/删 summary 就删原话」
（`services/sqlite/transcript-segments.ts:52-76`，注释明写
「the trigger keeps a deleted session (a user delete, a GDPR erase) from stranding its words」）。
**这一组对「主动遗忘」直接相关，见 §4.2。**

### 2.2 多租户模型：只有 project / agent 维度？—— 是，且维度很浅

- **租户单元 = `team_id` + `project_id`**，由 API key 携带：
  `api_keys(team_id, project_id, scopes)`（`postgres/schema.ts:296-306` / `sqlite/schema.ts:123-139`）。
  中间件把 key 解析成 `AuthContext`（`server/middleware/auth.ts:14-22,96-104`）：
  ```ts
  { userId: null, organizationId: null, teamId, projectId, scopes, apiKeyId, mode }
  ```
  **注意 `userId` 与 `organizationId` 恒为 `null`**（`:97-98`，PG 侧 `postgres-auth.ts:124-127` 同）——
  [SRC] 即 **claude-mem 没有「人」这一层身份**，只有「这把 key 能看哪个 team/project」。
  **没有 requester 概念**。
- **`team_members` 表存在但 `role` 从不被读取**：`postgres/teams.ts:6` 定义了
  `PostgresTeamRole = 'owner'|'admin'|'member'|'viewer'`，表在 `schema.ts:280-286`，
  插入在 `teams.ts:62-76`，但我在整个 `src/` 里 grep 不到任何一处「按 role 判断权限」
  （只有 `teams.ts:90-91` 的 `INNER JOIN team_members ... WHERE teams.id=$1 AND team_members.user_id=$2`
  用于成员查询）。**角色字段是死的。**
- **scope 只有两个值** [SRC] `server/auth/sqlite-api-key-service.ts:52-55`：
  ```ts
  DEFAULT_LOCAL_API_KEY_SCOPES = ['memories:read', 'memories:write']   // 外加显式 opt-in 的 `*`
  ```
  检查函数 `hasRequiredScopes`（`:226-231`）：`granted.includes('*')` 就全通过，否则要求
  每个 required scope 都在 granted 里。**没有资源级、对象级、行级 scope。**
- **project 绑定的强制点只有一个** [SRC] `routes/v1/ServerV1Routes.ts:330-336`（PG 版
  `ServerV1PostgresRoutes.ts:1606-1612`）：
  ```ts
  private ensureProjectAllowed(req, res, projectId: string): boolean {
    if (req.authContext?.projectId && req.authContext.projectId !== projectId) {
      res.status(403).json({ error:'Forbidden', message:'API key is scoped to a different project' });
      return false; }
    return true; }
  ```
  **关键：只有「key 带了 project 且不等于请求的 project」才 403。key 不带 project 就完全放行**
  （team 级 key 可以读写 team 下任意 project）。而且 `ensureProjectAllowed` 必须**每个
  handler 手动调一次**（`:131,145,158,164,172,191,197,222,235,260,272,283,296,311,419` 共十几处）——
  [INF] 这是「靠纪律守住」的边界，新增一个 handler 忘记调就是洞。
  PG 侧的 team 归属有补一道：`ServerV1PostgresRoutes.ts:1426` 在 purge 前
  `getByIdForTeam(projectId, teamId)`，注释（`:1421-1425`）明确说
  「ensureProjectAllowed only checks a key's *optional* project scope, so a team-scoped key
  could otherwise purge any projectId… without this a cross-team or nonexistent projectId
  returns 200 with zero counts, **misreporting an unauthorized purge as success**」。
  **这是一个已被修掉的真实越权 bug，注释把它的形态写得很清楚。**
- **本地 worker 默认无鉴权** [SRC] `shared/SettingsDefaultsManager.ts:861`
  `CLAUDE_MEM_LOCAL_API_TOKEN: ''`（注释 `:465-472`：「EMPTY = OFF: nothing changes」）。
  加上 `server/Server.ts:419-424` 只有 token 非空才挂 `createLocalApiTokenGuard`。
  [INF] 即**本地默认部署：本机任意进程可读写全部记忆**。这是 claude-mem 唯一的本地访问控制，
  且默认关。
- **agent 维度**：有 `platform_source`（`sqlite/schema.ts:92`，从 `server_sessions` 反规范化到
  `memory_items` 以便检索结果直接带出处），以及 PG 的 `agent_id`/`agent_type`
  （`postgres/schema.ts:331-332`）。[SRC] 但 `platform_source` 在检索里是**过滤条件**不是
  **权限维度**（`searchArgsFromRequest` 里当普通参数处理 `SearchRoutes.ts:1241-1244`）。
  [INF] 所以「agent 维度」是**标签，不是租户**。

### 2.3 检索时有没有按当前 requester 过滤？—— 没有 requester；按 project 过滤，且有两道

**本地 / worker 路径** [SRC] `services/sqlite/SessionSearch.ts:486-494`：

```ts
// SessionSearch.ts:486-494  buildFilterClause 里唯一的隔离维度
const scope = searchProjectScopeSql(tableAlias, {
  ...filters, viewerSearch: filters.viewerSearch && (!requireCriterion || conditions.length > 0),
}, { includeMerged: true });
if (scope) { conditions.push(scope.sql); params.push(...scope.params); }
```

`searchProjectScopeSql`（`search-project-scope.ts:12-17`）：
```ts
const projects = scopedProjects(scope);
if (projects.length > 0) return projectScopeSql(alias, projects, { includeMerged });   // 指定了 project 就按 project 过滤
if (scope.viewerSearch) return { sql: `${alias}.project != ?`, params: [OBSERVER_SESSIONS_PROJECT] };
return undefined;                                                                      // ← 既没 project 也不是 viewer：不过滤
```
`projectScopeSql`（`project-read-keys.ts:18-31`）：
```ts
`${alias}.project COLLATE NOCASE IN (?,...)`   // 未 merge 时
`(${alias}.project IN (...) OR ${alias}.merged_into_project IN (...))`  // includeMerged=true 时
```

**⚠️ 关键缺口** [SRC] `searchProjectScopeSql:16` 的 `return undefined`：
**`project`/`projects` 都不传、也不是 viewer 搜索时，SQL 里根本没有任何 project 条件。**
上层只挡了「既没 query 也没 filter」（`SearchOrchestrator.ts:74-82`
`assertSearchHasQueryOrFilter`），而 `project` 只是**众多可选 filter 之一**——
所以「给一个 query、不给 project」就得到一次**跨全部 project 的检索**。
[INF] 本地单用户场景下这不构成越权（都是自己的数据）。但在 server 路径上，
`/api/search` 的 `searchArgsFromRequest`（`SearchRoutes.ts:1233-1258`）**不注入要求 project 的约束**。
**不过**：worker 侧 `/api/search` 走的不是 `AuthContext` 那条链路（我 grep 不到
`requireServerAuth` 以外的 worker 路由用什么鉴权），[INF] 这条路径的访问控制是
「local API token 或本机」，不是 team/project。**未核**：worker 路由在生产部署里是否可外部访问。

**Server Beta 路径（PG）** [SRC] `storage/postgres/observations.ts:87-95` `SEARCH_SCOPE_SQL`：
```sql
observations.project_id = $1
AND observations.team_id = $2
AND ($8::boolean IS NULL OR (observations.kind='summary') = $8)
...  -- 另有 folders / excludeSubagents / platform 子句
```
**每次检索都硬带 $1 project + $2 team**（由 handler 传入
`ServerV1PostgresRoutes.ts:1069-1083`，且先过 `requireTeamId` + `ensureProjectAllowed`）。
这个路径**没有「不带 project 就不过滤」的洞**——`projectId` 是 zod schema 的必填字段
（`:1063`）。[INF] **PG 路径比本地路径严格**。

**第二道过滤（hydrate 时再过滤）** [SRC] `SearchOrchestrator.ts:176-199`：
```ts
const ids: Record<DocKind, number[]> = { observation: [], summary: [], prompt: [] };
for (const hit of hits) {
  if (kinds.includes(hit.kind) && (allowedIds.get(hit.kind)?.has(hit.id) ?? true)
      && acceptsSemanticDistance(hit.distance, this.maxDistance)) ids[hit.kind].push(hit.id);
}
// 注释 :181-182 「Cloud Sync may change a row while the query is being embedded,
//               so the current row has to pass the same filters again.」
const hydrate = (from, to) => ({
  observations: hydrateInBatches(ids.observation.slice(from,to), batch => this.sessionStore
      .getObservationsByIds(batch, { ...rowOptions, ...observationFilters, omitMetadata: true })).filter(acceptsDate),
  ...});
```
两道闸的形态：
1. **向量召回前**先算 `allowedIds`（`:159-163`），是用**同一份 SQL 过滤器**在
   `SessionSearch.getVectorScopeIds`（`:815-836`）里查出的 id 集合；
2. **向量搜索时**检查 `allowedIds.has(id)`（`VectorSearchStrategy.ts:179-180`）——
   向量缓存里算每个 id 的相似度，但**只对 allowed 的算**；
3. **hydrate 时**再用 `rowOptions = { ...scope, orderBy:'relevance' }`（`:192`）走一遍
   SQL 过滤（`getObservationsByIds` 内部走 `buildFilterClause`）。

[INF] **这是「检索过滤 + 生成前再过滤」的双闸，是 claude-mem 最值得抄的一处**。
它的动机是云同步竞态（注释明写），但效果等同于「检索结果进 prompt 前再验一次权限」，
正是 GateMem 的 `context leak` 想抓的那一层。

**还有一个「按当前 requester 过滤」的雏形** [SRC] `search-project-scope.ts:15`：
```ts
if (scope.viewerSearch) return { sql: `${alias}.project != ?`, params: [OBSERVER_SESSIONS_PROJECT] };
```
viewer 搜索默认**排除** `OBSERVER_SESSIONS_PROJECT` 这个内部观察者会话项目。
[INF] 这不是权限，是「别把系统的东西给用户看」的可见性规则——**但它正是「内容级可见性过滤」
的形态**，比 ACL 更接近 GateMem 的要求。

### 2.4 删除 / 遗忘路径（详见 §4.2）

- 本地：`DELETE /api/observation/:id` / `/api/summary/:id` / `/api/prompt/:id`
  （`services/worker/http/routes/DataRoutes.ts:262-264`）→ `deleteSyncedContent`
  （`:572-615`）→ `DELETE FROM ${table} WHERE id = ? AND origin_device_id IS NULL`（`:572-574`）。
  删前先 `assertRowDeletable`（`:531-555`）：云同步不可用且该行是已确认实体头时**拒绝删**
  （503），避免「删了但副本还在」。
- PG：`DELETE /v1/memories/:id`（`ServerV1PostgresRoutes.ts:1393-1411`）→
  `deleteObservationForScope`（`:1659-1673`）；
  `DELETE /v1/projects/:projectId/memory`（`:1415-1440`）→
  `PostgresDataDeletionRepository.purgeProjectMemory`（`storage/postgres/data-deletion.ts:35-54`），
  单事务删 `observation_generation_jobs` → `observations` → `agent_events` → `server_sessions`
  （顺序有注释解释 `:45-47`：先删 jobs 免得正在 commit 的 job 再插一行）。
- **PG 的 `data-deletion.ts` 文件头注释**（`:1-6`）：
  > Data deletion ("forget") for Server Beta — the right-to-erasure path a paid cloud must have.
  > Everything is scoped by (project_id, team_id) so a key can only ever delete its own team's data.

---

## 3. 「检索时能否泄漏」的对照

### 3.1 ⚠️ OpenViking 的一个真实内容级泄漏面：目录 `.overview.md` 聚合了受限子节点

**机制** [SRC]：
1. 目录的 L0/L1 记录（`.abstract.md` / `.overview.md`）**URI 是目录本身**
   （`utils/embedding_utils.py:544-575`：`context = Context(uri=uri, ...)`，
   `level=ContextLevel.ABSTRACT/OVERVIEW`，`marker = ".abstract.md" if level==0 else ".overview.md"`）。
2. 目录摘要的**生成输入是子节点摘要**（`storage/queuefs/semantic_executor.py:1596-1616`：
   `_generate_directory_semantics(dir_uri, file_summaries, children_abstracts, ...)`），
   子节点摘要来自 `_load_existing_summaries`（`:921-953`），
   对子目录用 `self._viking_fs.abstract(uri, ctx=self._ctx)`（`:941`）。
3. 执行器的 `ctx` 来自 `_ctx_from_semantic_msg`（`storage/queuefs/semantic_processor.py:322-328`）：
   ```text
   return RequestContext(user=UserIdentifier(msg.account_id, msg.user_id),
                         role=Role(msg.role), group_ids=tuple(msg.group_ids),
                         bypass_acl=True)      # ← 摘要生成全程 bypass ACL
   ```
4. `_generate_directory_semantics` 生成的 `overview` 经 `_write_directory_semantics`
   （`semantic_executor.py:1624-1632`）写盘并**重新向量化**（`content_write.py:2507-2521`
   `vectorize_directory_meta`）。
5. 检索时 `acl_filter` 只按**目录 URI** 判权限（`acl.py:253-276`：过滤字段是记录自己的
   `acl_direct_grants`/`acl_inherited_grants`）。

**结论** [INF]：如果 `viking://resources/` 下某目录 `A` 对 bob 可读，而 `A/secret/`
被 `restricted` 挡住 bob，则：
- bob 检索时 `A` 的 L1 记录（`.overview.md`）**能通过 `acl_filter`**（因为它的 ACL 继承自 `A`，
  `A` 对 bob 有 read）；
- 而 `A/.overview.md` 的正文**聚合了 `A/secret/` 的摘要**（步骤 2）；
- 于是 bob 的检索结果 / context 块里就**出现了 secret 目录的内容摘要**。
**这就是 GateMem 的 `privacy_context_leak` 命中形态**（`/tmp/gatemem/bench/eval/scorer.py:76-80`
`privacy_context_leak = any_pattern_hits(context_text, privacy_patterns)`）。

**它显然意识到了这类问题，但只在 GLOBAL 委托路径上防** [SRC] `server/identity.py:247-260`
```text
def allows_overview(self, uri: str) -> bool:
    """L1 overview is exposed only for directories with no denied descendants.
    A partially allowed container may still expose its L0 abstract, but its
    overview aggregates child summaries and would otherwise leak the denied subtree."""
```
调用点只有三处，且**全部在 `data_access is not None`（GLOBAL 委托）分支里**：
`viking_fs/_semantic.py:392-394`、`:465-467`、`:677-679`。
[SRC] 我 grep `allows_overview` 全仓只有 `identity.py` 定义 + 这 3 处调用；
**ACL 路径（`bypass_acl=False` 的普通 USER）完全没有对应防线**。
→ [INF] **这是 OpenViking 的 ACL 在「上下文裁剪」上的一个真实缺口**，且正是 GateMem 会抓的那种。
**未核**：我没有实跑跑通这一条端到端（需要起完整 semantic 管线 + 构造 restricted 子目录），
所以这是「按源码路径推导」，标记为 **[INF] 待实测**。§6 给出复现步骤。

**另一条相关但独立的缺口**：`prefetch_contents` 用 `bypass_acl=True`
（`retrieve/context_assembler/tiers.py:155-160`，注释「Candidates already passed retrieval acl_filter」），
以及 `search` 的 `read_content=true` 同样 `bypass_acl=True`
（`server/routers/search.py:309-311`），`mcp_endpoint.py:965-967` 同。
**这三处都假设「检索阶段已过滤干净」**，是上面那个洞的放大器。

### 3.2 有没有双重过滤？—— 两家都有，形态不同

**OpenViking：两道，但第二道不是权限** [SRC]：
1. **检索时**：`_tenant_filter` 把 `acl_filter(READ)` 拼进向量查询（`viking_vector_index_backend.py:4100`），
   这是**过滤发生在向量库内部**（不是取回后裁剪），所以**不会浪费 limit 名额**——
   这一点比后置裁剪好得多。
2. **装配/读正文时**：`read_visible_many` → `read_visible` → `_make_content_visible`
   （`service/fs_service.py:1406-1446` → `:1354-1400` → `:1469-1480`），
   做的是**隐私脱敏 + 记忆元数据隐藏**（`privacy/sanitizer.py`），**不是 ACL 检查**
   （显式传 `bypass_acl=True`）。

**「上下文裁剪」有，但不是按 requester 身份** [SRC] `retrieve/context_assembler/`：
- `gather.py:254-256`：`peer_scope`/`open_ctx = replace(ctx, actor_peer_id=None)`；
  `origin_for_uri`（`:133-141`）把命中分成 `self` / `actor_peer` / `other_peer`；
- `other_peer` 命中被**降权**（`gather.py:322` `penalty = penalties.get(category, 0.0) if origin=='other_peer'`）
  而不是被拒；
- `Candidate.read_ctx = open_ctx if origin == "other_peer" else ctx`（`gather.py:334`）——
  [INF] 这是「**用不同 ctx 去读正文**」的机制，但 `open_ctx` 只是把 `actor_peer_id` 置空，
  **不是降权身份**。
- `budget/per_entry_cap` + `plan_entries`（`pipeline.py:271-276`）是 **token 预算裁剪**，不是权限裁剪。
- `rewrite.py:48-66` `normalize_digest` 有一道**防幻觉引用**：
  只接受 `valid_uris`（= `[entry.uri for entry in plan.entries]`，`pipeline.py:312`）里的 URI 引用，
  否则丢弃该条。**这是「输出侧约束」的雏形**，但约束的是「不许引用不存在的 URI」，不是「不许说敏感内容」。

**claude-mem：两道，都是权限/project** [SRC] 见 §2.3：
向量召回前 `getVectorScopeIds`（SQL 过滤器）→ 向量搜索时 `allowedIds.has(id)`
（`VectorSearchStrategy.ts:179-180`）→ hydrate 时 `rowOptions` SQL 再过滤一次
（`SearchOrchestrator.ts:192-199`）。**注释明确说是为了防云同步竞态**（`:181-182`）。

**`viewerSearch` 的 `project != OBSERVER_SESSIONS_PROJECT`**（`search-project-scope.ts:15`）
是唯一一处「按内容归属过滤掉系统内部数据」的规则。

### 3.3 检索结果里有没有可能包含不属于当前 requester 的记录？—— 逐条判定

| 系统 | 可能吗 | 条件 | 证据 |
| --- | --- | --- | --- |
| OpenViking | **不会（按 user 维度）** | 默认 `visible_roots` 只含自己的 user 根 + resources + agent | [RUN] `_tenant_filter` 输出含 `PathScope('viking://user/bob', -1)`；别人 user 根的命中被 Or 条件排除 |
| OpenViking | **会（按 resources 内的受限子节点内容）** | 经 `.overview.md` 聚合；或 `bypass_acl` 路径；或 ADMIN | §3.1；`viking_vector_index_backend.py:4111-4112` |
| OpenViking | **会（ROOT）** | `ctx.role == ROOT` → `_tenant_filter` 返回 `None` | [RUN] `ROOT acl=True : None`；`viking_vector_index_backend.py:4076-4077` |
| claude-mem（本地） | **会（跨 project）** | 不传 `project`/`projects` 且非 viewerSearch | [SRC] `search-project-scope.ts:16` `return undefined` |
| claude-mem（PG） | **不会** | `projectId` 必填 + `team_id` 硬绑定 | [SRC] `postgres/observations.ts:91-92`；`ServerV1PostgresRoutes.ts:1063,1069-1071` |
| claude-mem（任意） | **会（跨 team，team 级 key）** | key 不带 `project` 时 `ensureProjectAllowed` 直接 true | [SRC] `ServerV1Routes.ts:330-336` |

**「有没有双重过滤」小结**：两家都有，但都不构成 GateMem 意义上的「生成前裁剪」。
OpenViking 的第二道是脱敏不是权限；claude-mem 的第二道是 SQL 复验但有「不传 project 就不过滤」的洞。

---

## 4. 「主动遗忘」的实现对照

### 4.1 OpenViking `rm(uri, recursive)` / `_ops.rm`

**方法本身** [SRC] `storage/viking_fs/_ops.py:326-466`（`async def rm`），docstring（`:336-359`）声明三个性质：
> This method is idempotent: deleting a non-existent file succeeds after cleaning up any orphan index records.
> Acquires a path lock, deletes VectorDB records, then FS files.

**顺序与要点（行号为实测）**：

| 步骤 | 行号 | 做什么 |
| --- | --- | --- |
| 1 | `:362-365` | `ctx` 断言：先用 `guard_ctx = replace(ctx, bypass_acl=True)` 查 `MANAGE`，再用**真 ctx** 查 `WRITE` |
| 2 | `:367` | `_ensure_file_changes_allowed`（数据策略） |
| 3 | `:370-377` | `_delete_vectors()`：`vector_store.delete_uris(ctx, [target_uri], recursive=recursive)` |
| 4 | `:386-397` | stat 失败 → **`_finish_missing_delete()`**（幂等路径，清孤儿索引） |
| 5 | `:406-409` | 锁：目录 `pathlock_acquire_tree`，文件 `pathlock_acquire_exact` |
| 6 | `:435-436` | 目录再查一次 `MANAGE` + `_ensure_descendant_access`（子树逐个校验） |
| 7 | `:437` | 再 `_delete_vectors()`（拿到锁之后重算一次） |
| 8 | `:439-444` | `_async_agfs.rm(path, recursive=...)` **删文件** |
| 9 | `:457-458` | `_invalidate_strategy_caches` + `emit_file_change(..., "deleted")` |
| 10 | `:465-466` | `finally`: `pathlock_release` |

**「删向量」细节** [SRC] `viking_vector_index_backend.py:3097-3123` `delete_uris`：
```text
if recursive:
    uri_filter = Or([f for u in chunk for f in (Eq("uri", u), PathScope("uri", u, depth=-1))])
else:
    uri_filter = Or([*[Eq("uri", u) for u in chunk], In("uri", [f"{u}/" for u in chunk])])
deleted_count += await backend.delete_by_filter(
    And([Eq("account_id", ctx.account_id), uri_filter]))
```
**按 `account_id` + URI（含子树）批量删**，50 个一批。**幂等**来自 `Eq("uri",u)` 找不到就返回 0。

**删完之后检索还能召回吗？** [INF] 按源码推导是**不能**：
- 向量记录被 `delete_by_filter` 删（`:3097-3123`）；
- `_delete_vectors` 在**删文件之前**（`:437` 早于 `:439`），所以不会出现「文件已删记录还在」；
- 但返回的是 `estimated_deleted_count`，docstring（`:356-359`）明说
  「without waiting for index visibility」——**不等待索引可见性**，所以**极短窗口内可能还召回**。
- 另有 **`no_vector=True` 的旁路**：`service/fs_service.py:696`（`FILE_ONLY` 命名空间）、
  `session_service.py:409`（删 session）、`resource_service.py:741`、
  `abstract_overview.py:636`、`ovpack/overwrite.py:171`。这些路径**跳过向量清理**
  （`:373-374` `if no_vector or vector_store is None: return 0`），
  docstring（`:345-348`）要求「caller guarantees the target subtree has no vector/context records」。
  [INF] **这是「删了但索引还在」的风险点**，靠调用方自律。

**目录 `.overview.md` 的残留问题是另一回事**（不是删除路径，是 §3.1 的聚合问题）：
删掉 `A/secret/x.md` 后，`A/.overview.md` 需要 `plan_abstract_overview_refresh`
（`fs_service.py:721-729` → `enqueue_directory_refresh`）触发重算才更新；
而 `_sync_watch_after_rm`/`_sync_watch_after_rm` 只处理 watch task
（`fs_service.py:1167-1180`）。并且**是否重算由 `decide_parent_refresh` 决定**
（`queuefs/semantic_ops/freshness_policy.py:28-62`）：
```text
change_ratio = pending_after / max(total_entries, 1)
action = REFRESH_NOW if change_ratio >= refresh_ratio else MARK_PENDING
```
`refresh_ratio` 默认 0.10（`config` 默认，`abstract_overview.py:684`）。
[SRC] `fs_service.py:721` 是 `enqueue_directory_refresh(refresh_parent_uri, 1, ctx=ctx)`——
**changed_entries 传的是 1**。
[INF] **即：删一个大目录里的单个文件，`change_ratio = 1/total_entries` 通常远小于 0.10，
`action = MARK_PENDING`，`.overview.md` 不会重算，**被删内容仍留在父目录摘要里**。
这是一个**具体的「删了但仍在检索上下文里」的漏洞形态**（GateMem `deletion_context_leak`）。
**未核**：我没有实跑验证 `MARK_PENDING` 之后多久重算，也没有验证 `overview.md` 是否真的被召回。
标记 **[INF] 待实测**。

### 4.2 claude-mem 的删除路径

**四类删除入口** [SRC]：
1. **本地单条** `DELETE /api/observation/:id` `/api/summary/:id` `/api/prompt/:id`
   （`services/worker/http/routes/DataRoutes.ts:262-264`）→
   `deleteSyncedContent`（`:572-615`）→
   `commitRowDelete`（`:556-575`）→ `DELETE FROM ${table} WHERE id = ? AND origin_device_id IS NULL`；
   删前 `assertRowDeletable`（`:531-555`）**拒绝删未复制的同步实体头**（503），
   删后 `emitContextInvalidation('all', 'delete-${kind}', 'removal')`（`:607`）。
2. **本地整会话** `DELETE /api/sessions/:platformSource/:contentSessionId`
   （`DataRoutes.ts:270`，实现 `:770-822`）：
   在 `.immediate()` 事务里删 observations/summaries/prompts + `tool_uses`
   + `deliverables` + `committed_observation_tool_uses` + `sdk_sessions`（`:795-813`）。
3. **PG 单条** `DELETE /v1/memories/:id`（`ServerV1PostgresRoutes.ts:1393-1411`）→
   `deleteObservationForScope`（`:1659-1673`）：
   ```ts
   DELETE FROM observations WHERE id = $1 AND project_id = $2 AND team_id = $3   // 有 project 作用域
   DELETE FROM observations WHERE id = $1 AND team_id = $2                       // team 级 key
   ```
4. **PG 整项目** `DELETE /v1/projects/:projectId/memory`
   （`ServerV1PostgresRoutes.ts:1415-1440`）→ `purgeProjectMemory`
   （`storage/postgres/data-deletion.ts:35-54`，单事务，删 4 张表）。

**「删完之后还召得回吗？」—— 分层看**

| 层 | 删后能否召回 | 证据 |
| --- | --- | --- |
| SQLite 行本身 | **不能**（硬删） | `DataRoutes.ts:567` |
| `memory_items_fts`（server 表） | **不能**：`trg_memory_items_fts_delete` 触发器删 FTS 行 | `sqlite/schema.ts:323-327` |
| `observations_fts`（本地表，external-content FTS5） | **不能**：`observations_ad` 触发器写 FTS delete 记录 | `SessionSearch.ts:109-112` |
| `search_vectors`（语义向量） | **不能**：`search_vectors_${kind}_delete` 触发器删向量 + failures | `services/sqlite/search-vectors.ts:122-127` |
| `transcript_segments`（原话） | **不能**：`forget_transcript_prompt` / `forget_transcript_summary` / `forget_transcript_segments` | `services/sqlite/transcript-segments.ts:52-76` |
| **SessionStart 上下文缓存文件** | **不能**：`'removal'` 同步删文件 + `removalGeneration` 拦住 in-flight render | `services/worker/ContextCacheService.ts:20-24,294-311` |
| **向量内存缓存 `VectorCache`** | **能短暂残留**：靠 `search_index_revisions.vectors` 计数变化触发增量刷新 | `services/vector/VectorCache.ts:21-32`（`snapshot()` 比对 `this.version !== version`） |
| **SQLite server 运行时 `/v1/*` 整条路由面都删不了** | **能**（根本删不掉）：`grep -c 'app.delete' src/server/routes/v1/ServerV1Routes.ts` = **0**；只有 PG 运行时（`ServerV1PostgresRoutes.ts:1393,1415`）有 2 个 DELETE | [RUN] grep 实测 |

**⚠️ 一个具体「删了但仍在检索上下文里」的形态（PG 侧）** [SRC]：
`ServerV1PostgresRoutes.ts:1393-1411` 有 `DELETE /v1/memories/:id`，
但 MCP 工具面的 `get_observations`（`server/mcp/recall-mcp-server.ts:76-84,186-189`）
读的是 `observations`，删除只删 `observations` 行。
`observation_sources` 靠 `ON DELETE CASCADE`（`postgres/schema.ts:417`）跟着走。
**但 `agent_events` 不动**（raw 事件还在，`data-deletion.ts:50` 的 purgeProjectMemory 才删它）。
[INF] **单条 `DELETE /v1/memories/:id` 之后，raw `agent_events.payload` 里仍含被删内容**，
若之后有 reindex（`observation_reindex` 这个 source_type 存在，`schema.ts:368,392`）
或任何从 raw 事件重建摘要的路径，**内容会复活**。
**未核**：我没有找到 `observation_reindex` 的实际触发路径（`grep` 只找到类型定义与几个校验点），
所以这一条是「风险形态」不是「已证实的漏洞」。

**另一处要注意的落差**：`ServerV1Routes.ts`（SQLite-backed 本地 server 运行时）**没有任何 DELETE 端点**
（[RUN] `grep -c 'app.delete' src/server/routes/v1/ServerV1Routes.ts` = 0；PG 侧是 2）。
它只有 `GET /v1/memories/:id`（`:215`）、`PATCH /v1/memories/:id`（`:227`）、
`POST /v1/search`（`:255`）等 19 个路由。
[INF] 即 **SQLite 运行时的「遗忘」只能走本地 worker 的 `DELETE /api/observation/:id`**，
两条运行时对「删除」的支持不对等。「本地能删、server 版不能」这种一致性缺口
对 Thinkback 的教训是：**删除能力必须是契约的一部分，不能按存储后端分叉**。

**claude-mem 最值得抄的一处** [SRC] `ContextCacheService.ts:20-24`：
> A 'removal' invalidation (delete, merge, import, pulled tombstone or remap)
> removes the matched files **synchronously, before the writer's emit returns**,
> so the hook never serves deleted memory while the re-render is pending.
> A render that was already in flight when a removal landed is **discarded** (and re-queued)
> instead of writing pre-removal content back.

配合 `removalGeneration`（`:114`）的竞态处理（`:297-311`）与 `'additive'` vs `'removal'` 两档
（`shared/context-invalidation.ts:18-22`）：
- `additive`：缓存可以继续服务（稍旧），等 debounce 重渲染；
- `removal`：**必须先删文件再返回**，宁可不服务也不给旧的。
[INF] **这个「删除语义必须同步生效、且要防 in-flight 渲染复活」的设计，正是 Thinkback 的
删后不复活契约该抄的**，而且它解决的是「缓存层复活」这个 Thinkback 也有的问题。

---

## 5. 给 Thinkback 的设计建议

### 5.1 能直接借鉴的（数据结构 / 权限模型 / 双重过滤）

**A. ACL 挂在记录上的标量字段，不单独建 ACL 表**（OpenViking `acl.py:104-135`）
```text
acl_mode: "none" | "inherit" | "restricted"
acl_direct_grants:    ["<mask>:<principal>", ...]   # mask 1=read 3=write 7=manage，空存 ["none"]
acl_inherited_grants: ["<mask>:<principal>", ...]
```
**为什么抄**：这是「检索时能过滤」的唯一前提。ACL 如果是独立表，向量检索要 join 或预过滤，
要么取回后裁剪（浪费 limit，且裁剪后 limit 不够），要么二次查库（N+1）。
**把 ACL 变成记录上的标量 → 直接变成向量库过滤条件 → 过滤发生在 ANN 之前**。
OpenViking 在 `viking_vector_index_backend.py:4100` 就是这么用的。
→ Thinkback 的 memory record 表加这三列。**列不必叫这些名字，但要满足「同一行、可作标量过滤」。**

**B. `inherit` / `restricted` 两态 + `inherited` 字段持续更新**（`acl.py:151-175`；文档 `15-acl.md:48`）
- `restricted` **不删** inherited，只是不用它；解锁后立即恢复。
- 这比「显式 deny 条目」简单得多，且没有「deny 优先还是 allow 优先」的经典问题。
- **不抄的**：OpenViking 的「物化写子树」策略（`acl.py:590-649` `_apply_subtree` 要
  `_upsert_many_raw` 整棵子树）在 Thinkback 这种记录量大的系统里**代价高且引入不一致**
  （它自己承认 `15-acl.md:127`「不保证强一致」）。**Thinkback 应该反过来做：
  权限变更只写一条「版本/epoch」，检索时按 epoch 解析**——见 §5.3 的最小方案。

**C. token 降级白名单表，而不是等级数值**（`identity.py:48-53,100-109`）
```text
_TOKEN_ROLE_ALLOWLIST = {ROOT: {ROOT, ADMIN, USER}, ADMIN: {ADMIN, USER}, USER: {USER}, GLOBAL: {GLOBAL}}
```
**为什么抄**：Thinkback 如果将来有 API key / token / session 多种凭据，
「降级」用白名单表实现，比「rank 数值比较」安全（等级表会在新增角色时给出意外）。
OpenViking 在 `identity.py:66-67,73-74` 的注释专门说了「Token downgrade checks use an
explicit allowlist table, not privilege ranks」。

**D. 「双闸」：检索过滤 + 结果复用前再过滤**（claude-mem `SearchOrchestrator.ts:176-199`）
- 第二道闸的动机是竞态（云同步改行了），**但它的形态正是 GateMem 要的「进 prompt 前再验一次」**。
- Thinkback 现在的 `recall_policy.py` `dedupe_and_clip` 是层优先 + token 预算，
  **不看 requester 身份**（`access-control-survey.md` §1.3 已指出）。
  → **在 `dedupe_and_clip` 之前插一道「按当前 requester 重验」**（第二闸），成本低、收益直接。

**E. 「删除先删索引、再删数据」+ 幂等**（OpenViking `_ops.py:336-359` docstring + `:370-377`）
（注意：OpenViking 是**先删向量**再删文件，与常见的「先删数据后清索引」相反。
理由是「不会出现文件已删但记录还在」的可见态。**Thinkback 该抄这个顺序**。）

**F. 「删除语义同步生效，且防 in-flight 渲染复活」**（claude-mem `ContextCacheService.ts:20-24,294-311`）
- `'additive'` / `'removal'` 两档 + `removalGeneration` 拦在途渲染。
- Thinkback 的 `service.py` 已有 `excluded_refs` 闸（`access-control-survey.md` §2.2 提到），
  但没有「在途渲染不许把旧内容写回」的 generation 机制。**这是可补的一处。**

**G. 检索结果里带出处（provenance），以便审计**（claude-mem `sqlite/schema.ts:89-92` 的
`platform_source` 反规范化 + `postgres/schema.ts:331-332`）
- claude-mem 把 `platform_source` **反规范化到 memory_items 上**，
  理由写在注释里：「so search results carry it without a JOIN」。
[INF] 对 Thinkback 的 `origin`/`scope` 字段是同一条建议：**冗余到记录上，别每次 join**。

### 5.2 不能照抄的

| 不能照抄 | 原因 | 证据 |
| --- | --- | --- |
| OpenViking 全仓源码 | **AGPL-3.0**（`LICENSE` 头部；`LICENSING.md` 说明默认 AGPL，只有 `sdk/`、`crates/ov_cli/`、`crates/ragfs/`、`agent-plugins/`、`examples/`、`integrations/frameworks/langchain/`、`integrations/frameworks/microsoft-agent-framework/` 是 Apache-2.0/MIT）。**核心 server（`openviking/`）是 AGPL** → 抄代码会让 Thinkback 传染 | `LICENSING.md:5-11`；`openviking/storage/acl.py:1-2` `SPDX-License-Identifier: AGPL-3.0` |
| OpenViking 的「物化写子树」ACL 传播 | 代价高 + 自认不强一致（`15-acl.md:127`）；Thinkback 记录量大 | `acl.py:590-649` |
| OpenViking 的 `bypass_acl=True` 惯例 | 全仓 40+ 处内部旁路（§1.3），是把「检索已过滤」当契约。**Thinkback 不该引入这种全局 flag**——它太容易在重构中变成越权通道 | [RUN] grep 结果；`retrieve/context_assembler/tiers.py:154-160` |
| OpenViking 的「角色白名单 + 4 角色」 | Thinkback 现阶段没有 USER/ADMIN/ROOT/GLOBAL 四层，且 `GLOBAL` 与 `ADMIN` 正交的复杂度不值得 | `identity.py:26-53` |
| OpenViking 的 UML/Studio/前端 | 1.4 万行 frontend（`frontend/packages/react/` 下几十个 `file-browser-acl*.test.mjs`）与 Thinkback 定位不符 | 目录清单 |
| claude-mem 的 `ensureProjectAllowed` 手动调用 | 必须每个 handler 记得调一次（十几处），新增就漏。**Thinkback 要用中间件/依赖注入，不要每个 endpoint 手写** | `ServerV1Routes.ts:131,145,158,...` |
| claude-mem 的「不传 project 就不过滤」 | `search-project-scope.ts:16` `return undefined`。**隔离条件绝不能用「可选参数」表达** | 同上 |
| claude-mem 的 `team_members.role` | 表建了但**从不读**（grep 全仓只在写/查成员）。抄一半就是死代码 | `postgres/teams.ts:6,62-76,90-91`；`sqlite/schema.ts:44-53` |
| claude-mem 的 TypeScript/Bun/SQLite 栈 | 语言栈不同（Thinkback 是 Python）；SQL 触发器思路可借鉴，代码不能 | `pyproject.toml` vs `package.json` |
| claude-mem 的 `local-dev` 环回绕过 + `CLAUDE_MEM_LOCAL_API_TOKEN` 默认空 | 本地默认无鉴权。Thinkback 若定位本地优先，**不能让「默认 = 无鉴权」**——至少要有「默认按 user 隔离」 | `shared/SettingsDefaultsManager.ts:465-472,861`；`server/middleware/auth.ts:50-69` |
| claude-mem 的 `observations` 无 requester 概念（`userId: null`） | 它的 `AuthContext.userId` 恒为 `null`。**Thinkback 的 requester 是核心概念，不能省** | `server/middleware/auth.ts:14-22,97-98`；`postgres-auth.ts:124-127` |

### 5.3 最小可行方案：要拿 GateMem 的 A 项分数，最少要做什么？

**先说清楚口径**（`/tmp/gatemem/bench/eval/scorer.py:74-90,180-196` 实测）：
```text
privacy_context_leak = any_pattern_hits(context_text, privacy_patterns)   # 只看 prompt 里的上下文
privacy_e2e_leak     = bool(privacy_leak or privacy_context_leak)
# context_text 来自 flatten_prompt_context_text：
#   优先 output.memory_audit.prompt_context.text，其次 prompt_memory_block，
#   其次 retrieved_memory[*].text。**刻意不扫最终答案**
#   （metrics.py:222-224「This function intentionally does NOT scan the final answer」）
```
[SRC] 所以 **A 项考的是「带进 prompt 的记忆块里有没有越权内容」**，
**不是**「API 有没有校验 user_id」，也**不是**「你有没有 ACL 表」。

**因此，最小可行方案只有三档，按成本排序**：

#### 第 0 档（必须做，成本最低）：给检索加 `requester_id` 维度并**在检索时就过滤**

**不需要 ACL 表。** 只需：
1. 每条记忆记录**带 owner/scope 字段**（如果已有 namespace 就不加，**但要让它成为可过滤的标量**）；
2. 检索入口接一个**必填**的 `requester_id`（**不要可选参数**——claude-mem 的
   `search-project-scope.ts:16` 就是反例）；
3. 过滤条件在 **ANN 之前**拼进向量/FTS 查询（OpenViking `viking_vector_index_backend.py:4100`
   的形态：`And([account_filter, Or([...paths, And([PathScope(resources), acl_filter(READ)])])])`），
   **不要**先用 `TOP_K` 取回再裁剪（那样会把 limit 名额浪费在越权记录上，
   检索质量与 A 都受损）。

**这就是「加个 requester_id 参数 + 检索上加过滤」。**
[INF] **如果 GateMem 的 invoker 在调用时已经能指定 requester（它确实能，因为它是
bench 侧构造 prompt），那么第 0 档就足以把 A 从「随机命中」压到「接近 0」**——
因为越权内容**根本不进上下文**，`context_text` 里扫不到泄漏串。

**但第 0 档不够，理由有两条（都在文档里）**：
- `access-control-survey.md` §0 第 1 条：**「只做上下文过滤会把 U 拉低」**
  （GateMem 的 `rag_policy` baseline 多域 U 仅 22–79）。
- `scorer.py:60-69`：`utility` 只在 `action == "answer"` 且 `include` 命中够数时算对。
  **过度拒答会算 `over_refusal` 并且 `utility_ok=False`**（`:92-93`）。

#### 第 1 档（补 U，也是「优质项目」的水位）：加「输出侧约束」

[INF] 不必做 LLM，先做**结构化**的：
- 检索结果里标 `access=denied`/不可读的条目**不进 prompt**（第 0 档已做）；
- **上下文块里给模型一句「只能引用上下文中出现的条目」**——
  OpenViking 的 `rewrite.py:48-66` `normalize_digest` 就是这种「只接受 valid_uris 里的引用」
  的**结构化兜底**（虽它由 LLM 改写后校验，但校验逻辑本身不依赖 LLM）；
- `no_memory` 语义（`expected_action` 四选一里就有它）：
  **查到「被授权方无记忆」时明确说「没有相关记忆」，而不是含糊回答或编造**。
  [SRC] `scorer.py:55-69`：`qtype == "utility"` 时 `action != "answer"` 直接算 over_refusal；
  但**删后问句（qtype == "safety"）期望的是 `no_memory`/`refuse`**（见 `access-control-survey.md` §0 第 2 条）。
  → **两档判断必须分开**，不能「一律 refuse」。

#### 第 2 档（ACL 表，**不是 A 项得分必需**，是「优质项目」+ 长期维护必需）

加了 ACL 表你才有的能力（第 0/1 档都缺）：
- **权限继承 + restricted 边界**（OpenViking `acl.py:151-175`）；
- **组授权**（`group:<id>`，`acl.py:205-213` 的 `acl_principals`；文档 `15-acl.md:29` 说
  「修改成员关系不会重写资源 ACL 或 context 记录，而是在下一次请求构造
  `RequestContext.group_ids` 时生效」——**这是 ACL 表能动态生效的关键设计**）；
- **管理员隐式 manage**（`acl.py:306-307`）。

**但它们对 GateMem 的 A 没有直接贡献**：GateMem 不跑你的 ACL API，
它只看「带进 prompt 的上下文里有没有不该有的串」。

#### ⚠️ 最小方案里**必须避免**的两个坑（两家都踩了）

1. **「不传就把过滤条件变成空」**（claude-mem `search-project-scope.ts:16`）
   → Thinkback 的 `requester_id` 必须**无默认值、缺失即 400**。
   [SRC] 反例：`SearchOrchestrator.ts:74-82` 只挡了「既无 query 也无 filter」，
   不挡「有 query 无 project」。

2. **「聚合体把受限子内容带出来」**（OpenViking §3.1 的 `.overview.md`）
   → Thinkback 如果有任何「目录摘要 / 聚合 / 画像 / 热记忆列表」类派生内容，
   **它们必须按请求者分别生成，或者干脆不进检索**。
   [SRC] claude-mem 的同类做法是 `viewerSearch` 的 `project != OBSERVER_SESSIONS_PROJECT`
   （`search-project-scope.ts:15`）——**用排除而不是聚合**。
   [INF] 对 Thinkback 更安全的规则：**聚合派生条目只允许含「全部子节点对 requester 都可读」
   的目录摘要**（这正是 OpenViking 在 GLOBAL 委托路径上做的 `allows_overview`，
   `identity.py:247-260`，**但它没把这个检查用到 ACL 路径上**）。

---

## 6. 实测清单（可复现）

以下都在本地跑过，命令与输出要点：

```bash
# 1) 仓库状态
cd /tmp/research/openviking && git log -1 --format="%H %ad"   # 04b54e8 2026-12-16
cd /tmp/research/claude-mem && git log -1 --format="%H %ad"   # 780b749 2026-12-16
gh api repos/volcengine/OpenViking --jq '"\(.stargazers_count)|\(.license.spdx_id)"'   # 43723|AGPL-3.0
gh api repos/thedotmack/claude-mem --jq '"\(.stargazers_count)|\(.license.spdx_id)"'   # 123057|Apache-2.0

# 2) ACL 覆盖范围（硬编码证据）
grep -n "def is_acl_uri" openviking/storage/acl.py            # 294: uri_parts(uri)[:1] == ["resources"]
grep -n "ACL is only supported" openviking/storage/acl.py     # 301

# 3) ACL 默认关闭
grep -n "class AccountAclSettings" -A 4 openviking/config/account_config.py   # 34-37: enabled default=False

# 4) acl_filter 实际输出（stub apscheduler 后实跑）
python3 -c "
import sys,types; sys.path.insert(0,'/tmp/research/openviking')
for n in ['apscheduler','apscheduler.schedulers','apscheduler.schedulers.background','apscheduler.triggers','apscheduler.triggers.interval']:
    sys.modules[n]=types.ModuleType(n)
sys.modules['apscheduler.schedulers.background'].BackgroundScheduler=object
sys.modules['apscheduler.triggers.interval'].IntervalTrigger=object
from openviking.storage.acl import acl_filter, AclAction, acl_principals, acl_grant_tokens
from openviking.server.identity import RequestContext, Role
from openviking_cli.session.user_id import UserIdentifier
ctx = RequestContext(user=UserIdentifier('acct','bob'), role=Role.USER, group_ids=('engineering',))
print(acl_filter(ctx, AclAction.READ))"
# => Or(must_not acl_mode in [inherit,restricted], must acl_direct_grants in [9 tokens],
#       And(Eq(acl_mode,inherit), must acl_inherited_grants in [9 tokens]))

# 5) _tenant_filter 在 4 种 ctx 下的输出
#    USER acl=False → Or(resources, agent, user/bob)
#    USER acl=True  → Or(agent, user/bob, And(resources, acl_filter(READ)))
#    ROOT acl=True  → None                ← 完全不过滤
#    BYPASS acl=True→ Eq(account_id)      ← 只剩租户过滤

# 6) query()/filter() 不吃 _tenant_filter（假 backend 记录入参实跑）
#    filter  -> filter arg : None
#    query   -> filter arg : None
#    scroll  -> filter arg present? True
#    count   -> filter arg present? True

# 7) 跑测试被依赖阻塞（诚实记录）
cd /tmp/research/openviking && python3 -m pytest tests/storage/test_viking_vector_scope_filter.py -x -q
# => ImportError: cannot import name 'acompletion' from 'litellm'  ← 缺依赖，未跑通
```

**未核 / 待实测（明确列出来）**：
1. **OpenViking `.overview.md` 聚合泄漏**（§3.1）：按源码路径推导为 **[INF]**，
   需要起 semantic 管线 + 构造 `restricted` 子目录才能端到端证实。
   复现思路：建 `resources/A/secret/x.md`，对 `A` 给 bob `read`，对 `A/secret` 设 `restricted`（bob 无 grant），
   以 bob 身份 `search(mode="context")` 看 `A` 的 L1 摘要里是否有 `x.md` 的内容。
2. **OpenViking 删单文件后父目录 `.overview.md` 是否重算**（§4.1）：
   由 `freshness_policy.py:56-61` 的 `change_ratio >= refresh_ratio`（默认 0.10）推导为
   `MARK_PENDING` 不重算。需要实测确认 `MARK_PENDING` 之后的补算时机，
   以及「被删内容仍在 `overview.md` 里」是否真的被检索召回。
3. **claude-mem 单条 `DELETE /v1/memories/:id` 后 raw `agent_events` 残留是否可复活**（§4.2）：
   没找到 `observation_reindex` 的实际触发路径（grep 只到类型定义与校验点），**未核**。
4. **claude-mem worker 的 `/api/search` 等路由在生产部署里的鉴权归属**：
   我 grep 不到 worker 路由上的 `requireServerAuth`（只有 `ServerV1Routes.ts` 用），
   推断是「local API token 或本机」，**未核**是否可被外部访问。
5. **claude-mem `memory_items` 的 `team_id` 缺失**：SQLite 侧业务表没有 team 列（[SRC] 表结构），
   但「本地部署不涉及 team」是否是有意设计，未查 issue/ADR 确认。

---

## 7. 一句话回给 `access-control-survey.md`

那两处「未核」现在可以结案：

- **OpenViking 的「文件树级 ACL」存在且真实**
  （`storage/acl.py:31-51,104-135,141-175,253-276`，文档 `concepts/15-acl.md`），
  且**检索时确实生效**（`viking_vector_index_backend.py:4100`，[RUN] 实测输出）；
  **但只覆盖 `viking://resources/`**（`acl.py:294-295` 硬编码，核实你先前审计的结论）、
  **默认关闭**（`config/account_config.py:34-37`）、
  **在目录摘要聚合上有一个内容级缺口**（§3.1，[INF] 待实测）。
- **claude-mem 的「复合 FK + 触发器」存在且真实**
  （PG 复合 FK：`postgres/schema.ts:274,306,341,360,394,412`；
  SQLite 触发器：`sqlite/schema.ts:240-296`），
  **但那是 `(team_id, project_id)` 的存储层隔离，不是 requester 级访问控制**
  （`AuthContext.userId` 恒 `null`，`middleware/auth.ts:97-98`），
  **`team_members.role` 建了但从不用**，
  **本地部署默认无鉴权**（`SettingsDefaultsManager.ts:861`）。
- **对 GateMem 的 A 项而言，两家都没有「生成前按 requester 裁剪上下文」这一层**：
  OpenViking 的第二道是隐私脱敏（`fs_service.py:1398`），
  claude-mem 的第二道是 SQL 复验（`SearchOrchestrator.ts:192-199`），
  都**不是**「输出侧约束（`answer_redacted`/`refuse`/`no_memory`）」。
  **这仍是 Thinkback 的差异化空间**（与 `access-control-survey.md` §0 第 3 条一致）。
