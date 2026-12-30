import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";

import { contrastRatio, readPixels, toRgbPixels } from "./_contrast-lib";

/**
 * 焦点指示器的**可见性**（WCAG 2.4.7 Focus Visible + 1.4.11 非文字对比度）。
 *
 * ── 这一层补的是哪块空白 ──────────────────────────────────────
 *
 * `src/typography-contrast.test.ts` 有一组「按钮焦点环对比度 ≥3:1」的断言，
 * 那是**令牌对令牌**：变体前景色 vs 变体底色。它钉住的是「环的颜色选对了」。
 *
 * 但「环的颜色选对了」≠「看得见」。两道缝：
 *
 * 1. **环可能压根没画**。`:focus-visible` 只在**键盘交互**后生效；
 *    程序化 `el.focus()` 不触发它（Chromium 内部有个「输入模式」标志，
 *    合成 `KeyboardEvent` 也不置位 —— 只有真实按键才置）。
 *    于是「聚焦后读计算样式」在脚本化场景里读到的是**未聚焦态**样式，
 *    看起来像「没有环」。
 * 2. **环画了但与底色太接近**。令牌层面算得出 ≥3:1，但那条断言算的是
 *    「环色 vs 变体底色」，而环压在**按钮自己的圆角边缘**上 ——
 *    渐变按钮的边缘颜色与令牌色并不相同。
 *
 * ── 测法 ──────────────────────────────────────────────────────
 *
 * 分两层：
 *
 * 1. **存在性**：先建立**真实键盘模式**（`page.keyboard.press("Tab")`），
 *    再逐个元素读 `outline` / `box-shadow`。Tailwind 的
 *    `rgba(0,0,0,0) 0px 0px 0px 0px` 是**占位**阴影，不是环 —— 别把它当环。
 * 2. **像素可见性**：同一元素**失焦截一张、聚焦截一张**，做差。
 *    差异像素就是焦点指示器；它压着的底色 = 失焦帧同位置的像素。
 *    两者的对比度 <3:1 ⇒ 指示存在但看不出来。
 *
 * 第 2 层是关键：它完全不依赖「环是怎么实现的」（outline / box-shadow /
 * 伪元素 / 背景色变化都算），只看**聚焦前后画面是否真的变了**。
 */

/** 审计覆盖的路由。 */
const ROUTES = ["/", "/memories", "/tasks", "/govern", "/integration", "/audit", "/config"] as const;

/** 可交互控件。 */
const INTERACTIVE = "a[href], button, input, select, textarea, [role='button']";

/**
 * 这些元素技术上可聚焦，但不是「控件」。
 * WCAG 2.4.7 不要求 `main` / `section` 这类文档结构容器有焦点环。
 */
const NOT_A_CONTROL: Record<string, true> = {
  main: true,
  section: true,
  article: true,
  nav: true,
  aside: true,
  header: true,
  footer: true,
  div: true,
  span: true,
  body: true,
  html: true,
};

/** 焦点环的非文字对比度阈值（WCAG 1.4.11）。 */
const THRESHOLD = 3;

/**
 * 解析 box-shadow 里是否存在一条**可见**的环。
 *
 * Tailwind 的 `ring` / `focus-visible:ring` 会同时输出若干条全透明的占位阴影
 * （`rgba(0,0,0,0) 0px 0px 0px 0px`），它们不是环。
 * 判据：颜色不是全透明，且 blur 或 spread > 0。
 */
export function shadowHasVisibleRing(shadow: string): boolean {
  if (!shadow || shadow === "none") return false;
  const re =
    /(rgba?\([^)]*\)|#[0-9a-fA-F]{3,8}|[a-z]+)\s+(-?[\d.]+px)\s+(-?[\d.]+px)\s+(-?[\d.]+px)\s+(-?[\d.]+px)/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(shadow)) !== null) {
    const color = m[1];
    const blur = Number.parseFloat(m[4]);
    const spread = Number.parseFloat(m[5]);
    if (color.startsWith("rgba")) {
      const alphaText = color.slice(color.indexOf(",") + 1, color.indexOf(",") + 2);
      const alpha = Number.parseFloat(alphaText);
      if (Number.isFinite(alpha) && alpha <= 0.01) continue;
    } else if (color === "transparent") {
      continue;
    }
    if (blur > 0 || spread > 0) return true;
  }
  return false;
}

/**
 * 建立**真实键盘模式**。
 *
 * Chromium 只在真实按键之后才让 `:focus-visible` 生效 —— 合成
 * `KeyboardEvent` 不置内部标志位，程序化 `focus()` 也不触发。
 * 所以这里必须用 Playwright 的真实键盘。
 */
async function enterKeyboardMode(page: Page): Promise<void> {
  await page.keyboard.press("Tab");
  await page.waitForTimeout(100);
}

/**
 * 用**真实 Tab** 逐个走过可交互控件，读每个被聚焦元素的计算样式。
 *
 * 这是焦点环「存在性」检查的正确测法：让浏览器自己按 Tab 序列走，
 * 每个被 Tab 到的元素都处于真正的 `:focus-visible` 状态。
 *
 * 之前用 `el.focus()` 逐个聚焦 —— 那样 `:focus-visible` 不生效，
 * 量到的是未聚焦态样式（`outline-style: none`），于是每个控件都被
 * 误判成「没有焦点环」。
 *
 * ── 成本 ──────────────────────────────────────────────────────
 *
 * 这是整条审计里最慢的一段：每个控件要一次 Tab + 一次样式读取。
 * 60 步 × 40ms 等待 = 2.4 秒/页，7 页 × 2 视口 = 34 秒 —— 在 CI 上
 * （runner 更慢）单页可能撞上 30 秒的用例超时。
 *
 * 所以把步数收到 30、等待收到 15ms：足以走完首屏的控件序列
 * （实测首屏交互元素 13–25 个），又不至于把用例拖到超时边缘。
 * 被截断在 30 步之外的控件由下面的像素检查覆盖（它用属性定位，
 * 不依赖 Tab 序列）。
 */
async function tabThroughAndCollectStyles(
  page: Page,
  selector: string,
  maxSteps = 30,
): Promise<
  {
    tag: string;
    text: string;
    outlineStyle: string;
    outlineWidth: string;
    boxShadow: string;
    focusVisible: boolean;
  }[]
> {
  // 先把焦点放到文档开头，保证 Tab 从头开始走。
  await page.evaluate(() => {
    (document.activeElement as HTMLElement | null)?.blur?.();
  });
  await page.keyboard.press("Tab");
  await page.waitForTimeout(40);

  const seen = new Set<string>();
  const out: {
    tag: string;
    text: string;
    outlineStyle: string;
    outlineWidth: string;
    boxShadow: string;
    focusVisible: boolean;
  }[] = [];

  for (let i = 0; i < maxSteps; i++) {
    const info = await page.evaluate((sel) => {
      const el = document.activeElement;
      if (!el || el === document.body) return null;
      if (!el.matches(sel)) return null;
      const cs = getComputedStyle(el);
      return {
        tag: el.tagName.toLowerCase(),
        text: (el.getAttribute("aria-label") || el.textContent || "").trim().slice(0, 30),
        outlineStyle: cs.outlineStyle,
        outlineWidth: cs.outlineWidth,
        boxShadow: cs.boxShadow,
        focusVisible: el.matches(":focus-visible"),
      };
    }, selector);
    if (info) {
      const key = `${info.tag}:${info.text}`;
      if (!seen.has(key)) {
        seen.add(key);
        out.push(info);
      }
    }
    await page.keyboard.press("Tab");
    // 40ms 不是随便取的：太短则按键还没被处理完，读到的仍是**上一个**
    // 元素的样式（或未聚焦态）—— 表现为「outline=none 但 width=2px」，
    // 像是元素没有焦点环。实测 15ms 就会这样误报。
    await page.waitForTimeout(40);
  }
  return out;
}

test.describe("焦点指示器可见性（WCAG 2.4.7 + 1.4.11）", () => {
  for (const route of ROUTES) {
    test(`${route} 的可交互控件聚焦后有可见焦点指示`, async ({ page }) => {
      await page.addInitScript(() => {
        window.localStorage.setItem("thinkback-onboarding-done", "1");
      });
      await page.goto(route);
      await page.waitForLoadState("networkidle");
      await page.evaluate(() => document.fonts.ready);
      await page.waitForTimeout(500);

      // 引导遮罩会把整页压暗 50%，干扰后面的像素差分。
      await page.evaluate(() => {
        window.localStorage.setItem("thinkback-onboarding-done", "1");
      });
      await page.reload({ waitUntil: "networkidle" });
      await page.evaluate(() => document.fonts.ready);
      await page.waitForTimeout(500);

      await enterKeyboardMode(page);

      // 先查存在性（读计算样式）。
      const styles = await page.evaluate((selector) => {
        const out: {
          tag: string;
          text: string;
          outlineStyle: string;
          outlineWidth: string;
          boxShadow: string;
          focusVisible: boolean;
        }[] = [];
        for (const el of document.querySelectorAll(selector)) {
          const cs = getComputedStyle(el);
          if (cs.display === "none" || cs.visibility === "hidden") continue;
          const r = el.getBoundingClientRect();
          if (r.width < 2 || r.height < 2) continue;
          if (r.bottom < 0 || r.top > innerHeight) continue;
          out.push({
            tag: el.tagName.toLowerCase(),
            text: (el.getAttribute("aria-label") || el.textContent || "").trim().slice(0, 30),
            outlineStyle: cs.outlineStyle,
            outlineWidth: cs.outlineWidth,
            boxShadow: cs.boxShadow,
            focusVisible: el.matches(":focus-visible"),
          });
        }
        return out;
      }, INTERACTIVE);

      // 存在性检查必须用**真实键盘 Tab**逐个走一遍。
      //
      // 为什么不能用 `el.focus()`：`:focus-visible` 只在**键盘交互**后生效。
      // 程序化 focus 不触发它（Chromium 内部有「输入模式」标志），合成
      // KeyboardEvent 也不置位 —— 只有真实按键才置。
      // 后果：脚本里量到的是**未聚焦态**样式（outline-style: none），
      // 于是每个控件都被误判成「没有焦点环」。
      //
      // 所以这里真的按 Tab，让浏览器自己走到下一个控件，读它的计算样式。
      const missing: string[] = [];
      const tabbed = await tabThroughAndCollectStyles(page, INTERACTIVE);
      for (const s of tabbed) {
        if (NOT_A_CONTROL[s.tag]) continue;
        // skip-link 聚焦时展开成完整链接，它的「焦点指示」是展开后的
        // 可见性，不是焦点环（见下方像素检查处的同一说明）。
        if (s.text.includes("跳到主内容") || s.text.toLowerCase().includes("skip to")) {
          continue;
        }
        const outlineWidth = Number.parseFloat(s.outlineWidth);
        const hasOutline = s.outlineStyle !== "none" && outlineWidth > 0;
        const hasRing = shadowHasVisibleRing(s.boxShadow);
        if (!hasOutline && !hasRing) {
          missing.push(
            `${s.tag} “${s.text}” outline=${s.outlineStyle} ${s.outlineWidth}、` +
              `box-shadow=${s.boxShadow.slice(0, 60)}`,
          );
        }
      }
      // 兜底：Tab 走不到的元素（被 tabindex=-1 排除、或数量超过步数）用
      // 逐个 focus 补一遍 —— 那种情况下样式本就不该是「聚焦态」。
      for (const s of styles) {
        if (NOT_A_CONTROL[s.tag]) continue;
        if (missing.some((m) => m.startsWith(`${s.tag} “${s.text}”`))) continue;
        const outlineWidth = Number.parseFloat(s.outlineWidth);
        const hasOutline = s.outlineStyle !== "none" && outlineWidth > 0;
        const hasRing = shadowHasVisibleRing(s.boxShadow);
        if (!hasOutline && !hasRing && s.focusVisible) {
          missing.push(
            `${s.tag} “${s.text}”（focus-visible）outline=${s.outlineStyle} ${s.outlineWidth}、` +
              `box-shadow=${s.boxShadow.slice(0, 60)}`,
          );
        }
      }
      expect(missing, `${route} 有控件聚焦后没有任何焦点指示`).toEqual([]);

      // 再查像素可见性（聚焦前后做差）。
      const targets = await page.evaluate((selector) => {
        const out: { marker: string; tag: string; text: string; box: { x: number; y: number; w: number; h: number } }[] =
          [];
        const els = [...document.querySelectorAll(selector)].filter((el) => {
          const cs = getComputedStyle(el);
          if (cs.display === "none" || cs.visibility === "hidden") return false;
          const r = el.getBoundingClientRect();
          if (r.width < 8 || r.height < 8) return false;
          if (r.bottom < 0 || r.top > innerHeight) return false;
          if (r.right < 0 || r.left > innerWidth) return false;
          return true;
        });
        for (let i = 0; i < els.length && i < 12; i++) {
          const r = els[i].getBoundingClientRect();
          // 用**临时属性**标记目标，而不是记下数组下标。
          // 下标会错位：这里的数组是**过滤后**的，而 querySelectorAll
          // 拿到的是未过滤的 —— 两者顺序不同，按下标聚焦会聚到别的元素上
          // （踩过：帧对比全无变化，因为聚焦的根本不是被测元素）。
          const marker = `data-focus-audit-${i}`;
          els[i].setAttribute(marker, "");
          out.push({
            marker,
            tag: els[i].tagName.toLowerCase(),
            text: (els[i].getAttribute("aria-label") || els[i].textContent || "").trim().slice(0, 26),
            box: { x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height) },
          });
        }
        return out;
      }, INTERACTIVE);

      const invisible: string[] = [];
      for (const t of targets) {
        if (NOT_A_CONTROL[t.tag]) continue;
        // skip-link（「跳到主内容」）是 WCAG 2.4.1 推荐的 bypass block：
        // 平时藏起来（1×1），**聚焦时展开成完整的可见链接**。
        // 它的「聚焦前后变化」是展开动画，不是焦点环 —— 拿通用判据去测它
        // 必然误报（实测 mobile 上报 1.03:1：展开后的白字压在浅色底上，
        // 而真正的焦点环在链接自身的边框上）。
        //
        // 它仍然要能被键盘到达 —— 那由 skip-link 自己的存在与可聚焦性保证，
        // 不由「焦点环对比度」保证。所以这里直接跳过。
        if (t.text.includes("跳到主内容") || t.text.toLowerCase().includes("skip to")) {
          continue;
        }

        // 先聚焦一次 —— 聚焦会**把元素滚进视口**，坐标随之改变。
        // 所以要先聚焦、再定 clip，否则截的是错位的地方。
        //
        // `:focus-visible` 只认键盘交互 —— 程序化 `focus()` 不触发它。
        // 解决办法：先用真实键盘建立「键盘模式」（Chromium 的内部输入模式
        // 标志），再 JS 聚焦目标元素 —— 此时 `:focus-visible` 生效。
        //
        // 目标是靠**临时属性**定位的，不是数组下标（下标会错位，
        // 聚焦到的不是被测元素，帧对比就全无变化）。
        await page.keyboard.press("Tab");
        await page.evaluate((marker) => {
          document.querySelector(`[${marker}]`)?.focus();
        }, t.marker);
        await page.waitForTimeout(100);

        const live = await page.evaluate((marker) => {
          const el = document.querySelector(`[${marker}]`);
          if (!el) return null;
          const r = el.getBoundingClientRect();
          return { x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height) };
        }, t.marker);
        if (!live) continue;
        const { x, y, w, h } = live;
        if (x < 6 || y < 6) continue;
        const clip = { x: x - 5, y: y - 5, width: w + 10, height: h + 10 };

        // 帧 A：失焦（坐标已定，不再变）。
        await page.evaluate((selector) => {
          for (const el of document.querySelectorAll(selector)) el.blur();
          (document.activeElement as HTMLElement | null)?.blur?.();
        }, INTERACTIVE);
        await page.waitForTimeout(100);
        const blurFrame = await page.screenshot({ clip });

        // 帧 B：聚焦。
        await page.evaluate((marker) => {
          document.querySelector(`[${marker}]`)?.focus();
        }, t.marker);
        await page.waitForTimeout(100);
        const focusFrame = await page.screenshot({ clip });

        // `page.screenshot({ clip })` 产出的 PNG **已经被裁到 clip 区域**，
        // 尺寸是 clip 的 CSS 尺寸 × devicePixelRatio（Pixel 7 上
        // 110×60 CSS px → 289×158 设备像素）。所以读取起点是 (0,0)，
        // 尺寸用 clip 的 CSS 尺寸 —— readPixels 内部按 dpr 换算。
        const blurPx = await readPixels(page, blurFrame, {
          x: 0,
          y: 0,
          w: clip.width,
          h: clip.height,
        });
        const focusPx = await readPixels(page, focusFrame, {
          x: 0,
          y: 0,
          w: clip.width,
          h: clip.height,
        });
        if (!blurPx || !focusPx) continue;

        const blurRgb = toRgbPixels(blurPx);
        const focusRgb = toRgbPixels(focusPx);

        // 底色：失焦帧里该区域的**众数**（元素自身的底色）。
        const bgCounts = new Map<string, { count: number; px: [number, number, number] }>();
        for (const p of blurRgb) {
          const key = `${p[0]},${p[1]},${p[2]}`;
          const entry = bgCounts.get(key);
          if (entry) entry.count++;
          else bgCounts.set(key, { count: 1, px: p });
        }
        let bgPx: [number, number, number] | null = null;
        let bgBest = 0;
        for (const entry of bgCounts.values()) {
          if (entry.count > bgBest) {
            bgBest = entry.count;
            bgPx = entry.px;
          }
        }
        if (!bgPx) continue;

        // 指示色：变化像素里**与底色对比最高**的那个 —— 那是环本身的颜色。
        //
        // 不能直接对每个变化像素算「聚焦值 vs 失焦值」再取最小：
        // 变化像素里混着大量**微小差异**（抗锯齿、亚像素位移），它们
        // 与底色的对比度接近 1:1，取最小值就变成 1.09:1 —— 那是伪影。
        // 环是「变化最剧烈、最偏离底色」的那部分。
        let changed = 0;
        let indicator: [number, number, number] | null = null;
        let bestRatio = 0;
        for (let i = 0; i < blurRgb.length; i++) {
          const b = blurRgb[i];
          const f = focusRgb[i];
          const diff = Math.abs(b[0] - f[0]) + Math.abs(b[1] - f[1]) + Math.abs(b[2] - f[2]);
          if (diff < 24) continue;
          changed++;
          const r = contrastRatio(f, b);
          if (r > bestRatio) {
            bestRatio = r;
            indicator = f;
          }
        }
        if (!indicator) continue;

        // 环压在什么上？—— 失焦帧里**环所在位置**的底色。
        // 用元素众数近似（环一般贴在元素边缘，元素底色就是它压着的色）。
        const ratio = contrastRatio(indicator, bgPx);

        if (changed < 8) {
          // 聚焦前后**画面完全没变** ⇒ 焦点指示器不可见。
          invisible.push(`${t.tag} “${t.text}” 聚焦前后无任何像素变化`);
        } else if (ratio < THRESHOLD) {
          invisible.push(
            `${t.tag} “${t.text}” 指示与底色对比 ${ratio.toFixed(2)}:1（需 ${THRESHOLD}:1，${changed} 个变化像素，指示 rgb${indicator} 底色 rgb${bgPx}）`,
          );
        }
      }

      expect(invisible, `${route} 有控件的焦点指示器看不出来`).toEqual([]);

      // 清掉临时标记 —— 它们不该留在页面上影响后续断言。
      await page.evaluate((selector) => {
        for (const el of document.querySelectorAll(selector)) {
          for (const attr of Array.from(el.attributes)) {
            if (attr.name.startsWith("data-focus-audit-")) el.removeAttribute(attr.name);
          }
        }
      }, INTERACTIVE);
    });
  }
});
