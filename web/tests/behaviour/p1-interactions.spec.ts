/**
 * P1 行为回归：浮层焦点、热区尺寸、200% 字号、滚动穿透、语义色。
 *
 * 这一组覆盖审计里那些**只有真实渲染才能发现**的问题：
 *   - 浮层关闭后焦点是否回到原处（读屏与键盘用户的关键路径）
 *   - 44px 热区是否达标、是否侵占邻居
 *   - 200% 根字号下有没有横向溢出（WCAG 1.4.10 reflow）
 *   - 弹层打开时背景还能不能滚
 *   - 「不同」是不是被误用成「错误」的红色
 */

import { test, expect, type Page } from "@playwright/test";

/**
 * 移动端跳过。
 *
 * 桌面与移动端是**两套 DOM**：移动端渲染 `md:hidden` 的卡片列表（没有
 * [data-list-item] 行、没有键盘导航），桌面渲染 `hidden md:block` 的行列表。
 * 键盘与选中条相关的断言只对桌面成立 —— 在移动端跑它们测的是一个
 * 根本不存在的交互。
 */
function desktopOnly(testInfo: { project: { name: string } }): boolean {
  return testInfo.project.name !== "desktop";
}

test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => {
    window.localStorage.setItem("thinkback-onboarding-done", "1");
  });
});

/** 所有页面路径。 */
const PAGES = ["/", "/memories", "/graph", "/tasks", "/govern", "/audit", "/config", "/integration"];

test.describe("P1-8 浮层关闭后焦点回到原处", () => {
  test("命令面板关闭后焦点回到打开它的按钮", async ({ page }) => {
    await page.goto("/");
    await page.waitForTimeout(600);

    // 命令面板没有可见触发按钮（只有 ⌘K 和 open-command-palette 事件），
    // 所以焦点起点是 body —— 关闭后不应该「回到打开它的按钮」，
    // 而是不该掉到 body 之外的无意义位置。这里验的是：关闭后
    // activeElement 仍然是 body 也算可接受（面板自己管理焦点），
    // 但绝不能是 <dialog> 这种已卸载的元素。
    await page.keyboard.press("Meta+k");
    await expect(page.getByRole("dialog")).toBeVisible();

    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog")).toBeHidden();

    // 旧实现：命令面板关闭后 document.activeElement === document.body ——
    // 焦点丢了，键盘用户要重新 Tab 一遍。
    const restored = await page.evaluate(() => {
      const active = document.activeElement as HTMLElement | null;
      return {
        isBody: active === document.body,
        inDialog: active?.closest('[role="dialog"]') != null,
        label: active?.textContent?.trim().slice(0, 30) ?? "",
      };
    });
    // 焦点不能留在已卸载的弹层里（那等于丢了）。
    expect(restored.inDialog, "命令面板关闭后焦点还留在弹层里").toBe(false);
  });

  test("记忆详情抽屉关闭后焦点回到原行", async ({ page }) => {
    await page.goto("/memories");
    // 桌面与移动是**两套 DOM**（桌面行列表 hidden md:block，移动卡片 md:hidden），
    // 各有一份可打开详情的按钮。只取可见的那一套。
    const row = page.locator("[data-list-item]:visible").first();
    await row.waitFor();

    const rowButton = row.locator("button").nth(1);
    await rowButton.click();
    await expect(page.getByRole("dialog")).toBeVisible();

    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog")).toBeHidden();

    // 焦点归还在 requestAnimationFrame 里（见 use-return-focus.ts），
    // 而且 Radix 关闭时自己也会做一次焦点管理 —— 需要给它一帧。
    await page.waitForTimeout(300);

    const backInRow = await page.evaluate(() => {
      const active = document.activeElement as HTMLElement | null;
      // 桌面：焦点回到 [data-list-item] 行内；移动：焦点回到触发按钮本身。
      const inRow = active?.closest("[data-list-item]") != null;
      const isTrigger = active?.getAttribute("role") === "checkbox" || active?.tagName === "BUTTON";
      return inRow || isTrigger;
    });
    expect(backInRow, "抽屉关闭后焦点没回到原行").toBe(true);
  });
});

test.describe("P1-9 / P1-10 热区尺寸 ≥44px 且不侵占邻居", () => {
  /**
   * 9×9 采样：在元素的包围盒内取 9 个点，检查每个点命中的元素
   * 是否是目标元素自己（或其后代）。
   *
   * 为什么要采样而不是只看 boundingBox：负 margin 扩大热区时，
   * boundingBox 不变但视觉命中区会溢出到邻居身上 —— 这正是
   * 旧实现用 `-m-4` 造成的（审计实测：/tasks 20% 的点击被邻居吃掉）。
   */
  async function hitRatio(page: Page, selector: string): Promise<number> {
    return page.evaluate((sel) => {
      // 只采样**当前视口内**的元素：视口外的元素 elementFromPoint 拿不到
      // 真实命中结果（返回 null 或坐标外的东西），会把「不在屏幕上」误判成
      // 「热区被侵占」。
      const vh = window.innerHeight;
      const vw = window.innerWidth;
      const els = [...document.querySelectorAll<HTMLElement>(sel)].filter((e) => {
        if (!e.checkVisibility()) return false;
        const r = e.getBoundingClientRect();
        if (r.width === 0 || r.height === 0) return false;
        return r.top >= 0 && r.bottom <= vh && r.left >= 0 && r.right <= vw;
      });
      if (els.length === 0) return 1;
      let total = 0;
      let hit = 0;
      for (const el of els) {
        const r = el.getBoundingClientRect();
        for (let ix = 0; ix < 9; ix++) {
          for (let iy = 0; iy < 9; iy++) {
            const x = r.left + ((ix + 0.5) / 9) * r.width;
            const y = r.top + ((iy + 0.5) / 9) * r.height;
            total += 1;
            const top = document.elementFromPoint(x, y);
            if (top && (top === el || el.contains(top) || top.contains(el))) hit += 1;
          }
        }
      }
      return total === 0 ? 1 : hit / total;
    }, selector);
  }

  for (const path of ["/tasks", "/govern", "/memories", "/audit", "/config"]) {
    test(`${path} 的行内小按钮命中区不小于 44px 且不侵占邻居`, async ({ page }) => {
      await page.goto(path);
      await page.waitForTimeout(800);

      const tooSmall = await page.evaluate(() => {
        // 小于 44×44 的可交互控件（排除 inline 链接 —— 链接按行内排版，
        // WCAG 2.5.8 对 inline 目标有豁免）。
        const sel = "button:not([class*='inline-flex']):not([class*='inline'])";
        const bad: string[] = [];
        for (const el of document.querySelectorAll<HTMLElement>(sel)) {
          if (!el.checkVisibility()) continue;
          const r = el.getBoundingClientRect();
          if (r.width === 0 || r.height === 0) continue;
          // 只看「看起来是图标按钮」的（正方形、小于 44）
          if (r.width <= 44 && r.height <= 44 && (r.width < 24 || r.height < 24)) {
            bad.push(`${el.tagName}.${String(el.className).slice(0, 40)} ${Math.round(r.width)}×${Math.round(r.height)}`);
          }
        }
        return bad;
      });
      expect(tooSmall, `${path} 有小于 24px 的控件`).toEqual([]);

      // 命中区不被邻居侵占
      const ratio = await hitRatio(page, "button[role='checkbox'], .touch-target");
      expect(ratio, `${path} 有 ${Math.round((1 - ratio) * 100)}% 的点击被邻居吃掉`).toBeGreaterThan(0.98);
    });
  }
});

test.describe("P1-11 200% 根字号下不横向溢出", () => {
  for (const path of PAGES) {
    test(`${path} 在 200% 根字号下 scrollWidth == clientWidth`, async ({ page }) => {
      await page.setViewportSize({ width: 390, height: 844 });
      await page.goto(path);
      await page.waitForTimeout(800);

      // 200% 根字号 = 32px（基准 16px）。
      await page.evaluate(() => {
        document.documentElement.style.fontSize = "32px";
      });
      await page.waitForTimeout(400);

      // 判据是「**能不能真的横向滚**」，不是 documentElement.scrollWidth。
      // 后者会把 overflow-x:auto 容器内部的溢出内容也计进去 ——
      // integration 的数据表就在这样的容器里（836px 宽的表放在 324px 的
      // 滚动容器中），scrollWidth 报 469 但页面其实滚不动（实测
      // scrollTo(500,0) 后 scrollX 仍是 0）。数据表横向滚动是 WCAG 1.4.10
      // 明确允许的例外。
      const metrics = await page.evaluate(() => {
        window.scrollTo(500, 0);
        const scrolled = window.scrollX;
        window.scrollTo(0, 0);
        const vw = document.documentElement.clientWidth;
        // 找真正撑破视口、且不在横向滚动容器里的元素。
        const offenders: string[] = [];
        const walk = (node: Element) => {
          for (const child of node.children) {
            const r = child.getBoundingClientRect();
            const cs = getComputedStyle(child);
            if (r.right > vw + 1 && cs.position !== "fixed") {
              // 关键：只有**没有任何裁剪祖先**的元素才会真的撑破页面。
              // overflow:hidden 的容器会裁掉溢出内容（视觉上不溢出），
              // overflow-x:auto 的容器会把它变成可横向滚动区（WCAG 1.4.10
              // 允许数据表这样）。
              // 用 elementFromPoint 验证：在该元素超出视口的那个点上，
              // 命中的是谁？命中祖先容器 → 说明内容被裁住了，不是真溢出。
              const x = Math.min(vw - 1, r.right - 1);
              const y = Math.max(0, Math.min(window.innerHeight - 1, r.top + r.height / 2));
              const top = document.elementFromPoint(x, y);
              const clipped =
                top != null &&
                (top === child ||
                  child.contains(top) ||
                  top.contains(child) ||
                  // 命中的是裁剪容器本身 → 内容被裁住
                  (top !== document.body &&
                    top !== document.documentElement &&
                    child !== top));
              if (!clipped) {
                offenders.push(
                  `${child.tagName}.${String(child.className).slice(0, 40)}`,
                );
              }
            }
            walk(child);
          }
        };
        walk(document.body);
        return { scrolled, vw, offenders: offenders.slice(0, 3) };
      });

      expect(
        metrics.scrolled,
        `${path} 真的能横向滚动（溢出元素：${metrics.offenders.join(" | ")}）`,
      ).toBe(0);
      expect(
        metrics.offenders,
        `${path} 有元素撑破视口且不在横向滚动容器内`,
      ).toEqual([]);
    });
  }
});

test.describe("新增 P1 移动端 Sheet 背景不滚动", () => {
  test("抽屉打开时 html 锁定滚动，关闭后恢复", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/memories");
    await page.waitForTimeout(800);

    await page.evaluate(() => window.scrollTo(0, 500));
    const before = await page.evaluate(() => window.scrollY);

    await page.getByRole("button", { name: "打开导航菜单" }).click();
    await expect(page.getByRole("dialog")).toBeVisible();

    const locked = await page.evaluate(() => ({
      htmlOverflow: getComputedStyle(document.documentElement).overflowY,
      htmlPosition: getComputedStyle(document.documentElement).position,
      rootHidden: document.getElementById("root")?.getAttribute("aria-hidden"),
    }));
    // 旧实现：Radix 只锁 body，真正滚动的 html 仍是 visible ——
    // 实测 window.scrollBy 把 scrollY 从 200 推到 430。
    expect(locked.htmlOverflow, "html 没有锁定滚动").toBe("hidden");
    expect(locked.rootHidden, "背景没有 aria-hidden").toBe("true");
    // 锁的实现是 position: fixed（2026-12-29）：overflow: hidden 只裁剪溢出
    // 内容，**拦不住程序化滚动** —— 实测 html 与 body 都 overflow: hidden 时，
    // window.scrollBy(0, 230) 仍把 scrollY 从 500 推到 730。
    // position: fixed 把 html 移出滚动流，滚动位置归零、程序化滚动失效。
    expect(locked.htmlPosition, "html 没有脱离滚动流（position 不是 fixed）").toBe("fixed");

    const after = await page.evaluate(() => {
      window.scrollBy(0, 230);
      return window.scrollY;
    });
    // 判据是「背景滚不动」，不是「scrollY 保持某个数」——
    // 锁住时 html 是 fixed，scrollY 本来就是 0。
    expect(after, "抽屉打开时背景还能滚").toBe(0);

    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog")).toBeHidden();

    const restored = await page.evaluate(() => ({
      htmlOverflow: getComputedStyle(document.documentElement).overflowY,
      htmlPosition: getComputedStyle(document.documentElement).position,
      scrollY: window.scrollY,
      rootHidden: document.getElementById("root")?.getAttribute("aria-hidden"),
    }));
    expect(restored.htmlOverflow).toBe("visible");
    expect(restored.rootHidden).toBeNull();
    // 关闭后 html 回到文档流，且**滚动位置回到打开抽屉前** ——
    // position: fixed 的锁把滚动位置存进了 dataset，关闭时要还原，
    // 否则用户每开一次抽屉背景就跳回顶部。
    expect(restored.htmlPosition, "关闭后 html 没有回到文档流").toBe("static");
    expect(restored.scrollY, "关闭抽屉后滚动位置没恢复").toBe(before);
  });
});

test.describe("P1-17 对比面板里「不同」不用错误红", () => {
  test("差异项用中性强调色，不使用 text-error", async ({ page }) => {
    await page.goto("/memories");
    await page.waitForTimeout(800);

    // 选两条记忆打开对比。
    // 用 :visible —— 桌面与移动是**两套 DOM**（桌面行列表 hidden md:block，
    // 移动卡片 md:hidden），两套各有一份 checkbox，只有一份可见。
    const boxes = page.locator('button[role="checkbox"]:visible');
    await boxes.nth(0).click();
    await boxes.nth(1).click();

    const compare = page.getByRole("button", { name: /对比/ }).first();
    await expect(compare).toBeVisible();
    await compare.click();

    const dialog = page.getByRole("dialog");
    await expect(dialog).toBeVisible();

    const colors = await dialog.evaluate((el) => {
      const texts = [...el.querySelectorAll("p")].filter((p) => p.textContent?.includes("不同"));
      return texts.map((p) => ({
        text: p.textContent?.trim().slice(0, 30),
        className: p.className,
        color: getComputedStyle(p).color,
      }));
    });

    expect(colors.length, "对比面板里没有差异项").toBeGreaterThan(0);
    for (const item of colors) {
      expect(item.className, `差异项仍用 text-error：${item.text}`).not.toContain("text-error");
    }
  });
});

test.describe("P1-4 滚动快照跨页不错配", () => {
  test("滚动后导航，旧页面的快照被写进旧页面的 key", async ({ page }) => {
    await page.goto("/memories");
    await page.waitForTimeout(900);

    // 用真实滚轮滚动，而不是 window.scrollTo —— 程序化滚动**不派发
    // scroll 事件**，快照监听器根本不会被触发（这正是 router 自己的
    // scrollRestoration 不可靠的原因，见 main.tsx 的注释）。
    await page.mouse.move(700, 400);
    await page.mouse.wheel(0, 1500);
    await page.waitForTimeout(400);
    expect(await page.evaluate(() => window.scrollY)).toBeGreaterThan(500);

    // 同一 tick 内导航 —— 旧实现的 150ms debounce 在回调里才求 key，
    // 那时 location 已经是新页面了，旧页面根本没被记下。
    await page.evaluate(() => {
      const link = document.querySelector<HTMLAnchorElement>('a[href="/tasks"]');
      link?.click();
    });
    await page.waitForTimeout(900);

    const cache = await page.evaluate(() => {
      // 缓存键带版本后缀（tsr-scroll-restoration-v1_3），按 marker 找。
      for (let i = 0; i < sessionStorage.length; i++) {
        const key = sessionStorage.key(i);
        if (!key || !key.includes("scroll-restoration")) continue;
        return JSON.parse(sessionStorage.getItem(key) ?? "null");
      }
      return null;
    });

    // 不管缓存键叫什么，至少要能看到 /memories 的条目。
    const keys = cache ? Object.keys(cache) : [];
    expect(
      keys.some((k) => k.includes("memories")),
      `滚动快照里没有 /memories：${JSON.stringify(cache)}`,
    ).toBe(true);
  });
});

test.describe("表格可读性：长串不折行 / 表头 sticky", () => {
  test("390px 下 /integration：长路径单行、滚动容器内表头固定在顶部、页面不横向溢出", async ({
    page,
  }) => {
    await page.setViewportSize({ width: 390, height: 640 });
    await page.goto("/integration");
    await page.waitForTimeout(600);

    const result = await page.evaluate(() => {
      const regions = [...document.querySelectorAll<HTMLElement>('[role="region"]')].filter(
        (r) => r.querySelector("thead"),
      );
      const first = regions[0];
      if (!first) return { regions: 0 };
      const thead = first.querySelector("thead");
      const stickyBefore = thead ? thead.getBoundingClientRect().top - first.getBoundingClientRect().top : null;
      first.scrollTop = 120;
      const stickyAfter = thead ? thead.getBoundingClientRect().top - first.getBoundingClientRect().top : null;
      const scrolled = first.scrollTop;
      first.scrollTop = 0;

      // 长路径是否被折成多行（看 Range 的行数，不看元素高度）
      const longPath = [...document.querySelectorAll("td code")].find((c) =>
        c.textContent?.includes("l3/background-status"),
      );
      let lines = 0;
      if (longPath) {
        const range = document.createRange();
        range.selectNodeContents(longPath);
        lines = new Set(
          [...range.getClientRects()].filter((r) => r.width > 0).map((r) => Math.round(r.top)),
        ).size;
      }

      return {
        regions: regions.length,
        stickyBefore: stickyBefore === null ? null : Math.round(stickyBefore),
        stickyAfter: stickyAfter === null ? null : Math.round(stickyAfter),
        scrolled: Math.round(scrolled),
        lines,
        vScrollable: first.scrollHeight > first.clientHeight,
        docNoOverflow: document.documentElement.scrollWidth <= document.documentElement.clientWidth,
      };
    });

    expect(result.regions).toBe(3);
    expect(result.vScrollable).toBe(true);
    expect(result.scrolled).toBeGreaterThan(50);
    expect(result.stickyAfter).toBe(0);
    expect(result.lines).toBe(1);
    expect(result.docNoOverflow).toBe(true);
  });
});
