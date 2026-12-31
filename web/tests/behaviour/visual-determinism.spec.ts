import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import { createHash } from "node:crypto";

/**
 * 视觉回归的**确定性门禁**（U1）。
 *
 * ## 为什么需要这一层
 *
 * 现有的视觉回归是「**当前渲染 vs 静态基线**」的比对。它能发现「样式跑偏」，
 * 但发现不了另一类问题：**这次渲染和上次渲染不一样**。
 *
 * 那个问题在实践中长这样：
 *
 * - 页面里有一个**每秒跳一次**的倒计时（`RefreshCountdown`：「距下次刷新 29s」）
 *   和一个**每秒跳一次**的「上次同步」计时（`StaleIndicator`）。它们让
 *   截图的像素**每秒都在变**。
 * - 页面里有一个 WebGL canvas（总览 hero 的极光），它走自己的 rAF，
 *   **CSS 的 `animation-duration: 0` 冻不住它**。
 * - 页面每 30 秒轮询一次，每次轮询把 `dataUpdatedAt` 刷新 ⇒ 倒计时重置。
 *
 * 这些**不会让基线比对立刻变红**（它们在阈值内），但它们是**定时炸弹**：
 * 哪天 CI runner 慢一点、或者新加一个 GPU 动效，抖动就会越过阈值，
 * 届时门禁会**间歇性变红** —— 最坏的形态：开发者开始习惯性重跑，
 * 门禁就失去了意义。
 *
 * `web/playwright.config.ts` 的注释记录了这个事实：不开
 * `reducedMotion: "reduce"` 时，总览页两次独立运行相差 108,601 px
 * （占全图 2.92%），**已经超过 `maxDiffPixelRatio=0.02` 的阈值** ——
 * 视觉门禁在总览页上**是靠运气过的**。
 *
 * ## 这一层钉的是什么
 *
 * 「**同一份代码，两次独立渲染，逐字节相同**」。
 *
 * ## 关键：怎么让时钟停下来
 *
 * 实测下来，漂移有**两个独立来源**，两个都要治：
 *
 * 1. **时间在走**（`Date.now()` 驱动���倒计时与计时器）。治法是
 *    `context.clock.install()` + **`context.clock.pauseAt()`**。
 *
 *    ⚠️ **必须在导航之前就暂停**。这是实测踩到的坑：`pauseAt()` 只能在
 *    「当前时刻之后」暂停（`Cannot fast-forward to the past`），所以在
 *    `page.goto()` 之后再暂停时，时钟已经走过了一段，页面**首屏是在
 *    走动的时钟下渲染的** ⇒ 第一次截图与后续截图不同（实测 `/`、`/audit`、
 *    `/integration` 三页首拍必不同）。
 *
 *    正确顺序：`install({time: T})` → `pauseAt(T + 1s)` → `newPage()` →
 *    `goto()`。这样页面从头到尾看到的是一个**静止的时钟**。
 *
 * 2. **CSS 动画在跑**（入场级联 `animate-editorial-fade-up` 带
 *    `animation-delay`，`fill-mode: both` ⇒ 延迟期间套 0% 关键帧即
 *    `opacity: 0`）。治法是注入一段 `FREEZE_CSS`，它**必须同时压
 *    `animation-delay`** —— 只压 `duration` 不够：延迟期间元素仍是隐藏的，
 *    截图落在延迟前还是延迟后就得到两幅不同的画。
 *
 *    ���与 `visual-regression.spec.ts` 用**同一段 CSS** —— 两处必须一致，
 *    否则「基线比对看到的画面」与「双跑比对看到的画面」不是同一个东西。
 *
 * ## 与基线比对的关系
 *
 * 两者**互补**，不重复：
 *
 * - 基线比对（`visual-regression.spec.ts`）：「渲染结果符合预期吗」。
 * - 本层：「渲染结果稳定吗」。
 *
 * 本层**不需要基线**（它自己和自己比），所以它不受「基线过期」影响。
 */

/** 抽样的页面。 */
const SAMPLED_PAGES = [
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
 * 关掉所有动画与过渡，让截图落在稳定的终态。
 *
 * `animation-delay` 必须一起压 —— 见文件头「关键：怎么让时钟停下来」。
 */
const FREEZE_CSS = `
  *, *::before, *::after {
    animation-duration: 0s !important;
    animation-delay: 0s !important;
    animation-iteration-count: 1 !important;
    transition-duration: 0s !important;
    transition-delay: 0s !important;
    caret-color: transparent !important;
  }
`;

/**
 * 静止的「现在」。
 *
 * 选一个固定时刻而不是「当前时间」：固定时刻让**跨机器**的两次运行
 * 也可比（CI runner 与本地机的真实时间当然不同）。
 */
const FROZEN_NOW = new Date("2026-12-31T08:00:00Z");

/**
 * 暂停点必须**晚于**装钟时刻 —— `pauseAt()` 不能回拨。
 *
 * `+1s` 是给「装钟到暂停之间流逝的时间」留的余量：装钟后时钟开始走，
 * 若暂停点正好等于装钟时刻，会撞上 `Cannot fast-forward to the past`。
 */
const PAUSE_AT = new Date(FROZEN_NOW.getTime() + 1000);

/** 页面就绪的等待：字体 + 首屏数据。 */
async function settle(page: Page): Promise<void> {
	await page.waitForLoadState("networkidle");
	await page.evaluate(() => document.fonts.ready);
	// 等字体真正被应用：font-display 是 swap，首帧可能先用回退字体。
	await page.waitForTimeout(300);
	await page.addStyleTag({ content: FREEZE_CSS });
}

/** 截一张整页图并返回字节。 */
async function shoot(page: Page): Promise<Buffer> {
	return page.screenshot({ fullPage: true, animations: "disabled" });
}

/** 字节的 SHA-256 —— 比逐字节比较更易读。 */
function digest(buffer: Buffer): string {
	return createHash("sha256").update(buffer).digest("hex");
}

test.describe("视觉回归确定性", () => {
	for (const theme of THEMES) {
		for (const path of SAMPLED_PAGES) {
			test(`${theme} ${path} 两次渲染逐字节相同`, async ({ page, context }) => {
				// ⚠️ **必须在导航之前**装钟并暂停 —— 见文件头的说明。
				// 装钟后时钟开始走，暂停点必须晚于装钟时刻。
				await context.clock.install({ time: FROZEN_NOW });
				await context.clock.pauseAt(PAUSE_AT);

				await page.addInitScript(
					([t]) => {
						window.localStorage.setItem("thinkback-onboarding-done", "1");
						window.localStorage.setItem("thinkback-admin-theme", t);
					},
					[theme],
				);

				await page.goto(path);
				await settle(page);
				const first = await shoot(page);

				// 重新加载：同一份代码、同一份数据、重新渲染一遍。
				// 时钟仍是暂停的 ⇒ 两次渲染看到的是同一个「现在」。
				await page.reload();
				await settle(page);
				const second = await shoot(page);

				expect(
					digest(second),
					`${theme} ${path} 两次渲染的像素不一致 —— 说明这个页面有渲染不确定性来源。`
						+ `常见来源：随时间变化的文本（倒计时 / 上次同步）、`
						+ `未冻结的 WebGL 动画、或带 animation-delay 的入场级联。`
						+ `注意：基线比对在抖动范围内是绿的，会把这个问题藏起来 —— `
						+ `所以要修的是**抖动来源**，不是基线。`,
				).toBe(digest(first));

				// 哈希相同 ⇒ 字节相同。显式断言一次（碰撞概率虽低，但这条
				// 断言是零成本的，且它是「逐字节相同」这句话的字面含义）。
				expect(second.equals(first)).toBe(true);
			});
		}
	}
});


test.describe("证据链光路的确定性（U5 / ADR-0039 §8.3）", () => {
  // 不暂停页面时钟（pauseAt 会停掉 rAF，Playwright 截图稳定性检查会卡死）；
  // 本元素（evidence-chain）内没有时钟文本，reduce + FREEZE_CSS 已足够确定。
  // 打开来源反链抽屉并冻结动效。光点的流动在冻结后停在一个固定位置，
  // 两次独立渲染应逐字节相同；方向箭头不依赖动效，两种动效偏好下都必须在。
  async function openSourceChain(page: Page): Promise<void> {
    await page.goto("/graph");
    await page.waitForLoadState("networkidle");
    await page.evaluate(() => document.fonts.ready);
    // 用搜索面板选中一个记忆节点（不依赖 d3 力导收敛，暂停时钟下也稳定），
    // 再点「查看详情」打开抽屉。
    await page.getByRole("searchbox", { name: /在图谱里搜索|Search in the graph/ }).fill("用户");
    const firstMatch = page.getByTestId("graph-search-results").locator("button").first();
    await expect(firstMatch).toBeVisible();
    await firstMatch.click();
    await page.getByRole("button", { name: /查看详情|View details|Details/ }).first().click();
    await page.getByRole("tab", { name: /来源反链|^Source$/ }).click();
    await expect(page.getByTestId("evidence-chain")).toBeVisible();
    await page.waitForTimeout(300);
    await page.addStyleTag({ content: FREEZE_CSS });
  }

  test("两次渲染光路截图逐字节相同（reduce 态）", async ({ browser }) => {
    const renderOnce = async () => {
      const context = await browser.newContext({
        reducedMotion: "reduce",
        viewport: { width: 1440, height: 900 },
      });
      await context.addInitScript(() => {
        window.localStorage.setItem("thinkback-onboarding-done", "1");
      });
      const page = await context.newPage();
      await openSourceChain(page);
      const buf = await page.getByTestId("evidence-chain").screenshot({
        animations: "disabled",
      });
      await context.close();
      return buf;
    };
    expect((await renderOnce()).equals(await renderOnce())).toBe(true);
  });

  test("方向箭头在 reduce 终态仍可见（不依赖动效传达方向）", async ({ browser }) => {
    for (const reduced of ["reduce", "no-preference"] as const) {
      const context = await browser.newContext({ reducedMotion: reduced });
      await context.addInitScript(() => {
        window.localStorage.setItem("thinkback-onboarding-done", "1");
      });
      const page = await context.newPage();
      await openSourceChain(page);
      const arrow = page.getByTestId("evidence-chain").locator("svg");
      await expect(arrow).toBeVisible();
      const dotOpacity = await page
        .getByTestId("evidence-chain")
        .locator(".evidence-beam-dot")
        .evaluate((el) => getComputedStyle(el).opacity);
      expect(Number(dotOpacity)).toBeGreaterThan(0);
      await context.close();
    }
  });
});
