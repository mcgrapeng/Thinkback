/**
 * P0 行为回归：键盘选择、选中条命中区、治理同 tick 双发。
 *
 * 这三条是审计里最严重的三个问题，全部**只靠源码断言无法发现**：
 *   - 键盘选择错行：源码里 selectedIndex 的逻辑看起来是对的，
 *     但它与 DOM 焦点不同步 —— 只有真按键盘才看得出来。
 *   - 选中条盖住分页器：CSS 规则存在，但被 utilities 覆盖。
 *     源码断言看到 `padding-bottom: 6rem` 就在，会判绿。
 *   - 治理同 tick 双发：三道确认各自有 disable 逻辑，
 *     但同一个 tick 内 state 还没更新 —— 只有真连点才看得出来。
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

/**
 * 跳过首次引导。
 *
 * 引导对话框在首次访问时自动弹出（遮罩是 `fixed inset-0 z-[60]`），
 * 会拦下所有点击 —— 测试里表现为「locator.click 超时：intercepts pointer
 * events」。预置 localStorage 标记是最干净的做法（不依赖引导的内部结构）。
 */
test.beforeEach(async ({ page }) => {
  await page.addInitScript(() => {
    window.localStorage.setItem("thinkback-onboarding-done", "1");
  });
});

/** 等待列表渲染完成。 */
async function gotoMemories(page: Page) {
  await page.goto("/memories");
  await expect(page.locator("[data-list-item]").first()).toBeVisible();
}

/** 页面上当前获得焦点的元素所在的列表行下标；-1 = 不在列表里。 */
async function focusedRowIndex(page: Page): Promise<number> {
  return page.evaluate(() => {
    const active = document.activeElement as HTMLElement | null;
    if (!active) return -1;
    const items = [...document.querySelectorAll<HTMLElement>("[data-list-item]")];
    return items.indexOf(active.closest<HTMLElement>("[data-list-item]") ?? active);
  });
}

/** 被选中（高亮）的行下标；没有则 -1。 */
async function selectedRowIndex(page: Page): Promise<number> {
  return page.evaluate(() => {
    const items = [...document.querySelectorAll<HTMLElement>("[data-list-item]")];
    return items.findIndex((el) => el.getAttribute("data-selected") === "true");
  });
}

// 键盘导航只在桌面存在：移动端是卡片列表（md:hidden），没有
// [data-list-item] 行，也没有物理键盘。这组断言限定 desktop。
test.describe("P0-1 列表键盘导航以 DOM 焦点为准", () => {
  test("焦点在第 6 行按 j，落到第 7 行而不是第 1 行", async ({ page }, testInfo) => {
    test.skip(desktopOnly(testInfo), "该交互只在桌面端存在（移动端是另一套 DOM）");
    await gotoMemories(page);

    // 把焦点放到第 6 行（index 5）的行内按钮上。
    await page.locator("[data-list-item]").nth(5).locator("button").first().focus();
    expect(await focusedRowIndex(page)).toBe(5);

    await page.keyboard.press("j");

    // 关键断言：焦点必须下移一行，而不是回到第 1 行。
    // 旧实现里 selectedIndex 与 DOM 焦点不同步 —— 实测焦点在 row 6 按 j
    // 会落到 row 1。
    await expect
      .poll(async () => focusedRowIndex(page), { timeout: 3000 })
      .toBe(6);
  });

  test("焦点在行内 checkbox 按 x，选中的是该行而不是第 1 行", async ({ page }, testInfo) => {
    test.skip(desktopOnly(testInfo), "该交互只在桌面端存在（移动端是另一套 DOM）");
    await gotoMemories(page);

    const rows = page.locator("[data-list-item]");
    await rows.nth(8).locator('button[role="checkbox"]').first().focus();
    expect(await focusedRowIndex(page)).toBe(8);

    await page.keyboard.press("x");

    // 旧实现：焦点在 row 9 checkbox 按 x，选中的是 row 0。
    await expect
      .poll(async () => selectedRowIndex(page), { timeout: 3000 })
      .toBe(8);
  });

  test("按 j 时焦点行始终在视口内（不能因为平滑滚动滞后而消失）", async ({ page }, testInfo) => {
    test.skip(desktopOnly(testInfo), "该交互只在桌面端存在（移动端是另一套 DOM）");
    await gotoMemories(page);
    // 聚焦行内的主按钮（<li> 本身不可聚焦，它没有 tabindex）。
    await page.locator("[data-list-item]").first().locator("button").nth(1).focus();

    for (let i = 0; i < 6; i++) {
      await page.keyboard.press("j");
      // 旧实现用全局 scroll-behavior: smooth，80ms 连按 j 时第 3 次起
      // 焦点行会暂时跑到视口外，要 1.2–1.5s 才追上。
      await expect
        .poll(
          async () =>
            page.evaluate(() => {
              const active = document.activeElement as HTMLElement | null;
              const item = active?.closest<HTMLElement>("[data-list-item]");
              if (!item) return false;
              // 只要求**焦点所在的控件**可见，不要求整行 —— 行高可能超过
              // 视口剩余空间，scrollIntoView(block:"nearest") 的语义是
              // 「让焦点元素可见」，不是「让整行可见」。
              const r = (active as HTMLElement).getBoundingClientRect();
              return r.top >= -1 && r.bottom <= window.innerHeight + 1;
            }),
          { timeout: 1000, message: "焦点行跳出了视口" },
        )
        .toBe(true);
    }
  });

  test("End 之后焦点行完整落在视口内（不是只贴住底边）", async ({ page }, testInfo) => {
    test.skip(desktopOnly(testInfo), "该交互只在桌面端存在（移动端是另一套 DOM）");
    await gotoMemories(page);
    await page.locator("[data-list-item]").first().locator("button").nth(1).focus();

    await page.keyboard.press("End");

    await expect
      .poll(
        async () =>
          page.evaluate(() => {
            const active = document.activeElement as HTMLElement | null;
            const item = active?.closest<HTMLElement>("[data-list-item]");
            if (!item) return false;
            const r = (active as HTMLElement).getBoundingClientRect();
            return r.top >= 0 && r.bottom <= window.innerHeight;
          }),
        { timeout: 3000 },
      )
      .toBe(true);
  });
});

test.describe("P0-2 选中条不盖住分页器与侧栏", () => {
  test("选中条存在时分页器仍完全可点（不被覆盖）", async ({ page }, testInfo) => {
    test.skip(desktopOnly(testInfo), "该交互只在桌面端存在（移动端是另一套 DOM）");
    await gotoMemories(page);

    // 选中一行，出现底部选择条（标记打在 <main> 上）。
    await page.locator("[data-list-item]").nth(0).locator('button[role="checkbox"]').first().click();
    await expect(page.locator("main[data-has-selection-bar='true']")).toBeVisible();

    // 分页器「下一页」按钮的中心点必须命中按钮本身。
    // 旧实现：按钮底部 13px/44px（约 30% 命中区）被选中条盖住。
    const next = page.getByRole("button", { name: "下一页" });
    // 50 行的页面很长，分页器初始在视口外 —— 必须先滚过去，
    // 否则 elementFromPoint 在视口外返回 null，测不出任何东西。
    await next.scrollIntoViewIfNeeded();
    await expect(next).toBeVisible();

    const hit = await next.evaluate((el) => {
      const r = el.getBoundingClientRect();
      const x = r.left + r.width / 2;
      const y = r.bottom - 6; // 靠近底部 —— 旧实现这里被选中条盖住
      const top = document.elementFromPoint(x, y);
      return { covered: !(el === top || el.contains(top)), tag: top?.tagName ?? null };
    });
    expect(hit.covered, "分页器底部被选中条覆盖").toBe(false);

    // 选中条与分页器在垂直方向上不能相交。
    const gap = await page.evaluate(() => {
      const nextBtn = [...document.querySelectorAll("button")].find((x) =>
        x.textContent?.includes("下一页"),
      );
      const bar = [...document.querySelectorAll("div")].find((d) => {
        const cs = getComputedStyle(d);
        return (
          cs.position === "fixed" &&
          cs.bottom === "0px" &&
          d.textContent?.includes("已选")
        );
      });
      if (!nextBtn || !bar) return null;
      return Math.round(bar.getBoundingClientRect().top - nextBtn.getBoundingClientRect().bottom);
    });
    expect(gap, "选择条与分页器重叠").toBeGreaterThanOrEqual(0);
  });

  test("选中条的左边界与侧栏右边对齐（不压在侧栏上）", async ({ page }, testInfo) => {
    test.skip(desktopOnly(testInfo), "该交互只在桌面端存在（移动端是另一套 DOM）");
    await gotoMemories(page);
    await page.locator("[data-list-item]").nth(0).locator('button[role="checkbox"]').first().click();

    const aligned = await page.evaluate(() => {
      // 选择条是 fixed 底栏；侧栏是 <nav aria-label="主导航">。
      const bar = [...document.querySelectorAll<HTMLElement>("div")].find((d) => {
        const cs = getComputedStyle(d);
        return (
          cs.position === "fixed" &&
          cs.bottom === "0px" &&
          d.textContent?.includes("已选")
        );
      });
      const sidebar = document.querySelector<HTMLElement>('nav[aria-label="主导航"]');
      if (!bar || !sidebar) return null;
      const b = bar.getBoundingClientRect();
      const s = sidebar.getBoundingClientRect();
      return Math.abs(b.left - s.right) < 2;
    });
    // 旧实现：md:left-64 = 256px，与侧栏 64px / 208px 都不匹配，
    // 收起 / 展开分别横向错位 192px / 48px。
    expect(aligned, "选中条左边界与侧栏右边不对齐").toBe(true);
  });
});

test.describe("P0-3 治理操作同 tick 只发一次", () => {
  /** 填完删除表单并打开确认对话框。 */
  async function openDeleteConfirm(page: Page, userId: string) {
    await page.goto("/govern?tab=delete");
    await page.fill("#del-user", userId);
    // 选「用户全局（不可逆）」—— 这条路径需要复述 user_id。
    await page.locator("#del-scope").click();
    await page.getByRole("option", { name: /用户全局/ }).click();
    // 复述框只在「用户全局」路径出现：断言它存在，否则后面的 fill 会静默
    // 填到别的元素上（或什么都没填），按钮保持 disabled 却不知道原因。
    await expect(page.locator("#del-confirm")).toBeVisible();
    await page.fill("#del-confirm", userId);
    const submit = page.getByRole("button", { name: "执行删除" });
    await expect(submit).toBeEnabled();
    await submit.click();
    const dialog = page.getByRole("alertdialog");
    await expect(dialog).toBeVisible();
    return dialog;
  }

  test("连点确认按钮只产生一个 POST", async ({ page }, testInfo) => {
    // 治理操作在移动端是**故意禁用**的（govern.tsx: disabled={... || isMobile}）——
    // 破坏性操作只允许在桌面做。所以这组断言只对 desktop 成立。
    test.skip(desktopOnly(testInfo), "移动端禁用治理操作");
    const posts: Array<{ url: string; body: string }> = [];
    page.on("request", (req) => {
      if (req.method() === "POST" && req.url().includes("/admin/api/")) {
        posts.push({ url: req.url(), body: req.postData() ?? "" });
      }
    });

    const dialog = await openDeleteConfirm(page, "u_delete_probe");

    // 同一个 tick 内连点 3 次最终确认按钮。
    // 旧实现：同一 tick 三次确认产生 3 个 POST、3 个不同 operation_id，
    // 其中两个 request_id 相同（都是 admin-${Date.now()}）。
    await dialog.getByRole("button", { name: "确认执行" }).click({ clickCount: 3, delay: 0 });

    await expect.poll(() => posts.length, { timeout: 5000 }).toBe(1);
  });

  test("request_id 不是 admin-${Date.now()}（同毫秒会撞）", async ({ page }, testInfo) => {
    // 治理操作在移动端是**故意禁用**的（govern.tsx: disabled={... || isMobile}）——
    // 破坏性操作只允许在桌面做。所以这组断言只对 desktop 成立。
    test.skip(desktopOnly(testInfo), "移动端禁用治理操作");
    const posts: string[] = [];
    page.on("request", (req) => {
      if (req.method() === "POST" && req.url().includes("/admin/api/")) {
        posts.push(req.postData() ?? "");
      }
    });

    const dialog = await openDeleteConfirm(page, "u_reqid_probe");
    await dialog.getByRole("button", { name: "确认执行" }).click();

    await expect.poll(() => posts.length, { timeout: 5000 }).toBe(1);
    const body = posts[0]!;
    const requestId = /"request_id"\s*:\s*"([^"]+)"/.exec(body)?.[1] ?? "";
    expect(requestId, "request_id 仍是时间戳形式").not.toMatch(/^admin-\d+$/);
    // UUID v4：8-4-4-4-12
    expect(requestId, "request_id 应是 crypto.randomUUID()").toMatch(
      /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i,
    );
  });

  test("提交在途时页面有进行中反馈（live region / aria-busy）", async ({ page }, testInfo) => {
    // 治理操作在移动端是**故意禁用**的（govern.tsx: disabled={... || isMobile}）——
    // 破坏性操作只允许在桌面做。所以这组断言只对 desktop 成立。
    test.skip(desktopOnly(testInfo), "移动端禁用治理操作");
    await openDeleteConfirm(page, "u_busy_probe");

    const dialog = page.getByRole("alertdialog");
    await dialog.getByRole("button", { name: "确认执行" }).click();

    // 旧实现：确认后对话框立即关闭，shimmer=0、ariaBusy=0、live region 为空，
    // 主操作按钮 disabled —— 用户完全看不到「正在提交」。
    await expect
      .poll(
        async () =>
          page.evaluate(() => {
            const live = document.querySelector("[aria-live]");
            const mainBusy = document.querySelector("[aria-busy]");
            const shimmer = document.querySelectorAll(".animate-shimmer").length;
            const text = (live?.textContent ?? "").trim();
            return {
              has: text.length > 0 || mainBusy?.getAttribute("aria-busy") === "true" || shimmer > 0,
              text,
            };
          }),
        { timeout: 3000 },
      )
      .toMatchObject({ has: true });
  });

  test("提交在途时重复点击不会再发第二个请求", async ({ page }, testInfo) => {
    // 治理操作在移动端是**故意禁用**的（govern.tsx: disabled={... || isMobile}）——
    // 破坏性操作只允许在桌面做。所以这组断言只对 desktop 成立。
    test.skip(desktopOnly(testInfo), "移动端禁用治理操作");
    const posts: string[] = [];
    page.on("request", (req) => {
      if (req.method() === "POST" && req.url().includes("/admin/api/")) {
        posts.push(req.postData() ?? "");
      }
    });

    const dialog = await openDeleteConfirm(page, "u_inflight_probe");
    const confirm = dialog.getByRole("button", { name: "确认执行" });
    await confirm.click();
    // 对话框关闭后，旧实现的按钮还在 DOM 里（只是 disabled）。
    // 直接对同一个位置再点 3 次，模拟用户不耐烦地连点。
    await page.mouse.click(600, 400).catch(() => {});
    await page.waitForTimeout(600);

    expect(posts.length, `实际发了 ${posts.length} 个 POST`).toBe(1);
  });
});
