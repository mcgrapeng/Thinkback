/**
 * 量出总览 hero 内每个文字元素相对 hero 容器的落点（横向 % / 纵向 %）。
 *
 * 为什么需要它：hero 的极光是**径向单点光源**（ADR-0039 §8.1），光源位置
 * 与文字落点的相对关系决定了对比度 —— 文字压在亮处会掉到 AA 之下。
 * CSS 注释里记的那些百分比是**手工量一次**的结果，改布局后就会漂。
 *
 * 用法（先起 mock dev server）：
 *
 *   VITE_USE_MOCK=1 npx vite --port 7193 --strictPort &
 *   node --experimental-strip-types scripts/measure-hero-text.ts http://localhost:7193/
 *
 * 输出：每行一个文字元素的标签、文本、横向区间、纵向位置、字号与颜色。
 * 拿到落点后对照 `.aurora-scrim` 的径向圆心 —— 文字必须落在压暗段内。
 */

import { chromium } from "@playwright/test";

const url = process.argv[2] ?? "http://localhost:7193/";

const browser = await chromium.launch();
try {
  for (const [width, height, label] of [
    [1440, 900, "desktop"],
    [390, 844, "mobile"],
  ]) {
    const ctx = await browser.newContext({ viewport: { width, height } });
    const page = await ctx.newPage();
    await page.addInitScript(() => {
      window.localStorage.setItem("thinkback-onboarding-done", "1");
    });
    await page.goto(url);
    await page.waitForLoadState("networkidle");
    await page.evaluate(() => document.fonts.ready);
    await page.waitForTimeout(600);

    const measured = await page.evaluate(() => {
      const section = document.querySelector("section.dark");
      if (!section) return [];
      const sectionRect = section.getBoundingClientRect();
      const rows: Array<{
        tag: string;
        text: string;
        left: number;
        right: number;
        top: number;
        fontSize: number;
        color: string;
      }> = [];
      const selector =
        "p, span, a, button, h1, h2, h3, h4, h5, h6, label, li, td, th, dt, dd, summary, code, kbd, small, strong, em, [class*='text-display']";
      for (const el of section.querySelectorAll(selector)) {
        const rect = el.getBoundingClientRect();
        if (rect.width === 0 || rect.height === 0) continue;
        const cs = getComputedStyle(el);
        const ownText = [...el.childNodes].some(
          (node) => node.nodeType === Node.TEXT_NODE && (node.textContent ?? "").trim(),
        );
        // 只报「直接含文本」的元素 + 展示型大数字（它的文本在子组件里）
        if (!ownText && !el.className.toString().includes("text-display")) continue;
        rows.push({
          tag: el.tagName,
          text: (el.textContent ?? "").trim().slice(0, 36),
          left: ((rect.left - sectionRect.left) / sectionRect.width) * 100,
          right: ((rect.right - sectionRect.left) / sectionRect.width) * 100,
          top: ((rect.top - sectionRect.top) / sectionRect.height) * 100,
          fontSize: parseFloat(cs.fontSize),
          color: cs.color,
        });
      }
      return rows;
    });

    console.log(`\n=== ${label} (${width}x${height}) ===`);
    for (const row of measured) {
      console.log(
        `  ${row.tag.padEnd(5)} "${row.text}" x=${row.left.toFixed(1)}%..${row.right.toFixed(1)}% y=${row.top.toFixed(1)}% ${row.fontSize}px ${row.color}`,
      );
    }
    await ctx.close();
  }
} finally {
  await browser.close();
}
