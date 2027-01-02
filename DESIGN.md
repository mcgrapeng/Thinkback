# Design System: Thinkback 治理台

本文是 Thinkback 界面设计的单一事实来源。改颜色、字号、圆角、动效之前先读这里，
改完同步更新这里。实现在 `web/src/index.css`（token 与工具类）与
`web/src/components/ui/*`（组件）。

历史决策见 `docs/archive/specs/2026-10-08-thinkback-editorial-premium-design.md`。
那份 spec 已与实现漂移（`max-w`、`.section-label` 字距），**以本文为准**。

---

## 1. Visual Theme & Atmosphere

暖白纸面上的运维仪器（亮色）/ 近黑仪器舱（暗色）。亮色底是暖调纸面而非冷灰，卡片
纯白浮在暖底上，阴影带暖棕色调；暗色底是近黑中性灰，层级只靠 1px 线与底色差。
彩色只承担状态语义，主操作色是黑白。数字用等宽字体做视觉锚点，一个页面只有
一个最大数字。

暗色与亮色共用同一批功能 token 的语义（Primer 的做法：亮暗两套灰阶方向相反），
不逐个覆盖。暗色实测自 axiom.co，完整画布见 `taste/axiom/`。

### 双面治理台（2026-12-31 定，ADR-0039）

这个界面有**两面**，两面用不同的规则，两面的规则都硬：

| | **骨架面** | **舞台面** |
|---|---|---|
| 覆盖 | 治理表单、任务表格、审计列表、配置页 | 总览 Hero、记忆图谱页、记忆溯源链路（§8 的三处 Signature Moment） |
| 追求 | 高密度、精准、零干扰 | 空间感、光场、流动感 |
| 动效 | 只服务于状态反馈与操作确认 | 可以有物理感（弹簧、受控辉光、GPU 场景） |
| 硬约束 | **全局不变**：文字、对比度、触达、密度、性能预算 | 受**分区预算制**约束（§6 / §7 的装饰层条款） |

**分面的判据是「这块界面是让人读数据还是让人看场景」**，不是「哪个页面更重要」。
治理台的高频操作是读表和填表 —— 那里的每一个像素都要让位于扫读速度。
看数据的页面数量少，但每次都要有记忆点 —— 那里的预算可以花在视觉上，
前提是**不牺牲可读性与可访问性**（§2 的对比度底线对两面一样）。

- **Density 6（Daily App 偏密）** — 运维台要看数字，但每页保留一个大数字锚点与呼吸区。
- **Variance 4（轻度不对称）** — 侧栏 + 主区固定骨架；Hero 左对齐，KPI 网格等分。
  不做杂志式错位，运维界面要可预期。
- **Motion 6（有呼吸感）** — 入场 cascade、悬停上浮、路由淡入淡出；允许**常驻环境动效**
  （品牌光带绕边、hero 格栅扫光、仪表瓦片顶线流动）——它们用 transform/opacity
  驱动、受预算约束（见 §6「常驻环境动效」）。
  弹簧物理**受解禁但受限**：只用于指针跟随 / 拖拽 / 展开回弹 / 图谱节点交互（§6）。

一句话：**纸面的温度，仪器的呼吸；骨架面是仪器，舞台面是舞台。**

## 2. Color Palette & Roles

### 中性底色（暖调）

| Token | Light | Dark | 角色 |
|---|---|---|---|
| `--background` | `#fdfcf8` | `#090909` | 主背景 |
| `--background-subtle` | `#f8f6f0` | `#0c0c0c` | 侧栏、卡片内分区 |
| `--background-muted` | `#f5f2ec` | `#111111` | 悬停底、代码块底 |
| `--background-strong` | `#ebe7df` | `#1f1f1f` | 分隔线、骨架 |
| `--card` | `#ffffff` | `#0c0c0c` | 卡片与容器 |

暗色底不用 `#000000`：纯黑配纯白 21:1 长时间盯屏会刺眼，9% 灰度让巨型标题
「压得住场」又不晃眼（同时避开 §2 禁纯黑的规矩）。

### 前景五档

| Token | Light | Dark | 角色 |
|---|---|---|---|
| `--foreground-intense` | `#101828` | `#fafafa` | 标题、关键数字 |
| `--foreground-emphasis` | `#1e2939` | `#eeeeee` | 强调正文 |
| `--foreground` | `#364153` | `#b4b4b4` | 正文 |
| `--foreground-muted` | `#5f6775` | `#8a8a8a` | 次要文字、描述 |
| `--foreground-soft` | `#656c7b` | `#7b7b7b` | 元数据、最弱一级 |

暗色前景改为中性灰（旧值带蓝调 `#d0d5dd` / `#99a1af` / `#7a8394`）：对底
19.08 / 17.16 / 9.60 / 5.77 / 4.70，最弱一级仍过 AA。

五档对主底均 ≥4.5:1（`web/src/typography-contrast.test.ts` 钉住）。

### 边框四档（职责分离）

| Token | Light | Dark | 角色 |
|---|---|---|---|
| `--border-muted` | `#f5f2ec` | `#1f1f1f` | 列表内分隔线 |
| `--border` | `#ebe7df` | `#222222` | 层级分隔（允许浅） |
| `--border-strong` | `#8f8773` | `#6e6e6e` | **可交互部件边界**（≥3:1） |
| `--input` | `#7b8494` | `#6e6e6e` | 表单边框（≥3:1） |

暗色的 `--border` `#222222` 对底只有 1.25:1 —— 它只管分区，**不能**用作可点击
边界。Axiom 全站只有这一种线，Semi Design 的 `rgba(255,255,255,.08)` 也是同一个
坑（≈1.2:1），两者都没照抄：可点击边界一律 `--border-strong` `#6e6e6e`（3.91:1）。

`--border` 负责层级分隔所以允许浅；凡是「可点的东西」的边界必须用
`--border-strong` / `--input`，WCAG 1.4.11 要求 ≥3:1。

### 主色与品牌色

| Token | 值 | 角色 |
|---|---|---|
| `--primary` | `#101828` / `#fafafa` | 主按钮、active 指示条（黑白） |
| `--ring` | `#101828` / `#7da2ea` | 焦点环（暗色用品牌色亮阶，7.80:1） |
| `--brand` | `#3b6fd4` | 品牌色基准，**只染标记核心**（`fill-brand`），单值跨主题 |

`--brand` 的约束：

- 饱和度 64%，色相 220，落在语义色空档（error 4° / warning 17° / success 155° /
  info 202° / violet 252°）
- 七个面上对比度均 ≥3:1（WCAG 1.4.11 非文字）：亮色 `--background-subtle` 4.41 /
  `--background` 4.64 / `--background-muted` 4.26 / `--card` 4.76；暗色
  `--background-subtle` 4.11 / `--background` 4.18 / `--background-muted` 3.97
  —— 最紧的是暗色 `--background-muted` 3.97:1
- **单值跨主题共用**——品牌色基准不随主题变色。`:root` 和 `.dark` 里都要声明
  （Tailwind v4 会把 `.dark` 里的同名变量编译成独立规则，漏改一处会静默不一致）
- 标记的**线**与**字标**不染品牌色，跟 `--foreground-intense`（对侧栏亮 16.42:1 /
  暗 18.74:1）；品牌色只出现在核心这一个部件上
- 改色时四处文件同步：`web/src/index.css`（`--brand`）、`web/index.html`（favicon +
  apple-touch-icon 两个 data-URI）、`assets/hero.svg`、`assets/social-preview.svg` ——
  后三份把 `#3B6FD4` 写死在路径上。`assets/architecture.svg` / `roadmap.svg` /
  `performance.svg` / `rule.svg` 不含品牌色，不用改
- 改形态（线宽 / 间隙 / 核心 / 圈数）时同样同步这四处 + `layout.tsx` 的 `MARK_LINE` /
  `MARK_CORE`；改字形时同步 `layout.tsx` 的 `WORDMARK` 与两份 assets

**旧版色带与字标墨色已删。** 折线三角标记用过 `--brand-t0`…`--brand-t4`（五档色调
沿路径流动）与 `--brand-ink`（字标文字专用，亮暗各一档，理由是 `--brand` 在亮色侧栏
只有 4.41:1、够不到文字的 4.5:1）。新标记是纯平色两件（线 + 核心），没有渐变；字标是
构造几何、跟前景色，不需要单独的墨色档。两个 token 连同 `--color-brand-band` /
`--color-brand-ink` 一起删除，现在无人引用。

### logo：「回」字螺旋 + 实心核心（2026-12-19）

**一句话。** 一根线从外框右上角起笔，逆时针绕两圈，落在中心的实心核心上。形上是「回」
（回想 = think back）与回纹；线是溯源路径，核心是被验证过的那条记忆。中英同一个意思。

上一版是折线三角 + 镂空内核 + 沿路径流动的五档色带（2026-12-18），用户看完说「我不
喜欢这个 logo，彻底重新设计」。换掉三件事：三角 → 回字螺旋，渐变 → 纯平色，手写字标
→ 构造字标。

**只有两个部件、两种颜色。** 线跟 `--foreground-intense`，核心跟 `--brand`；没有渐变、
没有滤镜，也不再需要 `useId()`（旧版三处 `BrandMark` 靠它拼 `url(#…)` 引用同一个
`<linearGradient>`）。

**几何（256 画布，kit 约定）。** 常规切法：线宽 22 / 间隙 22 / 边距 26 / 核心 28（墨迹
204）；小尺寸切法：线宽 30 / 间隙 20 / 边距 10 / 核心 36（墨迹 236）。两档是同一条螺旋、
同样两圈，差别只在比例 —— 常规切法线宽 = 间隙（各占墨迹 0.108）、核心占 0.137；小尺寸
切法线宽占 0.127、间隙 0.085、核心 0.152（更粗、核心更大）。**线尾压在核心下 3 单位**
（24 盒内 0.23），两色版因此没有接缝 —— 线尾若停在核心旁边就会留一道缝。

**切法按渲染尺寸选，不按文件位置。** 同一墨迹高度下：常规切法线宽占墨迹 0.108，
16px（32 盒 ×0.5）下只有 1.38px；小尺寸切法占 0.127，同样 16px 下加粗到 1.63px。
实测 16 / 28px 两档渲染对比后，`BrandMark`（28px）与 favicon（16px）用小尺寸切法，
apple-touch / hero / social 用常规切法。

**标记存了五处**（各自坐标缩放，比例同源；下表是实测值）：

| 位置 | viewBox | 切法 | 墨迹 | 线宽 | 间隙 | 核心 | 线尾压入核心 |
|---|---|---|---|---|---|---|---|
| `layout.tsx` `MARK_LINE` / `MARK_CORE` | 24×24 | 小 | 18 | 2.29 | 1.52 | 2.74 | 0.23 |
| `web/index.html` favicon | 32×32 | 小 | 25.6 | 3.25 | 2.17 | 3.9 | 0.32 |
| `web/index.html` apple-touch-icon | 180×180 | 常规 | 118.8 | 12.81 | 12.81 | 16.3 | 1.74 |
| `assets/hero.svg` | 1200×300 | 常规 | 173.82 | 18.75 | 18.74 | 23.86 | 2.56 |
| `assets/social-preview.svg` | 1280×640 | 常规 | 200.44 | 21.62 | 21.61 | 27.52 | 2.95 |

两份图标坐在 `#0C1222` 圆角底上（favicon `rx=7`、apple-touch `rx=40`），线用白色、核心
用 `#3B6FD4`（对底 3.92:1，非文字达标）。

**字标是构造几何，不是字体。** 「Thinkback」9 个字母由同一线宽（升部 150 单位上 17 单位）、
同一组半径与精确角度建成（x 高 100、圆形字过冲 1.5）。设计空间的这套比例入库时整体
×0.9：升部 135、线宽 15.3、x 高 90、过冲 1.34。它不需要字体文件，也敲不出来
—— 旧版用 Caveat Brush 手写体（67KB woff2），与标记的直线 / 直角不是一套语言，已整体
删除（`@fontsource/caveat-brush` 依赖、`--font-display`、`text-brand-ink` 一起删）。

字标存三处，同源：

| 位置 | 形式 | 墨迹 |
|---|---|---|
| `layout.tsx` `WORDMARK` | 12 段合成 **1 条** evenodd 路径 | 750.09 × 136.35（viewBox `32 32 750.09 136.35`） |
| `assets/hero.svg` | 9 条路径（12 段） | 839.80 × 152.65 |
| `assets/social-preview.svg` | 9 条路径（12 段） | 556.84 × 101.22 |

`layout.tsx` 里合成一条路径是为了少 8 个 DOM 节点（9 条 → 1 条）。合并路径的 12 段里有
3 个字母各拆成两段，但 9 个字母的包围盒互不相交 —— evenodd 因此不会在字母之间多挖出
洞。逐像素对比（814×200 画布放大 3 倍，146.5 万像素）：合并成 1 条与按字母分开渲染，
差异 1404 个像素、最大通道和差 21/765 —— 全部落在抗锯齿边缘，没有结构性差异。

**字标尺寸用 rem，跟根字号缩放。** `w-18`（4.5rem，16px 根字号下 72px）+ `h-auto`：viewBox
取**墨迹包围盒**而不是字体框，所以宽度类等于墨迹宽度，高度由 5.50:1 的墨迹比自动得出
—— 72px 宽时墨迹高 13.09px、线宽 1.47px、x 高 8.64px。`min-w-0` 让它在装不下时**收缩**
而不是撑破（旧实现 `<p className="truncate">` 是裁切）：200% 根字号下桌面侧栏内容区只有
71px，标记 56 + gap 20 已经超出，字标收缩到 0；移动顶栏从 144px 收缩到 108px（顶栏
内容区 358px 减去菜单键 88 + gap 8 + 主题键 78，剩 184px 给品牌行，减去标记 56 +
gap 20 后字标只剩 108）。

**字标与标记的比例。** 侧栏 152px 只能给字标 72px：标记墨迹 21px（28px 盒内 18/24），
字标升部 12.96px（同宽下），比值约 1.6 —— 落在横排锁定的常规区间内（标记高为字标
cap 高的 1.5–2.5 倍）。kit 主锁定用的是 1.15（标记墨迹 155.25 / 字标 `T` 高 135），
因为 kit 里字标与标记一起按整块尺寸缩放；界面把字标压到 72px 后比值才落到 1.6。

**可访问名。** 字标是图形，用 `role="img"` + `aria-label="Thinkback"`（旧实现是
`<p>Thinkback</p>`，可访问名就是文本）；旁边的标记 `aria-hidden="true"`，不重复报。

**hero 自带深底卡片，不靠 `<picture>` 切主题。** 事故：先做了一版透明底 hero，
配 `<picture>` + `prefers-color-scheme` 切明暗两套。GitHub 把 README 的
`<picture>` 渲染成 `<themed-picture>`，靠 JS 异步切主题 —— 首屏那段 JS 还没
生效时渲染的是亮色版，而亮色版的字标是深色（`#101828`），落在 GitHub 的暗色
页面上几乎完全隐形（用户报障截图）。

现在的做法是 hero 自带深底圆角卡片（纯色 `#0C1222`、`rx=20`，没有渐变），字标恒为
浅色。**与 GitHub 主题彻底解耦，一份资源在明暗页面上都清晰。** 参考
microsoft/FreeHand 的 `readme-header-light.svg` —— 它里面也有同样的深底矩形。

字标与副标都是构造路径（不是 `<text>`、也不是字体轮廓），所以不依赖读者机器上是否
装了字体；副标「Memory you can verify.」是同一套几何按 0.36 缩放（大写 `M` 用 cap 高
142、字距 1.6），`#93A1B8`（对底 7.14:1）。

**hero 的版式按真实墨迹坐标算，不靠 font metrics 猜。** 字标墨迹顶 y=26.00（`T` 的顶）、
基线 177.15、圆形字过冲到 178.65；副标基线 274（`i` 的竖笔 237.73–274），`y` 的降部
到 287.78。卡片高 300 —— 顶边到字标顶 26、底边到副标基线 26，**基线对齐的上下留白
对称**；降部越过基线 13.78（距底 12.22）是字形本身的要求，不改基线。用字体框高度算
会让副标整体掉到卡片底部 —— 早期版本就是这么翻车的，肉眼很难看出是哪个系数错了。

### 状态色六档 × 三用途

每个状态色三档，分工固定：

- **默认**（`--success` 等）= 徽章文字 / 正文文字色，对底 ≥4.5:1
- **`-soft`** = 徽章底色，同色相低透明度
- **`-strong`** = 条形 / 圆点等**非文字**图形

**`-strong` 不是「条形的默认色」**——它只用于卡片左边框等小面积图形。
亮色 `--neutral-strong`（`#98a2b3`）对轨道 `#ebe7df` 只有 2.09:1，条在轨道里几乎
不可辨；分布条的中性档用 `bg-neutral`（对轨道 8.36:1）。实测中性条渲染宽度常
只有 1–6px（`min-w-[2rem]` 只约束轨道），数字右对齐承担了全部信息，条形等于装饰
——所以条形的颜色至少要看得见。

**`--neutral-strong` 亮色对卡面只有 2.51–2.58:1，低于 WCAG 1.4.11 的 3:1，所以它也不
用于圆点**。旧实现 audit / overview 的时间轴圆点用 `bg-neutral-strong`（实测 audit
12×12px 对卡面 2.51、overview 10×10px 2.58；暗色同 token 7.45–7.74 达标）。时间轴圆点
用 `bg-neutral`（对卡面 10.30:1）。`--neutral-strong` 现在只用于 govern 卡片左边框
（`border-l-neutral-strong`，3px 语义色条）——`data-viz-contrast.test.ts` 钉住这两边。

| 状态 | Light 文字 | Light strong | Dark 文字 | Dark strong |
|---|---|---|---|---|
| success | `#067647` | `#00bb7f` | `#30cf9a` | `#00bb7f` |
| error | `#c2261b` | `#fb2c36` | `#ff8a80` | `#ff6568` |
| info | `#006fae` | `#00a5ef` | `#6ecbff` | `#00bcfe` |
| warning | `#b83c0a` | `#fe6e00` | `#ff9350` | `#ff8524` |
| neutral | `#364153` | `#98a2b3` | `#b4b4b4` | `#7b7b7b` |
| violet | `#5b4a9e` | `#6a5cae` | `#a79bd6` | `#ada2da` |

**violet 是有意的语义色**：死信（dead_letter）区别于失败（failed），所以保留色相，
但饱和度压到 34–43%（旧值 100%）。文案里 dead_letter 永远带「死信」文字标签，
不只靠颜色区分。

### 分类色六档（与状态色物理隔离，2026-12-21）

状态色回答「好不好」，分类色回答「是哪一类」。两者**不能混用**：

- 状态色（`--success` / `--error` / `--warning` / `--info` / `--neutral` / `--violet`）
  只用于真正的状态维度：任务状态、告警徽章、delta 方向。
- 分类色（`--cat-1` … `--cat-6`）只用于分类维度：记忆状态、数据分类、记忆来源。

旧实现把两者混用，后果有两条：

1. 「有效记忆」用 success（绿），「普通记忆」也用 success（绿）——同一页两个语义
   无关的维度共用一个颜色，读者无法从颜色反推含义。
2. 记忆状态 4 段里「已取代 / 已删除 / 已抑制」三段全是 neutral，条形图里完全无法
   区分，而「有效」是唯一有颜色的那段。

现在记忆状态四段四色、分类四档四色、来源五档五色。色相互相拉开
（蓝 220° / 紫 252° / 青 185° / 琥珀 32° / 玫红 332° / 绿 122°）。

对比度：亮色对卡面 4.76–7.20:1、对轨道 3.86–5.84:1；暗色对卡面 4.95–7.03:1、
对轨道 4.17–5.92:1。全部 ≥ WCAG 1.4.11 的 3:1。

暗色版按亮色版逐档对齐**对卡面的对比度**（cat-1 亮 4.76 / 暗 4.95，cat-2 亮 7.20 /
暗 7.03……），所以主题切换后「哪一档更重」不变，读者不会以为分类变了。
注意对齐的是**对比度排序**而非绝对亮度 —— 亮色卡面是白、暗色卡面近黑，同一颜色在
两种背景上的绝对亮度排序天然不同，比亮度没有意义。

| 分类档 | Light | Dark | 色相 |
|---|---|---|---|
| cat-1 | `#3b6fd4` | `#4f7ed8` | 蓝 220° |
| cat-2 | `#5b4a9e` | `#9f93cd` | 紫 252° |
| cat-3 | `#0e7c86` | `#10919d` | 青 185° |
| cat-4 | `#9a5b13` | `#c37318` | 琥珀 32° |
| cat-5 | `#a33a6b` | `#cd749e` | 玫红 332° |
| cat-6 | `#2f7d32` | `#39983d` | 绿 122° |

`data-viz-contrast.test.ts` 的 F6 组钉住：分类维度不得出现状态色、同维度内不得
有两段同色、token 两套齐全、对比度达标、亮暗权重顺序一致。

### 装饰 token（2026-12-31 新增，ADR-0039）

功能 token 之外**只加两个**装饰 token，给舞台面用：

| Token | 用途 | 硬限制 |
|---|---|---|
| `--accent-glow` | 装饰层辉光（节点高亮、光带、光晕） | **不用于文字**、不用于交互控件边界、不铺大面积底色 |
| `--accent-gradient` | 装饰层渐变端点（光场、能量连线） | 同上；**不得**用于正文或按钮 |

**「装饰层」的定义**：不承载信息、不承载操作、不承载状态的视觉元素 ——
背景场、节点高亮、光带、渐变端点。**凡是能被读成「状态」或「可点」的，一律不是装饰层** ——
状态色有它自己的六档（§2 状态色），可点的东西有它自己的边界规则。

新增装饰 token 不意味着解禁霓虹：§7 的饱和度与辉光预算对装饰层同样有效，
只是适用范围从「全局」改成「装饰层」。

### 禁止

- 纯黑 `#000000`（亮色用 `#101828`，暗色用 `#090909`）
- 霓虹 / 外发光阴影（**正文与交互控件**；装饰层见 §2 装饰 token 与 §7 预算）
- 饱和度 >80% 的强调色（**正文与交互控件**；装饰层见 §7 饱和度与辉光预算）
- 青→蓝→紫渐变（原品牌三色，2026-12-12 收敛为单色）
- 任何随主题变色的品牌色（指 `--brand`）—— 标记只有核心用它，线与字标跟
  `--foreground-intense`。旧版的色带 `--brand-t0`…`--brand-t4` 与字标墨色 `--brand-ink`
  是「单值做不到两头达标」的例外，已随折线三角标记删除

## 3. Typography Rules

- **Body:** Fraunces 400 — 15px（`0.9375rem`）/ 行高 1.6，标题与正文最大宽度 65ch
- **Display:** Geist Mono — 数字锚点，`tabular-nums`，字距收紧
- **Mono:** Geist Mono — 代码、时间戳、ID、全部数字
- **Wordmark:** 构造几何（不是字体）— 仅「Thinkback」字标，`w-18`（4.5rem），见 §2「logo」

Fraunces + Geist Mono 配对。**不用 Inter。**

Fraunces 是**过渡型衬线**（方括号衬线、中等对比、升部斜切），2026-12-17 从 Geist Sans
换过来，对标 Freehand 的字标。只引 latin 400/500/600 三个子集（各 18KB woff2）。

**数字不能交给 Fraunces**：实测它的数字不等宽（`1` 只有 0.61 倍宽），且
`font-variant-numeric: tabular-nums` 对它**无效**（开启前后宽度完全一致）。所以
`--font-mono` 保持 Geist Mono：ID / 时间戳 / 代码 / 展示数字需要等宽对齐，
衬线做不到。展示数字的容量断言（`display-type-scale.test.ts` 按 0.6em 算）也是
按 Geist Mono 成立的 —— Fraunces 的数字更窄（0.436em），换成它反而更宽松。

中文用 **Noto Sans SC 简体中文子集**（`@fontsource/noto-sans-sc`，OFL-1.1，2026-12-30 起
自托管，不再回退系统字体）。

为什么不回退系统字体：视觉回归基线是**像素**，而像素取决于字体栅格化。此前中文走
`-apple-system, "PingFang SC", ...` 的系统链 —— mac 用 PingFang SC，Linux CI 用容器
自带的 CJK 字体，两端字形与字宽都不同，同一段中文的换行位置都不一样，基线只能在
「生成它的那个系统」上匹配，开发者在自己机器上跑视觉必红。自托管后两端用同一份
woff2 里的同一套字形。系统字体仍留在栈尾兜底
（字体加载失败时不至于无字可显），正常路径命中不到。

**分片子集而非整包**（2026-12-30）：整包版每个字重是一个 1.1MB 的完整简体字库，
而它的 `unicode-range` 覆盖整个简体常用集 —— 浏览器没有「按需」可言，三个字重
共 3.3MB 全部下载。改用 `400.css`（同一个字库按 `unicode-range` 切成 97 片，
每片约 24KB）后，浏览器只拉页面上真正用到的那些：

| 页面 | 整包 | 分片 |
|---|---|---|
| `/` | 3346 KB / 3 片 | **281 KB / 10 片** |
| `/config` | 3346 KB | 341 KB / 12 片 |
| `/memories` | 3346 KB | 596 KB / 21 片 |

代价是 CSS 变大：每个字重的 `400.css` 有 102 条 `@font-face`，三个字重共 705KB
（gzip 后 221KB，原 439KB）。首屏净省约 3MB。

分片只改传输方式、不改字形 —— 实测 28 张视觉基线**逐像素未变**。

配合 `web/playwright.config.ts` 的确定性渲染旗标（`--disable-lcd-text` 等，关掉 Linux
默认的 LCD 子像素渲染 —— 中文会带红蓝彩边而 mac 是灰阶），实测 mac 与 GitHub
ubuntu-latest 的页面差异从 1.94% 降到 **0.04%**。视觉基线因此不再绑定平台。

字标不走字体：它是构造几何（`layout.tsx` 的 `WORDMARK` 路径），所以没有 `--font-display`，
也不引任何字标字体。旧实现用 Caveat Brush 手写体（只有 400 一个字重，叠 `font-semibold`
会被合成伪粗体；67KB woff2 子集），与标记的直线 / 直角几何不是一套语言，2026-12-19 整体
删除（`@fontsource/caveat-brush` 依赖、token、`text-brand-ink` 一起）。

### 正文字号（`text-body`）

`body` 声明 15px 不够 —— 它只对**没写字号类**的元素生效。Tailwind 内置档只有
12/14/16/18，没有 15px，于是旧实现把正文全写到 `text-xs` / `text-sm` 上，**实测 7 页
可见 15px 节点为 0**（所有 15px 都是 `.sr-only`）。

`@theme` 里加了 `--text-body: 0.9375rem`，用 `text-body` 工具类显式声明正文。
它必须登记进 `lib/utils.ts` 的 twMerge `font-size` 组（同展示字号类），否则
`cn("text-body text-foreground-muted")` 会把字号当颜色删掉。

**12px（`text-xs`）只用于真元数据**：时间戳、kbd、徽章内字形、表格表头、代码块、
侧栏分组标题、`copy` 提示、括号里的百分比。说明性文字（卡片副标题、键值表的键与值、
列表行标签、配置项名与值、搜索提示）一律 `text-body`。

**键值表的键与值同字号**：旧实现 `dt` 是 12px 而 `dd` 是 14px，键比值还弱，25 处
配置项标签读起来像注脚。

改字号先跑 `web/src/typography-contrast.test.ts`（无 px 字号）与
`web/src/distribution-overflow.test.ts`（200% 字号不横向溢出）。

### 展示字号（等宽数字锚点）

| 类 | 字号 | 用途 |
|---|---|---|
| `.text-display-xl` | `clamp(3rem, 12vw, 6rem)` | 页面唯一最大数字（总览 Hero） |
| `.text-display-lg` | `clamp(2.25rem, 12vw, 4.5rem)` | 预留 |
| `.text-display-md` | `clamp(1.5rem, 12vw, 3rem)` | **单列** Hero（记忆页总数） |
| `.text-display-md-grid` | `clamp(1.4375rem, 7.2vw, 3rem)` | **多列网格**里的数字 |

`md` 与 `md-grid` 分开是因为容量约束不同：单列可用整行宽度，2 列网格每列只有一半。
`12vw` 只按单列算过容量，414px 下 48px 字号的 9 字符（`1000/1000`）要 259px 而 2 列
只有 175px——实测尾部吃进 `gap-8`，与右邻间距从 32px 压到 15px。`7.2vw` 按 2 列
反推（font ≤ (vw−64)/10.8 ≈ 7.4vw，留裕度）。

768px 以上两者都夹回 48px，桌面视觉锚点一致。`web/src/display-type-scale.test.ts`
钉住容量、tabular-nums 与 line-height。

**新增展示字号类时必须登记进 `web/src/lib/utils.ts` 的 twMerge `font-size` 组**，否则它与
`text-error` / `text-foreground-intense` 出现在同一个 `cn()` 里会被当颜色类删掉。

### 字距与大小写

- **默认不加字距、不加 `uppercase`**。中英混排标签（「INDEXED MEMORIES · 索引记忆总数」）
  加 `letter-spacing: .08em` 后中文被拉散，字形松垮。
- 需要拉丁风格时显式加 `.label-latin`（仅纯英文标签：STATUS / RUNNING / UPTIME / HTTP）。
- 负字距只用于纯拉丁标题与等宽数字，不用于中文标题。

### 页面标题（H1）

**H1 是纯中文，与侧栏导航同名**（总览 / 记忆浏览器 / 任务监控 / 治理操作 / 审计日志 /
系统配置 / 接入协议）。旧实现 6 页写「MEMORY BROWSER · 记忆浏览器」式拉丁大写前缀、
只有总览是纯中文 —— 36px 下拉丁字母视觉重量明显大于汉字，标题读起来「英文在喊、
中文在跟」，而同一条导航在侧栏里并没有英文前缀。

**`useDocumentTitle` 的入参也是同一个名字**——浏览器标签、H1、侧栏三处必须一致。
实测漂移：H1 改「治理操作」后 govern.tsx 仍写「治理操作台」，同一页面两个名字。

`web/src/semantics-consistency.test.ts` 钉住「H1 等于对应侧栏 label」、「无 `[A-Z]{2,}`
前缀」、「document.title 也等于侧栏 label」。英文术语留给 `.section-label`
（如 `ACTIVE MEMORIES · 实时索引`），那是小字号标签，不是标题。

### 最小字号

**最小 12px（`text-xs`）**，只用于真元数据（见上方「正文字号」），包括时间戳、键帽、
徽章内字形、表格表头、代码块。不得出现 `text-[0.625rem]`（10px）/
`text-[0.6875rem]`（11px）。

12px 是 **WCAG 下限，不是默认值**——说明性文字用 `text-body`（15px）。

一律用 rem 不用 px——WCAG 1.4.4 要求文字能随根字号放大，px 值在 200% 根字号下不放大。
也不写 token 外的任意值（旧实现有 `text-[0.8125rem]` 13px）。

### 自定义工具类与 Tailwind 内置类的顺序陷阱

`.section-label`（`@layer utilities`）在产物里排在 `text-*` 内置类**之后**，同特异性下
后者胜。所以 `className="section-label text-[0.625rem]"` 实际渲染 12px，小字类被静默
吃掉——写了等于没写。**要在 `section-label` 上改字号，不能叠 `text-*`**，得改
`.section-label` 本身或换用不冲突的类。

新增 `@layer utilities` 自定义类时先确认它与内置类的产物顺序，别假设「后写的赢」。

### 死代码

`web/src/components/ui/table.tsx` 曾整个文件无人 import（6 个导出全未使用），已于
2026-12-12 删除。若将来需要表格组件，`TableHead` 不要照旧实现带 `uppercase
tracking-wider`——那是中文不安全的写法（见上方「字距与大小写」）。

## 4. Component Stylings

**Buttons** — `rounded-xl`（12px）。flat，无外发光。悬停 `-translate-y-px` + 阴影
加深，按压 `active:scale-[0.98]`。过渡属性必须逐个列名（`translate, scale, transform,
color, background-color, border-color, box-shadow, opacity`）——`transition-colors`
漏掉 `translate`/`scale`，上浮与按压会瞬切。尺寸 `default` 40px / `sm` 32px /
`icon` 44px，触达下限一律 44px：各变体无条件写 `min-h-11`（`min-height` 压过
`height`，所以桌面鼠标设备也是 44px）。不用 `pointer-coarse:` 变体——它与无条件
`min-h-11` 同值，对同一属性写同一个数，零作用；也不靠宽度断点（820px 触屏平板上
`sm:` 已生效，会回落成 32px）。

**触达下限不只管 Button 组件**——自写的 `<button>` / `<a>` 同样要 `min-h-11`。旧实现
审计页的复制目标 ID 按钮是 `block`（无高度声明，实测 962×20px）、总览治理动作行链接
940.8×16px、「查看全部 →」60.7×16px，共 24 处。走 `Button` 组件不自动豁免：组件的
`min-h-11` 只覆盖用了组件的按钮。纯文字按钮用 `inline-flex min-h-11 items-center`
（配 `-my-*` 负 margin 抵消占位）。

**句内链接是 WCAG 2.5.5 的明确豁免**（如「提交后可在 任务监控 跟踪执行状态。」）——
不强行 `min-h-11`，那会撑破段落行高。独立链接（行链接、「查看全部 →」）仍需 44px。

**热区扩张不得遮挡邻居**：用 `-m-4 p-4` 把小徽章扩到 44px 热区时，实测 tasks「重试」
徽章热区 79×52（可视 47×20）压住 task_id 复制按钮 63×18px（占其 19%），
`elementFromPoint` 确认命中的是徽章自身。扩热区后量一下邻居。

**Cards** — `default`: `rounded-2xl` + `shadow-xs`；`elevated`: `rounded-3xl` +
`shadow-md`。卡片只在「浮起」表达层级时用；高密度列表用 `divide-y` + `border-top`
分隔线，不用卡片。**静态卡片不对指针有反应**（无 hover 阴影变化）——悬停暗示可点，
不可点的卡片做悬停反馈是误导。

判断「该不该用卡片」看卡片里装的是什么：

| 卡片内容 | 用不用卡片 |
|---|---|
| 表格（需圆角收口 + 溢出裁剪） | 用，`overflow-hidden p-0` |
| 代码块（深色 `pre` 需要容器边界） | 用 |
| 连续多段叙述 | 不用，直接跟在 `h2` 下 |
| 「标签 + 一句说明」重复多条 | 不用，改单列 `divide-y` 清单 |

第四种最容易踩：`section-label` + 一段文字套上 `rounded-2xl` 边框 + 阴影，那个信息
密度下边框不传达层级，只增视觉噪声。`web/src/pages/integration.tsx` 的「写入语义」
6 条已从 2 列
卡片改为单列 `<dl>` + `divide-y`（2026-12-12），标签列 `sm:w-56` 固定宽、说明在右，
移动端堆叠。

**Inputs** — `rounded-xl`，label 在上、error 在下，无浮动 label。边框 `--input`
（≥3:1），聚焦时 `outline: 2px` + 3px 暖色光晕。

**FormField 的 error 槽**（`components/govern-parts.tsx`）：字段校验失败时把错误**渲染在控件
下方**（不是只靠 submit 按钮 disabled）—— disabled 不告诉用户为什么点不动。`FormField`
的 `error` 非空时渲染 `role="alert"` 的 `p#<htmlFor>-error`，调用方要给控件接
`aria-invalid` + `aria-describedby="<htmlFor>-error"`。用户全局删除的复述确认是第一个用例：
填错时实测 `aria-invalid=null`、无错误文案、submit 无 title，用户不知道为什么点不动。

**弹层必须 `aria-modal="true"`**：Radix 1.1.23 的 Dialog / AlertDialog / Sheet 的 Content
都只设 `role="dialog"` / `aria-labelledby` / `data-state`，**不设** `aria-modal`（实测三处都为
null）；且背景 `#root` 未被 `hideOthers` 遮蔽（实测 `rootAriaHidden=null`），读屏会读穿到弹层
后面。三个 `components/ui/{dialog,sheet,alert-dialog}.tsx` 都显式补了 `aria-modal="true"`；
手写的 `onboarding-dialog.tsx` 本来就有。新增弹层组件时不要漏。

**Loaders** — 骨架屏（`Skeleton` shimmer / `SkeletonLines`），尺寸匹配真实布局。
**不用圆形 spinner**。按钮 pending 态也用小骨架块，不用 `Loader2`。

**Empty / Error States** — `EmptyState` 组件：图标环 + 标题（`h2`）+ 描述 +
可选操作。不用「暂无数据」一行灰字。错误态保留旧数据时用顶部条幅说明「下面是上一次
成功的数据」，不整页换成错误页。

**Badges** — `rounded-md`，`soft` 底 + 语义文字色，无边框。状态永远带文字，不只靠
颜色（WCAG 4.1.1 / 1.4.1）。

**Sheets** — 桌面 480px（对比 720px），`rounded-l-3xl` 不顶边，`p-8`。入场 280ms /
出场 200ms。

**量表用指针式，不用填充条**（`components/queue-meter.tsx`）。填充条在低水位下几乎
不可见：5% × 274px 轨道 = 14px 的一截，而低水位恰恰是最常见状态 —— 那样量表退化成
装饰，数字仍承担全部信息（与分布条同理：真实数据下 9/18 条 < 4px 宽，条形等于装饰）。
指针式（竖线指针 + 80%/95% 刻度）在任何水位下都看得见「指针在哪、红线在哪」。

量表是 `role="meter"` 而不是纯装饰 div，`aria-valuetext` 要把警戒档说出来
（「逼近上限」「即将溢出」），不只靠颜色变化。百分比必须夹在 0–100：并发写入可能
超过 `max_pending_tasks`，指针不能跑出轨道。

## 5. Layout Principles

- 骨架：桌面 `sticky` 侧栏 **默认收起 64px（图标栏）/ 展开 152px** + 主区
  `max-w-[1400px]`；移动端 sticky 顶栏 57px + Sheet 抽屉。视口高度一律用 `100dvh`，
  **不用 `h-screen` / `min-h-screen`**（iOS Safari 地址栏伸缩时 vh 不变，侧栏底部
  控件被推出屏幕）。
- **展开宽度按内容量出来，不拍脑袋。** 导航项要 `pl-2`(8) + 图标(16) + `gap-2.5`(10) +
  最宽标签「记忆浏览器」(70) + `pr-3`(12) = 116px；品牌行要标记(28) + gap(10) +
  构造字标 `w-18`(72) = 110px。两侧 `px-3` 后 152px 的内容区是
  128px，两者都装得下；208px 里多出的 59px 是死区。
- **侧栏默认收起**，选择记进 `localStorage.thinkback-sidebar-collapsed`。固定 256px
  宽时 7 个导航项只占到 y=530，下面整片是死的（实测）；收起后主区左边距从 256px
  回到 88px。收起态：只渲染图标 + `aria-label` + hover tooltip，品牌名与分组标题
  隐藏，链接仍 47×44px（≥44px 触达）。展开态字标是 `<svg className="h-auto w-18 min-w-0">`：
  装不下时**收缩**（`min-w-0` 压掉 flex 的自动最小尺寸），不用 `nowrap` —— 200% 根字号下
  侧栏内容区只有 71px，标记 56 + gap 20 已经超出，字标收缩到 0 而不是把侧栏撑出横向滚动。
- **侧栏尾部是全局控件区。** 主题 / 产品引导 / 侧栏收放三个控件竖排在侧栏尾部的
  `mt-auto` 块里（上方一条细分隔线，与导航分开）。展开态是一整行「图标 + 文字」
  （`w-full`，127px 宽 44px 高，文字就是可访问名）；收起态退回 44px 图标 +
  tooltip。移动抽屉里也竖排展开态，与抽屉里的导航一致。
  旧实现把这三个 44px 图标横排在主区右上角的一条独立工具栏里 —— 那一行只为图标
  而存在（52px 高），而「侧栏」开关离开被它控制的东西跑到主区，视觉上找不到归属；
  更早之前横排在侧栏尾部时它们要 132px，侧栏收到 152px 后装不下，且
  `justify-between` 把三个图标拉开 21px，在一片空白底下显得突兀。
  不做 `sticky` 后桌面仍然没有吸顶栏，`memories.tsx` 的 `md:scroll-mt-6` 不用改。
- **激活态不叠底色**：`bg-background-muted` 是 hover 的底色，叠上后「当前页」与
  「鼠标悬停」长得一样。激活只留左边 3px 指示条 + 字重/前景色，且不改 padding
  （旧实现 `pl-4`→`pl-3` 实测文字跳 4px）。
- 页面内边距 `p-4 md:p-6 lg:p-8`，页面根容器 `space-y-6`，区块间距 `space-y-6`，
  editorial 分隔线 `.editorial-rule`。
- CSS Grid 优先，不用 `calc()` 百分比凑宽度。
- **元素不重叠**，每个元素占独立空间区（时间轴圆点、抽屉、选中条各自成层）。
- Hero 左对齐，不做居中三卡。3 列网格必须用 `col-span` 打破均分（3+1 或 1+2）。
- **`col-span` 必须挂在 grid item 上**。组件把 col-span 传到内层 `<Card>` 时，它就不是
  grid item 了——旧实现 `overview.tsx` 把 `sm:col-span-2 xl:col-span-3` 传给
  `DistributionBars`，Card 被一个无类名 wrapper div 包住，实测
  `card.gridColumn="span 3"` 但 `parentDiv.gridColumn="auto"`，span 完全不生效：
  「记忆状态」卡 357px 而非 1120px，右侧空 763px（网格宽 68%）。同文件 L3 区块的 Card
  直接是 grid 子元素，`lg:col-span-2` 实测 739px 正确——写完量一下实际宽度。
- **两列等高网格按项数降序排**（同项数按名字字母序）。旧实现按 `localeCompare` 字母序，
  「日志」卡 2037px 高只装 1 项、卡内 1863px（91%）空白，而相邻「应用标识」卡仅 224px。
- 移动端单列折叠，无横向滚动。展示字号用 `clamp()` 保证 320px 起装得下 9 字符数字。

## 6. Motion & Interaction

**弹簧物理受解禁但受限**（2026-12-31，ADR-0039）：只用于**指针跟随 / 拖拽 /
展开回弹 / 图谱节点交互**这四类直接操作反馈 —— 它们的共同点是「用户的手或指针
正在参与」，物理感表达的是「这个东西跟着你」。**状态类动效一律不用弹簧**：
状态是系统的判断，用弹簧会把它渲染成「还在动」。

dashboard 场景用四档时长 + 两条缓动，exits 比 entrances 短。
**全部 `animation` / `transition` 简写都引用 token**，不写毫秒字面量——声明了不用
等于没统一（旧实现散落 7 种时长 + 4 种缓动）。

| Token | 值 | 用途 |
|---|---|---|
| `--duration-fast` | 150ms | tooltip / 遮罩出场 / 焦点环 |
| `--duration-base` | 200ms | 弹层入场 / 面板出场 / tab 切换 |
| `--duration-slow` | 280ms | 抽屉入场 / 路由 view-transition |
| `--duration-editorial` | 640ms | 页面级入场（总览的 7 张卡） |
| `--ease-out` | `cubic-bezier(0.16, 1, 0.3, 1)` | 入场（减速到位） |
| `--ease-in` | `cubic-bezier(0.4, 0, 1, 1)` | 出场（加速离场） |

没有 `--ease-in-out`：它从未被引用，而 shimmer / pulse-soft 用的字面 `ease-in-out`
是 CSS 关键字（与 token 的 cubic-bezier 不同）——循环动画不该被过渡缓动约束。
留一个没人用的 token 只会让下一个人以为缓动已经统一了。

- **弹层入场**：`@keyframes dialog-pop` 只做 `scale(0.97 → 1)` + `opacity`，**不含
  位移**。居中由 `DialogContent` / `AlertDialogContent` 类名上的
  `-translate-x-1/2 -translate-y-1/2` 承担（Tailwind v4 走 `translate` 属性）。
  `translate` 与 `transform` 是两个独立属性、互不覆盖——两处都写会位移两次
  （实测命令面板 1440px x=160、应居中 440；390px 可见宽只有 195/390）。
- **弹层动画用手写 CSS 选择器挂，不用 Tailwind 变体**：Tailwind v4 只为**它自己
  认识的工具类**生成变体规则。`data-[state=open]:sheet-panel-from-right` 里的
  `sheet-panel-from-right` 是 index.css 手写的类，框架不认 → 整条变体规则**根本没
  生成**。实测抽屉面板 `animation-name=none`（入场出场都是瞬切），而遮罩（走手写
  `.sheet-overlay[data-state="open"]`）正常有动画。方向由 `data-side` 属性传给
  index.css 的 `.sheet-panel[data-state=…][data-side=…]`。回归见
  `web/src/overlay-motion.test.ts`。
- **弹层出场**：Radix Presence 会等 `animationend` 才卸载节点，所以 closed 状态
  有独立的 animation-name 就能跑出场动画。入场 200ms（`dialog-pop`），出场
  150ms（`dialog-pop-out`，反向缩放 + 淡出）—— exits 比 entrances 短。
- **入场 cascade**：`animate-editorial-fade-up`（640ms），区块 delay 递增
  80 / 200 / 250 / 550 / 600 / 650ms。**长列表不做逐行 stagger**——50 行时底部空白
  近 0.8s。入场只留给路由切换。
- **入场编排与共享元素转场（2026-12-31 受控解禁，ADR-0039）**：允许**有节制的
  stagger**（受控 = 有上限、有延迟封顶、只作用于首屏可见元素），允许**共享元素
  转场**（一个元素在两个视图间保持视觉连续）。硬约束：
  ① **只动 `transform` / `opacity`**（不触发布局）；
  ② **stagger 总延迟封顶 650ms**（超出这个数的等待是纯粹的延迟）；
  ③ **长列表仍不做逐行 stagger**（同上一条：50 行时底部空白近 0.8s）；
  ④ 共享元素转场**不得**跨越「骨架面 → 舞台面」的边界（治理表单与数据表的转场
     永远是淡入淡出，不做位置插值 —— 位置插值会让「数据在哪」这件事在转场中不可读）；
  ⑤ 必须走既有时长 token，不新增第五档时长。
  这条解禁的理由：入场编排是「让操作有因果」的廉价手段（用户点 A，看到 A 变成 B），
  而共享元素转场是**唯一能让「同一个东西」在转场中不失联**的手段。两者都直接服务
  可用性，不只是好看。
- **行展开（tasks）**：详情区高度用 `grid-template-rows: 0fr → 1fr` 过渡
  （不测高，不需要 JS），被推开的行用 FLIP 平滑滑到新位置（`lib/use-flip-list.ts`，
  只动 `transform`）。实测展开后后续行 y 从 539 渐进到 706（约 150ms），旧实现是
  瞬跳（中间无过渡帧）。收起态详情区保留在 DOM 里（不然看不到收缩过程），用
  `aria-hidden` + `visibility` 让辅助技术跳过。
  **FLIP 只处理「之前就存在」的元素**——新出现的行属于入场，项目已明确移除。
- **audit 的 `<details>` 展开**：只做内容淡入（`details-fade-in`），不改布局。
  它的内容在 `<li>` 内部，展开不推开兄弟行，不需要 FLIP；原生 `<details>` 也没有
  可过渡的 grid 行高（收起动画各浏览器表现不一）。

- **路由过渡**：View Transitions API，old 180ms / new 280ms 淡入淡出。**只给内容区的
  低频导航**（如进入详情），**侧栏导航不开**（`AppLink transition={false}`）。实测点一次
  侧栏链接触发 1 次 `startViewTransition`，动画持续约 420ms，且
  `::view-transition-old(root)` 是整页快照 —— 侧栏自己也在淡出淡入。侧栏导航是运维台
  最高频操作（每天几十上百次），按频率原则高频操作不该有动效；要过渡也该只过渡主区
  （给侧栏 `view-transition-name`），而不是整页。
- **分布条非零值至少 4px 宽**（`minWidth`）。旧实现只写 `width%`，实测真实数据下 18 条里
  9 条 < 4px（最极端 0.4px）——条形小到看不见。0 值仍不渲染，不谎报比例。
- **悬停**：只在真悬停设备生效。工具类靠 Tailwind v4.3.3 内置 hover 变体自带的
  `(hover: hover)` 守卫（实测 11 条 `hover:` 工具类全在 media 块内、裸露 0 条）；
  自写规则（`.row-hover-warm:hover`）显式包 `@media (hover: hover)`。
  **不要**在文件末尾加 `@media (hover: none) { *:hover { ... } }` 复位块：未分层 CSS
  胜过所有 `@layer`，而 `:hover` 与工具类同特异性 —— 它只能靠源码顺序取胜，于是
  把常驻声明一并抹掉（对话框 `shadow-lg`、链接的常驻 `underline`、
  `-translate-x/y-1/2` 居中，实测均变 `none`）。也不要改成
  `@custom-variant hover (@media ...)`（v4.3.3 不支持在 custom-variant 选择器里嵌
  `@media`，实测 hover 规则数归零）。
- **常驻环境动效（2026-12-30 放宽）**：从「只有倒计时最后 3s 与 fetch 进度条」
  放宽到四类，均属**环境动效（ambient）**，不得传递假信息：
  ① 倒计时最后 3s（`animate-pulse-soft`）与 fetch 进度条（`fetch-bar`）——原样保留；
  ② 品牌描边光带（appica `BorderBeam`，三处：总览 hero / 引导弹层 / 需关注告警区）
     ——不再 `revealOn="hover"`，改为常驻绕边（各自 speed 7 / 9 / 9s）；
  ③ hero 格栅扫光（`.hero-grid-scan`）：一条沿 48px 格栅下滑的极淡亮带（10s 一圈）；
  ④ 仪表瓦片顶线流光（`.pulse-tile::after` 上的 `pulse-line-drift`，6s 一圈）。
  **预算约束**：同时运行的常驻动画不限个数，但只动 `transform` / `opacity` /
  `background-position`（不触发布局）；每个动效必须逐像素过对比度审计（
  `web/tests/a11y/rendered-contrast.spec.ts`）；必须 `aria-hidden`；
  reduced-motion 下全部压成终态。
  总览 hero 的极光底（WebGL MeshGradient，`aurora-backdrop.tsx`）是**基线实现**，
  §8 落地的总览 Hero 整舱化会在这里换成受控的多场景光场。
  **GPU 画布预算制**（2026-12-31，ADR-0039，解除了旧「一屏只此一个 WebGL canvas」）：

  | 条款 | 规则 |
  |---|---|
  | 数量 | 同一视口内**可见**的重型 GPU 画布 ≤2；离屏或不可见的画布必须暂停渲染 |
  | 像素 | 单个画布的渲染分辨率不超过其 CSS 尺寸 × 2（Retina 封顶 2x，不做 3x） |
  | 帧预算 | 装饰层动画走 rAF，但不得让主线程每帧做布局读取（`getBoundingClientRect` 等） |
  | 降级 | WebGL 不可用时必须退到 CSS 静态背景，**不留空白**（`prefers-reduced-motion` 与无 WebGL 两条路径都要有终态） |
  | 归位 | 新增 GPU 画布必须登记进 `web/src/visual-determinism.test.ts` 的 GPU 清单，并进入视觉回归双跑集合 |

  代价与原因：多画布会吃掉 GPU 与电池，且**让视觉回归基线变得不确定** ——
  所以数量上限与「离屏暂停」是硬条款，不是建议。回归见 §6「视觉回归确定性门禁」。
- **视觉回归确定性门禁（2026-12-31，ADR-0039 / U1）**：**任何新 GPU 动效落地之前**，
  页面必须先满足「同代码两次独立渲染，逐字节一致」。门禁由三部分组成：
  ① **确定性来源审计**（`web/src/visual-determinism.test.ts`）：断言没有未加种子的
     `Math.random()`、WebGL 画布在 reduce 模式下只画确定帧、`d3-force` 用固定种子、
     页面时钟在导航**之前**被暂停；② **抽样双跑**：抽样的页面 × 亮暗两色，
     同一版本渲染两次，逐字节比对必须完全一致（`web/tests/behaviour/visual-determinism.spec.ts`）；
  ③ **新增 GPU 动效自动进入双跑集合**（清单在同一个测试文件里）。
  为什么这是前置：旧实现里总览页的视觉基线**靠运气过**（实测两跑差 108,601 px / 2.92%），
  在那种基线上加 GPU 动效等于每次提交都在赌运气。
- **性能**：只动 `transform` / `opacity` / `background-position`。
- **reduced-motion**：`animation-duration` / `animation-delay` /
  `animation-iteration-count` / `transition-*` 全部压到近零，**并显式关掉
  `::view-transition-*`**（`*` 选择器盖不到这些伪元素）。
- 焦点环全局 `2px solid var(--ring)` + `outline-offset: 2px`；`<main>` 是编程式焦点
  目标，不显示焦点环。

## 7. Anti-Patterns (Banned)

**颜色**
- 纯黑 `#000000`
- 霓虹 / 外发光阴影（**正文与交互控件**；装饰层受 §7「饱和度与辉光预算」约束）
- 饱和度 >80% 的强调色（**正文与交互控件**；装饰层受 §7「饱和度与辉光预算」约束）
- 青→蓝→紫渐变（原品牌三色）
- 随主题变色的品牌**图形**色（`--brand`）
- 冷灰（`#f3f4f6` / `#98a2b3` / `#7b8494`）压在暖底上混用——亮色 token 一律取暖调
- 暗色里用带蓝调的灰（旧值 `#d0d5dd` / `#99a1af` / `#7a8394`）——暗色一律取中性灰

**饱和度与辉光预算**（2026-12-31，ADR-0039）

「霓虹 / 外发光 / 饱和度 >80%」从**全局禁止**改为**分区预算制**：

| 区域 | 规则 |
|---|---|
| 正文与交互控件 | **维持原禁令**：霓虹、外发光、饱和度 >80% 一律不用。文字与控件边界是信息载体，视觉冲击必须让位 |
| 装饰层（§2 定义） | 受控可用：单处辉光强度与饱和度上限**按 §8 的规格**，且必须逐像素过对比度审计（`web/tests/a11y/rendered-contrast.spec.ts`）；**不得**用装饰层辉光给文字加光（文字靠 `--foreground` 三档，辉光会破坏对比度判读） |
| 大面积底色 | **不铺**：装饰层渐变不得作为大面积背景（实测会破坏小字对比度 —— 现有 `aurora-scrim` 的多档渐变就是为这件事妥协出来的） |

**为什么解禁而不是全禁**：视觉预算全禁会让「舞台面」无法存在（§8 的三处都靠受控光场），
而全禁在**骨架面**是必要的（那里每个像素都属于信息）。分区是最诚实的表达 ——
**它承认「有些地方值得花视觉预算」，同时把边界画出来**。

**字体**
- Inter
- 把数字 / ID / 时间戳交给衬线体（Fraunces 的数字不等宽，且 `tabular-nums` 对它无效）
- 中文标签加 `uppercase` / `letter-spacing`
- 硬编码 px 字号（必须 rem）

**组件**
- 圆形 spinner（`Loader2 animate-spin` 等）
- 静态卡片的悬停阴影变化
- 「暂无数据」一行灰字当空状态
- 状态只靠颜色区分（必须带文字）
- 圆形/方形 loading 指示器以外的通用 spinner

**布局**
- 居中 Hero + 3 张等分卡片
- 3 列完全均分的特性行
- `h-screen` / `min-h-screen`
- 元素重叠、绝对定位堆叠
- 移动端横向滚动

**文案**
- AI 陈词：赋能、无缝、下一代、极致、Elevate、Seamless、Unleash、Next-Gen
- 填充 UI 文案：「Scroll to explore」「Swipe down」「了解更多」、滚动箭头、弹跳箭头
- 通用假名：John Doe、Acme、Nexus
- 假圆整数字：99.99%、50%

**其它**
- emoji（勾选框用 `☑`/`☐` 文本字形是允许的，它带 `aria-hidden`）
- 自定义鼠标光标
- 失效的图片链接

---

## 8. 视觉高潮规格（Signature Moments，2026-12-31，ADR-0039）

「震撼」不是形容词，是**可验收的规格**。全站只指定三处 Signature Moment；
每一处都写清：视觉概念 / GPU 预算 / 动效预算 / reduced-motion 终态 / 性能上限。
**没被指定为 Signature Moment 的页面不追求震撼** —— 那是骨架面（§1）。

三处的共同底线：**装饰层不得承载信息**。任何被读成「状态」「数据」「可点」的视觉
都不属于 Signature Moment 的预算，它属于 §2 / §6 的常规规则。

### 8.1 总览 Hero ——「整舱化的单点光源」

| 项 | 规格 |
|---|---|
| 视觉概念 | 极光从「右半条」改成**整屏暗场里的单点光源**：中心光源 + 边缘压暗一档（现实现是 0–44% 实心 → 64–70% 全透 → 78% 起实心的多档渐变，属**实测出来的对比度妥协**，整舱化后必须重做对比度实测）；`GodRays` 画在 Hero 数字**背后**，不铺全屏 |
| 技术 | `MeshGradient` + `GodRays`（`@paper-design/shaders-react` 已装，**0 新依赖**） |
| GPU 预算 | 1 个画布；分辨率 ≤ CSS 尺寸 ×2；离屏/标签页隐藏时 speed=0 |
| 动效预算 | 光源随 Hero 数字呼吸（慢周期常驻动效）；入场只走既有 `animate-editorial-fade-up` |
| reduce 终态 | speed=0，只画第 0 帧；`GodRays` 落到静态第 0 帧（不是空白） |
| 性能上限 | 单帧主线程占用 < 4ms；不每帧读布局 |
| 验收 | 对比度实测（正文 ≥4.5:1，可交互边界 ≥3:1）+ 视觉回归双跑 0 抖动 |

### 8.2 记忆图谱 ——「会教人的图谱」

| 项 | 规格 |
|---|---|
| 视觉概念 | 点击节点后不只列条目，而是显示**「这条记忆为什么在这张图上」**：它属于谁 / 占哪个槽位 / 来自哪次会话 / 还有哪些记忆与它同源 —— 把静态图变成解释器 |
| 技术 | **保留 `d3-force` 固定种子**（这是 32 张像素基线能成立的唯一支点）；只增强渲染层 + 加**搜索 + 问答面板** |
| 硬约束 | 问答面板**不引入 LLM 依赖** —— 实现为**结构化查询 + 图内路径高亮**，「答案」是图的结构事实，不是生成文本（治理台不是聊天产品） |
| GPU 预算 | **不引 GPU 图谱引擎**；Canvas 2D 渲染层增强；若引入 WebGL 叠加层，按 §6 预算制登记 |
| 动效预算 | 节点交互可用弹簧（§6 四类之一）；路径高亮走既有时长 token |
| reduce 终态 | 布局固定在种子解上；路径高亮改为静态描边 |
| 验收 | 图上每条边都能追到条目里的真实关系（`lib/memory-graph.test.ts` 钉住：不编造边）+ 双跑 0 抖动 |

#### 8.2.1 密度规格（2027-01-02 重构）

**为什么有这一节**：旧版把 479 个节点（200 记忆 + 48 用户 + 56 会话 +
6 槽位 + 6 实体）丢进**一个**自由力导向场，收敛成一团毛球：73 个
32 字符会话 id 的常驻标签互相压盖成一坨糊字，572 条边全是同一种灰线，
节点只有实心圆 / 空心环两种形状。那不是配色问题，是**信息架构问题** ——
渲染层救不了密度。

于是有了三条结构性规格（**形状差异 > 颜色差异**，因为颜色只有 6 档分类色，
而形状与线型是无限档的，且在暗色主题与色觉障碍下依然可分）：

| 维度 | 规格 | 为什么 |
|---|---|---|
| **布局** | **分组布局**：主区 62% 是「用户的簇」（每个用户一块，块内是它的记忆，按记忆数用 squarified treemap 分配面积）；共享区 38% 是「会话 / 槽位 / 实体」的列表段 | 单中心力导向会让 479 个节点堆到画布中央。簇让归属边变成**短线**，跨用户的边（槽位）变成少数**长边** |
| **边** | 4 种边 4 种画法（归属=实线 / 槽位=粗实线+端点圆 / 来源=虚线 / 实体=点线+端点环），并**按 hub 聚合**：一条线代表 N 条连接，线宽按 `log2(N)` 增粗；选中 / 悬停时展开成单条边 | 172 条槽位边汇聚到 6 个槽位节点，全画出来是一团从簇区射向右边的灰线，把簇底纹全糊掉。读者要的信息是「这个槽位上有 29 条记忆」，不是「172 条边」 |
| **标签** | **预算 + 碰撞剔除**：常驻标签只给 hub，按度数排序取前 N；放不下（与别的标签或与别的节点圆重叠）就不画；交互标签（选中 / 悬停 / 路径）**无条件放置** | 旧版对**所有** hub 常驻画标签 —— 73 个 32 字符会话 id 在 840×480 上必然互相压盖。节点圆当障碍物是必要的：标签压住**别的**节点圆会被误读成那个节点的标签 |
| **共享区** | 列表式：每个 hub 一行（行高 ≥14px），节点靠左、标签在右；会话 id 用**保留尾部的缩写**（`education_episode_rewrite_en_003` → `education_003`）；**放不下的合并成「+N 个来源会话」标记** | 56 个会话在一页 200 条记忆里物理上放不下 56 行可读标签（实测行高只有 7.4px）。通用截断（取前 14 字符）会让 10 个会话的标签都变成 `education_epis…`，区分度归零 |
| **簇标签** | 用户 id 画在**簇底纹的左上角**（不是挂在节点旁） | 簇底纹是一块明确的区域，标签在区域角上比在节点旁更不容易与节点标签打架 |

**信息不丢**：合并掉的 hub 与聚合掉的边都不是信息丢失 —— 完整清单在右侧
节点列表里（canvas 是 `aria-hidden` 的纯呈现层，列表才是键盘与读屏的
等价物）；图上保留聚合形态（线宽编码连接数、簇底纹编码归属）。

**依赖**：新增 `d3-hierarchy`（3.1.3，ISC，零依赖，105KB）—— 只用它的
`treemap()` 做 squarified 面积分配。**不自实现**：squarified 的「行厚度 /
最扁平度」公式推错过两次（第一版所有簇高度为 0 挤成一条带，第二版面积
只填 37%），而写错不报错、只是画得歪。

**护栏**：`web/src/lib/memory-graph-visual.test.ts`（27 条）钉住
边聚合、形状区分、标签预算与碰撞、簇不重叠、溢出守恒、treemap 面积守恒
与确定性。像素基线只能告诉你「变了」，护栏才说得清「为什么该变」。

### 8.3 记忆溯源链路 ——「证据链光路」

| 项 | 规格 |
|---|---|
| 视觉概念 | **两级有向链路：L3 事实 → L1 原始轮次**，用一条**有方向的、流动的光路**表达「这条记忆从哪来」，命中原文处高亮 |
| 技术 | CSS 渐变 + SVG 箭头（**不引入 GPU**，也不额外依赖 `motion`） |
| GPU 预算 | 0 |
| 动效预算 | 光点流动只动 `transform` / `opacity`（`evidence-beam-flow` keyframes）；方向箭头**无动画** |
| reduce 终态 | 光点**静止在光带中段**（`opacity: 1`、可见），方向箭头保留（不靠流动表达方向） |
| 验收 | 方向在静止态也可读（不依赖动效传达方向）+ 双跑逐字节相同 + 光点不落在透明帧（`visual-determinism.spec.ts` 的「证据链光路」两条用例） |

**与原稿的差异（实测数据后修正）**：原稿写的是「L3 → L2 → L1 三级」。
但 `/admin/api/memories/{id}/source` 返回的**只有 L1 轮次**（`rounds`）——
L2 是**会话级聚合**（按会话汇总，不按单条记忆反链）。画一个假的 L2 中间层
就是「看起来有、其实推出来」。所以实现画**真实存在的两级**，并在组件下方
写明「L2 摘要是会话级聚合，它不在这条链上」。宁可少画一层，也不编造关系。

**已落地（U5）**：组件 `web/src/components/evidence-chain.tsx`，接入记忆详情抽屉的
「来源反链」tab（`web/src/components/memory-detail.tsx`）。

**为什么只有三处**：Signature Moment 的成本不只是视觉预算，还有**基线维护成本**
（每处都要进双跑集合与视觉回归基线）与**对比度实测成本**。三处已经覆盖
「打开就震撼」「探索有深度」「追溯有故事」三种叙事。

---

## 回归护栏

设计约束由测试钉住，改 token / 组件时先看这些文件：

| 文件 | 钉住什么 |
|---|---|
| `web/src/typography-contrast.test.ts` | 无 px 字号、无 10/11px、前景 ≥4.5:1、边框 ≥3:1 |
| `web/src/display-type-scale.test.ts` | 展示字号容量（含多列网格） |
| `web/src/distribution-overflow.test.ts` | 200% 字号不横向溢出 |
| `web/src/hover-transition.test.ts` | 触屏不应用悬停、过渡属性合法 |
| `web/src/touch-targets.test.ts` | 44px 触达、hover 在 `(hover: hover)` 内 |
| `web/src/a11y-semantics.test.ts` | 标题层级、role、aria-live |
| `web/src/reduced-motion.test.ts` | reduced-motion 完整覆盖 |
| `web/src/index.css.test.ts` | token 块外无裸 hex |
| `web/src/continuity.test.ts` | 侧栏 sticky、`dvh`、命令面板无假数据 |
| `web/src/dialog-centering.test.ts` | 弹层 keyframes 不含位移（`translate` 与 `transform` 不叠加） |
| `web/src/command-palette-selection.test.ts` | 键盘选中项有视觉反馈 |
| `web/src/data-viz-contrast.test.ts` | chip 边框 ≥3:1、热力图 0/1 次可分辨、分布条对轨道 ≥3:1 |
| `web/src/motion-touch-consistency.test.ts` | 无冗余 `pointer-coarse`、动效 token 真的被用、无触屏复位块、常驻环境动效都在且带 reduced-motion 终态 |
| `web/src/overlay-motion.test.ts` | 弹层动画类用 `[data-state=…]` 选择器挂（不用 Tailwind 变体）、四向出入场齐；环境动效（非弹层）在显式白名单里 |
| `web/src/flip-motion.test.ts` | FLIP 只动 transform、走 token、尊重 reduced-motion；行上无入场动画 |
| `web/src/semantics-consistency.test.ts` | 可访问名不吞正文、移动卡带 user_id、中文旁白、填充与描边同源 |
| `web/src/lib/memory-graph.test.ts` | 图谱只画条目里已有的关系（归属 / 槽位 / 来源会话）；三维度前缀不撞名；不存在的边不编造 |
| `web/src/visual-determinism.test.ts` | 视觉确定性的静态审计：全部页面都在确定性门禁的抽样集合里；用 canvas/shader 的文件与用 `Date.now()` 渲染的文件都在登记册里；门禁的 FREEZE_CSS 压 `animation-delay`；装钟与暂停在导航之前 |
| `web/src/design-constitution.test.ts` | 视觉宪法的可测约束（ADR-0039）：装饰 token 只有两个且不用于文字与控件边框；弹簧解禁只到四类直接操作；GPU 画布预算与登记要求；三处 Signature Moment 的规格项齐全 |

改完跑 `cd web && npx vitest run`。视觉改动还要跑
`cd web && npm run test-behaviour:determinism`（双跑门禁）与
`npm run test-behaviour:visual`（视觉基线）。

### 渲染层门禁的两层

| 层 | 问的问题 | 命令 | 缺了会怎样 |
|---|---|---|---|
| **基线比对** | 渲染结果**符合预期**吗（当前 vs 静态 PNG） | `npm run test-behaviour:visual` | 样式悄悄跑偏（间距 3px→4px、暗色下硬编码浅色把对比度拉垮）无人发现 |
| **确定性门禁** | 渲染结果**稳定**吗（这次 vs 上次，逐字节相同） | `npm run test-behaviour:determinism` | 抖动在 `maxDiffPixelRatio` 阈值内**是绿的**，潜伏到某天被新 GPU 动效顶出阈值 ⇒ 门禁间歇性变红 ⇒ 开发者习惯性重跑 ⇒ 门禁失效 |

确定性门禁的三个前提（都在 `tests/behaviour/visual-determinism.spec.ts` 里，
改动时三处必须同步）：

1. **静止的时钟** —— `context.clock.install()` + `context.clock.pauseAt()`，
   且**必须在 `page.goto` 之前**（`pauseAt` 不能回拨；导航后再暂停时页面
   首屏已在走动的时钟下渲染，首拍必然与后续不同）。
2. **`FREEZE_CSS` 同时压 `animation-delay`** —— 入场级联用
   `fill-mode: both`，延迟期间元素套 0% 关键帧（`opacity: 0`），只压
   `duration` 的话截图落在延迟前还是延迟后是两幅画。
3. **`reducedMotion: "reduce"`** —— shader 的 `speed=0` ⇒ 只画第 0 帧。

实测定位到的三个漂移来源（2026-12-31）：倒计时（`RefreshCountdown`，每秒
变一次）、「上次同步」（`StaleIndicator`，每秒变一次）、入场级联的
`animation-delay`。**极光 shader 本身不是漂移源** —— reduce 模式下它
`currentFrame=0`、`speed=0`，是静止的。

`make test-determinism` 与 `make test-visual` 分开跑，失败原因要能一眼分开
（「基线不匹配」vs「两次渲染不一致」）。
