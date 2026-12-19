# 擦除证明的扫描器独立可运行；核对者不需信任 Thinkback

**Status:** implemented
**验收测试:** `tests/unit/test_erase_proof.py`; `tests/unit/test_erase_backend_verification.py`; `tests/script/real_mem0_erase_verification.py`

「可证明的擦除」要名副其实，扫描逻辑必须**独立可运行**：核对者拿着证明，
自己跑一遍扫描，对照散列，就能判断「原文是否真的不在那里」——
**不需要信任 Thinkback 的服务**。

当前实现的扫描器跑在服务进程内，且**五个位置里只有一个是真扫的**
（`local_index` 是硬编码常量）。这不构成自证，因此本条把它改造成独立件。

## 背景

### 1. 「可证明」目前是自证

ADR-0020 §3 声称「核对者不需要信任 Thinkback」。但实测（ADR 一致性评审 §2）：

| 扫描位置 | 结论来源 | 真扫？ |
| --- | --- | --- |
| `vector_store` | `_residual_backend_ids` 逐条点查 | ✅ |
| `engine_history` | `purged` 字典的**计数**（引擎说清几行就信几行） | ⚠️ |
| `local_index` | **硬编码常量**（根本没查） | ⚠️⚠️ |
| `backups` | 硬编码，**永远扫不了** | ⚠️ |
| `engine_messages_other_sessions` | 硬编码 | ⚠️ |

**⇒ 散列只能证明「删的是那段内容」，不能证明「别的地方没有」。**

### 2. 但「可证明」的合规必要性被证伪了

**GDPR 第 17 条** 与 **PIPL 第 47 条** 要求的是「删除」或「**停止除存储外的处理**」这个**结果**，
以及「响应请求并记录」这个**过程**——**没有任何一条明文要求出具第三方可复核的删除证明**。

PIPL 第 47 条原文（2026-12-16 取）：

> **法律、行政法规规定的保存期限未届满，或者删除个人信息从技术上难以实现的，
> 个人信息处理者应当停止除存储和采取必要的安全保护措施之外的处理。**

**⇒ Thinkback 的第四档（`backup_expiry`）说的是「我们删了，但备份里可能还有」，
**不是** PIPL 第 47 条要求的「停止除存储外的处理」——
后者是一个尚未存在的状态（见 ADR-0026）。**

**⇒ 「可证明」的价值定位改为：信任特征 + 差异化能力**（源码审计显示无一对手实现；
⚠️ 那是静态源码审计，不是运行时实测），
而不是合规义务。这降低了它的紧迫性，**但没有降低它的价值**——因为
「数据在哪、还在不在、有没有残留」正是出事故时唯一要回答的问题。

### 3. 市场侧：整条链上没人把「删除证明」做成产品

| 证据 | 结论 |
| --- | --- |
| mem0 定价页 Custom 层：`SSO, audit logs and SLA` + `On-prem deployment` | 治理是清单项 |
| Hindsight Cloud 按操作计价，无治理项 | 同上 |
| memU `CONTRIBUTING.md`：`SSO, RBAC, audit logging` 列为 Medium 未实现 | 同上 |
| **claude-mem（12.3 万★）`docs/ip-boundary.md`**：DLP / policy engine / Enterprise audit log UI / SSO 列为 **"Reserved commercial/private areas"** | 连 12 万★ 的项目都把治理当企业版清单项 |
| **社区项目 `0xSero/anthropic-gdpr-toolkit`（118★，CC0，2026-12-10 活跃；owner 是个人账号 `0xSero`，**不是 Anthropic 官方仓库**）** | 整个生态里能找到的只是**法律模板 + 人工流程编排，没有自动化的删除证明** |
| DSAR 自动化的开源生态：最高 117★，`ethyca/fidesops` 停更于 2022-11 | 无成熟件 |

**法律模板有、自动化没有。**

## 决定

### 1. 扫描器做成独立可运行的件，与服务同源不同进程

**形态**：一个 CLI（或独立入口），与 Thinkback 服务**共享同一份扫描实现**，
但**独立进程运行**，接收「目标范围 + 期望的散列」，输出「扫描结论」。

```
$ thinkback-verify-erase --scope user-1/ns --expect salt:digest
vector_store        not_found   (0 residual)
engine_history      not_found   (0 residual)
local_index         not_found   (0 residual)
backups             not_scannable
exit: 0
```

**同源不同进程**的理由：扫描逻辑必须与服务**共用**（否则两边判定会漂移），
但必须**能被第三方独立调用**（否则仍是自证）。

### 2. 扫描结论必须可被第三方复算

每条结论要带**足够复现的信息**：

| 结论 | 必须带 |
| --- | --- |
| `not_found` | 扫描的**范围定义**（哪些存储位置、按什么谓词）、扫描时刻、扫描器版本 |
| `found` | 残留条数 + 残留的散列（**不含量本身**） |
| `not_scannable` | **为什么扫不了**（后端不支持 / 无权限 / 位置不可达） |

**「扫不了」必须是显式结论**，不是省略。省略会让读者以为「扫过了，没找到」。

### 3. 五个位置的诚实口径

| 位置 | 扫描方式 | 能否真扫 |
| --- | --- | --- |
| `vector_store` | 按 ID 逐条点查 | ✅ |
| `engine_history` | 查引擎侧历史表里该 scope 的行数 | ❌ **现在只信 `purge_history` 返回的计数**（`service.py:3065-3070` 读 `purged['history']` 就写 `NOT_FOUND`）——**需要引擎暴露按 scope 计数的接口（尚未存在）** |
| `local_index` | 查本地索引表该 scope 的行数 | ❌ **当前是硬编码 `NOT_FOUND`**（`service.py:3079-3083` 直接写死「已随擦除删除」，没查过）——**要改** |
| `backups` | 服务管不到 | ❌ **永远 `not_scannable`** |
| `engine_messages_other_sessions` | 查同 scope 其他会话的消息行数 | ✅（需引擎支持按 session 计数） |

**`backups` 永远是 `not_scannable`** —— 这不是缺陷，是事实。
它**必须出现在证明里**，因为「原文可能在备份里」正是第四档要说的事。

### 4. 证明的等级要说清

`EraseProof` 增加一个字段，声明**这次证明的强度**：

| 等级 | 含义 |
| --- | --- |
| `service_attested` | 服务自报，扫描在服务进程内完成（**当前状态**） |
| `independently_verifiable` | 扫描器可独立运行，核对者可自己复算（**目标状态**） |

**服务自报时不能写成「可证明」**——那会让「可证明」这个词贬值。

### 5. 散列按位置分桶（承接 ADR-0020 复核 B-3）

已经在 `domain/proof.py` 实现：`ContentDigest(location, digest)`。
向量库里是**抽取后的事实**，L1 轮次里是**用户原话**——
**第三方拿向量库里被删掉的内容去验，必须对得上那一桶**。

## 代价

- **要改引擎接口 —— 而这不是「可能要」，是「现在就没有」**：
  `engine_history` 与 `engine_messages_other_sessions` 需要「按 scope 计数」的能力，
  而 mem0 的 `purge_history` 只返回删除行数，**不提供查询**。
  更进一步：当前适配层的 `point_lookup` 与 `erase` **在引擎侧根本不校验 scope**
  （`src/thinkback/memory/backends/mem0_adapter.py` 的注释自己写着
  「mem0 的 `get` 不接受 scope 参数（它按 ID 全局查），所以这里的 `scope`
  只用于接口一致性」）——
  **⇒ 「按 scope 计数」是一个尚未存在的能力，不是改一下就有。**
  这要求引擎适配层新增方法（ADR-0016 第 3 步的端口扩展），且可能要求 mem0 侧配合。
- **客户端约定要复杂**：独立扫描器要能连上引擎侧历史表——而那在进程本地文件里
  （mem0 的 `history.db`）。**⇒ 扫描器与服务必须同机**，或共享卷。
  这限制了「第三方在别处复算」的可能——**诚实地说：这是「同源可复算」，不是「异地可复算」**。
- **证明等级从 `independently_verifiable` 起步成本不低**：上面两条是真成本。
- **商业价值下调**（§2.2）：它是信任特征，不是合规义务——
  **卖点的措辞要改**，但技术方向不变。

## 验证

- **扫描器可独立运行**：不启动 Thinkback 服务，只跑扫描器，能得出与证明一致的结论。
- **扫描器与服务结论一致**：同一范围，两者扫描结论相同（防漂移）。
- **`not_scannable` 不被省略**：证明里必须列出扫不了的位置与原因。
- **`local_index` 真的查了**：改掉硬编码后，未删除的行会让结论变 `found`。
- **证明等级如实**：服务自报时 `service_attested`，不写成可独立验证。
