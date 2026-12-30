import { defineConfig, devices } from "@playwright/test";

/** dev server 端口。CI 固定 7099；本地并行跑多个会话时用 PW_PORT 换个端口。 */
const PORT = process.env.PW_PORT ?? "7099";

/**
 * 渲染层回归测试配置。
 *
 * 为什么需要 Playwright：现有的 38 个测试文件（458 条断言）几乎都是
 * `expect(SOURCE).toMatch(...)` —— 它们断言**源码文本**里有没有某个字符串，
 * 而不是断言**渲染后的行为**。
 *
 * 这类测试的一个致命后果：它们会**把 bug 固化**。
 * 例如 touch-targets.test.ts 曾要求源码里必须出现 `-m-4`（用负 margin 扩大
 * 热区）—— 而那正是热区侵占邻居的根因。测试是绿的，交互是坏的。
 *
 * 这一层用真实浏览器验证行为，覆盖审计中确认过的 12 个 P0/P1：
 *   焦点行选择、选中条命中区、同 tick 仅 1 个 POST、唯一 operation ID、
 *   在途反馈、滚动恢复、End 焦点可见、浮层回焦、44px 9×9 采样、
 *   200% 无横向溢出、Sheet 背景不滚动、对比差异不用错误红。
 *
 * mock 模式（VITE_USE_MOCK=1）：不依赖后端 / Postgres / Milvus / LLM，
 * 测试可以离线跑。治理提交这类写操作仍然打真实 HTTP，但走 mock 插件的
 * 固定响应 —— 我们要验的是「发了几次、发了什么」，不是后端语义。
 */
export default defineConfig({
  // 测试目录按环境变量切换。
  //
  // 默认跑 tests/behaviour/（交互与视觉回归）。可访问性审计
  // （tests/a11y/：渲染后对比度 + 焦点指示器可见性）**单独跑** ——
  // 它们有自己的 npm script 与独立的 CI step，原因是耗时：每页每个控件
  // 要截两帧做逐像素比对，跟着 behaviour 跑会让那个步骤再长一截，
  // 还让失败原因混在一起（曾因如此，CI 报「Frontend behaviour tests
  // 超时」，而超时的是 a11y 审计，看不出来）。
  //
  // 用环境变量而不是 testIgnore：testIgnore 会把**显式指定文件**也滤掉
  // （`playwright test tests/a11y/xxx.spec.ts` 会报 "No tests found"）。
  testDir: process.env.PW_SUITE === "a11y" ? "./tests/a11y" : "./tests/behaviour",
  // 截图基线的命名规则。
  //
  // 默认规则会把平台名（darwin/linux/win32）塞进文件名，于是 mac 上生成的
  // 基线在 CI（linux）上永远匹配不上 —— 每个平台的字体栅格化和抗锯齿不同，
  // 这本该是「平台差异」，但对门禁来说只意味着「基线用不了」。
  //
  // 这里把平台从文件名里去掉，并约定**基线以 linux 为准**（CI runner 就是
  // linux）：{projectName} 区分 desktop/mobile，{arg} 是用例自己给的名字。
  // 换平台要重新生成基线：npm run test-behaviour:visual -- --update-snapshots
  snapshotPathTemplate: "{testDir}/__screenshots__/{projectName}/{arg}.png",
  // 渲染层测试比单元测试慢（要起 dev server + 浏览器），超时放宽。
  //
  // 可访问性审计（PW_SUITE=a11y）要更宽：它每页每个控件截两帧做
  // 逐像素比对，/memories mobile 是元素最多的页面。
  // 实测本地 mac 10.9 秒，CI runner（慢约 3 倍）**32 秒 —— 撞上 30 秒
  // 的上限**（CI 首次跑挂的就是这个）。所以给这一套单独放宽到 90 秒。
  //
  // 放宽超时而不是继续压耗时：压到 15ms 的 Tab 等待会读到上一个元素的
  // 样式（误报「没有焦点环」），压采样数量会漏掉控件 —— 都是在用
  // 覆盖面换时间，不划算。
  timeout: process.env.PW_SUITE === "a11y" ? 90_000 : 30_000,
  expect: { timeout: 5_000 },
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  workers: process.env.CI ? 2 : undefined,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : [["list"]],
  use: {
    baseURL: `http://localhost:${PORT}`,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    locale: "zh-CN",
    timezoneId: "Asia/Shanghai",
    // 视觉回归必须开 reduce（2026-12-29 实测）：
    //
    // 总览 hero 的极光底是 WebGL MeshGradient（@paper-design/shaders），
    // 它走自己的 rAF，**不受 CSS 的 animation-duration 影响** —— 所以
    // Playwright 的 `animations: "disabled"` 与测试里注入的 FREEZE_CSS
    // 都冻不住它。实测同一份代码两次独立运行，总览页相差 108,601 px
    // （占全图 2.92%），已经**超过 maxDiffPixelRatio=0.02 的阈值** ——
    // 也就是说视觉门禁在总览页上是靠运气过的。
    //
    // reducedMotion="reduce" 让 useReducedMotion() 返回 true，
    // aurora-backdrop 于是把 speed 传 0（ShaderMount 在 speed 0 时停 rAF，
    // 只画第 0 帧的静态渐变）→ 极光成了一张静止的图。
    // 实测开 reduce 后：7 页 × 亮/暗 14 张，两次独立运行**逐像素完全相同**
    // （0 px 差异）；不开 reduce 时仅总览页就有 108,601 px 的抖动。
    //
    // 这也正是 visual-regression.spec.ts 开头注释「为什么用
    // reduced_motion="reduce"」写的那件事 —— 注释一直在说该这么做，
    // 但配置里从没设过。现在把它接上。
    reducedMotion: "reduce",
  },
  projects: [
    {
      name: "desktop",
      use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } },
    },
    {
      name: "mobile",
      use: { ...devices["Pixel 7"], viewport: { width: 390, height: 844 } },
    },
  ],
  webServer: {
    // 端口可覆盖：本地并行跑多个会话时，固定 7099 会互相抢端口
    // （vite --strictPort 撞了就直接失败）。CI 里固定 7099。
    command: `VITE_USE_MOCK=1 FRONTEND_PORT=${PORT} npx vite --port ${PORT} --strictPort`,
    url: `http://localhost:${PORT}`,
    reuseExistingServer: !process.env.CI,
    timeout: 60_000,
    stdout: "ignore",
    stderr: "pipe",
  },
});
