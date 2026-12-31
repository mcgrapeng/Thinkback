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
 * 基线怎么来：在**本机**生成 ——
 *   scripts/gen-visual-baselines.sh
 * 基线文件进版本库（web/tests/behaviour/__screenshots__/），评审时能看出
 * 这次改了哪一屏。
 *
 * **基线不再绑定平台**（2026-12-30 起）。此前必须用 Linux 容器生成，因为
 * 像素取决于字体栅格化：macOS 的 CoreText 和 Linux 的 FreeType 对同一份
 * 字形、抗锯齿、字距的处理不同，而 Linux 默认还开 LCD 子像素渲染（中文
 * 带红蓝彩边）。两处改动解掉了这件事：
 *   1. 中文字体自托管（@fontsource/noto-sans-sc 简体中文子集，OFL-1.1）——
 *      两端用同一份 woff2 里的同一套字形，不再各自用系统字体。
 *   2. playwright.config.ts 的 launchOptions 加了确定性渲染的 Chromium
 *      旗标（--disable-lcd-text 等）—— 关掉 LCD 彩边，把抗锯齿路径拉齐。
 * 实测 mac vs GitHub ubuntu-latest 的页面差异：1.94%（系统字体）→ **0.04%**。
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
  "/graph",
  "/tasks",
  "/govern",
  "/audit",
  "/config",
  "/integration",
] as const;

const THEMES = ["light", "dark"] as const;

/**
 * 页面上每个可见汉字，是否都被某个**已加载**的 Noto Sans SC 字体面覆盖。
 *
 * 这直接证明「渲染出的中文用的是真字形」，而不是间接推断：在页面里跑这个
 * 函数（page.evaluate 会把函数体带进浏览器执行）。
 *
 * 为什么不直接用 document.fonts.check()：它的语义是「用这个族渲染**这串字符串**
 * 会不会用已加载的字形」，对还没被请求的分片也返回 false —— 分片版下实测：
 * 「审计日志」返回 false（它的分片未全部下载），而单字「审」「计」「志」都
 * 返回 true。用整串去查会误判。
 */
function chineseGlyphsCoveredByLoadedNoto(): boolean {
	const noto = [...document.fonts].filter((f) => f.family.includes("Noto Sans SC"));
	const ranges = noto
		.filter((f) => f.status === "loaded")
		.flatMap((f) =>
			(f.unicodeRange ?? "")
				.split(",")
				.map((s) => s.trim().replace(/^U\+/, ""))
				.filter(Boolean)
				.map((s) => {
					const m = s.match(/^([0-9A-Fa-f]+)-([0-9A-Fa-f]+)$/);
					return m
						? ([parseInt(m[1], 16), parseInt(m[2], 16)] as const)
						: ([parseInt(s, 16), parseInt(s, 16)] as const);
				}),
		);
	if (ranges.length === 0) return false;

	// 收集页面上所有可见中文（跳过 script/style 里的文本）
	const chars = new Set<string>();
	const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
	while (walker.nextNode()) {
		const node = walker.currentNode;
		if (!node) continue;
		if (node.parentElement?.closest("script,style,noscript")) continue;
		for (const ch of node.textContent ?? "") {
			if (/[\u4e00-\u9fff]/.test(ch)) chars.add(ch);
		}
	}
	if (chars.size === 0) return true; // 本页没有中文，不构成约束

	return [...chars].every((ch) => {
		const cp = ch.codePointAt(0) ?? 0;
		return ranges.some(([lo, hi]) => cp >= lo && cp <= hi);
	});
}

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
        // fonts.ready 只保证「当前已发起、且确实被用到的字体」就绪。
        // font-display 是 swap —— 首帧可能先用系统字体画一遍，等字体到了再换
        // 过去。若截图正好落在换字中间，拍到的就是一次性的回退字形
        // （基线上再也复现不了）。
        //
        // 判据：**页面上每个可见汉字，都被某个已加载的 Noto 字体面覆盖**。
        // 这直接证明了「渲染出的中文用的是真字形」，而不是间接推断。
        //
        // 为什么不用 document.fonts.check()：它的语义是「用这个族渲染这段
        // 字符串会不会用已加载的字形」，对**还没被请求的分片**也返回 false
        // —— 分片版下实测：「审计日志」返回 false（它的分片未全部下载），
        // 而单字「审」「计」「志」都返回 true。用整串去查会误判。
        //
        // 为什么不用「所有 Noto 面都 loaded」：页面上没出现过的字重对应的
        // 字体面根本不会被请求，状态恒为 unloaded。
        await expect
          .poll(async () => page.evaluate(chineseGlyphsCoveredByLoadedNoto), {
            timeout: 15_000,
            message: "中文字体（Noto Sans SC）未在 15s 内加载完成",
          })
          .toBe(true);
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

// 证据链光路的**元素级**基线（U5 / ADR-0039 §8.3）。
//
// 为什么单独一条而不是并进整页截图：证据链在记忆详情**抽屉**里，
// 整页截图截不到它（抽屉是浮层，不在整页 DOM 流里）。
//
// 截**组件自身**而不是抽屉：抽屉里还有 tab、按钮等别的元素，它们变了
// 会让这条基线跟着红 —— 那不是光路的问题。组件级基线只盯光路本身。
test.describe("证据链光路", () => {
  for (const theme of THEMES) {
    test(`${theme} 证据链光路`, async ({ page }) => {
      await page.addInitScript(
        ([t]) => {
          window.localStorage.setItem("thinkback-onboarding-done", "1");
          window.localStorage.setItem("thinkback-admin-theme", t);
        },
        [theme],
      );

      await page.goto("/graph");
      await page.waitForLoadState("networkidle");
      await page.evaluate(() => document.fonts.ready);
      await page.getByRole("searchbox", { name: /在图谱里搜索|Search in the graph/ }).fill("用户");
      const firstMatch = page
        .getByTestId("graph-search-results")
        .locator("button")
        .first();
      await expect(firstMatch).toBeVisible();
      await firstMatch.click();
      await page.getByRole("button", { name: /查看详情|View details|Details/ }).first().click();
      await page.getByRole("tab", { name: /来源反链|^Source$/ }).click();

      const chain = page.getByTestId("evidence-chain");
      await expect(chain).toBeVisible();
      await page.waitForTimeout(300);
      await page.addStyleTag({ content: FREEZE_CSS });

      await expect(chain).toHaveScreenshot(`evidence-chain-${theme}.png`, {
        animations: "disabled",
        maxDiffPixelRatio: 0.02,
      });
    });
  }
});
