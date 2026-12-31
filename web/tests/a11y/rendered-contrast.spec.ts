import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";

import {
  NON_TEXT_THRESHOLD,
  contrastRatio,
  parseCssRgb,
  readPixels,
  relativeLuminance,
  textContrastThreshold,
  toRgbPixels,
} from "./_contrast-lib";

/**
 * 渲染后的文本对比度（WCAG 1.4.3）—— 逐字形像素实测。
 *
 * ── 这一层补的是哪块空白 ──────────────────────────────────────
 *
 * `src/typography-contrast.test.ts` 已经钉住 token 层面的对比度：
 * 五档前景色对主底 ≥4.5:1、边框对卡面 ≥3:1、焦点环对变体底色 ≥3:1。
 * 那些断言**必要**，但它们有一个共同的前提：**文字压在纯色上**。
 *
 * 一旦文字压在渐变、极光、阴影或图片上，实际对比度就与令牌对比度
 * 无关了。真实案例（2026-12-30）：总览页 hero 右舱 12–14px 的
 * `--foreground-muted` 灰字压在极光 MeshGradient 的最亮一段上。
 * 令牌层面 muted 对 background 远超 4.5:1，渲染出来只有 **2.66–3.94:1** ——
 * token 级断言对此完全无感，而这是**已经发生过一次的真实缺陷**。
 *
 * 所以这一层做的是**渲染后**的测量：把字形找出来，在字形所在的
 * 每一个像素上取真实背景，算对比度。
 *
 * ── 测法（两帧逐字形像素）────────────────────────────────────
 *
 * 帧 A：文字可见。帧 B：文字 `color: transparent`。
 * 两者做差 → 变化的地方就是字形笔画 → 在笔画像素上取帧 B 的真实背景色。
 *
 * 测法上的三个坑（都踩过，见 `_contrast-lib.ts` 顶部注释）：
 *   - 不能用 `visibility:hidden`（会把承载背景的元素也隐藏）
 *   - 不能用「盒内最亮像素」当背景（那是字形本身）
 *   - 不能只做盒级采样（盒里还有图标、边框、邻居）
 *
 * ── 为什么不用 axe ────────────────────────────────────────────
 *
 * axe 能查对比度，但它查的是**元素自身的计算色 vs 祖先背景色** ——
 * 对渐变背景同样无感（它读不到渲染后的像素）。这里要的是像素真相。
 */

/** 审计覆盖的路由。 */
const ROUTES = ["/", "/memories", "/graph", "/tasks", "/govern", "/integration", "/audit", "/config"] as const;

/** 主题。与视觉回归一致：亮/暗两套都要查 —— 极光在两套里表现不同。 */
const THEMES = ["light", "dark"] as const;

/**
 * 所有可能直接承载可见文字的元素。
 *
 * 只取**直接含文本节点**的元素（`childNodes` 里的 text node）——
 * 父元素的 `textContent` 会把子元素的内容也算进来，那样同一个文字
 * 会被测很多遍，且父元素的盒子往往远大于文字本身。
 */
const TEXT_SELECTOR =
  "p, span, a, button, h1, h2, h3, h4, h5, h6, label, li, td, th, dt, dd, summary, code, kbd, small, strong, em";

/**
 * 让文字消失、但保留元素自身背景。
 *
 * 只设 `color: transparent`：字形不再绘制，而元素的 background / border /
 * box-shadow 全部保留 —— 这正是我们要采样的东西。
 *
 * **不要改成 `visibility: hidden`**：那会把按钮、卡片这些**承载背景的元素
 * 本身**也隐藏掉，背景随之消失，露出页面底色，于是采到的是页面色而不是
 * 元素色（实测「检索」按钮 bg `rgb(16,24,40)` 被采成 `rgb(253,252,248)`）。
 *
 * **必须同时清 `-webkit-text-fill-color`**：渐变文字（`background-clip: text`）
 * 会把字形颜色从 text-fill-color 取，而不是 color —— 只设 color 时那些
 * 元素（总览 hero 的 Fraunces 大字就是）字形照旧，差分找不到笔画。
 *
 * ── 注意：必须写成**真函数**，不能是字符串 ─────────────────────
 *
 * `page.evaluate` 收到**字符串**时按**表达式**求值：`(x) => x * 2` 会被算成
 * 一个函数对象然后**丢掉**，返回 undefined —— 函数体压根没执行。
 * 踩过这个坑：隐藏逻辑静默失效，两帧截图完全相同，于是每个元素都
 * 「测不到」（41 个未测量），而断言只会报「未测量过多」，看不出真因。
 */
async function hideText(page: Page): Promise<void> {
  await page.evaluate((selector) => {
    const w = window as Window & { __restoreTextColor?: () => void };
    const prev: [HTMLElement, string, string][] = [];
    for (const el of document.querySelectorAll<HTMLElement>(selector)) {
      prev.push([el, el.style.color, el.style.webkitTextFillColor]);
      el.style.color = "transparent";
      el.style.webkitTextFillColor = "transparent";
    }
    w.__restoreTextColor = () => {
      for (const [el, c, f] of prev) {
        el.style.color = c;
        el.style.webkitTextFillColor = f;
      }
    };
  }, TEXT_SELECTOR);
}

/** 恢复文字颜色。 */
async function restoreText(page: Page): Promise<void> {
  await page.evaluate(() => {
    const w = window as Window & { __restoreTextColor?: () => void };
    w.__restoreTextColor?.();
  });
}

/** 收集页面上直接含可见文字的元素及其渲染信息。 */
async function collectTextNodes(
  page: Page,
): Promise<
  {
    tag: string;
    text: string;
    color: string;
    fontSize: number;
    fontWeight: string;
    disabled: boolean;
    box: { x: number; y: number; w: number; h: number };
  }[]
> {
  return await page.evaluate((selector) => {
    const out: {
      tag: string;
      text: string;
      color: string;
      fontSize: number;
      fontWeight: string;
      disabled: boolean;
      box: { x: number; y: number; w: number; h: number };
    }[] = [];
    for (const el of document.querySelectorAll(selector)) {
      const cs = getComputedStyle(el);
      if (cs.visibility === "hidden" || cs.display === "none") continue;
      if (Number.parseFloat(cs.opacity) === 0) continue;
      const text = [...el.childNodes]
        .filter((n) => n.nodeType === Node.TEXT_NODE)
        .map((n) => (n.textContent ?? "").trim())
        .join("")
        .trim();
      if (!text) continue;
      const r = el.getBoundingClientRect();
      if (r.width < 2 || r.height < 2) continue;
      if (r.bottom < 0 || r.top > innerHeight) continue;
      if (r.right < 0 || r.left > innerWidth) continue;
      out.push({
        tag: el.tagName.toLowerCase(),
        text: text.slice(0, 40),
        color: cs.color,
        fontSize: Number.parseFloat(cs.fontSize),
        fontWeight: cs.fontWeight,
        disabled: el.hasAttribute("disabled") || el.getAttribute("aria-disabled") === "true",
        box: { x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height) },
      });
    }
    return out;
  }, TEXT_SELECTOR);
}

/** 一个元素的对比度判定结果。 */
type TextVerdict = {
  tag: string;
  text: string;
  fg: [number, number, number];
  ratio: number;
  threshold: number;
  inkPixels: number;
  box: { x: number; y: number; w: number; h: number };
};

/**
 * 逐字形像素算一个元素的实际对比度。
 *
 * 返回 `null` 表示这个元素没法测（取不到笔画像素）—— 调用方**必须**
 * 把它记成一条「未测」而不是跳过，否则测不到的元素就成了盲区。
 */
async function measureElementContrast(
  page: Page,
  node: { color: string; box: { x: number; y: number; w: number; h: number } },
  frameVisible: Buffer,
  frameHidden: Buffer,
): Promise<{ ratio: number; inkPixels: number } | null> {
  const fg = parseCssRgb(node.color);
  if (!fg) return null;

  const { x, y, w, h } = node.box;
  const visible = await readPixels(page, frameVisible, { x, y, w, h });
  const hidden = await readPixels(page, frameHidden, { x, y, w, h });
  if (!visible || !hidden) return null;

  const pxVisible = toRgbPixels(visible);
  const pxHidden = toRgbPixels(hidden);
  if (pxVisible.length === 0) return null;

  // ── 两个量各取各的 ────────────────────────────────────────────
  //
  // **前景取声明的计算色**（node.color），不取观测到的像素。
  // 观测到的字形像素是「前景 × alpha + 背景 × (1-alpha)」的混合 ——
  // 抗锯齿边缘上它是灰的（alpha=0.8 时 #5f6775 混白底得 rgb(127,133,145)），
  // 拿它当前景会算出 3.71:1 这种**伪影比值**，而真实值是 5.70:1。
  //
  // **背景取隐藏帧的逐点颜色**，不取区域众数。
  // 文字压在渐变/极光上时，同一段文字的不同笔画压着不同的底色 ——
  // 逐点取才测得到「最差的那一笔」。用众数会把极光最亮的一段漏掉。
  //
  // 这正是 hero 那个真实缺陷的测法：声明色 rgb(138,138,138) 逐点压在
  // 极光上，最差的一笔 2.70:1 —— 而 token 级断言看不见它。
  //
  // 笔画判定：两帧不同（这里原本画了字）且可见帧该点**接近声明色**
  // （覆盖率高，是字形实心部分，不是极光造成的差异）。
  const INK_TOLERANCE = 90;

  let inkPixels = 0;
  let minRatio = Number.POSITIVE_INFINITY;
  for (let i = 0; i < pxVisible.length; i++) {
    const v = pxVisible[i];
    const hd = pxHidden[i];
    const diff = Math.abs(v[0] - hd[0]) + Math.abs(v[1] - hd[1]) + Math.abs(v[2] - hd[2]);
    if (diff < 24) continue;
    const dFg = Math.abs(v[0] - fg[0]) + Math.abs(v[1] - fg[1]) + Math.abs(v[2] - fg[2]);
    if (dFg > INK_TOLERANCE) continue;
    inkPixels++;
    const r = contrastRatio(fg, hd);
    if (r < minRatio) minRatio = r;
  }

  if (inkPixels < 4) return null;
  return { ratio: minRatio, inkPixels };
}

test.describe("渲染后的文本对比度（WCAG 1.4.3）", () => {
  for (const theme of THEMES) {
    for (const route of ROUTES) {
      test(`${theme} ${route} 的可见文本对比度 ≥4.5:1（大号 ≥3:1）`, async ({ page }) => {
        await page.addInitScript(
          ([t]) => {
            window.localStorage.setItem("thinkback-onboarding-done", "1");
            window.localStorage.setItem("thinkback-admin-theme", t);
          },
          [theme],
        );

        await page.goto(route);
        await page.waitForLoadState("networkidle");
        await page.evaluate(() => document.fonts.ready);
        await page.waitForTimeout(500);

        // 引导遮罩是 `fixed inset-0 z-[60] bg-black/50` —— 它把整页压暗 50%，
        // 所有像素采样全部失真。而 `addInitScript` 写入的标记在**首次**导航
        // 时会被应用启动逻辑覆盖（React 首次挂载时读不到 → 弹引导），
        // 所以必须在导航**之后**再设一次并 reload。
        await page.evaluate(() => {
          window.localStorage.setItem("thinkback-onboarding-done", "1");
        });
        await page.reload({ waitUntil: "networkidle" });
        await page.evaluate(() => document.fonts.ready);
        await page.waitForTimeout(500);

        const overlay = await page.evaluate(() => {
          const el = [...document.querySelectorAll("div")].find((d) =>
            String(d.className).includes("z-[60]"),
          );
          return el ? String(el.className).slice(0, 80) : null;
        });
        expect(overlay, `${route} 测量时存在遮挡遮罩，像素采样会失真`).toBeNull();

        const nodes = await collectTextNodes(page);
        expect(nodes.length, `${route} 一个可见文本都没找到 —— 测量层可能坏了`).toBeGreaterThan(0);

        // 两帧：文字可见 / 文字透明。
        const frameVisible = await page.screenshot();
        await hideText(page);
        await page.waitForTimeout(150);
        const frameHidden = await page.screenshot();
        await restoreText(page);

        const failures: string[] = [];
        const unmeasured: string[] = [];

        for (const node of nodes) {
          // WCAG 1.4.3 明确豁免 disabled 控件（它们靠 opacity 表达不可用状态）。
          if (node.disabled) continue;

          const bold = Number.parseInt(node.fontWeight, 10) >= 700;
          const threshold = textContrastThreshold(node.fontSize, bold);
          const measured = await measureElementContrast(page, node, frameVisible, frameHidden);

          if (!measured) {
            // 测不到必须报出来 —— 静默跳过就等于留盲区。
            unmeasured.push(`${node.tag} “${node.text}”`);
            continue;
          }

          if (measured.ratio < threshold) {
            failures.push(
              `${node.tag} “${node.text}” ${measured.ratio.toFixed(2)}:1（需 ${threshold}:1，` +
                `${node.fontSize}px${bold ? " 粗体" : ""}，${measured.inkPixels} 个笔画像素）`,
            );
          }
        }

        expect(failures, `${route}（${theme}）有文本对比度不达标`).toEqual([]);
        // 未测量的元素允许存在（纯图标按钮、装饰性文字等），
        // 但数量必须受控 —— 突然变多说明测量层退化了。
        expect(
          unmeasured.length,
          `${route}（${theme}）有 ${unmeasured.length} 个元素未能测量：${unmeasured.slice(0, 5).join(" / ")}`,
        ).toBeLessThanOrEqual(Math.max(3, Math.floor(nodes.length * 0.25)));
      });
    }
  }
});

/**
 * 证据链光路的方向箭头对比度（U5 / ADR-0039 §8.3）。
 *
 * 为什么单独测：箭头**不是文本**，WCAG 1.4.11 对非文本图形的要求是 3:1
 * （不是文本的 4.5:1）。它是纯 SVG 填充，`rendered-contrast.spec.ts` 里
 * 那套「按文本节点扫可见文字」的通用扫描**抓不到它** —— 通用扫描扫的是
 * 文本节点的对比度，箭头里没有文本。
 *
 * 曾经真的踩了：箭头最初用 `text-border-emphasis`，实测暗色主题下对卡面
 * 只有 2.21:1（不达标）。现在用 `foreground-soft`，两态都 >4.5:1。
 *
 * 测法：**取真实像素**（不是读 CSS 值）—— 箭头是 8px 的小三角，
 * 抗锯齿边缘会混色，取不到像素就说明它没画出来。
 */
test.describe("证据链光路的方向箭头", () => {
  for (const theme of ["light", "dark"] as const) {
    test(`${theme} 方向箭头对卡面 ≥3:1（非文本图形）`, async ({ page }) => {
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
      await page
        .getByRole("searchbox", { name: /在图谱里搜索|Search in the graph/ })
        .fill("用户");
      await page.getByTestId("graph-search-results").locator("button").first().click();
      await page.getByRole("button", { name: /查看详情|View details|Details/ }).first().click();
      await page.getByRole("tab", { name: /来源反链|^Source$/ }).click();

      const arrow = page.getByTestId("evidence-chain").locator("svg");
      await expect(arrow).toBeVisible();
      const rect = (await arrow.boundingBox())!;
      // 截**整屏**再按箭头在屏幕上的位置取样：readPixels 的坐标是相对传入
      // 那张 PNG 的，clip 截图会让坐标系对不上（取到 null）。
      const png = await page.screenshot();
      const data = await readPixels(page, png, {
        x: rect.x - 1,
        y: rect.y - 1,
        w: rect.width + 2,
        h: rect.height + 2,
      });
      expect(data, "取不到箭头像素 —— 箭头可能没画出来").not.toBeNull();
      const pixels = toRgbPixels(data!);
      // 按亮度排序：最暗的一批是卡面背景，最亮的一批是箭头实体填充。
      const sorted = [...pixels].sort(
        (a, b) => relativeLuminance(a) - relativeLuminance(b),
      );
      const bg = sorted[0]!;
      const fg = sorted[sorted.length - 1]!;
      const ratio = contrastRatio(fg, bg);
      expect(
        ratio,
        `${theme} 主题下方向箭头对卡面只有 ${ratio.toFixed(2)}:1 —— `
          + `低于 WCAG 1.4.11 对非文本图形要求的 3:1`,
      ).toBeGreaterThanOrEqual(NON_TEXT_THRESHOLD);
    });
  }
});
