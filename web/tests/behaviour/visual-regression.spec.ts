import { expect, test } from "@playwright/test";

/**
 * 视觉回归：全部 7 页 × 亮/暗两套主题的整页截图基线。
 *
 * 为什么需要这一层：现有的 vitest 层几乎全是 `expect(SOURCE).toMatch(...)` ——
 * 断言**源码文本**里有没有某个字符串，断言不了「渲染出来长什么样」。而 a11y
 * 层只查 axe 规则命中，查不出「样式悄悄跑偏」：比如 `row-hover-warm` 硬编码
 * 浅色 `#fdf8ed`，在暗色主题下对比度掉到 1.39:1 —— 那是 axe 的对比度规则
 * 抓到的，可要是有人把某个间距改成 3px 而不是 4px，axe 一声不吭。
 *
 * 基线怎么来：**在 Linux 容器里生成** ——
 *   scripts/gen-visual-baselines-linux.sh
 * 基线文件进版本库（web/tests/behaviour/__screenshots__/），评审时能看出
 * 这次改了哪一屏。
 *
 * **基线以 linux 为准**（CI runner 就是 linux）。基线是像素，像素取决于
 * 字体栅格化：macOS 的 CoreText 和 Linux 的 FreeType 对同一份字形、
 * 抗锯齿、字距的处理不同。实测同一页在两个平台上的 PNG 大小都不同
 * （desktop/light-.png：linux 619KB vs mac 642KB）。
 * maxDiffPixelRatio=0.02 能吸收大部分差异，但不保证全部（实测 mac 上
 * 14 张里 2 张仍超阈值）—— 所以**不要在 mac 上更新基线**，那会写出一份
 * 在 CI 上必然不匹配的文件。
 *
 * 为什么用 reduced_motion="reduce"：
 *   入场动画进行到一半时截图，得到的是半透明/位移中的中间态，基线永远对不上，
 *   而且这种"对不上"没有信息量。reduce 模式下动画直接落到终态 —— 截的就是
 *   用户最终看到的画面。这跟 a11y 层用 reduce 是同一个理由。
 *
 * 为什么关掉动画而不是等它播完：等播完会让每页多花 1~2 秒，7 页 × 2 主题
 * × 2 断点 = 28 张图，多等一分钟换一张更稳的基线不划算；终态才是要回归的东西。
 */
const PAGES = [
  "/",
  "/memories",
  "/tasks",
  "/govern",
  "/audit",
  "/config",
  "/integration",
] as const;

const THEMES = ["light", "dark"] as const;

/** 关掉所有动画与过渡，让截图落在稳定的终态。 */
const FREEZE_CSS = `
  *, *::before, *::after {
    animation-duration: 0s !important;
    animation-delay: 0s !important;
    transition-duration: 0s !important;
    transition-delay: 0s !important;
    caret-color: transparent !important;
  }
`;

test.describe("视觉回归", () => {
  for (const theme of THEMES) {
    for (const path of PAGES) {
      test(`${theme} ${path}`, async ({ page }) => {
        // 预置主题 + 跳过首次引导弹层（否则截图全是遮罩）
        await page.addInitScript(
          ([t]) => {
            window.localStorage.setItem("thinkback-onboarding-done", "1");
            window.localStorage.setItem("thinkback-admin-theme", t);
          },
          [theme],
        );

        await page.goto(path);
        // 等首屏数据落位：mock 模式下请求是本地 fixture，但仍要等 React 渲染完
        await page.waitForLoadState("networkidle");
        // 字体是自托管的（@fontsource 打进 bundle，不走网络），但 @font-face
        // 是异步应用的：不等它，截图会拿到 fallback 字体的画面 —— 基线看着
        // 对，渲染其实不对。document.fonts.ready 等的是「所有已用字体加载完」。
        await page.evaluate(() => document.fonts.ready);
        await page.waitForTimeout(300);
        await page.addStyleTag({ content: FREEZE_CSS });

        // 整页截图：只看首屏会漏掉长列表下半屏的样式问题。
        // 名字里不带平台 —— 平台由 snapshotPathTemplate 统一处理，
        // 基线以 linux 为准（CI runner 就是 linux）。
        await expect(page).toHaveScreenshot(`${theme}${path.replace(/\//g, "-")}.png`, {
          fullPage: true,
          animations: "disabled",
          maxDiffPixelRatio: 0.02,
        });
      });
    }
  }
});
