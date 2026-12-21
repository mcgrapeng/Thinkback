/**
 * 长串可读性回归：被截断的长串必须有**键盘与触屏可达**的完整值入口。
 *
 * 探针实测（390px，7 个页面）暴露的真实缺口：
 *   - `/config` 10 个被截断节点（字段名 5 + 值 5）：focusable=false、hasTitle=false
 *     → 完整值没有任何可达入口。title 键盘与触屏都够不着（WCAG 2.1.1）。
 *   - `/audit` operator 被截断（visibleW=144 / scrollW=162）：同样不可聚焦。
 *
 * 判据不是「有没有 title」而是**焦点能不能落到触发器上**：键盘 Tab 到该
 * 元素 → 完整值必须出现在可访问树里（Tooltip 打开）。
 */
import { test, expect, type Page } from "@playwright/test";

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => {
    window.localStorage.setItem("thinkback-onboarding-done", "1");
  });
});

/** 被截断（scrollWidth > clientWidth）且可见的文本节点。 */
async function clippedNodes(page: Page): Promise<{ text: string; focusable: boolean }[]> {
  return page.evaluate(() => {
    const out: { text: string; focusable: boolean }[] = [];
    for (const el of document.querySelectorAll<HTMLElement>("*")) {
      const cs = getComputedStyle(el);
      if (cs.textOverflow !== "ellipsis") continue;
      const text = (el.textContent ?? "").trim();
      if (!text || el.children.length > 0) continue;
      if (el.scrollWidth <= el.clientWidth + 1) continue;
      if (!el.checkVisibility()) continue;
      out.push({
        text,
        focusable: el.tabIndex >= 0 || ["A", "BUTTON", "INPUT"].includes(el.tagName),
      });
    }
    return out;
  });
}

test.describe("长串可读性：截断值有键盘可达的完整值入口", () => {
  test("/config 被截断的值都有可聚焦祖先（完整值键盘/触屏可达）", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/config");
    // 等配置项真的渲染出来（mock 端点是异步的；固定 sleep 会偶发 0 命中）。
    await page.waitForSelector("text=MEMORY_P0_SLOTS", { timeout: 15_000 });
    await page.waitForTimeout(300);

    // 字段名已改为换行显示（不截断），所以这里应至少有「值」被截断。
    const clipped = await clippedNodes(page);
    expect(clipped.length, "config 页应有被截断的字段值").toBeGreaterThan(0);

    // 每个被截断的值，其最近的交互祖先（按钮）必须可聚焦 ——
    // 完整值入口挂在按钮上（Tooltip 触发器就是按钮本体）。
    const unreachable = await page.evaluate(() => {
      const out: string[] = [];
      for (const el of document.querySelectorAll<HTMLElement>("*")) {
        const cs = getComputedStyle(el);
        if (cs.textOverflow !== "ellipsis") continue;
        const text = (el.textContent ?? "").trim();
        if (!text || el.children.length > 0) continue;
        if (el.scrollWidth <= el.clientWidth + 1) continue;
        if (!el.checkVisibility()) continue;
        // 向上找最近的交互祖先。
        let node: HTMLElement | null = el;
        let reachable = false;
        while (node) {
          if (node.tabIndex >= 0 || ["A", "BUTTON", "INPUT"].includes(node.tagName)) {
            reachable = true;
            break;
          }
          node = node.parentElement;
        }
        if (!reachable) out.push(text.slice(0, 40));
      }
      return out;
    });

    expect(
      unreachable,
      "这些被截断的值没有可聚焦的祖先 → 完整值键盘/触屏都够不着",
    ).toEqual([]);
  });

  test("/config 焦点到被截断的值上时，完整值出现在可访问树里", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/config");
    await page.waitForSelector("text=MEMORY_P0_SLOTS", { timeout: 15_000 });
    await page.waitForTimeout(300);

    // 找第一个被截断的值按钮，聚焦它。
    const focused = await page.evaluate(() => {
      for (const el of document.querySelectorAll<HTMLElement>("button")) {
        const span = el.querySelector<HTMLElement>("span.truncate");
        if (!span) continue;
        if (span.scrollWidth <= span.clientWidth + 1) continue;
        el.focus();
        return (el.textContent ?? "").trim().slice(0, 80);
      }
      return null;
    });
    expect(focused, "应能找到被截断的值按钮").not.toBeNull();

    // 完整值必须在按钮的可访问名里（aria-label 拼了全文），不依赖 title。
    const accessibleName = await page.evaluate(() => {
      const active = document.activeElement as HTMLElement | null;
      return active?.getAttribute("aria-label") ?? "";
    });
    expect(accessibleName.length, "被截断值的按钮应有含全文的 aria-label").toBeGreaterThan(10);
  });

  test("/audit 被截断的操作者有可聚焦祖先", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/audit");
    await page.waitForSelector("text=memory_id_", { timeout: 15_000 });
    await page.waitForTimeout(300);

    const unreachable = await page.evaluate(() => {
      const out: string[] = [];
      for (const el of document.querySelectorAll<HTMLElement>("*")) {
        const cs = getComputedStyle(el);
        if (cs.textOverflow !== "ellipsis") continue;
        const text = (el.textContent ?? "").trim();
        if (!text || el.children.length > 0) continue;
        if (el.scrollWidth <= el.clientWidth + 1) continue;
        if (!el.checkVisibility()) continue;
        let node: HTMLElement | null = el;
        let reachable = false;
        while (node) {
          if (node.tabIndex >= 0 || ["A", "BUTTON", "INPUT"].includes(node.tagName)) {
            reachable = true;
            break;
          }
          node = node.parentElement;
        }
        if (!reachable) out.push(text.slice(0, 40));
      }
      return out;
    });

    expect(unreachable, "审计页被截断的节点没有可聚焦祖先").toEqual([]);
  });
});

test.describe("数字列等宽", () => {
  test("/config 配置项数走 tabular-nums", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/config");
    await page.waitForSelector("text=MEMORY_P0_SLOTS", { timeout: 15_000 });
    await page.waitForTimeout(300);

    const counts = await page.evaluate(() => {
      const out: { text: string; tnum: string }[] = [];
      for (const el of document.querySelectorAll<HTMLElement>("*")) {
        const text = (el.textContent ?? "").trim();
        if (!/^\d+ 项$/.test(text)) continue;
        // 只看最内层的那个（外层容器的 textContent 也会匹配）。
        if ([...el.children].some((c) => /^\d+ 项$/.test((c.textContent ?? "").trim()))) continue;
        out.push({ text, tnum: getComputedStyle(el).fontVariantNumeric });
      }
      return out;
    });

    expect(counts.length, "config 页应有「N 项」计数").toBeGreaterThan(0);
    for (const c of counts) {
      expect(c.tnum, `${c.text} 未走 tabular-nums（数字列不等宽）`).toContain("tabular-nums");
    }
  });
});
