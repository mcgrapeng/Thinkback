import path from "node:path";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

/**
 * 变异审计专用的 vitest 配置。
 *
 * 与 vitest.config.ts 的唯一区别：排除两个**读仓库根目录**的契约测试。
 *
 * 为什么：Stryker 在沙箱里跑测试，沙箱只包含 web/ 目录。而
 * src/pages/integration.contract.test.ts 和 src/svg-assets.test.ts 要读
 * ../src/thinkback/api/*.py（前端路由与后端路由对账）—— 沙箱里没有这些
 * 文件，于是初始测试跑就报 ENOENT，整个变异审计起不来。
 *
 * 这两个测试本身是有价值的（它们守住前后端路由不漂移），它们照常在
 * 常规 vitest / CI 里跑，只是不参加变异审计 —— 变异审计的对象是
 * src/lib/ 下的纯逻辑模块，这两个契约测试跟那些模块无关。
 */
export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
    exclude: [
      "src/pages/integration.contract.test.ts",
      "src/svg-assets.test.ts",
      "node_modules/**",
      ".stryker-tmp/**",
    ],
    // Stryker 的 initial test run 会**并发**起 13 个 test runner 进程，每个进程
    // 都要新建 jsdom 环境（实测单进程 85s）。并发抢 CPU 时，jsdom 初始化 +
    // 首帧渲染很容易超过 vitest 默认的 5s —— 实测 `EmptyState > 渲染标题与描述`
    // 在 5000ms 处超时，Stryker 直接判「initial test run 有失败」并退出，
    // 门禁报的是一个和变异质量无关的假红。
    //
    // 15s 给足余量：本地单进程跑同样的用例只要 1.8s，15s 是并发下的宽裕值，
    // 不会让真的慢用例提前失败（真的慢会撞上 Stryker 的 timeoutMS）。
    testTimeout: 15_000,
  },
});
