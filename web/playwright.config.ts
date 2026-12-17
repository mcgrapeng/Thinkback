import { defineConfig, devices } from "@playwright/test";

/**
 * 渲染层回归测试配置。
 *
 * 为什么需要 Playwright：现有的 38 个测试文件（458 条断言）几乎都是
 * `expect(SOURCE).toMatch(...)` —— 它们断言**源码文本**里有没有某个字符串，
 * 而不是断言**渲染后的行为**。
 *
 * 这类测试的一个致命后果：它们会**把 bug 固化**。
 * 例如 touch-targets.test.ts 曾要求源码里必须出现 `-m-4`（用负 margin 扩大
 * 热区）—— 而这正是热区侵占邻居的根因。测试是绿的，交互是坏的。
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
  testDir: "./tests/behaviour",
  // 渲染层测试比单元测试慢（要起 dev server + 浏览器），超时放宽。
  timeout: 30_000,
  expect: { timeout: 5_000 },
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  workers: process.env.CI ? 2 : undefined,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : [["list"]],
  use: {
    baseURL: "http://localhost:7099",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    locale: "zh-CN",
    timezoneId: "Asia/Shanghai",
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
    command: "VITE_USE_MOCK=1 FRONTEND_PORT=7099 npx vite --port 7099 --strictPort",
    url: "http://localhost:7099",
    reuseExistingServer: !process.env.CI,
    timeout: 60_000,
    stdout: "ignore",
    stderr: "pipe",
  },
});
