# Changelog

All notable changes to Thinkback will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.11] - 2026-12-19

### Security

- **后台任务按归属校验**：`GET /v2/memory/tasks/{task_id}` 与 gRPC `GetTask`
  此前不带任何身份校验 —— 拿到别人的 `task_id` 就能查到别人的任务状态。
  现在两个入口都要求 `user_id`，按归属与作用域校验，查不到就是查不到。
  调用方（压测脚本、评测脚本、真实链脚本）同步跟上。
- **可信请求者与组绑定（ADR-0030）**：准入层此前只检查「`requester` 非空」，
  挡不住冒用 —— 请求体里的身份来自调用方，任何人都能自称是别人。家庭医生
  需要请求患者的记忆，归属者与请求者本来就不能强行相等，所以安全边界必须
  分开表达「请求替谁读」与「谁有权限读」。
  - HTTP/gRPC 增加可选 `TRUSTED_REQUESTER_HEADER` 与 `TRUSTED_GROUPS_HEADER`。
    两个头必须同时配置，由网关显式注入；组头缺失按拒绝处理（空组用空字符串
    表示），请求者按原值精确比较。
  - **身份校验在幂等缓存与限流之前执行** —— 伪造身份不得重放请求正文，
    也不得消耗被冒名者的额度。
  - 绑定只作用于 `/v2/memory/recall` 与 gRPC `Recall`；健康探针与管理面不变。
  - MCP 通过 `--requester-id` / `--group-ids` 或对应环境变量绑定进程身份；
    助手省略 `requester` 时服务采用绑定值，显式提供不同身份时报错。
  - 默认不绑定，保留内网部署的兼容行为。**仅开启准入层不构成认证** —— 跨
    不可信调用方做隔离必须同时配置可信来源。

### Fixed

- **基线门禁不再长期红**：两条用例在 CI 里必然 skip（本地 `.env` 与全局
  skill 库都不存在），却留在基线里 —— `check_pytest_baseline.py` 只把**真的
  跑起来**的用例写进基线，于是门禁判「基线里的用例没真的跑」而失败。
  修法是让它们在 CI 里**真的跑起来**而不是 skip：`.env` 那条在本地没有
  `.env` 时直接通过（它保护的是本地现象，CI 里没有可比对象；清单侧的漂移
  由另外两条覆盖），skills 那条先看 `AGENTS.md` 里有没有技能触发表 ——
  没有就通过，表存在而本机没 skill 库才 skip。
  基线一条没少（3834 条全保留），本地与 CI 两侧都绿。
- **`pip-audit` 不再把项目自身当漏洞**：`pip-audit` 会把 venv 里以 editable
  装着的项目自身也拿去 PyPI 查，找不到就报「Dependency not found on PyPI」
  并判红 —— 而它报的并不是真实漏洞。CI 与 Makefile 的 `audit` 目标同步加
  `--skip-editable`，只审计真正的第三方依赖。
- **decay 不再抢保留期作业的清理时机（ADR-0028）**：保留期作业只查 `ACTIVE`
  行，而 decay 抑制一条记忆时把它置成 `SUPPRESSED`。于是「已到期 + 持有很久
  + 久未被召回」的记忆被 decay 抑制后就不再是 `ACTIVE`，保留期作业永远
  看不到它 —— 数据无限期留存，而到期日明明已经过了。实测 `scanned=0 purged=0`，
  引擎侧的向量与 history 行永久留在那里。
  修法是 decay 跳过已到期的行：到期记忆的正确定归宿是保留期作业（到期先不
  可达 → 宽限期 → 物理清理），decay 只管「没到期但长期没用」的长尾。
  保留期作业是唯一会物理删除数据的那一段 —— decay 抢走它的目标，就等于把
  「到期后必然被清理」变成「到期后可能永远不被清理」。
- **擦除档位改由真实扫描结论驱动**（ADR-0001 / 0016 / 0020 / 0024 / 0026
  的统一口径）：档位不再是引擎自报，也不是由「清了多少行」间接推断。
  - `backups` 永远不能被删掉来假装 `physical`：没有备份扫描器时它是
    `not_scannable`，落档只能是 `backup_expiry` / `processing_stopped`。
  - 服务可控位置（向量库 / 引擎历史 / 本地索引 / 同作用域消息 / 兄弟事实）
    出现 `found` 或 `not_scannable` → `logical`；引擎侧历史不支持清理 →
    `unreachable`。
  - `processing_stopped` 只在显式声明停止处理、且服务可控位置全部干净、仅剩
    备份面时成立。
- **可独立运行的擦除扫描器**（ADR-0020 / 0024）：服务进程内扫描与独立 CLI
  扫描器共用同一份实现（同一套 SQL / 仓储谓词，不同进程运行）—— 两边判定
  不会漂移，核对者也不必信任服务进程。每个扫描函数只读存储、不改状态；扫不了
  （表结构漂移 / 连接失败 / 仓储没有能力）一律返回 `not_scannable`，
  **绝不把「没看」说成「没找到」**。
  新增命令行入口 `thinkback-verify-erase`。

### Added

- **GateMem 评测适配器**（`tests/script/gatemem_thinkback_agent.py` 与
  `tests/script/eval_gatemem_thinkback.py`）：把 Thinkback 接到 GateMem 的
  episode 级可见性与删除语义上。
- ADR-0028 / ADR-0029 / ADR-0030 三条新决策记录；既有 27 条 ADR 补上
  `Status` 标记，落地形态与原文不同的地方（ADR-0029 的三处偏离）写在 ADR 里，
  而不是藏在实现里。
- **标记几何五处同源的回归护栏**（`web/src/svg-assets.test.ts`）：新标记是
  手抄到五处的（应用内 `BrandMark`、`index.html` 的 favicon 与
  apple-touch、`hero.svg`、`social-preview.svg`）。漏改一处，界面上就会出现
  「应用里是新的、README 里是旧的」，而现有测试只验 XML 良构，几何完全没人管。
  护栏钉两个不变量：命令拓扑（M + 20 段 L + Z）防形态被换掉，归一化几何
  防缩放比例抄错。

### Changed

- **logo 彻底重做：「回」字螺旋 + 实心核心**（上一版是折线三角 + 镂空内核 + 沿路径
  流动的五档色带）。一根线从外框右上角起笔、逆时针绕两圈，落在中心的实心核心上 ——
  形上是「回」（回想 = think back）与回纹；线是溯源路径，核心是被验证过的那条记忆。
  - 只剩两个部件、两种颜色：线跟 `--foreground-intense`、核心跟 `--brand`；渐变、
    滤镜、`useId()` 一起删掉。
  - 同一墨迹高度下两种切法：常规（线宽 22 / 间隙 22 / 边距 26 / 核心 28）与小尺寸
    （30 / 20 / 10 / 36）。16px 下常规切法线宽只有 1.38px，所以 favicon 与应用内
    `BrandMark` 用小尺寸切法，apple-touch / hero / social 用常规切法。
  - 线尾压在核心下 3 单位，两色版因此没有接缝。
- **字标从 Caveat Brush 手写体改成构造几何**：「Thinkback」9 个字母由同一线宽、同一组
  半径与精确角度建成，合成一条 evenodd 路径（`layout.tsx` 的 `WORDMARK`）。任何机器上
  都不依赖字体文件。侧栏 / 移动顶栏的字标因此不再需要字体回退与 `truncate` 裁切 ——
  装不下时按 `min-w-0` 收缩，200% 根字号下桌面侧栏收缩到 0、移动顶栏收缩到 108px。
- **删除**：`@fontsource/caveat-brush` 依赖（67KB woff2 子集）、`--font-display` token、
  `--brand-t0`…`--brand-t4` 色带、`--brand-ink` 字标墨色与 `--color-brand-band` /
  `--color-brand-ink` 派生 token。
- `assets/hero.svg` / `assets/social-preview.svg` 与 `web/index.html` 的两个 data-URI
  图标同步换成新标记；hero 仍是自带深底卡片的一份资源（GitHub 明暗主题都清晰）。
- README 的 10 张治理台截图重产：旧图烤着上一版的蓝三角 + 手写体字标。
  `take-readme-screenshots.mjs` 显式写 `thinkback-sidebar-collapsed=0` —— 侧栏收起时
  整个品牌行不渲染，截图会拍到没有 logo 的 64px 图标栏。
- `DESIGN.md` 的 logo / Typography / Layout 三节按新几何重写。

## [0.1.10] - 2026-12-18

### Changed

- **logo 改版为细线折线三角 + 镂空内核**：上一版是连续粗带绕三角一圈
  （带宽 2.4），用户看完说「丑！！！ 边要细，要极具视觉冲击、借鉴主流大厂的
  logo 设计风格」。所以线宽降到 0.95 —— 冲击来自几何精度、留白与镂空对比，
  不是堆量。
  - 折线轮廓：三条边各在 45% / 70% 处一个外凸（+1.2）/ 内凹（−0.8）折点，
    折点精确插值算出（非样条），miter 尖角。曲折来自线条走法，不来自加粗。
  - 镂空内核：三角中心挖一圈实心环（evenodd），呼应「记忆可验证」。
  - 节点留白：折线从节点边缘起笔，不从圆心 —— 否则必然有一道线穿过镂空节点
    的孔，放大后节点上出现斜线。
  - 轮廓与内核两个渐变方向相反：轮廓 `t0`→`t4`，内核反向，中心最亮、
    边缘最深。
  - 尺寸分档：hero / social-preview / 应用内 BrandMark / apple-touch 用
    折线 + 镂空内核；favicon（16px）用**无内核** + 线宽 1.7 —— 内核在 16px
    会填成一团，三角读不出来，实测四档对比只有这一档在 16px 下最清楚。
  - `assets/hero.svg` 拆成 `hero-light.svg` / `hero-dark.svg` 两份，README 用
    `<picture>` + `prefers-color-scheme` 切换（GitHub 支持 `<picture>`）。
    随后又合回单张自带深底卡片的 `assets/hero.svg`（4b7e5be）：GitHub 把 README
    的 `<picture>` 渲染成 `<themed-picture>`，靠 JS 异步切 `prefers-color-scheme`，
    而首屏那段 JS 还没生效时渲染的是亮色版 —— 亮色版的深色字标落在 GitHub 暗色
    页面上几乎完全隐形（用户报障截图）。改成 hero 自带深底卡片，与 GitHub 主题
    彻底解耦，一份资源在明暗页面上都清晰。
  - 字标用 Caveat Brush 轮廓路径而非 `<text>`，不依赖读者机器上的字体。
  - `web/index.html` 两个 data URI 图标同步更新：favicon 4.3KB → 1.7KB，
    apple-touch-icon 23.5KB → 2.4KB。
  - `web/index.html` 的图标注释修成当前 logo 形态（086165e）—— 之前是两段拼
    在一起的残骸：前半段还是旧丝带版的描述（"带宽 42%、丝带翻面"），后半段
    指向已删除的 `hero-light.svg` / `hero-dark.svg`。注释比代码更容易骗人。
  - `DESIGN.md` 的 logo 参数表整段重写。

## [0.1.9] - 2026-12-18

### Fixed

- **README 首屏 logo 在 GitHub 上成了破图**：`assets/hero.svg` 的 XML 注释里写了
  `--brand-t0..t4`。XML 规范规定注释内容**不得包含 `--`** —— 宽松解析器（浏览器）
  照样画得出来，本地预览也是好的；GitHub 渲染 README 里的 `<img>` 用的是严格
  XML 解析器，整张图解析失败。`assets/social-preview.svg` 同一句注释、同一个问题。
  改成 `brand-t0..t4`。配套 `web/src/svg-assets.test.ts`：用真 XML 解析器
  （`DOMParser` 的 `image/svg+xml` 严格模式）解析 `assets/*.svg` 与 `index.html`
  的两个 data-URI 图标，并断言注释里没有 `--`（解析器只说「not well-formed」，
  不指出元凶）。回归验证：把旧版 hero.svg 放回去，三条断言立刻变红。

### Changed

- **管理台侧栏收窄到 152px，全局控件收回侧栏尾部**：收起/展开的全局控件
  （主题 · 产品引导 · 侧栏收放）从主区右上角那条独立工具栏搬回侧栏尾部，
  `mt-auto` 贴底竖排。旧实现的那一行只为三个 44px 图标而存在（白占 52px 高），
  而「侧栏」开关离开被它控制的东西跑到主区，视觉上找不到归属。三个控件统一成
  `SidebarControl`：展开态是整行「图标 + 文字」（127×44，控件自己带名字），
  收起态退回 44px 图标 + tooltip；移动抽屉底部同样竖排展开态。
  展开宽度 208px → 152px，按内容量出来（导航项 116px、品牌行 110.3px，
  两侧 `px-3` 后内容区 128px）；配套把 `BrandMark` 的 responsive 分支去掉，
  全局用 `truncate` 而非 `nowrap`。

### Added

- **README 按「可验证的记忆治理」重写定位与证据**（ADR-0025）：开头从「解决什么」
  入手（这条谁能看 / 是不是真的没了 / 这条从哪来 / 答案是不是变差了），新增
  「别处不容易拿到的能力」一节，补准入层写读字段表、按身份过滤召回的 curl 示例、
  擦除证明的真实响应样例与「诚实到什么程度、还缺什么」；运维段补四个默认关闭的
  开关，API 表补 `requester` / `access_grant` / `erase_proof`。中文版同步。

## [0.1.8] - 2026-12-17

### Fixed

- **混合标签下 L2 摘要泄漏未打标轮次（P0，真实泄漏）**：`narrowest_audience` 用
  `{a for a in audiences if a}` 把空串受众过滤掉了 —— 等于「未打标的那一轮不参与
  求交」。于是 `narrowest_audience(['public', ''])` 返回 `'public'`，未打标内容通过
  摘要流给所有人。这正是 ADR-0022 §4 引的 OpenViking `bypass_acl=True` 聚合泄漏。
  空串在其它地方都意味着「谁都看不到」（fail-closed），聚合时必须一致：任何一个
  空受众直接把整个交集压成空串。
- **外部写入契约打不了可见性标签（P0，功能按文档不可用）**：`AppendEventRequest`
  （HTTP `/v2/memory/events`、gRPC `AppendEvent`、MCP `append_memory`）没有
  `access_grant`，而 `service.append` 会剔除 metadata 里的 `acl_*` 键。于是准入
  一旦开启，经任何公开契约写入的记忆都是未打标 ⇒ 对所有人不可见。而
  `docs/API.md` 与 `docs/GRPC.md` 当时写着「写入侧可以打标」—— 与实现相反。
  补上 `AppendEventRequest.access_grant`、proto 的 `optional AccessGrant
  access_grant = 9`、gRPC 转换器与 MCP `append_memory` 的 `access_grant` 参数；
  非法 `visibility` 直接报错，不静默落成默认可见性。
- **MCP 召回拿不到请求者身份（P0）**：`recall_memories` 的参数表里没有 `requester`，
  准入层一启用每次召回都 fail-closed，MCP 这条接入面永远读不到记忆。补
  `requester` 参数（dict → `Requester`，`group_ids` 转 `frozenset`）。
- **`answer_redacted` 只在 L3 生效（P0）**：同一条标了 `redact` 的记忆走 L1、L2、
  槽位回填仍返回 `answer` + 明文。三条路径补齐 `acl_redacted` 标记与
  `mark_partial`：L1 读 `entry.request_metadata`；槽位回填读本地索引行的
  metadata；L2 新增 `SummaryEntry.acl_redact` / `CurrentSummaryRecord.acl_redact`，
  聚合口径是「任意一轮 redact ⇒ 整份摘要 redact」，配迁移 `20261217_0018`。
- **越权召回被报成 `no_memory`（P0）**：准入条件拼进引擎查询（ADR-0022 §2 要求
  过滤在 ANN 前），被挡条目根本不返回服务层，服务层无从计数，于是「存在且被拒」
  被说成「我没有」。补一次本地索引探测（只计数不返回内容，相关性与槽位回填同
  口径），经 `add_filtered` 一次性补计数；能力位缺失时不探测（否则与逐条计数
  双计），并对账扣除循环已计过的条数。
- **MCP 写入路径的 `AccessGrant` 字符串炸掉（P0）**：MCP 参数是 dict，
  `AccessGrant(**dict)` 里的 `visibility` 是字符串而不是 `Visibility` 枚举 ——
  `as_metadata()` 的 `.value` 在写入路径上抛 `AttributeError`
  （`'str' object has no attribute 'value'`）。HTTP 请求体经 Pydantic 校验时会转成
  枚举，所以只有 MCP 这条路中招。在 `__post_init__` 里统一归一：visibility 字符串
  （含大小写/空白）、redact 字符串布尔；非法值直接报错。
- **私有记忆的 `owner_id` 漏传（P1）**：变异审计报 `converters._to_access_grant` 的
  `owner_id` 赋值有 2 个存活体 —— 原来的 gRPC 断言只覆盖了 group 场景，把
  `owner_id` 改成 `None` 或删掉都拓不到回退。落掉 `owner_id` 会让受众令牌变成
  `user:`，属主自己也拿不到自己的记忆（fail-closed 的误伤）。

### Changed

- **品牌视觉重做**：字标改用 Caveat Brush 400（手写笔刷），界面拉丁文字改用
  transitional serif（Fraunces），ID / 时间戳 / 代码保留 Geist Mono。Logo 保留
  三角语义与节点坐标（源 `6,6` / `18,6`，汇聚 `12,18`），但形态重做为**折叠色带
  三角**：一条连续色带绕三角一圈，边向外弓、转角圆角，环路起点与终点都落在右边
  那条边上 —— 那里带宽收到 42%、色调从最暗一档翻回最浅一档，这一翻就是丝带
  翻面。带宽 3.8 → 2.4、节点半径 2.8/3.5 → 1.7/2.1（细带 + 小节点，让丝带本身
  成为主体）。汇聚节点用 `evenodd` 圆环挖孔，不把 logo 所在底色硬编进去。
- **色带按主题分档**：图形要过 WCAG 1.4.11 的 3:1。亮色侧栏要求色标 Y ≤ 0.263，
  暗色侧栏要求 Y ≥ 0.117 —— 单值同时满足两头只剩 1.47:1 的窗口，渐变幅度被压到
  看不见。这与 `--brand-ink` 按主题取档是同一条理由。亮色档最弱 3.12:1、跨度
  3.17:1；暗色档最弱 3.24:1、跨度 4.26:1；静态资源坐在 navy 上用第三套
  （最弱 3.19:1、跨度 3.74:1）。全部色标同色相 220、饱和度 64%。

### Added

- **准入层的变异覆盖补齐**：`domain/admission.py` 此前一个变异体都没有，所以
  「mutation-audit 无新增存活」对它是空的 —— 那不是覆盖证据。受众令牌的比较方向
  反了、fail-closed 分支写成放行、无标签当成公开，每一条都是真实越权。进范围后
  37 个存活变异体全部杀死（ADR-0029）。
- **准入层端到端契约测试**（426 行）：HTTP / gRPC / MCP 三条写入路径的
  `access_grant` 契约、混合标签的 L2 摘要不泄漏（含「两轮真进了 journal」的前置
  断言）、`private` 的 `owner_id` 透传、`add_filtered` 累计计数。
- **真实栈准入验证脚本**（159 行）：三轮独立审核，每轮逐条修完 P0 再跑真实栈
  （10/10 → 14/14 → 20/20）。第一版测试用错了 scope 导致空跑，被变异验证抓出来。
- **外部契约的请求者身份与四态动作文档**：`docs/MCP.md`、`docs/GRPC.md`、
  `docs/SDK.md` 补 `requester` 参数与四态动作（`answer` / `no_memory` /
  `filtered_out` / `answer_redacted`）的说明；`docs/schemas.py` 的 docstring 漂移
  修正（此前漏写「没传 requester 是 fail-closed」）。

## [0.1.7] - 2026-12-17

### Added

- **管理台渲染层回归测试层**（Playwright + mock）：新增 `web/tests/behaviour/`，
  在真实 Chromium 里验证渲染后的行为而非源码文本。覆盖审计确认的 17 条断言：
  焦点行选择、选中条命中区、同 tick 仅 1 个 POST、唯一 operation ID、
  在途 `aria-busy` / live 反馈、滚动恢复、End 焦点可见、浮层回焦、
  44px 9×9 采样、200% 根字号无横向溢出、Sheet 背景不滚动、对比差异不用错误红。
  配套 CI job（`web-gates`）与 `make test-behaviour` target（浏览器缺失时跳过）。
- **管理台离线外壳**（Service Worker）：外壳 stale-while-revalidate，
  API network-first 失败回退缓存并标记来源。运维人员常在网络不稳的环境里
  （跳板机 / VPN 抖动）打开这个台子，此前离线刷新直接是浏览器的
  `ERR_INTERNET_DISCONNECTED` 错误页，连上次看到的数据都拿不到。
- **快捷键列表面板**：引导页一直列着「? 打开快捷键列表」，但全站没有任何
  `?` 的 keydown 处理 —— 按 ? 什么都不发生。现在它真的能打开，且清单改为
  单一真源（引导页与面板引用同一份），以后加快捷键只改一处。
- **记忆详情展示「到期时刻」**：后端一直返回 `expires_at`，但前端类型里没这个
  字段，于是从不展示。治理人员此前看不到 TTL 已过而状态仍是有效的情况
  （后端有意保留过期条目以便事后查看与擦除）。
- **高对比度与情境性能力**：`prefers-contrast: more` 的 token 覆盖、
  `forced-colors` 下的可见边界与焦点环、`text-wrap: balance / pretty`。
- **`<noscript>` 降级**：此前无 JavaScript 时是空白页，用户连「打不开」的原因
  都看不到。

### Fixed

- **槽位回填绕过准入（P0，真实泄漏）**：`domain/admission.py` 与
  `memory/service.py` —— `_backfill_matching_slot_memories` 从本地索引直接追加
  L3 内容，不经引擎、不做准入判定，于是 private 记忆被原文回填给越权请求者，
  且 `suggested_action` 错报 `answer`。现在回填候选同样用本地索引的受众标签判定。
- **生产接线从未安装准入层（P0，fail-open）**：`api/dependencies.py` 构造
  MemoryService 时没传 `admission_layer`，`requester` 在生产上是装饰字段。
  新增配置项 `memory_admission_enabled`（默认关：存量数据没有受众标签，打开会
  看起来像「记忆全丢了」），打开时装上 `DefaultAdmissionLayer`。
- **「没传 requester」改为 fail-closed**：已声明按身份过滤的部署，不传身份就放行
  等于给了一条绕过准入的旁路。现在短路返回空 items + refuse + degraded，
  且**不碰引擎**（没身份拼不出过滤条件，发查询就是一次越权召回）。
- **列表键盘导航按错行**（P0）：导航以 DOM 焦点为准，不再信任 `selectedIndex`。
  旧实现只在 `move()` 里更新 state，Tab 进列表或鼠标点某行都不经过 `move()`，
  state 与真实焦点脱钩 —— 焦点在第 6 行按 `j` 会落到第 1 行，焦点在第 9 行的
  checkbox 按 `x` 选中的却是第 1 行。
- **方向键在 checkbox 上失效**：焦点在行内 checkbox 按 `j` 完全没反应 ——
  方向键在 checkbox / 链接上没有原生语义，让路只会让键盘流整条断掉。现在
  `j/k` 接管，且移动后焦点保持同类控件（否则下一步按空格会从「切换选中」
  变成「打开详情」）。
- **选中条盖住分页器与侧栏**（P0）：选中条与侧栏宽度改为同源
  （`--sidebar-w`）。旧实现写死 `md:left-64`（256px），而侧栏是 64px / 208px ——
  收起时右移 192px，展开时反向盖住侧栏 48px；`main` 的 `padding-bottom` 规则
  被 utilities 覆盖（实测 32px 而非 96px），分页器底部 13px/44px 的命中区被
  选中条吃掉。
- **治理操作同一 tick 双发**（P0）：三道确认各自有 disable 逻辑，但同一 tick
  内 state 还没更新 —— 三次确认产生 3 个 POST、3 个不同 operation_id，其中两个
  `request_id` 相同。现在用同步闩锁（`useRef`）挡住重复提交，确认按钮在途禁用
  并显示「提交中…」，pending 指示移到卡片，`request_id` 改用
  `crypto.randomUUID()`（原先是 `admin-${Date.now()}`，同毫秒会撞）。
- **滚动快照跨页错配**：快照在 scroll 事件发生时捕获页面 key。旧实现在 150ms
  debounce 回调里才求 key，那时 location 已是新页面 —— 滚到 1500 后同 tick
  导航，缓存里只有新页面的条目，旧页面从未保存。
- **浮层关闭后焦点丢失**：命令面板与记忆对比 Sheet 关闭后焦点掉到 `body`。
  Radix 的 `triggerRef` 只在用 `<SheetTrigger>` 时才被填上，本项目的浮层都是
  受控 state 打开。现在自记并归还焦点。
- **热区侵占邻居**：移除用负 margin 扩大热区的做法（`-m-4` 正是侵占的根因），
  改用触屏专用 `.touch-target`，并修 audit summary、Select item、govern 与
  overview 内联链接、tasks 按钮的触达尺寸。
- **移动端抽屉背景滚动穿透**：Radix 只锁 `body`，真正滚动的 `html` 仍是
  `visible` —— 抽屉打开时背景还能继续滚。现在同步锁 `html` 并给背景加
  `aria-hidden`。
- **200% 根字号横向溢出**：7 个页面全部 `scrollWidth > clientWidth`（最大
  637px）。根因是移动顶栏的 nowrap 品牌行（`truncate` 对嵌套 inline 不生效）、
  页头操作组不换行、以及长标识符在 flex 里没有 `min-w-0` 约束。
- **FLIP 与 grid 过渡冲突**：删除 `use-flip-list.ts`。展开时 grid 平滑推开下一行，
  收起时 FLIP 的 transform 只写一帧就出现约 150ms 的内容重叠。
- **常驻定时重绘**：数据新鲜度指示仅在显示文本变化时更新；全局进度条只在
  query / mutation 实际运行时渲染（此前空闲页仍有一个名为 `fetch-bar` 的
  running animation）。
- **审计日志读噪音**：真实后端 168 条里 `list` 占 145 条、`source` 占 14 条
  （94.6%），且 `memory.erase` 不在标签表里、原样显示英文。现在前端增加
  「写操作」聚合分面并补中文标签。
- **高亮误报**：泛词（如「用户」「记忆」）不再被当作用户输入高亮。
- **对比面板把「不同」标成错误**：状态、分类、用户与文本差异都用错误红 ——
  那是人工核验哪条记忆对的场景，不是报错场景。改用中性强调色 + 图标。
- **搜索框文案撒谎**：placeholder 承诺记忆 ID 与 scope，实际只发送 `user_id`。
- **深色主题首屏闪烁**：主题预绘从 React 的 `useEffect`（提交之后，必然闪一帧）
  移到 `index.html` 的内联脚本。
- **`color-scheme` 跟随操作系统而非应用主题**：`.dark` 已生效时 computed 值仍是
  `light dark`，原生滚动条与表单控件仍为浅色。
- **中文文案标点混用**：41 处半角标点与汉字相邻，统一为全角，并加
  `chinese-punctuation.test.ts` 锁住约定。
- **分段淡入的最长延迟 650ms**：最后一个区块要等 1.29s 才出现，压缩到 280ms。

### Added

- **gRPC 响应契约补四态与计数**：请求方向接了 `requester`，响应方向却没接 ——
  gRPC 客户端看不到四态语义。`proto` 补 `suggested_action` / `filtered_out`。
- **`answer_redacted` 从不可达变为可达**（ADR-0023）：默认准入层只有可见 / 不可见
  两分，必然产生不了这一态。新增 `AccessGrant.redact` 与 `acl_redact` 标记 ——
  写入方说「这条能给高层摘要，明细受限」。
- **召回准入层进变异审计范围**（`domain/admission.py`）：此前该模块零变异体，
  「无新增存活」对它是空的 —— 那不是覆盖证据。受众令牌的比较方向反了、
  fail-closed 分支写成放行、无标签当成公开，每一条都是真实越权。

### Changed

- 治理操作在移动端保持禁用（破坏性操作只允许在桌面做），相关渲染层断言
  只在 desktop project 跑。
- `config` 页搜索的 URL 同步加 300ms 防抖 —— 此前每击键一次 `replaceState`，
  连续输入会往历史里塞多条记录。
- 12px 说明性正文（错误提示、段落说明、分布条描述）升到 15px；表头、徽章、
  代码、时间戳等低层级信息保持 12px。

## [0.1.6] - 2026-12-15

### Added

- **擦除四档对外落地**（ADR-0020）：删除响应新增 `erase_tier`，声明擦除到了哪一档
  （`unreachable` / `logical` / `physical` / `backup_expiry`），并列出**已知仍可能留有
  原文的位置**（`residual_locations`）。此前实现只有 `purge_state` 三值
  （`unsupported` / `complete` / `partial`），ADR-0001 承诺的四档从未兑现，审计字段
  还写死 mem0 措辞（`mem0_history_purged`）。现在档位由服务层判定而非引擎自报，
  审计字段改为 `erase_tier` / `residual_locations` / `engine_rows_deleted`。
- **定位重塑为「记忆的可证明契约层」**（ADR-0020）：基于对 mem0 / memU / Hindsight /
  OpenViking / claude-mem 的一手源码审计（`docs/research/`，十份文档）—— Thinkback 的
  能力清单 90% 与市面产品重叠，独有的全是治理，而治理不可见、说不清、不会主动被买。
  定位从「治理控制平面」改为「让『记忆被正确管理』可被第三方验证」：治理能力从内部
  机制变成对外可见的产物（擦除回执带档位、记忆带可查谱系、合规导出）。
- 引擎能力声明落地（ADR-0016 第 2 步）：`EngineCapabilities` 显式列出
  RETAIN / RECALL / SCOPED_ERASE 等能力，替代原先 `getattr(backend, "get", None)`
  式的隐式探测；启动期强制校验能力集，缺能力直接阻断启动而不是运行期静默降级。
- 多语言三轴与向量库可插拔（ADR-0018 / ADR-0019）：语言按「输出语言 / 输入语言 /
  存储语言」三轴独立声明；向量库访问收敛到端口层，运行时不再直接依赖具体实现。

### Changed

- Hindsight 部署契约的防线加固：`tests/unit/test_hindsight_deployment_contract.py`
  固化上游变量名清单（`docs/research/upstream/hindsight-v1.3.2-env-vars.txt`，616 个变量），
  不再依赖开发机上的临时目录 —— 那个目录被系统清理后，整条「配置名写错但静默失效」
  的核对会静默 skip，防线形同虚设。上游源码在场时仍会再核对一次。

### Fixed

- **就绪探针读环境代理导致 readiness 503**：`check_mem0_library` 用裸 `OpenAI()`
  构造客户端，httpx 会去读机器上的 `http_proxy` / `all_proxy`。机器配了 SOCKS 代理
  又没装 socksio 时，客户端在**构造阶段**就抛 ImportError。症状最误导人的地方：mem0
  后端本身能正常读写（它走 `trust_env=False`），就绪探针却报 503，两边对不上，排查
  方向被带偏到「服务坏了」。现在显式传 `http_client=httpx.Client(trust_env=False)`。
- 代理隔离的防线从「逐处修」改成「契约拦住」：新增扫描全部服务源码的契约测试，
  任何 `httpx.Client(` / `OpenAI(` 缺 `trust_env=False` 直接失败。这个坑已修过四轮
  （mem0 库 / embedder / 应用层 LLM 客户端 / 就绪探针），每一轮都是漏一处修一处。
- 依赖容器的重启策略：postgres 与 milvus 的 restart policy 从默认的 `no` 改为
  `unless-stopped` —— 机器重启后容器原先会停在「存在但已退出」的状态，需手动
  `docker compose up -d` 才能恢复。

## [0.1.5] - 2026-12-15

### Added

- 引擎可插拔的调研与部署基线（ADR-0016 / ADR-0017）：调研 Hindsight、MemOS 与
  mem0 三个引擎，产出引擎中立端口的设计与 Hindsight 的接入准入条件。ADR-0017 把
  「原文不留引擎侧、删除可复核、抽取失败显性、必须鉴权」四条写成**可执行契约**
  （`tests/unit/test_hindsight_deployment_contract.py`，14 例），而不是文档约定——
  Hindsight 的配置项全用 `os.getenv` 读，变量名写错不报错，只是不生效。
- `domain/engine.py`：引擎中立端口与能力声明。`EngineCapabilities` 显式列出
  RETAIN / RECALL / SCOPED_ERASE 等能力，替代原先 `getattr(backend, "get", None)`
  式的隐式探测；`mem0_adapter.py` 把 mem0 适配到该端口，内部逻辑不动。
- Hindsight 的 k8s 部署物：ConfigMap 段（含监听地址收窄、trace/audit 上界、鉴权
  扩展）、Secret 模板条目、以及只放行 Thinkback namespace 的 NetworkPolicy。
  上游默认监听 `0.0.0.0` 且无鉴权，缺这两样则集群内任何 Pod 都能读写它的
  任何 bank。

### Changed

- 引擎对比评测脚本（`tests/script/eval_engine_comparison.py`）的判定口径：失败
  case 计入分母（原先被静默排除，引擎越不稳剩下的越漂亮）；整条命中率参与
  「不劣于 mem0」的判定（原先只算不判）；新增失败率上限与相对基线的允许差距。
  异常信息在写入报告前脱敏——报告是入库文件，异常消息常带连接串密码。
- Hindsight 的 trace 排除 scope 清单补全：`decision_recall_rerank` /
  `decision_recall_dedup` / `decision_consolidation_triage` 等会把候选记忆原文
  塞进 LLM 请求的 scope 逐个列出。这三个名字没有公共前缀，写 `decision*` 一个
  都匹配不到（上游只支持前缀通配）。

### Fixed

- 仓库内文档残留真实 API key 与内网地址：操作记录里的明文 key 换占位符，
  事故记录里的保留截断形式以便审计；`.env` 与本地凭据文件权限收紧到 `600`。
  密钥未轮换——需在 LLM 服务端操作。

## [0.1.4] - 2026-12-14

### Changed

- Make the sidebar collapsible, defaulting to a 64px icon rail (208px when expanded),
  with the choice persisted in `localStorage`. A fixed 256px sidebar left the seven
  navigation items ending at y=530 with the rest of the column dead space; collapsing
  returns 168px to the main area (its left edge moves from 256px to 88px). Collapsed:
  icons only, with `aria-label` plus a hover tooltip, brand name and group headings
  hidden, links still 47×44px so the 44px touch target holds.
- Drop the active item's background fill. It used `bg-background-muted`, which is the
  hover fill, so "current page" and "pointer hover" looked identical. The active state
  is now only the 3px left indicator plus weight/foreground colour.
- Stop the active item shifting its label by 4px. It switched `pl-4` to `pl-3`; padding
  is now uniform.

### Fixed

- Keep the brand name on one line when the sidebar is expanded. At 208px
  "Thinkback · 治理台" wrapped into "Thinkback · 治理" plus a stray "台".

## [0.1.3] - 2026-12-11

### Fixed

- Fix the "confirm user ID" field on the irreversible user-wide delete silently refusing
  input. Typing a non-matching confirmation only disabled the submit button with no
  `aria-invalid`, no error text and no `title` on the button — measured all three
  absent while the user had no way to learn why the button was dead. `FormField` now
  has an `error` slot that renders a `role="alert"` message under the control and wires
  `aria-invalid` / `aria-describedby` to it.
- Add `aria-modal="true"` to the Radix modal surfaces (`dialog`, `alert-dialog`,
  `sheet`). Radix 1.1.23's Content only sets `role="dialog"` / `aria-labelledby` /
  `data-state` — measured `aria-modal` as null on all three — and the background
  `#root` is not `aria-hidden` while a modal is open (measured `rootAriaHidden: null`),
  so screen readers could read through to the content behind. The hand-rolled onboarding
  dialog already had it; the three Radix wrappers now match.
- Align the govern page's `document.title` with its H1 and sidebar label. Renaming the
  H1 to「治理操作」left `useDocumentTitle("治理操作台")` behind, so the browser tab and
  the in-page heading named the same page two different things.

- Fix the overview distribution grid's `col-span` never applying. `sm:col-span-2
  xl:col-span-3` was passed to `DistributionBars`, which put it on the inner `<Card>`,
  but the grid item was an unclassed wrapper `<div>` — measured `card.gridColumn="span
  3"` against `parentDiv.gridColumn="auto"`. The "记忆状态" card rendered 357px instead
  of 1120px, leaving 763px (68% of the grid) empty. The class now lands on the grid item.
- Fix 24 touch targets below 44px that bypassed `Button`'s `min-h-11`. The audit page's
  copy-target button measured 962×20px (200×20px at 390), the overview governance row
  links 940.8×16px, and "查看全部 →" 60.7×16px. Self-written `<button>` / `<a>` elements
  now declare `min-h-11` themselves; in-sentence links stay exempt per WCAG 2.5.5.
- Fix timeline dots failing WCAG 1.4.11 in light mode. `bg-neutral-strong` (`#98a2b3`)
  measured 2.51–2.58:1 against the card, below the 3:1 threshold for non-text graphics
  (dark mode measured 7.45–7.74:1). Dots now use `bg-neutral` (10.30:1).
- Fix the config page's first-viewport column imbalance. Groups were sorted by
  `localeCompare`, so a card holding one field ("日志") stretched to 2037px with 1863px
  (91%) empty while its neighbour was 224px. Groups now sort by field count descending.
- Fix sidebar navigation triggering a 420ms whole-page View Transition. Sidebar links
  use `AppLink`, so every click ran `startViewTransition` over the `root` snapshot —
  the sidebar itself faded out and back in, with a `translateY(-4px)` shift. Sidebar
  navigation is the console's highest-frequency action and now opts out via
  `transition={false}`.
- Fix distribution bars rendering under 4px for small non-zero values. Measured 9 of 18
  bars below 4px (0.4px at the extreme) in real data, so the bar carried no information
  and the right-aligned number did all the work. Non-zero bars now have a 4px minimum;
  zero stays unrendered so the ratio is never misrepresented.
- Fix key/value rows where the key was smaller than the value: `Row`'s `<dt>` was 12px
  against a 14px `<dd>`, making 25 config labels read like footnotes.
- Fix the 13px `text-[0.8125rem]` value outside the type scale (mobile brand mark), and
  remove the `compact` prop that only existed to apply it.
- Fix `text-body` being silently dropped by `cn()`. It is registered in the twMerge
  `font-size` group alongside the display sizes, so pairing it with a colour class in
  the same `cn()` no longer deletes it.

### Changed

- Make the declared 15px body size real. `body` set `0.9375rem`, but that only applies
  to elements with no font-size class, and Tailwind has no 15px step — measured **zero**
  visible 15px nodes across all seven pages, with 12px at 71–89% of text nodes. A
  `--text-body` token (15px) now backs `text-body`, and 12px is narrowed to genuine
  metadata (timestamps, key caps, badge glyph, table headers, code blocks). Config
  dropped from 84% to 33% 12px and gained 57% at 15px; audit from 89% to 57%.
- Make page H1s pure Chinese and identical to their sidebar labels. Six pages carried a
  Latin uppercase prefix ("MEMORY BROWSER · 记忆浏览器") while the overview did not, and
  the sidebar has no such prefixes — two names for one destination. At 36px the Latin
  glyphs outweigh the Chinese, so the heading read as English shouting over Chinese.
- Sync `DESIGN.md` with the implementation: body type scale, what 12px is reserved for,
  H1 naming, the touch-target exemption for in-sentence links, heat-zone overlap, the
  "`col-span` must land on the grid item" rule, two-column ordering by item count, and
  that `--neutral-strong` is not for dots either.

### Added

- Regression guards for the H1/sidebar naming contract (and the matching
  `document.title` contract), for timeline dots not reverting to `bg-neutral-strong`,
  for `aria-modal` on all three Radix modal wrappers, and for `FormField`'s error slot.
  The existing `bg-neutral-strong` guard asserted the opposite; its premise was
  falsified by the measurement above and it now pins the govern card border instead.

## [0.1.2] - 2026-12-11

### Changed

- Converge the brand mark to a single blue (`#3B6FD4`), replacing the cyan / blue /
  violet palette. The sidebar logo was the only coloured element in an otherwise
  black-and-white interface, and violet already carried the dead-letter status
  meaning. Sidebar logo, favicon, apple-touch-icon, the four `assets/*.svg` and the
  README badges are now in sync.
- Lower the violet status colour's saturation (100% to 34-43%) while keeping the hue,
  so dead-letter stays distinct from failed.
- Raise the minimum font size to 12px. Metadata labels, key caps and badge glyphs were
  10-11px; `Badge`'s `sm` variant affected all nine status badges.
- Remove `uppercase` / `tracking-wider` from Chinese labels and table headers, which
  spaced the characters apart without upper-casing them.
- Replace circular spinners with skeleton placeholders, and `h-screen` with `100dvh`
  so the sticky sidebar survives iOS Safari's collapsing address bar.
- Add `.text-display-md-grid` for multi-column grids: the old `12vw` value was sized
  for a single column and squeezed neighbouring tiles on narrow viewports.
- Turn the six "write semantics" cards on the integration page into a single-column
  `divide-y` list.
- Refresh the README screenshot tour, and drop `03-tasks-list.png` — no README
  referenced it (the task monitor only shows the expanded state).

### Added

- `DESIGN.md` as the single source of truth for the design system.
- `web/take-readme-screenshots.mjs` to regenerate the README screenshot tour.

## [0.1.1] - 2026-12-11

### Changed

- Refresh the README screenshot tour with current light and dark admin console screens.
- Restructure the English and Chinese READMEs with branded badges, collapsible screenshots, and a FAQ.
- Update the triangular brand mark with a cyan, blue, and violet palette.

## [0.1.0] - 2026-10-08

### Added

**Core memory model**
- Three-layer memory architecture (L1 Round Journal / L2 Session Summary / L3 Long-term Memory)
- Bitemporal validity (`valid_at` / `invalid_at`) for fact supersession
- Business index state machine (`ACTIVE` / `DELETED` / `SUPERSEDED` / `SUPPRESSED`)
- Decay sweeper for long-tail memory suppression (opt-in)

**API surface**
- HTTP + gRPC with shared Pydantic schema (26+ endpoints)
- Idempotent writes via `request_id` / `round_id` fingerprints
- Explicit `degraded=True` signal with `degradation_reasons`
- Scoped deletes (`MEMORY` / `SESSION` / `ALL`) with tombstones

**v1 public integration protocol**
- API key + Scope-based auth (`memory:append` / `memory:recall` / `memory:read` / etc.)
- Token Bucket rate limiting (`X-RateLimit-*` headers, `Retry-After`)
- `Idempotency-Key` header for replay-safe writes
- Standardized error codes (`TB-1001` ~ `TB-2003`)
- Tenant isolation (`X-Tenant-Id`)

**Admin dashboard**
- React 19 + Vite + TanStack Query/Router
- 7 pages: Overview / Memory Browser / Tasks / Govern / Audit / Config / Integration
- Overview: 96px hero KPI + sparkline + 5min throughput heatmap + recent audit timeline
- Memory browser: editorial card list + source back-link + ⌘K command palette + j/k keyboard nav
- Tasks: 4 KPI sparklines + retry count chips + expandable detail rows
- Governance: scoped delete with confirmation + update + rebuild + operation ID idempotency
- Audit: timeline view with color-coded action dots
- Config: grouped config with SECRET badges + search aliases
- Integration: API Key management + mem0 prompt editing + protocol reference

**Operability**
- Kubernetes-native liveness/readiness probes
- Prometheus metrics (request latency, queue depth, task states, L3 worker stats)
- Alembic migrations
- 615+ tests (in-memory + fake Mem0 backends)

**mem0 prompt management**
- Real-time editing of `custom_instructions` / `update_memory_prompt` / `memory_answer_prompt`
- 4-stage pipeline explanation for AI engineers
- Tuning tips + examples per prompt

### Dependencies
- Python 3.12+ / FastAPI / SQLAlchemy 2.0 / Mem0 / Milvus / PostgreSQL
- React 19 / Vite 6 / TanStack Query 5 / TanStack Router / Radix UI / Tailwind CSS 4
- gRPC (proto3) / Pydantic v2 / mypy --strict / ruff

---

## [Unreleased]

### Planned
- Webhook event delivery (`memory.extracted`, `memory.superseded`, `memory.deleted`, `task.completed`)
- Python SDK (`thinkback-py`)
- TypeScript SDK (`@thinkback/sdk`)
- Multi-tenant isolation
- SSO integration for admin dashboard
