# Thinkback 管理台 UI 深度调研报告

> 只读调研，2026-12-31。仓库：`/Users/zhangpeng/workspace/liaohe/Thinkback`（分支 `chore/font-and-visual-baselines`）。
> 本报告未修改仓库内任何文件。所有外部事实均以 `gh api` / `gh search repos` / `registry.npmjs.org` / 上游仓库源码实测得出，
> 附 URL、stars、pushed_at、license、包体积字节数。凡未实测到的，明确标注「未实测」或「未找到」。

---

## 0. 执行摘要（TL;DR）

1. **mcgrapeng 账号共 729 个仓库**（`gh api 'users/mcgrapeng/repos?per_page=100&sort=pushed' --paginate` → 8 页 = 100×7 + 29）。
   其中 **仅 11 个是非 fork 原创**（Thinkback / Culprit / attest / Nissl / Lodestone 等），其余 718 个全是 fork。
   **718 个 fork 的上游已 100% 解析**（GraphQL `parent`），其中 **72 个**属于 UI / 动效 / 视觉 / 图谱 / 设计系统方向。
2. **他 fork 过的最强视觉库**：
   - `KnowifyLab/Understand-Anything`（**98,380★**，MIT，2026-12-27）——**可交互知识图谱**，口号「Graphs that teach > graphs that impress」
   - `nexu-io/open-design`（**114,125★**，Apache-2.0）——本地优先 AI 设计工作台，71 套设计系统
   - `nexu-io/openmotion`（**21,764★**，Apache-2.0）——参考视频 → 品牌套件 → 动态图形
   - `bilalgursen/liquid-glass`（**8,440★**，MIT）——**每个控件都是折射 WebGL 透镜 + 弹簧物理**
   - `nolly-studio/cult-ui`（8,294★，MIT）——150+ 动画 shadcn 组件
   - `MengTo/threeui`（7,964★）——Three.js 社区组件目录站
3. **他 fork 过的最"震撼"但从未引入 Thinkback 的两个**：`liquid-glass`（WebGL 折射玻璃控件）与
   `Understand-Anything`（交互式知识图谱）。**后者与 Thinkback 记忆图谱页直接同构。**
4. **依赖溯源**：`@appica/ui-react` / `@paper-design/shaders-react` / `@number-flow/react` / `motion`
   **全部来自 2026-12-21 的 `e96b3b3` 一次性视觉改造提交**，与 718 个 fork **无因果关系**。
   fork 集合是**独立的审美取样册**：UI 方向 72 个上游，`web/package.json` 一个都没用。
5. **当前管理台的视觉水位**：已在 2026-12-30 被主动放宽到「Motion 6 仪器的呼吸」——四类常驻环境动效已落地，
   hero 有 WebGL 极光底。**技术债不在"不够炫"，而在"炫得零散"**：视觉高潮只在 Overview hero 一处，其余 7 页全是纸面卡片。
6. **记忆图谱是最被低估的舞台**：`graph.tsx` 是手写 Canvas 2D + `d3-force`，
   而他 fork 的 `Understand-Anything` 证明他要的是「**能教人的**图谱」。
7. **最大风险不是包体积，是确定性**：视觉回归 28 张基线是像素级门禁（`maxDiffPixelRatio=0.02`），
   而 WebGL 极光**走自己的 rAF，CSS `animation-duration: 0` 冻不住它**——目前靠 `reducedMotion: "reduce"` 兜底
   （`web/playwright.config.ts`）。任何新增 GPU/WebGL 组件都会踩同一颗雷。

---

## 1. 第一步：mcgrapeng GitHub 仓库全量审计

### 1.1 分页完整性验证

```
gh api 'users/mcgrapeng/repos?per_page=100&sort=pushed' --paginate --slurp
→ 8 个数组，长度 [100,100,100,100,100,100,100,29] = 729
```

**总仓库数 729**（分页穷尽，非第一页）。`sort=pushed` 保证最新改动的仓库在最前。

### 1.2 原创 vs fork

| 类型 | 数量 | 说明 |
|---|---|---|
| 非 fork（原创） | **11** | Thinkback(5★)、Culprit(3★)、attest(5★)、Nissl、Lodestone(1★)、ccg、casemap、github-desc-rewriter(1★)、undine-issue-tracker-test、blue-bird-payment、blue-bird-realtime |
| fork | **718** | 全部为 `fork: true`，上游通过 GraphQL `parent` 字段取回 |

**上游溯源覆盖度已验证**：718 个 fork **全部**解析出上游（`unresolved count: 0`，718 条 local→upstream 映射，
落盘 `/tmp/fork-upstream-map.json`）。**注意：GitHub 搜索 API 的 `fork:true` 检索会漏**——
第一轮用 `gh search repos "user:mcgrapeng fork:true <kw>"` 只捞到 30 余个 UI 相关 fork，
而 GraphQL `parent` 全量扫描捞到 **72 个**。**因此本报告的 UI 清单以 GraphQL 全量扫描为准。**

### 1.3 UI / 动效 / 视觉方向 fork 清单（本次调研重点）

下表每个条目都实测了上游仓库的 stars / pushed_at / license。
**「上游状态」列为上游 `pushed_at` 距今**：超过 12 个月无提交者已标注「仅借鉴」。
**⭐ 标记者 = 他 fork 过且上游仍然活跃的"震撼候选"。**

#### A. 现成高冲击组件 / registry 生态

| 上游仓库 | stars | 上游 pushed_at | license | mcgrapeng fork | 备注 |
|---|---|---|---|---|---|
| [DavidHDev/react-bits](https://github.com/DavidHDev/react-bits) | **55,556** | 2026-12-29 | NOASSERTION（实为 MIT + Commons Clause，见下） | ❌ 未 fork | **最大视觉候选**。220+ 动画组件/背景。**License 有陷阱**：Commons Clause 禁止"卖/再分发组件本身"（做成产品内部使用 OK） |
| [nolly-studio/cult-ui](https://github.com/nolly-studio/cult-ui) | 8,294 | 2026-10-29 | MIT | ✅ fork（SAME_OID，未改） | 150+ shadcn 动画组件，Tailwind + Motion。CLI 直接拷源码进项目 |
| [magicuidesign/magicui](https://github.com/magicuidesign/magicui) | 24,926 | 2026-12-30 | MIT | ❌ | shadcn registry，Motion 驱动 |
| [ibelick/motion-primitives](https://github.com/ibelick/motion-primitives) | 7,372 | 2026-09-28 | MIT | ❌ | 基于 `motion` + Tailwind。README 自称 beta |
| [kokonut-labs/kokonutui](https://github.com/kokonut-labs/kokonutui) | 2,551 | 2026-12-30 | MIT | ❌ | 140+ AI/UI 组件，Motion + shadcn |
| [karthikmudunuri/eldoraui](https://github.com/karthikmudunuri/eldoraui) | 1,980 | 2026-09-26 | MIT | ❌ | 150+ 组件/区块 |
| [shadcn/originui](https://github.com/shadcn/originui) | 20 | 2025-08-07 | MIT | ❌ | **已废弃**：上游迁到 [cosscom/ui](https://github.com/cosscom/ui)（11,412★，2026-12-30 活跃，Cal.com 设计系统）。README 首行即 "coss.com/ui (formerly Origin UI)" |
| [imskyleen/animate-ui](https://github.com/imskyleen/animate-ui) | 5,709 | 2026-12-21 | NOASSERTION（MIT + Commons Clause） | ❌ | 全动画组件分发 |
| [appica-dev/appica-ui](https://github.com/appica-dev/appica-ui) | 512 | 2026-12-25 | MIT | ❌ **但已 star** | **Thinkback 正在用**。75+ 组件，Base UI + Tailwind + Motion |
| [pqoqubbw/icons](https://github.com/pqoqubbw/icons) | 8,467 | 2026-12-14 | MIT | ❌ | 2600+ 动画图标 |
| [shadcn-ui/ui](https://github.com/shadcn-ui/ui) | 132,059 | 2026-12-29 | MIT | ✅ fork（DIFF） | 生态根 |
| [meta/astryx](https://github.com/meta/astryx) | 38,316 | 2026-12-30 | MIT | ✅ fork（DIFF） | Meta 官方设计系统，"agent ready" |
| [radix-ui/colors](https://github.com/radix-ui/colors) | 1,797 | **2025-12-17** | MIT | ✅ fork（SAME） | ⚠️ **1 年无提交，仅借鉴** |
| [bilalgursen/liquid-glass](https://github.com/bilalgursen/liquid-glass) | **8,440** | 2026-12-27 | MIT | ✅ fork（DIFF） | 🔥 **「每个按钮/开关/滑块都是折射 WebGL 透镜 + 弹簧物理」**——最"震撼"的一个 |
| [crenspire/glass-ui](https://github.com/crenspire/glass-ui) | 107 | 2026-10-14 | MIT | ❌ | 玻璃拟态 shadcn registry |
| [BreezyHQ/evil-buttons](https://github.com/BreezyHQ/evil-buttons) | 331 | 2026-12-28 | MIT | ❌ | 恶趣味高动画按钮 registry |
| **[shadcn-labs/pdfcn](https://github.com/shadcn-labs/pdfcn)** | 3,292 | 2026-12-30 | MIT | ✅ fork（`mcgrapeng/pdfcn`，GraphQL 全量扫描才发现） | **shadcn 官方 labs 的"漂亮 PDF 组件"**，零配置一命令接入。治理台导出报告可用 |
| **[shadcn/improve](https://github.com/shadcn/improve)** | 12,356 | 2026-09-12 | MIT | ✅ fork | shadcn 本人的 agent skill：审计代码库 → 写自包含规格 → 交给便宜模型执行。**「计划即产品」的工程方法论** |
| **[satnaing/shadcn-admin](https://github.com/satnaing/shadcn-admin)** | 17,506 | 2026-12-30 | MIT | ✅ fork（DIFF） | **shadcn + Vite 后台模板**：布局/表格/表单/权限页齐全。治理台骨架参考 |
| **[guokaigdg/animal-island-ui](https://github.com/guokaigdg/animal-island-ui)** | 5,313 | 2026-12-29 | MIT | ✅ fork（DIFF） | 可爱风 React 组件库（**风格不符 Thinkback**，仅借鉴其"成套组件 + 主题变量"做法） |
| **[palakonweb/Rewamp-UI](https://github.com/palakonweb/Rewamp-UI)** | 214 | 2026-12-29 | 无 license | ✅ fork（DIFF） | **UI 重设计示例集**：经典界面重制的前后对比。**改造 Thinkback 时的现成参照** |
| **[oil-oil/oil-ui](https://github.com/oil-oil/oil-ui)** | 4,973 | 2026-12-30 | MIT | ✅ fork（DIFF） | 见 §F |
| **[thesysdev/openui](https://github.com/thesysdev/openui)** | 28,699 | 2026-12-28 | MIT | ✅ fork（DIFF） | 生成式 UI 开放标准 |
| **[anomalyco/rune](https://github.com/anomalyco/rune)** | 15,451 | 2026-12-30 | MIT | ✅ fork（DIFF） | 原生（Rust）UI 框架 |
| **[mengto/threeui](https://github.com/MengTo/threeui)** | 7,964 | 2026-11-17 | MIT | ✅ fork（SAME） | Three.js 社区组件目录站（在线预览 + 完整源码） |
| **[open-motion-anything → nexu-io/openmotion](https://github.com/nexu-io/openmotion)** | 21,764 | 2026-12-30 | Apache-2.0 | ✅ fork（本地名 `mcgrapeng/html-anything`，2026-05-18） | **「开源 Claude Motion & CapCut 替代」**：参考视频 → 可编辑动态图形 + 品牌套件 → 导出 MP4。300+ Motion.md 指南、22 种 agent 支持。**视频动效生产线的范式参考** |
| **[nexu-io/open-design](https://github.com/nexu-io/open-design)** | 114,125 | 2026-12-30 | Apache-2.0 | ✅ fork（DIFF，2026-05-18） | **「本地优先的协作式 AI 设计工作台」**：19 个 Skills + 71 套设计系统，做 motion / 原型 / 网站 / 仪表盘 / 演示 / 视频。**他 fork 的最大设计类仓库** |
| **[EKKOLearnAI/ekko-studio](https://github.com/EKKOLearnAI/ekko-studio)** | 12,186 | 2026-12-28 | MIT | ✅ fork（本地名 `mcgrapeng/hermes-studio`） | local-first AI 工作台：**可视化工作流 + 多 agent 群聊 + 桌面/网页/手机同源** |
| **[KnowifyLab/Understand-Anything](https://github.com/KnowifyLab/Understand-Anything)** | **98,380** | 2026-12-27 | MIT | ✅ fork（本地名 `mcgrapeng/Understand-Anything`） | 🔥 **「把任意代码库/知识库/文档变成可交互知识图谱」**——口号"Graphs that teach > graphs that impress"。**与 Thinkback 记忆图谱页同构，是最直接的对标物** |
| **[mermaid-js/mermaid](https://github.com/mermaid-js/mermaid)** | 91,709 | 2026-12-30 | MIT | ✅ fork | 文本 → 流程图/时序图。治理台"写入语义"流程的可视化候选 |
| **[apache/superset](https://github.com/apache/superset)** | 76,156 | 2026-12-30 | Apache-2.0 | ✅ fork | 数据可视化与数据探索平台（重量级，**仅借鉴其仪表盘布局规范**） |
| **[penpot/penpot](https://github.com/penpot/penpot)** | 63,947 | 2026-12-30 | MPL-2.0 | ✅ fork | 开源设计平台。**Thinkback 的 DESIGN.md 方法论与 Penpot 的 DTCG token 体系同源** |
| **[Kanaries/pygwalker](https://github.com/Kanaries/pygwalker)** | 16,019 | 2026-12-23 | Apache-2.0 | ✅ fork（本地名 `mcgrapeng/pygwalker`） | 把 dataframe 变成交互式可视化 UI（Python 侧） |
| **[semantica-agi/semantica](https://github.com/semantica-agi/semantica)** | 15,212 | 2026-12-30 | MIT | ✅ fork（本地名 `mcgrapeng/semantica`） | 「Graph-Native Semantic Layer for Trustworthy Enterprise AI」——与 Thinkback 记忆图谱同域 |
| **[flowiseai/flowise](https://github.com/FlowiseAI/Flowise)** | 55,633 | 2026-08-13 | 无 | ✅ fork | ⚠️ **已 archived**（GraphQL `isArchived: true`），仅借鉴 |

#### B. 动效编排引擎

| 上游仓库 | stars | pushed_at | license | mcgrapeng fork | npm 体积 |
|---|---|---|---|---|---|
| [motiondivision/motion](https://github.com/motiondivision/motion) | 37,886 | 2026-12-30 | MIT | ✅ fork（DIFF） | `motion@15.0.4` 1,095KB；`framer-motion@15.0.4` **10,624KB**。peer `react ^18 \|\| ^19` ✅ |
| [greensock/GSAP](https://github.com/greensock/GSAP) | 33,424 | **2026-11-04** | **非标准 OSS**（见下） | ❌ 但 fork 了官方 `gsap-skills`（20,712★） | `gsap@3.15.1` **6,127KB**，0 依赖 |
| [juliangarnier/anime](https://github.com/juliangarnier/anime) | 76,758 | 2026-12-16 | MIT | ✅ fork（SAME） | **`animejs@5.1.0`（已是 v5，不是 v4）** 2,412KB |
| [pmndrs/react-spring](https://github.com/pmndrs/react-spring) | 29,429 | 2026-12-29 | MIT | ❌ | `@react-spring/web@10.1.2` 55KB，peer React 16.8–19 ✅ |
| [darkroomengineering/lenis](https://github.com/darkroomengineering/lenis) | 18,104 | 2026-12-30 | MIT | ❌ | `lenis@1.3.32` 563KB，peer React ≥17 ✅ |
| [franciscop/ola](https://github.com/franciscop/ola) | 2,333 | 2026-10-24 | MIT | ✅ fork（SAME） | 数字插值库（与已装的 `@number-flow/react` 功能重叠） |
| [pmndrs/use-gesture](https://github.com/pmndrs/use-gesture) | 9,637 | **2024-07-15** | MIT | ❌ | ⚠️ **2 年无提交，仅借鉴** |
| [motion-canvas/motion-canvas](https://github.com/motion-canvas/motion-canvas) | 21,830 | **2026-07-02** | MIT | ✅ fork（SAME） | 动画视频（Remotion 同类） |
| [remotion-dev/remotion](https://github.com/remotion-dev/remotion) | 82,524 | 2026-12-30 | NOASSERTION | ✅ fork（DIFF） | 视频合成 |

**Motion+ 生态实测**（`motiondivision/motion` README 原文）：
> **⚡️ Motion+** — A one-time Personal licence with lifetime updates, or an annual per-seat Business plan for teams:
> **450+ examples** / **110+ tutorials** / **Premium APIs** like Cursor and Ticker / Transition editor / AI Kit / Private Discord / Early access content

→ **Motion 核心库 MIT 免费，但「示例与教程」是付费档。** 想抄官方动效范式要看付费墙（或直接读 registry 源码）。

#### C. Shader / WebGL / 3D

| 上游仓库 | stars | pushed_at | license | mcgrapeng fork | npm 体积 |
|---|---|---|---|---|---|
| [paper-design/shaders](https://github.com/paper-design/shaders) | 4,337 | 2026-12-18 | **Apache-2.0** | ❌（但**已在用** `@paper-design/shaders-react`） | `@paper-design/shaders` 882KB + `-react` 421KB |
| [mrdoob/three.js](https://github.com/mrdoob/three.js) | 123,486 | 2026-12-30 | MIT | ❌（fork 了 `MengTo/threeui` 组件目录 7,964★） | `three@0.188.0` **18,775KB** |
| [pmndrs/react-three-fiber](https://github.com/pmndrs/react-three-fiber) | 34,809 | 2026-12-08 | MIT | ❌ | v9.8.2 稳定 2,343KB；**v10.0.0-beta.1（2026-12-05）转向 WebGPU-first** |
| [pmndrs/drei](https://github.com/pmndrs/drei) | 10,397 | 2026-12-08 | MIT | ❌ | 1,713KB，21 个依赖，peer `react ^19` ✅ |
| [pmndrs/postprocessing](https://github.com/pmndrs/postprocessing) | 3,257 | 2026-12-29 | **Zlib** | ❌ | 2,709KB |
| [oframe/ogl](https://github.com/oframe/ogl) | 4,806 | **2025-04-13** | Unlicense | ❌ | ⚠️ **1.5 年无提交，仅借鉴**；413KB，极轻 |
| [pixijs/pixijs](https://github.com/pixijs/pixijs) | 49,403 | 2026-12-23 | MIT | ❌ | 79,210KB（**太重**） |
| [tsParticles/tsparticles](https://github.com/tsParticles/tsparticles) | 9,208 | 2026-12-30 | MIT | ❌ | `@tsparticles/engine` 1,227KB + slim 1,142KB |
| [patriciogonzalezvivo/thebookofshaders](https://github.com/patriciogonzalezvivo/thebookofshaders) | 7,123 | 2026-02-28 | NOASSERTION | ✅ fork（SAME） | GLSL 学习资料 |

**Paper Shaders 可用组件全清单（实测 `import` 导出名，31 个）**：
`ColorPanels, Dithering, DotGrid, DotOrbit, FlutedGlass, GemSmoke, GodRays, GrainGradient, HalftoneCmyk, HalftoneDots,
Heatmap, ImageDithering, LensDistortion, LiquidMetal, MeshGradient, Metaballs, NeuroNoise, PaperTexture, PerlinNoise,
PulsingBorder, ShaderMount, SimplexNoise, SmokeRing, Spiral, StaticMeshGradient, StaticRadialGradient, Swirl, Voronoi, Warp, Water, Waves`

→ **当前只用了 `MeshGradient` 一个**（`web/src/components/aurora-backdrop.tsx:16`）。
`LiquidMetal`（液态金属）、`GodRays`（体积光）、`Metaballs`（流体球）、`Dithering`/`HalftoneDots`（网点半调）、
`DotGrid`/`DotOrbit`（点阵轨道）、`PulsingBorder`（脉冲描边）都是现成的"震撼"素材，且**同包同 license（Apache-2.0）、同 API**。

#### D. 图谱 / 数据可视化

| 上游仓库 | stars | pushed_at | license | npm 体积 | 适配 Thinkback 图谱页 |
|---|---|---|---|---|---|
| [reaviz/reagraph](https://github.com/reaviz/reagraph) | 1,113 | **2026-06-25** | Apache-2.0 | 671KB | WebGL 图谱，React 封装，**peer `react >=16`（旧写法）**，依赖 three+drei+R3F（21 deps） |
| [cosmosgl/graph](https://github.com/cosmosgl/graph) | 1,330 | 2026-12-30 | MIT | 5,868KB | 🔥 **GPU 力导向图谱引擎**，全部计算+绘制在 fragment/vertex shader 里，几十万节点。peer `@luma.gl/* ~9.3.0` |
| [cosmograph-org/py_cosmograph](https://github.com/cosmograph-org/py_cosmograph) | 155 | 2026-10-20 | **GPL-3.0**（wrapper） | — | ⚠️ 其 JS 依赖 `@cosmograph/cosmograph@2.6.1` 是 **CC-BY-NC-4.0（非商用）** |
| [jacomyal/sigma.js](https://github.com/jacomyal/sigma.js) | 12,290 | 2026-12-23 | MIT | 3,411KB | WebGL2 图谱渲染器，十万级节点。**无 React 封装** |
| [graphology/graphology](https://github.com/graphology/graphology) | 1,785 | 2026-12-07 | MIT | 2,666KB | 图数据结构库，sigma 的底座 |
| [xyflow/xyflow](https://github.com/xyflow/xyflow) | 39,549 | 2026-12-29 | MIT | 1,309KB | React Flow，`@xyflow/react@13.1.0`，peer React ≥18 ✅，4 deps |
| [antvis/G6](https://github.com/antvis/G6) | 12,450 | 2026-12-30 | MIT | 7,423KB | `@antv/g6@5.1.1`，11 deps，含 `@antv/g-canvas` |
| [airbnb/visx](https://github.com/airbnb/visx) | 21,155 | **2026-06-22** | MIT | `@visx/shape` 222KB / `@visx/xychart` 421KB | peer React 18/19 ✅，但 visx 已 6 个月无提交 |
| [plouc/nivo](https://github.com/plouc/nivo) | 14,152 | **2026-07-21** | MIT | `@nivo/core` 248KB / `@nivo/line` 363KB | peer React 16–19 ✅ |
| [recharts/recharts](https://github.com/recharts/recharts) | 28,000 | 2026-12-30 | MIT | 8,742KB | v3.11.3，peer React 16.8–19 ✅，但 10 deps（react-redux/immer/reselect） |
| [tremorlabs/tremor](https://github.com/tremorlabs/tremor) | 3,809 | **2025-10-10** | Apache-2.0 | `@tremor/react@3.18.7` 483KB | ⚠️ **1 年+ 无提交；peer `react ^18.0.0`（不含 19）** |
| [TanStack/react-charts](https://github.com/TanStack/react-charts) | 3,132 | 2025-03-10 | MIT | 25KB | ❌ **仓库已 archived**（GraphQL `isArchived: true`），已被新仓库接替 |
| [TanStack/charts](https://github.com/TanStack/charts) | 896 | 2026-12-30 | MIT | `@tanstack/charts@1.7.2` 2,949KB | ✅ **新接替仓库**（2026-07-28 创建，2 个月内 896★），peer React 18/19 + preact |
| [leeoniya/uPlot](https://github.com/leeoniya/uPlot) | 10,780 | 2026-12-30 | MIT | 533KB | 极致性能时序图，无 React 封装 |
| [apache/echarts](https://github.com/apache/echarts) | 68,158 | 2026-12-29 | Apache-2.0 | 58,884KB（太重） | — |
| [vasturiano/react-force-graph](https://github.com/vasturiano/react-force-graph) | 3,409 | 2026-12-20 | MIT | 28,263KB | WebGL/2D/3D 力导向，React 封装，6 deps |

#### E. AI 原生交互 UI

| 上游仓库 | stars | pushed_at | license | npm 体积 | 判定 |
|---|---|---|---|---|---|
| [assistant-ui/assistant-ui](https://github.com/assistant-ui/assistant-ui) | 13,842 | 2026-12-30 | MIT | `@assistant-ui/react@0.16.1` 2,989KB | peer React 18/19 ✅，10 deps（含 zod/zustand/assistant-stream）。**完整聊天线程栈** |
| [vercel/ai-elements](https://github.com/vercel/ai-elements) | 2,559 | 2026-12-16 | NOASSERTION（LICENSE 实为 **Apache-2.0**） | `ai-elements@1.9.1` 9KB | shadcn registry 形态，**拷源码进项目**。依赖 `@rive-app/react-webgl2`（Rive 动画）+ `@xyflow/react` + `ai@^6` |
| [ibelick/prompt-kit](https://github.com/ibelick/prompt-kit) | 3,236 | 2026-09-28 | MIT | — | AI 输入区组件，37 deps |
| [flohoeller/affectui](https://github.com/flohoeller/affectui) | 3,110 | 2026-12-29 | MIT | — | **Agent 专用 UI**：agent tree / tool call / trace / handoff。**与 Thinkback「记忆溯源流」高度同构** |
| [CopilotKit/CopilotKit](https://github.com/CopilotKit/CopilotKit) | 39,470 | 2026-12-30 | MIT | — | 生成式 UI 框架，太重 |
| [ag-ui-protocol/ag-ui](https://github.com/ag-ui-protocol/ag-ui) | 24,115 | 2026-12-30 | MIT | — | Agent-UI 协议，非组件库 |
| [vercel-labs/json-render](https://github.com/vercel-labs/json-render) | 20,272 | 2026-12-24 | Apache-2.0 | — | JSON → 组件树渲染 |

#### F. 设计方法论 / Skill 类（他 fork 最密集的方向）

| 仓库 | stars | pushed_at | mcgrapeng fork | 对 Thinkback 的意义 |
|---|---|---|---|---|
| [pbakaus/impeccable](https://github.com/pbakaus/impeccable) | 133,707 | 2026-12-29 | ✅ DIFF | 设计词汇表；与 Thinkback 现有 `impeccable` skill 同源 |
| [nextlevelbuilder/ui-ux-pro-max-skill](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill) | 176,416 | 2026-12-29 | ✅ DIFF | — |
| [emilkowalski/skills](https://github.com/emilkowalski/skills) | 69,376 | 2026-12-28 | ✅ DIFF | **Design Engineer 方法论**：本机 skill 列表里也有 `emil-design-eng` |
| [VoltAgent/awesome-design-md](https://github.com/VoltAgent/awesome-design-md) | 149,217 | 2026-12-21 | ✅ DIFF | Thinkback 的 `DESIGN.md` 写法直接来自 `google-labs-code/design.md` |
| [heydamir/unslop](https://github.com/heydamir/unslop) | 35,507 | 2026-12-26 | ✅ DIFF | 去 AI 味 UI 的 skill |
| [ibelick/ui-skills](https://github.com/ibelick/ui-skills) | 12,796 | 2026-12-30 | ✅ DIFF | — |
| [jakubkrehel/skills](https://github.com/jakubkrehel/skills) | 14,777 | 2026-12-30 | ✅ DIFF | — |
| [oil-oil/oil-ui](https://github.com/oil-oil/oil-ui) | 4,973 | 2026-12-30 | ✅ DIFF | **探索多方向 + 比较的 UI 设计 skill**，与本任务三档方案方法同构 |
| [abdiraimov-otabek/dashboard-design-skill](https://github.com/abdiraimov-otabek/dashboard-design-skill) | 1,747 | 2026-09-09 | ✅ DIFF | **治理台直接对口**：KPI 瓦片/图表/状态/布局 + 截图 QA |
| [vercel-labs/web-interface-guidelines](https://github.com/vercel-labs/web-interface-guidelines) | 1,572 | 2025-10-05 | ✅ SAME | ⚠️ 1 年+ 无提交，仅借鉴 |

### 1.4 Starred 列表（29 条）——比 fork 更能反映"当下口味"

```
yetone/alma 8,238★        stencil-hq/tern 3,593★     langfuse/langfuse 39,229★
microsoft/FreeHand 15,366★ ibelick/skills 3,905★      stablyai/orca 225,336★
ethanplusai/sellbird 12,333★ thedotmack/claude-mem 124,628★
github/spec-kit 157,648★   tt-a1i/archify 115,786★     code-yeongyu/oh-my-openagent 71,671★
gaoyang/codex-powertools 13★   ← "本地用量看板与交互动效增强工具"
cruzedevelopment/use-ui-libraries 47★
appica-dev/appica-ui 512★   ← Thinkback 正在用
```
→ Star 里唯一的纯 UI 库是 **`appica-ui`（已 star + 已在用）**，加上 `use-ui-libraries`（"让 agent 用现成 UI 库而不是手搓"）。
**`gaoyang/codex-powertools`（"本地用量看板 + 交互动效增强"）说明他也在做"仪表盘动效增强"方向的工具。**

### 1.5 依赖溯源：`web/package.json` 里的四个库从哪来

`git log -S` 实测：

```
e96b3b3  2026-12-21 16:01  feat(web): 管理台视觉改造：总览 Hero、极光背景、数字滚动与侧栏动效
  「新增依赖：@appica/ui-react、@number-flow/react、@paper-design/shaders-react、motion。」
ba963f7  2026-12-30 18:04  feat(web): 视觉动效放宽为 Motion 6「仪器的呼吸」
```

**结论（关键）**：

| 依赖 | 来源 | 与 fork 集合的关系 |
|---|---|---|
| `@appica/ui-react@1.6.0` | `e96b3b3` 一次性引入 | **不是从 fork 来的**。mcgrapeng 只 star 了 `appica-dev/appica-ui`，没 fork |
| `@paper-design/shaders-react@0.0.84` | `e96b3b3` | 同上，**未 fork** `paper-design/shaders`（仓库里搜 `paper` 零命中） |
| `@number-flow/react@0.6.2` | `e96b3b3` | 同上 |
| `motion@14.14.0` | `e96b3b3` | 同上 |

**他 fork 了 motion（`motiondivision/motion`，DIFF_OID）但 fork 与依赖引入无因果关系。**
fork 集合是**独立的审美取样册**：729 个仓库里 UI/动效/视觉方向 60+ 个，而 `web/package.json` 一个都没用。
这解释了一个重要事实：**Thinkback 的视觉栈是「一次性灵感落地」，不是「持续跟随某条 registry 演进」。**

### 1.6 审美画像（从 fork 集合反推）

**他明确偏好（有仓库为证）**：

1. **Shader / WebGL 背景** — fork 了 `thebookofshaders`（GLSL 教材）、`liquid-glass`（WebGL 折射）、
   `anatomy`（"SVG + 可选 WebGL shader 和 3D 效果"）、`anidiagram`（"语义优先的动画架构图"）、
   `guizang-ppt-skill`（"杂志与 Swiss 排版风格 + 图片提示词 + **WebGL 动效**"）。
2. **高频微交互的"手感"** — fork 了 `liquid-glass`（**明确用弹簧物理**：`react-spring`）、
   `ola`（数字插值）、`cubepod`、`trig` 等小而专的库。
3. **"给 agent 的设计方法论"** — 20+ 个 UI skill 仓库（impeccable / unslop / ui-skills / emilkowal / oil-ui /
   dashboard-design-skill / design-extract / awesome-design-md / design.md / diagram-design / guizang-ppt-skill /
   **shadcn/improve**）。**这说明他的审美是靠 skill 规范化的，不是靠组件库。**
4. **编辑器级交互动效** — fork 了 `text-animate`（`appica`）、`GSAP`（3.15.1 + 官方 gsap-skills 20,712★）。
5. **"能跑起来的演示"** — `remotion` / `motion-canvas` / `raea` / `cinetic`（"用代码做电影级 launch film"）/
   `frontend-slides` / **`nexu-io/openmotion`（21,764★，"参考视频 → 品牌套件 → 导出 MP4"，300+ Motion.md 指南）**。
6. **⭐ 交互式知识图谱** — fork 了 `KnowifyLab/Understand-Anything`（**98,380★**，MIT，2026-12-27 活跃）。
   其 README 首句口号是 **"Graphs that teach > graphs that impress"**（会教人的图 > 好看的图），
   功能是「把任意代码库/知识库/文档变成可交互知识图谱，可探索、可搜索、可提问」。
   **这是与 Thinkback 记忆图谱页最直接的对标物**，也是他 fork 集合里**最被低估的审美信号**：
   他要的图谱是**"能教会人东西"的图**，不是"炫技的粒子"。
7. **⭐ 本地优先的 AI 设计工作台** — fork 了 `nexu-io/open-design`（**114,125★**，Apache-2.0，2026-12-30 活跃），
   描述：「19 个 Skills 加 71 套设计系统」「Create motion, prototypes, websites, apps, **dashboards**,
   presentations, images, and videos」。

**他没有 fork / 没有 sign 的**（反向证据同样有效）：
`recharts` / `visx` / `nivo` / `echarts` / `d3` 生态**全部缺席** → **他不做通用数据可视化库**。
`react-bits` / `magicui` / `aceternity` **缺席** → 他不追 registry 潮流（至少不在 GitHub 上追）。
`three` / `R3F` / `drei` 本体缺席（只 fork 了 `threeui` 组件目录站）→ **他不写 3D 场景**。
`cosmograph` / `sigma.js` / `reagraph` **缺席** → **他不追 GPU 图谱引擎**。

**综合画像**：
> **「纸面质感 + 单点 WebGL 高潮 + 严谨的设计规范 + 会教人的图谱」**。
> 不是 registry 拼接派，不是 3D 派对，不是流行动效库收集派，也不是 GPU 图谱派。
> 他要的是**一个全站成立的克制基调 + 一两处极高完成度的视觉爆点**，
> 并且这套基调要有文档和测试钉死；图谱要**承载信息**而不是**表演技术**。

**这与 Thinkback 现状高度吻合**——DESIGN.md 的「暖白纸面 / 近黑仪器舱 / 纸面的温度，仪器的呼吸」正是这个画像的产物。
**真正的问题不是"审美不对"，而是"爆点太少、太集中"。**

---

## 2. 第二步：Thinkback 管理台 UI 现状深度自检（只读）

### 2.1 设计系统基线（`DESIGN.md`，702 行）

| 维度 | 现状 | 关键约束 |
|---|---|---|
| 视觉主题 | 暖白纸面（亮）/ 近黑仪器舱（暗） | 暗色底 `#090909`，禁纯黑；层级只靠 1px 线与底色差 |
| 密度 | **Density 6**（Daily App 偏密） | 每页保留一个大数字锚点与呼吸区 |
| 变化度 | **Variance 4**（轻度不对称） | 侧栏+主区固定骨架；Hero 左对齐；不做杂志式错位 |
| 动效 | **Motion 6**（有呼吸感） | 四档时长（150/200/280/640ms）+ 两条缓动；**不用弹簧物理** |
| 主色 | `--brand: #3b6fd4`（单值跨主题） | 只染 logo 核心；饱和 64% ≤ 80%；7 个面对比度 ≥3:1 |
| 字体 | Fraunces（正文）+ Geist Mono（数字/ID）+ Noto Sans SC（中文） | 不用 Inter；数字不进衬线体 |
| 禁项 | 霓虹/外发光、饱和>80%、青→蓝→紫渐变、居中 Hero+3 等分卡、圆形 spinner、emoji | §7 |

**§6「常驻环境动效」（2026-12-30 放宽）四类**：
① 倒计时 pulse + fetch 进度条 ② 品牌描边光带（appica `BorderBeam`，3 处，7/9/9s）
③ hero 格栅扫光 `.hero-grid-scan`（10s）④ 仪表瓦片顶线流光 `.pulse-line-drift`（6s）
+ 页头 `.editorial-flow-rule`（12s，commit ba963f7 新增）
**预算约束**：只动 `transform`/`opacity`/`background-position`；逐像素过对比度审计；必须 `aria-hidden`；reduced-motion 压终态。

### 2.2 视觉栈实测清单

| 组件 | 位置 | 状态 |
|---|---|---|
| `AuroraBackdrop`（WebGL MeshGradient） | `web/src/components/aurora-backdrop.tsx` | ✅ 唯一 WebGL canvas。懒加载、无 WebGL2 零开销、MutationObserver 重读 token、`useReducedMotion` → speed=0 |
| `BorderBeam`（appica） | `overview-hero.tsx:18`、`overview.tsx:43`、`onboarding-dialog.tsx:21` | ✅ 3 处，常驻绕边 |
| `GradientGlow`（appica） | `overview-hero.tsx:19` | ✅ 仅描边（`glow={false}`）——因外发光撞 §7 禁令 |
| `TextAnimate`（appica） | `page-header.tsx:11`、`onboarding-dialog.tsx:22` | ✅ 标题逐字升起 |
| `BackgroundPattern`（appica） | `empty-state.tsx:7`、`onboarding-dialog.tsx:20` | ✅ |
| `SpotlightCard` | `spotlight-card.tsx` | ✅ 自实现（CSS 变量 + XOR mask），**非** aceternity 原版 |
| `Odometer` | `odometer.tsx` | ✅ `@number-flow/react` 翻牌 |
| `motion` | `main.tsx:13`（`MotionConfig reducedMotion="user"`）、`nav-link.tsx`、`command-palette.tsx`、`layout.tsx`（`LayoutGroup`）、`memory-graph-canvas.tsx`（`useReducedMotion`） | ✅ 封装良好：`lib/motion-tokens.ts` 从 CSS 变量读时长/缓动，**无硬编码毫秒** |
| `d3-force` | `memory-graph-canvas.tsx:27` | ✅ Canvas 2D 力导向 |

**`web/src/index.css` 实测统计**：1387 行 / **31 个 `@keyframes`** / 8 个 `@utility` / 28 处 `animation:` 简写。

### 2.3 视觉基线实测（读取 PNG 像素）

| 文件 | 侧栏平均 RGB | 主底 (600,20) |
|---|---|---|
| `dark-.png` | 17.3,17.3,17.4 | (9,9,9) ✅ 近黑仪器舱 |
| `light-.png` | 242.2,240.5,235.2 | (253,252,248) ✅ 暖白纸面 |
| `dark-graph.png` / `light-graph.png` | 同上 | ✅ |

**真实视觉诊断（读图结论）**：

1. **Overview（亮色）**：暖白纸面 + 顶部一块近黑"暗舱" hero（`section.dark` 作用域），暗舱内是极光 + 大数字 8,247 + 右舱趋势。
   **视觉语言成立，但极光只占 hero 右侧 40%，左侧被 `.aurora-scrim` 压成纯黑**——「震撼点」实际被裁成了一个窄条。
2. **System Pulse 四瓦片**：纯白卡 + 极淡品牌色渐亮 + 顶线流光。**克制到接近"无设计"**——四张卡完全等分等重，
   是 §7 明令的「3 列完全均分的特性行」的近亲，与「Variance 4 轻度不对称」有张力。
3. **Needs Attention 区**：红/紫左边框 + 徽章。**唯一的"报警"色**，对比其他区块足够跳。
4. **分布条区**（任务状态/数据分类/记忆来源）：纯文字 + 极细横条。**这是全站最"平"的区域**——三个卡片
   用了同一套"标签+条+数字"模板，无视觉差异化。
5. **记忆状态 8,689**：一条横贯全宽的四色堆叠条 + 下方图例。**唯一有"仪表"感的一块**。
6. **热力图（5min）**：绿/蓝两片格子。**色相与品牌蓝无关**，且两片用了绿/蓝——绿是 success 语义色（§2 分类色与状态色物理隔离），
   **这里存在潜在的语义色混用**（append 写入绿 / recall 检索蓝），与 DESIGN.md §2 的分类色体系不衔接。
7. **记忆图谱页（亮/暗）**：Canvas 2D，节点是实心圆点 + 细连线 + 48px 网格底纹，右侧节点列表。
   **暗色下非常干净，但完全谈不上"震撼"**——它看起来像一个调试工具，不像一个产品主舞台。
   且**亮色下节点标签可读性明显弱于暗色**（灰字压浅底）。
8. **治理操作页**：**大面积空白**。三张卡（删除/更新/重建）只渲染了第一张（DELETE），右侧 50% 是空的。
   这是"低信息密度 + 卡片壳"的组合，视觉上最弱的一页。
9. **侧栏**：64px 收起态，图标栏。**底色在亮色下是 242/240/235 的暖米灰**——与主底 253/252/248 差 13 级，
   分隔极弱；暗色下 17 vs 9 也只有 8 级。

### 2.4 测试门禁清单（引入重型动效会踩什么）

| 门禁 | 位置 | 约束 | 重型动效的影响 |
|---|---|---|---|
| **视觉回归** | `web/tests/behaviour/visual-regression.spec.ts` | 8 页 × 2 主题 × 2 断点 = **28 张整页基线**，`maxDiffPixelRatio: 0.02` | 🔴 **最大风险**。任何 GPU/canvas 逐帧渲染都可能超阈值 |
| **reduced-motion 冻结** | `web/playwright.config.ts` `reducedMotion: "reduce"` | 让 `useReducedMotion()` 返回 true → aurora speed=0 停 rAF | ⚠️ **只对遵守 `useReducedMotion` 的库有效**。R3F/three/sigma 若自跑 rAF，freeze 不掉 |
| **CSS 动画冻结** | `visual-regression.spec.ts` `FREEZE_CSS` | `animation-duration: 0s !important` | ⚠️ **对 WebGL 库无效**（README 已明写） |
| **确定性渲染旗标** | `playwright.config.ts` `launchOptions.args` | `--disable-lcd-text --disable-font-subpixel-positioning --font-render-hinting=none --force-color-profile=srgb --disable-gpu --disable-partial-raster --disable-skia-runtime-opts` | 🔴 **`--disable-gpu`** → WebGL 走 SwiftShader 软件渲染，**新 WebGL 组件在 CI 里行为与本地不同** |
| **渲染后对比度** | `web/tests/a11y/rendered-contrast.spec.ts` | 8 页 × 2 主题，**逐像素**测真实背景对比度 | 🔴 任何渐变/发光/流光叠在文字下都会实测失败（2026-12-30 已真实发生一次：hero 右舱灰字压极光 2.66–3.94:1） |
| **焦点可见性** | `web/tests/a11y/focus-visibility.spec.ts` | 8 页 × 2 主题，两帧差分 | 🟡 装饰层需 `pointer-events: none` |
| **环境动效白名单** | `web/src/overlay-motion.test.ts:104` `AMBIENT_ANIMATIONS` | 8 个名字：`shimmer, pulse-soft, hero-grid-scan, pulse-line-drift, sparkline-trace, bar-grow, editorial-fade-up, fetch-bar` | 🔴 **新增环境动效必须改这个 Set**，否则门禁红 |
| **动效 token 一致性** | `web/src/motion-touch-consistency.test.ts` | 无 `pointer-coarse`、token 真被用、无触屏复位块、环境动效有 reduced-motion 终态、BorderBeam 必须不带 `revealOn` | 🔴 新增动效必须走 token |
| **reduced-motion 覆盖** | `web/src/reduced-motion.test.ts` | 6 条断言（duration/delay/transition/scroll-behavior/伪元素） | 🟡 只查 CSS 块；JS 动画靠 `MotionConfig reducedMotion="user"`（`main.tsx:323`） |
| **字体约束** | `web/src/typography-contrast.test.ts`、`display-type-scale.test.ts`、`distribution-overflow.test.ts` | 无 px 字号、前景 ≥4.5:1、边框 ≥3:1、200% 字号不横向溢出 | 🟡 |
| **数据可视化对比度** | `web/src/data-viz-contrast.test.ts` | 分类维度不得用状态色、同维度不得两段同色、token 两套齐全 | 🔴 图谱/图表换色必踩 |
| **图谱语义** | `web/src/lib/memory-graph.test.ts` | 只画条目里已有的关系；不存在的边不编造 | 🔴 换图谱库必须保住"不编造"契约 |
| **变异审计** | `web/stryker.config.js` | 只变异 `src/lib/` 11 个纯函数模块 | 🟢 不受影响 |
| **CI 编排** | `.github/workflows/ci.yml` `web-gates` | `npm audit --audit-level=high`（阻断）→ unit → build → behaviour → a11y → visual | 🔴 **新依赖必须 0 high 漏洞**，否则 CI 第一个 step 就红 |

**新增一个 `@react-three/fiber` 的连锁成本**：
`npm audit --audit-level=high` 会拉进 three / drei / maath / troika-three-text / hls.js / mediapipe 等 21+ 传递依赖；
`--disable-gpu` 下 CI 的 WebGL 走软件渲染，`@react-three/drei` 的 `detect-gpu` 会返回不同结果；
视觉回归基线需在 CI 重新生成（且本地 mac 生成的不一定匹配）。**这是全仓最贵的一条路。**

### 2.5 自检核心短板（按影响排序）

| # | 短板 | 证据 | 严重度 |
|---|---|---|---|
| **S1** | **视觉高潮只在一页**。8 页里只有 Overview 有"震撼"，其余 7 页是同一套纸面卡片 | 读 4 张基线图；`graph.tsx`/`govern.tsx` 无任何环境动效 | 🔴 高 |
| **S2** | **记忆图谱页是手写 Canvas 2D**，在 2026 生态里落后一代（`reagraph`/`cosmos.gl`/`sigma` 都是 WebGL/GPU） | `memory-graph-canvas.tsx` 16KB 手写绘制 + 手工 hitTest + 手工标签描边 | 🔴 高 |
| **S3** | **Paper Shaders 只用了 1/31 个组件**。`LiquidMetal`/`GodRays`/`Metaballs`/`Dithering`/`PulsingBorder` 等全是现成的 | 实测 `import` 导出 31 个组件，仓库只用 `MeshGradient` | 🟡 中高 |
| **S4** | **极光被 scrim 裁成右半条**，「震撼」没有兑现到整屏 | `aurora-scrim` 44%/78% 实心档位；`aurora-mask` 只在右 58% 显形 | 🟡 中高 |
| **S5** | **治理页大面积空白**（右侧 50% 空），信息密度与"震撼"两头不占 | `light-govern.png` 实测：卡片区只占左半 | 🟡 中 |
| **S6** | **分布条三卡模板同质**，"任务状态/数据分类/记忆来源"视觉无差异 | `overview.tsx:535` 三次同构调用 | 🟡 中 |
| **S7** | **热力图用 success 绿**（append 写入），与 §2「分类色/状态色物理隔离」体系不衔接 | `overview.tsx` 5min 吞吐区绿/蓝格子 | 🟡 中 |
| **S8** | **视觉回归对 WebGL 脆弱**：靠 `reducedMotion: reduce` 侥幸过，不是工程保证 | `playwright.config.ts` 注释自陈"否则总览页基线靠运气过" | 🔴 高（工程风险） |
| **S9** | **`--disable-gpu` 使 CI 与本机 WebGL 行为分叉**，任何新 GPU 组件都无法本地复现 CI 像素 | `playwright.config.ts` launchOptions | 🟡 中 |
| **S10** | **无 scroll-driven / 3D / 粒子 / 文字解码类动效**，与 2026 潮流（scroll-driven animation、view transitions）脱节 | 依赖清单零 | 🟢 低（可选） |

---

## 3. 第三步：GitHub 2026 最新 UI / 动效 / 视觉技术（全部实测）

### 3.1 动效编排

| 库 | 版本 | stars | license | 体积 | React 19 | 判定 |
|---|---|---|---|---|---|---|
| **motion** | 15.0.4 | 37,886 | MIT | 1,095KB（`framer-motion` 10,624KB） | ✅ `^18 \|\| ^19` | ✅ **已在用，基础层最优**。Motion+ 付费但核心库免费 |
| **gsap** | 3.15.1 | 33,424 | **非标准 OSS**（"no charge" license） | 6,127KB，0 依赖 | N/A | ⚠️ **许可证不是 MIT**。Webflow 收购后 100% 免费含全部 bonus plugins（SplitText/MorphSVG/ScrollTrigger/Flip），**但**禁止"做竞品可视化动画构建器"。上�� 11-04 有提交（半活跃）。**对 Thinkback 风险偏高**：条款复杂 + 6MB |
| **animejs** | **5.1.0** | 76,758 | MIT | 2,412KB | N/A | ⚠️ **已是 v5 不是 v4**（任务书假设过时）。纯 JS 时间轴引擎，**不面向 React** |
| **@react-spring/web** | 10.1.2 | 29,429 | MIT | **55KB** | ✅ `16.8–19` | 🟡 **最轻的弹簧物理**。但 DESIGN.md §6 禁用弹簧物理 → 与既有决策冲突 |
| **lenis** | 1.3.32 | 18,104 | MIT | 563KB | ✅ `>=17` | 🟢 平滑滚动（scroll-driven 叙事的前提）。**运维台滚动联动收益低** |
| **ola** | — | 2,333 | MIT | 小 | N/A | 与 `@number-flow/react` 功能重叠，不建议再引 |

**关于 `motion` 的使用现状**：项目已装 `motion@14.14.0`，上游已到 **15.0.4**（2026-12-30）。
`motion@15` 依赖 `framer-motion@15`（10.6MB unpacked），比 14 更重；升级需重测视觉基线。

### 3.2 Shader / WebGL / WebGPU / 3D

| 库 | 版本 | stars | license | 体积 | React 19 | 判定 |
|---|---|---|---|---|---|---|
| **@paper-design/shaders(-react)** | 0.0.84 | 4,337 | **Apache-2.0** | 882KB + 421KB | ✅ `^18 \|\| ^19` | 🔥 **已在用，最该深挖**。31 个组件，同 API。⚠️ 官方 README 明确："**Please pin your dependency – we will ship breaking changes under 0.0.x**"（0.0.84 已发布 18 个版本，破坏性变更频繁） |
| **@react-three/fiber** | 9.8.2 / **10.0.0-beta.1** | 34,809 | MIT | 2,343KB | ✅ peer `>=19 <19.4`（**本机 React 19.3.0 在范围内**） | 🟡 v9.8.2 稳定；v10 beta **转向 WebGPU-first**（`/webgpu` 入口移除、默认渲染器换 WebGPU）。⚠️ 21 deps（drei）+ three 18.7MB；`--disable-gpu` 下 CI 行为分叉 |
| **@react-three/drei** | 10.7.9 | 10,397 | MIT | 1,713KB，21 deps | ✅ `react ^19` | 同上 |
| **three** | 0.188.0 | 123,486 | MIT | **18,775KB** | N/A | 太重，除非做真 3D |
| **postprocessing** | 6.39.6 | 3,257 | **Zlib** | 2,709KB | N/A | three 后处理（bloom/DOF），仅在有 3D 场景时有用 |
| **ogl** | 1.0.11 | 4,806 | **Unlicense** | **413KB** | N/A | ⚠️ 1.5 年无提交（仅借鉴）。极轻 WebGL，适合自写轻量 shader 背景 |
| **pixi.js** | 8.24.0 | 49,403 | MIT | **79,210KB** | N/A | ❌ 太重 |
| **@tsparticles/engine** | 4.6.0 | 9,208 | MIT | 1,227KB（+ slim 1,142KB） | ✅ | 🟡 粒子系统成熟，但"粒子=廉价炫技"风险高 |

**Paper Shaders 全组件与治理台适配度**：

| 组件 | 视觉效果 | 治理台适配 | 确定性风险 |
|---|---|---|---|
| `LiquidMetal` | 液态金属流动 | 🔥 记忆图谱页背景 / hero 边缘 | 中（走自己的 rAF） |
| `GodRays` | 体积光束 | 🔥 「可信溯源」隐喻极佳（光穿过记忆层） | 中 |
| `MeshGradient` | 软网格渐变 | ✅ **已在用**（hero 极光） | 已解决（speed=0） |
| `Metaballs` | 流体融合球 | 🟡 图谱节点可做成融合球（关系=粘连） | 中 |
| `PulsingBorder` | 脉冲描边 | 🟡 记忆状态徽章 | 低 |
| `Dithering` / `HalftoneCmyk` / `HalftoneDots` | 网点半调 | 🟡 暗色主题纸面质感 | 低 |
| `DotGrid` / `DotOrbit` | 点阵 / 轨道点 | 🟡 空态 / 加载态 | 低 |
| `PaperTexture` / `GrainGradient` / `PerlinNoise` / `SimplexNoise` / `NeuroNoise` | 纸质颗粒 | 🔥 **与「暖白纸面」主题天然契合**（替代 CSS 的 `.aurora-grain`） | 低 |
| `Swirl` / `Spiral` / `Voronoi` / `Warp` / `Water` / `FlutedGlass` / `Dithering` | — | 🟡 备选 | 低 |

### 3.3 现成高震撼组件生态（2026 现状）

| Registry | stars | 状态 | 与 Thinkback 的关系 |
|---|---|---|---|
| **react-bits** | 55,556 | 活跃（2026-12-29） | 🔥 视觉冲击最强（**220+ 组件/背景**）。⚠️ **MIT + Commons Clause**：可自由用于产品，**禁止把组件本身作为产品/包分发**。Thinkback 是闭源服务 → 合规 |
| **magicui** | 24,926 | 活跃（2026-12-30） | 🟢 Motion 驱动，与现有 `motion` 同源，无新依赖 |
| **cult-ui** | 8,294 | 2026-10-29（2 个月） | 🟢 150+ 动画 shadcn 组件，**CLI 拷源码进项目**（无运行时依赖）——**零包体积成本** |
| **motion-primitives** | 7,372 | 2026-09-28 | 🟢 基于 `motion`，已装 |
| **animate-ui** | 5,709 | 2026-12-21 | ⚠️ MIT + Commons Clause |
| **kokonutui** | 2,551 | 活跃（2026-12-30） | 🟢 AI 组件 + UI，Motion + shadcn |
| **eldoraui** | 1,980 | 2026-09-26 | 🟢 |
| **cosscom/ui**（原 Origin UI） | 11,412 | 活跃（2026-12-30） | 🟢 **注意：Origin UI 旧仓库 `shadcn/originui` 只有 20★ 且 2025-08 停更，已并入 cosscom/ui** |

**Registry 复制源码 vs 装包的成本对比（Thinkback 特有）**：
Thinkback 是**闭源 Apache-2.0 服务**，不是组件库发行者 → **registry 源码复制几乎无许可证风险**
（只要不是把组件本身打包分发）。这是「不新增依赖就获得视觉冲击」的最优路径：
`cult-ui` / `motion-primitives` / `magicui` 的组件都是 `shadcn add` 拷源码，
可**直接复用 Thinkback 现有的 CSS 变量 token 体系**（不引新 token，与 §2「token 块外无裸 hex」护栏兼容）。

### 3.4 图谱与数据可视化（治理台核心舞台）

**Thinkback 现状**：`web/src/components/memory-graph-canvas.tsx`（16,244 字节）—— 手写 Canvas 2D + `d3-force`：
`forceLink`(46/78px) + `forceManyBody`(-170) + `forceCenter` + `forceCollide` + 自写 `boundForce`；
`alphaDecay = 1 - 0.001^(1/170)`，约 3 秒收敛后停 rAF；
reduced-motion 走 `sim.tick(340)` 直接到终态（**确定性极好**）；
标签描边打底色保证可读；命中检测手写 `hitTest`。
**设计取舍写在注释里**："DESIGN.md §6 把『一屏只一个 WebGL canvas』钉成硬约束"。

**⭐ 用户自己 fork 的对标物：`KnowifyLab/Understand-Anything`（98,380★，MIT，2026-12-27 活跃）**

这是本报告最重要的一条发现。他的 README 首句是：

> **"Graphs that teach > graphs that impress."**（会教人的图 > 好看的图）
> Turn any codebase, knowledge base, or docs into an interactive knowledge graph you can **explore, search, and ask questions about**.

与 Thinkback 记忆图谱页逐条对位：

| Understand-Anything 的能力 | Thinkback 图谱页现状 | 差距 |
|---|---|---|
| 可探索（explore） | ✅ 点击节点看关联 | 一致 |
| 可搜索（search） | ❌ 图上无搜索（要跳回记忆浏览器） | 🟡 缺 |
| 可提问（ask questions） | ❌ 无任何图上问答 | 🔴 **缺，且这是最有价值的一条** |
| "会教人"（teach） | ❌ 图只呈现结构，不解释结构 | 🔴 **缺** |

→ **这条 fork 直接回答了"用户到底想要什么样的图谱"**：
他要的不是 GPU 粒子炫技，而是**能回答问题的记忆关系图**。
这与本报告 §3.4 的技术结论（B1：保留 d3-force）**方向一致**——
真正的升级是**给图谱加"提问/搜索/解释"能力**，而不是换渲染引擎。

**升级选项实测对比**：

| 方案 | stars | license | 体积 | 依赖 | React 19 | 确定性 | 适配 Thinkback |
|---|---|---|---|---|---|---|---|
| **reagraph** | 1,113 | Apache-2.0 | 671KB | 21（three + drei + R3F + graphology + d3-*） | `react >=16`（旧写法，实测 peer 未含 19 上界） | ⚠️ 依赖 R3F → WebGL + rAF | 🟡 成熟，但依赖树过重 |
| **@cosmos.gl/graph** | 1,330 | MIT | 5,868KB | 12 + peer `@luma.gl/* ~9.3.0` | N/A（框架无关） | ⚠️ 全 GPU shader 模拟 | 🔥 **十万级节点 GPU 力导向**，最"震撼" |
| **sigma.js** | 12,290 | MIT | 3,411KB | 2（events, graphology-utils） | N/A | 🟡 WebGL2 | 🟡 需自写 React 封装与布局（无 forceatlas2 内置） |
| **@cosmograph/react** | — | ⚠️ **CC-BY-NC-4.0 非商用** | 578KB + 1,288KB | 18 | `>=16.8 \|\| ^17 \|\| ^18`（**不含 19**） | — | ❌ **非商用许可，企业产品不可用** |
| **@xyflow/react** | 39,549 | MIT | 1,309KB | 4（zustand/classcat） | ✅ `>=18` | 🟢 DOM 渲染，天然确定性 | 🟡 **节点图编辑器范式**（可拖拽编排），不是网络力导向 |
| **@antv/g6** | 12,450 | MIT | 7,423KB | 11 | N/A | 🟡 | 🟡 功能最全，最重 |
| **react-force-graph** | 3,409 | MIT | 28,263KB | 6（含 3D/AR/VR） | `react:*` | ⚠️ | 🟡 2D 版很轻量可用，3D 版重 |
| **@tanstack/charts**（新） | 896 | MIT | 2,949KB | 19 | ✅ `^18 \|\| ^19` + preact | 🟢 | 🟡 通用图表语法（非图谱） |
| **recharts** | 28,000 | MIT | 8,742KB | 10 | ✅ `^16.8–^19` | 🟢 SVG | 🟡 已在 2026 活跃；10 deps 偏重 |
| **@nivo/core** + line | 14,152 | MIT | 248KB + 363KB | 14/12 | ✅ `16.14–^19` | 🟢 SVG | 🟢 **最轻**，但 2026-07-21 后 5 个月无提交 |
| **@visx/shape / xychart** | 21,155 | MIT | 222KB / 421KB | 5/16 | ✅ `^18 \|\| ^19` | 🟢 SVG | 🟢 可控性最强，但 2026-06-22 后无提交 |
| **uplot** | 10,780 | MIT | **533KB** | 0 | N/A | 🟢 canvas | 🟢 时序图极致性能，但无 React 封装 |
| **@tremor/react** | 3,809 | Apache-2.0 | 483KB | 7 | ⚠️ `react ^18.0.0`（**不含 19**） | 🟢 | ⚠️ **1 年+ 无提交 + peer 不含 React 19** → 不建议 |

**关键结论**：**图谱页最该追的不是"换一个图谱库"，而是"保留 d3-force 布局 + 升级渲染层"**。
`d3-force` 是 ISC、零依赖、固定种子 LCG（确定性），这是当前视觉回归能稳住的根本原因。
任何引入 WebGL 图谱的方案都会打破这个性质，除非同样实现"测试态冻结/种子固定"。

### 3.5 AI 原生交互 UI

| 库 | stars | license | 体积 | 判定 |
|---|---|---|---|---|
| **affectui** | 3,110 | MIT | — | 🔥 **最契合**。定位就是「UI for AI agents：agent trees / tool calls / traces / handoffs / approvals」。**Thinkback 的「记忆溯源流」本质是 trace UI** —— 可借鉴其交互模型而不引依赖 |
| **vercel/ai-elements** | 2,559 | Apache-2.0（LICENSE 实测） | 9KB（registry 形态） | 🟡 shadcn registry，**拷源码进项目**。含 `@rive-app/react-webgl2`（Rive 动画）+ `@xyflow/react` + `ai@^6`。适合做「对话式查记忆」的输入区与流式渲染 |
| **assistant-ui** | 13,842 | MIT | 2,989KB | 🟡 完整聊天线程栈，10 deps（含 zod/zustand/assistant-stream）。Thinkback 目前**没有对话入口**，引入前需先想清楚产品定位 |
| **prompt-kit** | 3,236 | MIT | — | 🟡 AI 输入区组件，37 deps 太重，可只抄源码 |

**产品判断**：Thinkback 定位是「企业 AI 助手的可插拔记忆服务」，管理台是**治理台不是对话台**。
因此 AI 原生 UI 的正确用法是**借鉴交互模型**（溯源流 / 命令面板 / diff 视图），
而不是引入完整聊天栈。这与 `affectui` 的"借鉴而非引入"结论一致。

---

## 4. 第四步：三档视觉升级路线 + 深度自检问题清单

### 4.0 真实张力诊断（诚实版）

用户这次的表述：「**极其看重页面/UI/视觉/交互，喜欢震撼的视觉效果，追求潮流，确保极佳水准**」。

DESIGN.md 现状：「**暖白纸面 / 近黑仪器舱 · 纸面的温度，仪器的呼吸 · Density 6 / Variance 4 / Motion 6**」，
且 §7 明确**禁霓虹/外发光、禁饱和>80%、禁居中 Hero+3 等分卡、禁 Inter、禁 emoji**。

**张力不在"要不要更炫"，而在三个更具体的错配**：

1. **"震撼" vs "Density 6 + Variance 4"**：
   震撼感通常靠**大面积留白 + 单一极强视觉主体**（拉满对比、压掉一切杂讯）。
   Density 6 是"每屏塞更多数字"，Variance 4 是"轻度不对称"。**两者天然互相拆台**：
   一个塞满的页面不会让人震撼，只会觉得吵。
   → **真正的解法不是加装饰，是"减 + 聚焦"**：在已经是 Density 6 的总览页里，
   震撼必须来自**把一个数字/一个区域推到极致**，而不是给 12 个卡片各加一层光效。
2. **"潮流" vs "不用弹簧物理 + 四档时长"**：
   2026 潮流前端大量用**弹簧/惯性**（`liquid-glass` 明确用 react-spring；Motion 生态本身也主推 spring）。
   DESIGN.md §6 白纸黑字「不用弹簧物理」。
   → **这不是"落后"，是取舍**。但取舍有代价：全站动效偏"机械准时"，缺少"物理有机感"。
   → **可行解**：**分层**。保留"仪器层"（仪表、状态、反馈）用 token 化时长（机械感 = 可信）；
   在"展示层"（hero、图谱、空态、引导）允许**一次性入场**用弹簧/惯性（入场有机的瞬间不传递信息）。
   这样既拿到"手感"，又不让状态动效变得不可预测。
3. **"确保极佳水准" vs "当前只有 1 页有视觉高潮"**：
   现状不是水准不够，而是**投入分布不均**：技术债全押在 Overview hero，
   图谱页/治理页/记忆页是裸的。
   → **最高杠杆的动作是把已有能力（Paper Shaders 31 组件里那 30 个未用的、
   appica 的 registry 组件、已有的 Spotlight/BorderBeam/TextAnimate）复制到其余 7 页**，而不是引入新的重库。

### 4.1 三档方案

---

#### 档位 A：保守增强（"在同一语言里加密度"）

**视觉概念**：不动主题/字体/token。保持「纸面的温度，仪器的呼吸」。把已有的四类环境动效
**从 1 页扩展到 8 页**，并把 Paper Shaders 从 1 个组件扩到 3–4 个（全部走同一包、同一 license）。

**字体与色彩 token**：**完全不动**（Fraunces + Geist Mono + Noto Sans SC；
`--brand` 单值、分类色六档、状态色六档全保留）。

**引入的库**：
- **foundation 保留**：`@appica/ui-react`、`@paper-design/shaders-react`、`@number-flow/react`、`motion`（**零新依赖**）
- **registry 复制源码**（`shadcn add` 拷源码，无运行时依赖）：
  `cult-ui`（MIT，150+ 动画组件）、`motion-primitives`（MIT，已装 motion）、
  `magicui`（MIT，Motion 驱动）——**全部拷贝源码并改写为 Thinkback 的 CSS 变量 token**
- **专项重型库**：**无**

**"震撼时刻"分布**：

| 页面 | 震撼点 | 实现 | 成本 |
|---|---|---|---|
| Overview | 极光强度提升（scrim 放宽到 35%/72%） | 改 `aurora-scrim` 档位 + `aurora-mask` 到 45% | 低 |
| **Memory Graph** | 图谱背景加 `PaperTexture`/`GrainGradient` 纸纹 + 节点 hover 涟漪 | Paper Shaders + CSS | 中 |
| **Memories** | 列表页头加 `DotOrbit` 微粒场（低透明度） | Paper Shaders | 中 |
| **Govern** | 三卡加 `PulsingBorder` 状态描边（仅在 pending 时） | Paper Shaders + appica | 低 |
| 空态 | `Dithering`/`HalftoneDots` 半调网格替代当前 `BackgroundPattern` | Paper Shaders | 低 |
| 溯源 | `memory-detail` 抽屉加 `GodRays` 微光（仅"有源"标记） | Paper Shaders | 中 |

**治理表单不误伤可用性**：所有新增动效层一律 `aria-hidden` + `pointer-events-none`，
且**只加在装饰位（背景、描边、空态）**，绝不加在输入控件上方；
`rendered-contrast.spec.ts` 的逐像素对比度必须逐个通过（实测右舱灰字压极光已失败过一次）。

**包体积 / 60fps 预算**：
- **0 KB 新依赖**（registry 拷源码；Paper Shaders 已在 bundle 内）
- 新增 GPU canvas **≤ 1 个/页**，且 `speed=0` + `prefers-reduced-motion` 兜底（复用 aurora 的既有解法）
- 只动 `transform`/`opacity`/`background-position`

**测试态确定性策略**（沿用已验证解法）：
1. 每个新 shader 组件统一走 `useReducedMotion()` → `speed={0}`（照抄 `aurora-backdrop.tsx` 的模式）
2. `playwright.config.ts` 已全局 `reducedMotion: "reduce"` → 视觉回归截到的是**终态静态帧**
3. 新环境动效名加进 `overlay-motion.test.ts` 的 `AMBIENT_ANIMATIONS` Set
4. 新动画时长/缓动**必须走 `--duration-*` token**（`motion-touch-consistency.test.ts` 会查）
5. 重生成 28 张基线，**连跑两次验证 0 抖动**（既有做法，ba963f7 已验证）

**实施顺序**：
1. 扩 `aurora-scrim`/`aurora-mask` 档位（10 分钟，Overview 立刻更震撼）
2. Paper Shaders 扩到 `PaperTexture` + `GrainGradient`（背景纹理，全站）
3. 图谱页加纸纹 + 节点 hover 涟漪
4. 空态半调网格
5. 记忆列表页头 `DotOrbit`
6. 治理页 pending 描边
7. 重生成基线 + 双跑验证

**风险**：低。最坏情况是某个 shader 的 `speed=0` 没生效导致视觉回归抖动 → 用 aurora 的既有模式即可。

---

#### 档位 B：推荐突破（"把震撼集中到两个主舞台 + 修确定性基建"）

**视觉概念**：
**「仪器舱里的天体观测」**——保留暖白纸面作为"图纸"，把两个主舞台升级为"观测舱"：
- **Overview hero**：极光从"右半条"扩为"整舱星云"，主数字成为唯一发光主体
- **Memory Graph**：从"调试工具"升级为"**记忆星图**"——节点有体积、有光晕、有轨道
其余页面保持纸面克制（**这是对的**：治理台不需要每页都炫，需要的是"有一个地方能震住人"）。

**字体与色彩 token**：
- 字体**不动**（Fraunces/Geist Mono/Noto Sans SC 是资产）
- 色彩 token **加 2 个，不是改**：
  - `--ambient-glow`（装饰性辉光色，仅装饰层用，不参与任何对比度计算）
  - `--viz-3d-tint`（图谱 3D 深度色阶）
  - 两者都必须在 `:root` 和 `.dark` 同时声明（§2 铁律，Tailwind v4 会编译成独立规则）
- `--brand` **绝对不动**（单值跨主题是 §2 的硬约束，改它要同步 4 处文件）

**引入的库**：

| 类别 | 选择 | 理由 |
|---|---|---|
| **foundation 保留** | `motion`（升级到 15.x 后重测）、`@appica/ui-react`、`@paper-design/shaders-react`、`@number-flow/react`、`d3-force` | 全部已有 |
| **registry 复制源码** | `cult-ui` + `motion-primitives` + `magicui`（挑 6–10 个组件，如 `shimmer`/`gradient-text`/`animated-beam`/`border-beam`/`shimmer-text`） | **零包体积、零新 license 风险、可完全 token 化** |
| **专项重型库** | `@react-three/fiber@9.8.2` + `three`（**仅图谱页**）**或** 保留 Canvas 2D + 手写 WebGL 图层 | 见下方权衡 |

**图谱升级的三选一（必须决策）**：

| 选项 | 做法 | 优点 | 缺点 |
|---|---|---|---|
| **B1 推荐** | **保留 `d3-force` 布局不动**，只升级渲染层：Canvas 2D → WebGL2 自绘（~300 行），或叠一层 `@paper-design/shaders` 的 `Metaballs` 做节点融合 | ✅ **确定性完全保留**（d3-force 固定种子）；✅ 0 新依赖；✅ 增量可控 | 要自己写 WebGL 渲染与 hitTest |
| B2 | `reagraph`（671KB / Apache-2.0） | 开箱即用 WebGL 图谱 | ❌ 拖进 three(18.7MB) + drei(1.7MB) + 21 deps；❌ `npm audit --audit-level=high` 风险；❌ `--disable-gpu` 下 CI 分叉；❌ 破坏 `memory-graph.test.ts` 的"不编造边"契约 |
| B3 | `@cosmos.gl/graph`（5.9MB / MIT） | 🔥 最震撼（GPU 十万节点） | ❌ peer `@luma.gl/*` 整栈；❌ 全 GPU 模拟 → 确定性几乎无法保证 |

> **决策建议：走 B1。** 理由不是保守，而是 `d3-force` 的固定种子 LCG 是 Thinkback 视觉回归能稳住的**唯一支点**，
> 而 `reagraph`/`cosmos.gl` 都会替换掉它。在一个**有 28 张像素级基线 + 逐像素对比度审计**的门禁体系里，
> 「确定性」比「节点规模」值钱得多。Thinkback 的图谱是**一页最多 200 条记忆的取样**，根本不需要 GPU 级规模。

**"震撼时刻"分布**：

| 页面 | 震撼点 | 实现 | 确定性 |
|---|---|---|---|
| **Overview** | 极光整舱化 + 主数字辉光 + `GodRays` 体积光 | `aurora-scrim` 改档 + `GodRays` | speed=0 |
| **Memory Graph** | **记忆星图**：节点带光晕/轨道/融合球 **+ 「图上提问」面板**（按 `Understand-Anything` 对标：explore / search / ask） | B1：d3-force 不动 + WebGL 渲染层 + `Metaballs` 融合；**加搜索框 + 问答面板** | tick(340) 终态（沿用现有） |
| **记忆溯源** | `memory-detail` 的"来源反链"做成**溯源光路**（GodRays + 流动粒子） | Paper Shaders + CSS | speed=0 |
| **背景环境场** | `PaperTexture`/`GrainGradient` 全站纸纹（**替代**现在手写的 `.aurora-grain`） | Paper Shaders（更真实的颗粒） | 静态帧 |
| **治理表单** | **零新增动效**（保持现状） | — | — |

**治理表单如何不误伤可用性**（硬规则）：
1. 治理页**不引入任何 GPU 组件**——删除/更新/重建是**不可逆操作**，可读性与确认流程优先于视觉
2. 表单控件上方**不放**任何装饰层；装饰只在卡的最外圈 1px 描边
3. `rendered-contrast.spec.ts` 必须逐像素通过（这是现成门禁，直接当护栏用）
4. `focus-visibility.spec.ts` 必须通过（装饰层 `pointer-events: none`）

**包体积 / 60fps 预算**：
- 新依赖：**0 KB**（若走 B1）
- 若坚持走 B2/B3：**+19MB～25MB unpacked**，21+ 传递依赖，`npm audit --audit-level=high` 必查
- 每屏 GPU canvas **≤ 1**（Overview 已有 1 个 → 图谱页 1 个，**不同页不共存**）
- 目标：主线程 60fps；shader 帧预算 ≤ 4ms/帧

**测试态确定性策略**（本档的关键增量）：
1. **统一 shader 冻结协议**：新建 `components/shader-mount.tsx` 抽象，
   内部统一处理 `useReducedMotion → speed=0`、`IntersectionObserver → 离屏 speed=0`、
   `aria-hidden`、`pointer-events-none`。**所有** Paper Shaders 组件必须走它。
2. **视觉回归**：全局 `reducedMotion: "reduce"` 已是既有机制 → 所有新 shader 截到终态
3. **双跑验证**：每次重生成基线必须**连跑两次 0 抖动**（既有做法）
4. **a11y 审计**：新增动效页必须在 `rendered-contrast` 的 8 页 × 2 主题里通过
5. **回归护栏**：`overlay-motion.test.ts` 的 `AMBIENT_ANIMATIONS` 增补；
   `motion-touch-consistency.test.ts` 的时长 token 约束继续生效

**实施顺序**（每步独立可发布）：
1. **基建**：`shader-mount.tsx` 抽象 + 对应测试（不动视觉，先让门禁有标准）
2. **Overview**：极光整舱化 + `GodRays` → 重生成基线 → 双跑验证
3. **背景纹理**：全站 `PaperTexture`/`GrainGradient` 替换手写 `.aurora-grain`
4. **图谱 B1**：d3-force 不动，渲染层升级 WebGL → 保持 `memory-graph.test.ts` 语义
5. **溯源光路**：`memory-detail` 的来源反链动效
6. **registry 精选**：从 cult-ui / motion-primitives / magicui 拷 6–10 个组件并 token 化
7. 全量门禁 + 双跑基线

**风险**：
- 🔴 **图谱重写是本档最大工程风险**：自写 WebGL 渲染层意味着自写 hitTest、自写标签遮挡、自写 DPR 处理。
  缓解：保留 Canvas 2D 版本作为 fallback，WebGL 层只做"增强渲染"，命中仍用 2D 几何计算
- 🔴 **`--disable-gpu` 的 CI 分叉**：新 WebGL 图层在 CI 里走软件渲染，像素可能与本地不符
  → 缓解：图谱视觉回归基线**必须在 CI runner 上生成**（`scripts/check-visual-baselines.sh` 已有此路径）
- 🟡 一次改动面过大（28 张基线全换）→ 缓解：分 7 步，每步独立重生成 + 验证

---

#### 档位 C：激进重塑（"把治理台变成可演示的产品"）

**视觉概念**：
**「记忆星图观测舱」**——整个管理台从"运维台"重塑为"**可展示的记忆宇宙**"：
- 全站暗色优先（近黑仪器舱作主基调，亮色降级为次选）
- Overview = 星图主舞台；Memory Graph = 3D 记忆宇宙；记忆溯源 = 飞行式回溯
- 字体引入第二套 display（几何/科技感），与 Fraunces 形成对比

**字体与色彩 token**：
- **要动**：新增 display 字体族（破坏「不用 Inter」之外的排版基线）、色彩 token 大改（品牌色从单色→双极渐变）
- ❌ **与 §2/§3/§7 多条铁律直接冲突**（禁青→蓝→紫渐变、禁饱和>80%、禁霓虹外发光、品牌色禁随主题变色）
- ❌ 需先改 DESIGN.md 并重跑所有 token/对比度护栏

**引入的库**（全部为专项重型库）：
- `@react-three/fiber` + `three` + `drei`（**19MB+**）
- `@react-three/postprocessing`（bloom/DOF —— **霓虹外发光，与 §7 直接冲突**）
- `reagraph` 或 `@cosmos.gl/graph`
- `ai-elements` / `assistant-ui`（对话式查记忆）
- `gsap`（ScrollTrigger 滚动叙事）
- `react-bits` 组件（MIT+Commons Clause，可用于产品）

**"震撼时刻"**：每一页都是高潮（3D 星图、滚动叙事、流体背景、粒子爆炸转场）。

**治理表单如何不误伤可用性**：**做不到可靠保证**。
在重塑后的视觉密度下，`rendered-contrast.spec.ts`（逐像素对比度）与 `focus-visibility.spec.ts` 会持续红；
治理页的"复述 user_id(sc=all)"这种**高摩擦确认流程**在动效环境里极易被误触。

**包体积 / 60fps 预算**：
- **+25MB～40MB unpacked**，40+ 传递依赖，`npm audit --audit-level=high` 风险显著
- 移动端 60fps **难以保证**（WebGL + 后处理 + 3D）
- 首屏 LCP 受字体与 3D 初始化拖累

**测试态确定性策略**：
- 视觉回归**基本不可能保持**。3D + 后处理 + 粒子 = 逐帧不确定。
- 唯一出路：把 3D 页面从视觉回归里排除（`testIgnore`）或改成"断言不变式"而非像素比对
  → **这等于放弃当前最有价值的门禁**

**实施顺序**：需要先做定位级决策（这不再是 UI 升级，是产品重塑），且必须重写 DESIGN.md 全文。

**风险**：
- 🔴🔴 **与 DESIGN.md 现有全部铁律冲突**（§2 色彩禁令、§3 字体、§7 反模式、§6 动效预算）
- 🔴🔴 **视觉回归门禁失效** → 28 张基线形同虚设
- 🔴🔴 **与 Thinkback 定位冲突**：治理台的核心用户是运维/治理人员，
  "可演示的产品"会稀释"可证明的治理台"这一产品主张（ADR-0025：「可证明」从合规义务降为信任特征）
- 🔴 治理可用性回归风险最高
- 🟢 唯一优势：视觉冲击上限最高

> **明确结论：不推荐档位 C。** 它不是"更激进的 UI 方案"，而是"换产品"。

---

### 4.2 三档对比速查

| 维度 | A 保守增强 | **B 推荐突破** | C 激进重塑 |
|---|---|---|---|
| 新增依赖 | **0** | **0**（走 B1 图谱方案） | +25–40MB / 40+ deps |
| DESIGN.md 改动 | 只改 §6 白名单 | §2 加 2 个装饰 token、§6 扩白名单 | **全文重写** |
| 视觉高潮页数 | 8 页轻量 | **2 页重 + 6 页轻** | 8 页重 |
| 视觉回归基线 | 28 张重生成 | 28 张重生成 | ❌ **实质失效** |
| 逐像素对比度门禁 | 全过（需逐页验） | 全过（需逐页验） | 大概率持续红 |
| 治理可用性风险 | 低 | 中（图谱页重写） | **高** |
| 产品定位一致性 | ✅ 高 | ✅ 高 | ❌ 低 |
| 60fps 移动端 | ✅ | ✅（每页 ≤1 GPU canvas） | ⚠️ 难保证 |
| 实施周期 | 1–2 天 | 1–2 周 | 1–2 月 |
| 与用户「震撼」诉求的满足度 | 中（每页有呼吸感） | **高（两处真正震撼）** | 高（但不可持续） |

### 4.3 深度自检问题清单（交给实施者逐条回答）

**A. 视觉与美学**
1. 「震撼」在 Thinkback 里具体指什么？——是 hero 一处震住人（B 档），还是每页都要？（A/C 档）
2. Density 6 与"震撼"冲突时，砍哪一头？（砍密度 → 保留呼吸区；保密度 → 只做局部）
3. 四类常驻环境动效的**同时运行数**上限是多少？现在不限个数（DESIGN.md §6）——加到 8 页后要不要限？
4. `--brand` 恒为单值的约束，在"震撼"诉求下是否必须打破？（改它要同步 4 处文件）

**B. 动效工程**
5. Paper Shaders 的 `0.0.x` 破坏性变更频率（实测 0.0.67→0.0.84 共 18 版）——是否锁定精确版本并加 CI 版本检查？
6. 新增 shader 组件是否统一走 `shader-mount.tsx`（speed=0 / 离屏暂停 / aria-hidden / pointer-events-none）？
7. 弹簧物理：§6 明令禁用。要不要在"展示层"开一个例外口子？
8. `motion@14.14.0` → `15.0.4` 升级要不要现在做？（framer-motion 从 ? → 10.6MB）

**C. 图表与图谱**
9. 图谱页要不要离开 Canvas 2D？——若离开，`d3-force` 固定种子是否保留？
10. `memory-graph.test.ts` 的"只画已有关系、不编造边"契约在换库后如何保留？
11. 热力图用 success 绿是否违反 §2 分类色/状态色隔离？（自检项 S7）
12. 分布条三卡同质化（自检项 S6）——是否需要差异化视觉？

**D. 门禁与确定性**
13. 新 GPU 组件在 `--disable-gpu` 的 CI runner 上像素是否可复现？基线必须在 CI 生成？
14. `rendered-contrast.spec.ts` 的 8 页 × 2 主题 —— 新动效页全部要过逐像素对比度，谁负责？
15. `overlay-motion.test.ts` 的 `AMBIENT_ANIMATIONS` 白名单由谁维护？新增动效的登记流程是什么？
16. `npm audit --audit-level=high` 对新依赖是否过？（CI 第一道门禁）

**E. 产品与治理**
17. 治理页要不要动？（**建议：不动**）不可逆操作 + 高摩擦确认流程 = 可读性优先
18. 记忆溯源（memory-detail）要不要加动效？它是「可证明」的产品主张载体，动效会不会削弱"证据感"？
19. 引入 AI 原生 UI（affectui / ai-elements）是否意味着要做「对话式查记忆」？——这会改产品定位

**F. 资源与预算**
20. 每个新动效的 GPU 帧预算 ≤ ? ms？
21. 移动端（Pixel 7 基线）是否降级？（如关闭 shader、只留 CSS）
22. 视觉基线重生成 28 张的工作量与频率如何控制？

---

## 5. 附：全部实测命令与数据落点

| 数据 | 落点 |
|---|---|
| mcgrapeng 729 仓库全量 | `/tmp/mcgrapeng-repos.json`（8 页拼接后 `jq 'add'`） |
| **718 个 fork → 上游完整映射**（718 条，unresolved=0） | **`/tmp/fork-upstream-map.json`** |
| 72 个 UI/视觉方向上游的完整元数据 | 从上表派生（见 §1.3） |
| 早期 169 个 UI 候选的 parent 元数据（部分批次失败，仅供参考） | `/tmp/mcgrapeng-ui-all.json` |
| 2026 生态仓库元数据（57 个，stars/pushed/license/archived） | `/tmp/eco2026.json` |
| 上游 `package.json` 实测（依赖树/peerDeps/license） | `/tmp/eco-pkgjson.json` |
| npm registry 最新版元数据 + **unpackedSize 字节数** | `/tmp/registry-all.json` |
| npm 批量视图 | `/tmp/npm-exact.json` |
| GSAP 标准许可全文 | `/tmp/gsap-license.html`（正文已解析） |
| 视觉基线像素采样 | `web/tests/behaviour/__screenshots__/desktop/*.png`（用 PIL 读取） |

**关键实测命令**：
```bash
# 仓库全量（穷尽分页）
gh api 'users/mcgrapeng/repos?per_page=100&sort=pushed' --paginate --slurp | jq 'add'

# fork 上游
gh api graphql -f query='query { repository(owner:"X",name:"Y") { isFork parent { nameWithOwner stargazerCount pushedAt licenseInfo{spdxId} } } }'

# 包体积（字节）
curl -sL https://registry.npmjs.org/<pkg>/latest | jq '.dist.unpackedSize'
```

---

## 6. 给主代理的四条决策建议

1. **⭐ 图谱页的第一优先级不是换渲染引擎，是加"提问/搜索"能力**。
   用户自己 fork 了 `KnowifyLab/Understand-Anything`（98,380★，口号"Graphs that teach > graphs that impress"），
   而 Thinkback 图谱页只有"explore"，缺 "search" 与 "ask"。
   **给图谱加一个搜索框 + 一个问答面板，是低成本、高价值、且不碰任何确定性门禁的升级。**

2. **走档位 B 的 B1 图谱方案**（保留 `d3-force` 固定种子，只升级渲染层）。
   理由：视觉回归 28 张像素基线 + 逐像素对比度审计是本仓最有价值的资产，
   `d3-force` 的确定性 LCG 是它能成立的根本原因。`reagraph`/`cosmos.gl` 都会替换掉这个支点，
   而 Thinkback 图谱只有 ≤200 节点，GPU 规模优势用不上。
   **反向证据也支持这个判断**：他没 fork `cosmograph`/`sigma.js`/`reagraph`/`three` 任何一个。

3. **优先级排序应是「扩 Paper Shaders 组件」>「引 registry 源码」>「引新库」**。
   Paper Shaders 已在 bundle 内、Apache-2.0、31 个组件只用 1 个（`MeshGradient`）；
   registry（cult-ui / magicui / motion-primitives）都是 MIT + 拷源码 + 零运行时依赖。
   **这两条路径能让 7 个裸页面立刻有视觉层次，而不新增 1 KB 依赖、不破坏任何门禁。**

4. **先解一个工程债再谈视觉**：`playwright.config.ts` 的 `--disable-gpu` + `reducedMotion: "reduce"`
   这套组合目前让 Overview 的 WebGL 极光"靠运气过"（配置注释自陈）。
   建议先补一条**"视觉回归双跑 0 抖动"的 CI 断言**（连续两次跑 visual 比对哈希），
   再做任何新的 GPU 动效。否则每加一个 shader 都要靠人工双跑来保证。

**明确不建议**：引入 GSAP（许可证非 MIT，6.1MB，"Prohibited Uses" 条款复杂）、
引入 `@react-three/fiber`/`three`（+19MB、21+ 传递依赖、`--disable-gpu` 下 CI 分叉）、
引入 `@cosmograph/*`（**CC-BY-NC-4.0 非商用**，企业产品不可用）、
`@tremor/react`（peer 不含 React 19 且 1 年+ 无提交）、
`TanStack/react-charts`（**仓库已 archived**，新仓库是 `TanStack/charts`）、
`Origin UI`（旧仓库已停更，已并入 `cosscom/ui`）。

---

## 7. 补充：图谱页「密度」问题的实测诊断（2027-01-02 重构时补记）

> **这份补充是对本报告 §3.4 / §4 的自我更正。**
> 上面 §3.4 把图谱页的差距归因为「能力缺失（search / ask）」与「渲染技术落后一代」，
> 全文**零命中**「边聚合 / 分层布局 / 标签重叠 / 毛球 / 拥挤」——
> 也就是说，**这份调研从未诊断过密度问题**，方向性地把答案指向「换渲染引擎」。

### 7.1 实测数据（200 条记忆的真实规模）

| 指标 | 实测值 |
|---|---|
| 节点总数 | 479（200 记忆 + 48 用户 + 56 会话 + 6 槽位 + 6 实体） |
| 边总数 | 572（其中 **172 条槽位边汇聚到 6 个槽位节点**） |
| 画布面积 | 840×480 = 403,200px² ⇒ 每节点 842px² |
| 单个带标签节点的**最低**面积需求 | ~1,300px²（12px 标签 + 节点 + 间距） |
| 常驻标签冲突 | 73 个 32 字符会话 id（如 `education_episode_rewrite_en_003`）在 840×480 上**必然**互相压盖 |
| 通用截断后的区分度 | `education_epis…` —— **十个会话的标签完全一样** |

**结论**：479 个节点挤在每节点 842px² 的空间里，而每个带标签的节点需要 ~1,300px²。
**这是信息架构问题，不是渲染层问题** —— 换任何渲染引擎（WebGL / Sigma / Cosmos.gl）
都不会改变「每节点可用面积不足」这个事实。

### 7.2 上游可借鉴与不可借鉴（实测元数据）

| 上游 | ★ | License | 最近提交 | 判定 |
|---|---|---|---|---|
| [cognee](https://github.com/topoteretes/cognee) | 34,364 | Apache-2.0 | 2026-12-28 | ✅ **借鉴** `pickNonOverlappingLabels()`：优先级降序贪心剔除 + **节点圆本身作障碍物**（标签压住别的节点圆会被误读成那个节点的标签） |
| [vis-network](https://github.com/visjs/vis-network) | 3,659 | Apache-2.0 | 2027-01-01 | ✅ **借鉴**聚簇模型的思路（簇边替换簇内边、可逆）；❌ 不引依赖（1.9MB） |
| [force-graph](https://github.com/vasturiano/force-graph) | 2,189 | MIT | 2026-11-27 | ✅ **借鉴**命中区可单独放大（hub 半径 4px 时实际只有 10px 直径，极难点中） |
| [d3-hierarchy](https://github.com/d3/d3-hierarchy) | 1,289 | ISC | 2026-11-03 | ✅ **已引入**（3.1.3，零依赖，105KB）—— 只用它的 `treemap()` 做 squarified 面积分配 |
| [d3.ForceBundle](https://github.com/upphiminn/d3.ForceBundle) | 288 | **GPL-2.0** | **2018-05-04** | ❌ **不适用**：GPL-2.0 与本仓 Apache-2.0 冲突（§3(b) 传染）；无 seeded RNG（放弃确定性基线）；且它假设「层次化汇聚图」，而本仓的边是**平行扇出**，强行捆绑会造出假线索 |
| [cytoscape.js-cose-bilkent](https://github.com/cytoscape/cytoscape.js-cose-bilkent) | 140 | MIT | 2021-09-09 | ❌ **不适用**：需引 `cytoscape.js`；且换布局算法不解决密度 |
| [elkjs](https://github.com/kieler/elkjs) | 2,976 | **NOASSERTION**（EPL-2.0 + 商业双轨） | 2026-12-07 | ❌ **不适用**：许可证需法务确认；2MB WASM；ELK 的 layered 要求**有向无环**图，本仓是星型扇出 |

### 7.3 落地的三条结构性规格

见 `DESIGN.md` §8.2.1（密度规格）：**分组布局**（用户的簇 + 共享骨架的列表段）、
**边按 hub 聚合**（线宽编码连接数）、**标签预算 + 碰撞剔除**（节点圆作障碍物）。

### 7.4 两条给下次的教训

1. **不要自实现 squarified treemap**。自己推导的「行厚度 / 最扁平度」公式**错了两次**
   （第一版所有簇高度为 0 挤成一条带，第二版面积只填 37%），而写错**不报错**、
   只是画得歪。成熟实现（`d3-hierarchy`，ISC，零依赖）更划算。
2. **mock 数据必须尊重 `limit` 参数**。原来 mock 无视 limit、固定返回 50 条，
   于是图谱页想看 200 条却只拿到 50 条 —— **稠密图从来没进过像素基线**，
   这页的视觉回归形同虚设（而稠密图才是生产的常态）。

---

*报告完。所有数字均来自实测命令输出；未实测项已在正文明确标注。*
