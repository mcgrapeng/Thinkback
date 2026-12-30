# Thinkback 管理台 · UI 技术选型与自检报告

日期：2026-12-21
范围：`web/` 管理台（React 19 + Vite 7 + Tailwind v4 + @appica/ui-react 1.6.0）
方法：实跑 mock 站（7 页 × 亮/暗 × 1440/390）+ 源码审查 + GitHub API 实查（star / license / 最近提交）

---

## 0. 结论先行

**Thinkback 管理台的 UI 基线已经相当高，不是"要不要换库"的问题，而是"已装的能力用了多少、颜色语义有没有混、哪些数据没读出来"的问题。**

- 已装的 `@appica/ui-react` 1.6.0（MIT，Base UI + Motion + Tailwind v4）本身就是 2025-2026 最活跃的一线组件库。
  它的 75+ 组件里，Thinkback **只用了 3 个**（`background-pattern` / `border-beam` / `text-animate`），
  其余 40+ 组件（含 `gradient-glow` / `timeline` / `command-palette` / `table` / `progress` / `meter` / `copy-button` / `kbd` / `countdown` / `chart-*` token）全部闲置。
- 真正"震撼"的那类（WebGL 折射、粒子、3D 组件）Thinkback 一个没用，且**不适合**直接用在这类运维后台（见 §3）。
- 视觉冲击力的真实缺口不在"库不够"，在**三个具体位置**（见 §4）。

**建议路线：不换库，换用法。** 已实施两处改动：
分类色与状态色分离（改动 B）、队列水位量表（改动 C）。

---

## 已实施改动的验证结果

| 项 | 结果 |
|---|---|
| 前端单测 | **536 passed**（改前 520，新增 16 条） |
| typecheck (`tsc -b`) | 通过 |
| 构建 (`vite build`) | 通过 |
| 实跑渲染 | 7 页 × 亮/暗 × 1440/390：无横向溢出、无 <12px 字号 |
| 分类色实测 | 亮色 `--cat-1..6` 对卡面 4.76–7.20:1、暗色 4.95–7.03:1（均 ≥3:1） |
| 量表实测 | `role="meter"`，`aria-valuetext="队列已用 5%"`，指针在任何水位下可见 |
| 视觉回归基线 | **需在 Linux 重新生成**（颜色变了；mac 上生成的基线与 CI 不匹配，见下） |

**待办**：视觉回归基线（28 张）需用 `scripts/gen-visual-baselines.sh` 重新生成（2026-12-30 起基线已跨平台收敛，中文字体改为自托管 + 确定性渲染旗标）
（本机沙箱无 docker，且 mac 栅格化与 CI 的 linux 不匹配 —— 这也是仓库既有约定）。

---

## 1. GitHub 实查：候选库清单

全部经 GitHub API 实查（stars / pushed_at / license / open_issues），2026-12-21 时点。

### 1.1 mcgrapeng 名下相关仓库（= 用户自己的账号，fork 自以下上游）

| 仓库 | 上游 | stars | license | 最近 push | 视觉技术 | 对 Thinkback 的适配度 |
|---|---|---|---|---|---|---|
| `motion-canvas` | motion-canvas/motion-canvas | 21461 | MIT | 2026-07-02 | 生成器驱动的矢量动效 + 编辑器 | ✗ 视频/演示向，非 UI 运行时 |
| `ola` | franciscop/ola | 2225 | MIT | 2026-10-24 | 纯数字插值（弹簧缓动） | △ 可替 `use-count-up`，但已有 `motion` |
| `anime` | juliangarnier/anime | 76250 | MIT | 2026-12-16 | JS 动画引擎（v4 新 API） | △ 与 `motion` 功能重叠 |
| `pixelfx` | patch-gg/pixelfx | 13557 | MIT | 2026-11-13 | 244 个像素特效（canvas 粒子/火焰/闪电） | ✗ 像素游戏向，与"仪器台"美学冲突 |
| `affectui` | flohoeller/affectui | 2019 | MIT | 2026-12-20 | Agent UI 组件（74 组件 + 16 插画 + 4 动效） | ✓ **高**：单文件 .tsx，shadcn registry 装 |
| `cinetic` | Leonxlnx/cinetic | 8267 | MIT | 2026-12-19 | Remotion 动效影片 | ✗ 视频生成向 |

### 1.2 同期高质量视觉/UI 库（非 fork）

| 库 | stars | license | 最近 push | 技术 | 判断 |
|---|---|---|---|---|---|
| `paper-design/shaders` | 4248 | Apache-2.0 | 2026-12-18 | 零依赖 canvas shader | ✓ **已在用**（MeshGradient 极光） |
| `bilalgursen/liquid-glass` | 7526 | MIT | 2026-12-15 | WebGL 折射透镜控件 | △ 震撼但**不适合运维台**（见 §3） |
| `MengTo/threeui` | 7863 | MIT | 2026-11-17 | Three.js 组件目录（shader/webgl） | ✗ 3D 组件，运维台过重 |
| `nolly-studio/cult-ui` | 8142 | MIT | 2026-10-29 | 150+ shadcn 动效组件 | △ 与 appica 重叠 |
| `motiondivision/motion` | 37087 | MIT | 2026-12-20 | React 动画 | ✓ **已在用** |
| `formkit/auto-animate` | 14023 | MIT | 2026-11-24 | 零配置列表过渡 | △ 可省手写列表动画 |
| `recharts/recharts` | 27950 | MIT | 2026-12-21 | React 图表 | ✗ Thinkback 无图表需求 |
| `tsparticles/tsparticles` | 9192 | MIT | 2026-12-19 | 粒子系统 | ✗ 营销页向 |
| `juliangarnier/anime` | 76250 | MIT | 2026-12-16 | JS 动画引擎 v4 | △ 与 motion 重叠 |
| `tremorlabs/tremor` | 3797 | Apache-2.0 | **2025-10-10** | 图表 | ✗ **已停更** |
| `airbnb/visx` | 21143 | MIT | 2026-06-22 | 可视化原语 | ✗ 活跃度下降，且无需求 |
| `plouc/nivo` | 14154 | MIT | 2026-07-21 | 图表 | ✗ 活跃度下降 |

### 1.3 趋势技术核查（浏览器原生，零依赖）

已核查并在 Thinkback 现状中确认可用：
View Transitions API（已用）、`prefers-reduced-motion`（已用）、容器查询（Tailwind v4 内建）、
`@starting-style`（Tailwind v4 内建）、`light-dark()`、OKLCH（appica 全套 token 就是 OKLCH）、
CSS anchor positioning（Tailwind v4.3 内建）、React 19 `useOptimistic` / Actions（后端已通，可接）。

---

## 2. Thinkback 现状自检（实测，非推测）

### 2.1 已达标项

| 项 | 实测结果 |
|---|---|
| 触达尺寸 | 7 页全量采样，**0 处 < 44px**（唯一 1×1px 是 sr-only skip-link） |
| 字号阶梯 | 12 / 14 / 15 / 16 / 18 / 24 / 36 / 48px，无 < 12px |
| 横向溢出 | 7 页 × 390 / 1440 视口，**scrollWidth − clientWidth = 0** |
| 暗色模式 | 全站 token 双套，hero 极光、卡片、表格全部正确 |
| 动效 token 化 | 四档时长 + 两条缓动，全部被引用，无硬编码 |
| reduced-motion | 全局兜底压成终态，含 view-transition 伪元素 |
| 组件库 | `@appica/ui-react` 1.6.0（MIT）—— 2025-2026 一线库，Base UI + Motion + Tailwind v4 |

### 2.2 实测缺口（按严重度）

#### [P1] 12px 仍是默认字号，占比 38–59%

实测（1440 视口，可见叶子节点）：

| 页面 | 12px / 总节点 | 占比 |
|---|---|---|
| /tasks | 121 / 205 | **59%** |
| /integration | 90 / 169 | **53%** |
| /memories | 259 / 564 | 46% |
| /audit | 15 / 39 | 38% |
| /overview | 68 / 154 | 44% |

**实测修正**：逐个节点分类后（长度 >14 且非等宽且非 section-label），**7 页里 12px 的
散文节点数是 0**。12px 全部落在真元数据上：时间戳、kbd 键帽、状态徽章、section-label、
表格里的路径 / 端点 / 枚举值、等宽 ID。

所以 12px 占比高不是「正文被压小了」，而是**列表页元数据密度本来就高**（一页 40 行任务，
每行 4–5 个等宽字段）。12px 在这里是对的（WCAG 下限），把它提到 13px 只会让长列表
更难扫读。

**结论：此项不构成缺陷。** 上一版报告把「占比高」当成「正文被压小」，是误判。
真要改善的方向不是改字号，而是**降低每行的字段密度**（折叠次要字段），
那是信息架构问题，不是排版问题。

#### [P1] 颜色语义与视觉编码脱节

`distribution-bars.tsx` 的语义色分配有问题：

```
MEMORY_STATUS_ORDER:  ACTIVE→success  SUPERSEDED/DELETED/SUPPRESSED→neutral   （3 个同色）
CLASSIFICATION_ORDER: normal→success  personal→info  sensitive→warning  restricted→error
```

问题：
1. **「有效」用绿色**。但 `normal`（普通）也用绿色 —— 同一页里两个语义完全不同的维度共用一个颜色，
   读者无法从颜色反推含义。
2. **3 个记忆状态同色**（已取代 / 已删除 / 已抑制），条形图里三段完全无法区分。
   DESIGN.md 自己的原则是"彩色只承担状态语义"，这里恰恰是彩色被滥用了。
3. **紫罗兰只用于死信**（`bg-violet`），而 appica token 体系里 violet 不在语义六档内 —— 是个孤儿色。

#### [P2] appica 已装能力闲置

40+ 组件未用，其中与 Thinkback 场景直接对应的：

| 组件 | 对应 Thinkback 的什么 | 价值 |
|---|---|---|
| `gradient-glow` | 品牌色辉光 | 已有 `animate-gradient-glow` 工具类但没用组件 |
| `timeline` | 审计日志时间线 | 审计页现在是手写时间轴（18 个手搓圆点） |
| `command-palette` | ⌘K 命令面板 | 现在是手搓 217 行 |
| `table` | 接入协议端点表 | 现在是手搓 table |
| `progress` / `meter` | L3 队列水位 47/1000 | 现在是手搓进度条 |
| `copy-button` | 审计页复制 task_id | 现在是手搓（且是高频操作） |
| `countdown` | 刷新倒计时 | 现在是手搓 |
| `kbd` | 键盘提示 | 手搓 |
| `--chart-1..5` token | 分布条/图表配色 | 未使用 |

#### [P2] 无"活"的视觉：全站静态

实跑 7 页，**没有任何持续性的动态视觉**（除极光与 BorderBeam 在 hero）。
运维台不需要酷炫，但"需要关注项"列表里那条红色告警、任务失败计数的变化，
目前完全没有视觉反馈 —— 数字变了，眼睛要自己重新定位。

---

## 3. 关于"震撼视觉"：为什么不该整库搬进来

用户的偏好是"震撼的视觉效果"。但 Thinkback 是**记忆治理台**，不是营销页。硬搬会踩三个坑：

1. **`liquid-glass`（WebGL 折射透镜）**：每一个 button/switch/slider 都是 WebGL 折射 + 弹簧物理。
   在运维台里，14 个任务行 × 每行 1 个 badge + 复述确认输入框 = 几十个 WebGL canvas。
   GPU 开销、键盘可达性、reduced-motion 降级全部成问题。**视觉冲击换来了「看不清数字」。**
2. **`pixelfx`（244 个像素特效）**：像素艺术与"暖白纸面上的仪器"美学直接冲突。
   这是两个不同的设计语言，塞在一起会让产品显得廉价。
3. **`threeui` / `tsparticles`（3D、粒子）**：运维台的界面密度是"一屏看完系统状态"，
   常驻动画会抢走对数字的注意力，且违反 DESIGN.md 明写的"不做常驻循环动画"。

**该保留的"震撼"是：只在 hero 一个锚点出现（极光 MeshGradient + BorderBeam + 指针聚光），
并且已经有 reduced-motion 终态降级。** 这正是 appica.dev 的做法 —— 视觉冲击力集中在品牌区，
工作区保持克制。

---

## 4. 建议的三处具体改动（可执行）

### 改动 A：把 12px 从"默认"降为"例外" —— **实测后撤回**
见 §2.2 P1 的实测修正：12px 全部是真元数据，无一处散文。**不改。**
改成记一笔观察：列表页元数据密度高，是信息架构问题（每行字段太多），
不是排版问题。

### 改动 B：给分布条建立"一维一色"的语义编码 —— **已实施**

引入独立分类色 `--cat-1..6`，与状态色物理隔离：

| 分类档 | Light | Dark | 色相 |
|---|---|---|---|
| cat-1 | `#3b6fd4` | `#4f7ed8` | 蓝 220° |
| cat-2 | `#5b4a9e` | `#9f93cd` | 紫 252° |
| cat-3 | `#0e7c86` | `#10919d` | 青 185° |
| cat-4 | `#9a5b13` | `#c37318` | 琥珀 32° |
| cat-5 | `#a33a6b` | `#cd749e` | 玫红 332° |
| cat-6 | `#2f7d32` | `#39983d` | 绿 122° |

- 记忆状态四段四色、分类四档四色、来源五档五色；任务状态仍用状态色。
- 亮色对卡面 4.76–7.20:1、对轨道 3.86–5.84:1；暗色对卡面 4.95–7.03:1、
  对轨道 4.17–5.92:1（全部 ≥ WCAG 1.4.11 的 3:1）。
- 暗色按亮色逐档对齐**对卡面的对比度**，主题切换后「哪一档更重」不变。

**踩过的坑（已由测试钉住）**：第一版暗色分类色直接照亮色「提亮」，结果暗色下的对比度
排序与亮色相反 —— cat-1 在亮色最轻、在暗色最重，主题一切换读者会以为分类变了。
是 `data-viz-contrast.test.ts` 的新断言抓出来的。

另外注意：不变式是**对比度排序**，不是绝对亮度排序 —— 亮色卡面是白、暗色卡面近黑，
同一颜色在两种背景上的绝对亮度排序天然不同，比亮度没有意义。

护栏：`data-viz-contrast.test.ts` 的 F6 组（9 条）——
分类维度不得出现状态色、同维度内不得有两段同色、token 两套齐全、
对比度达标、亮暗权重顺序一致。

### 改动 C：给队列水位一根可读的量表 —— **已实施**

System Pulse 的 L3 QUEUE 原来只有绝对分数（47/1000）和一句「已用 5%」。
读者不知道水位线在哪 —— 47 安全，那 947 呢？同一张卡长得一样。

新增 `components/queue-meter.tsx`：**指针 + 刻度**，不是填充条。

第一版做成了填充条，实测发现 5% × 274px 轨道 = 14px 的一截，低水位下几乎不可见 ——
而低水位恰恰是最常见状态，那样量表退化成装饰，数字仍承担全部信息
（与仓库既有判断一致：分布条在真实数据下 9/18 条 < 4px 宽，条形等于装饰）。
改成指针式后，任何水位下都能看清「指针在哪、红线在哪」。

- 警戒档：<80% 正常 / ≥80% warning / ≥95% error
- `role="meter"` + `aria-valuetext` 把警戒档说出来（「逼近上限」「即将溢出」），
  不只靠颜色变化
- 百分比夹在 0–100（并发写入可能超过 `max_pending_tasks`，指针不能跑出轨道）

护栏：`components/queue-meter.test.tsx`（7 条）——
低水位下指针仍然存在、指针位置跟着百分比走、超限夹紧、
警戒档进读屏文案、80%/95% 刻度标记都在轨道上。

### 改动 D（未实施，建议）：把 appica 已装能力用满

| 组件 | 对应什么 | 状态 |
|---|---|---|
| `gradient-glow` | 告警卡的品牌色辉光 | 可选 —— 已有 BorderBeam，叠加会过 |
| `timeline` | 审计页时间轴（替掉 18 个手搓圆点） | 可做，但手搓版已达标 |
| `progress` / `meter` | 队列水位 | 自己做指针式更贴合（appica 是填充式） |
| `command-palette` | ⌘K 命令面板（替掉手搓 217 行） | 可做 |
| `copy-button` | 审计页复制 task_id | 可做 |
| `table` | 接入协议端点表 | 可做 |
| `countdown` / `kbd` | 刷新倒计时 / 键盘提示 | 可做 |
| `--chart-1..5` token | 图表配色 | 不适用（分类色已自建） |

**优先级低于 B / C**：手搓版本都过了对比度与触达护栏，替换的收益是「代码更短」，
不是「体验更好」。且每次替换都要重生成视觉回归基线。

---

## 5. 可选增强（若要更激进）

| 方案 | 代价 | 收益 | 建议 |
|---|---|---|---|
| `liquid-glass` 折射控件 | WebGL canvas × N，键盘/降级需重做 | 局部控件质感跃升 | ❌ 不建议（运维台） |
| `affectui` 单文件组件 | 74 组件，MIT，可 shadcn 装 | Agent Tree / Tool Call Card 等 Thinkback 没有的形态 | △ 若将来做"记忆调试视图"可用 |
| `auto-animate` | 3KB | 列表增删/重排动画省手写 | △ 可考虑，但 motion 已能做 |
| `anime v4` | 与 motion 重叠 | — | ❌ 不要同时引入两个动画引擎 |
| `shadcn charts` / `recharts` | +100KB+ | 正式图表 | ❌ 现在没有图表需求（热力图/分布条/火花线都是定制 SVG） |

**结论：不要换 UI 库。`@appica/ui-react` + `motion` + `@paper-design/shaders` 这三件已经站在 2026 的前沿，
缺的是把已装能力用满 + 修三个具体缺口。**

---

## 附：核查方法

- 视觉自检：mock 站 7 页 × 亮/暗 × 1440×900 / 390×844 实跑截图 + DOM 实测（字号分布、触达尺寸、溢出）
- 库选型：GitHub API 实查（`gh api repos/...`），stars / pushed_at / license / open_issues 均取自 API 返回
- 代码现状：`web/src/` 源码通读 + `DESIGN.md` 单一事实源对照
