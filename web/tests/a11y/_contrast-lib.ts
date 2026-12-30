import type { Page } from "@playwright/test";

/**
 * 像素级对比度测量的共享原语。
 *
 * ── 为什么需要这一层 ─────────────────────────────────────────────
 *
 * 仓库已有的对比度断言（`src/typography-contrast.test.ts`、
 * `src/data-viz-contrast.test.ts`）全是**token 对 token**：
 *
 *   contrast(tokenValue("--foreground-muted"), tokenValue("--background"))
 *
 * 也就是「设计令牌之间」的对比度。它看不见**渲染后的实际对比度** ——
 * 而文字压在渐变、极光、阴影、图片上时，实际对比度与令牌对比度无关。
 *
 * 真实案例（2026-12-30）：总览页 hero 右舱 12–14px 的 `--foreground-muted`
 * 灰字压在极光 MeshGradient 的最亮一段上。令牌层面一切正常
 * （muted 对 background 远超 4.5:1），渲染出来只有 **2.66–3.94:1** ——
 * 不满足 AA。token 级断言对此**完全无感**。
 *
 * ── 测法：两帧逐字形像素 ───────────────────────────────────────
 *
 * 一帧「文字可见」、一帧「文字透明」，两者做差定位出**字形笔画**所在，
 * 然后在**每一个笔画像素**上，取该点「文字透明帧」里的真实背景色，
 * 算它与文字色的对比度。取笔画上的**最小值**作为该元素的判定值。
 *
 * ── 三条踩过的坑 ───────────────────────────────────────────────
 *
 * 1. **不能用 `visibility: hidden`** —— 它把**承载背景的元素本身**也隐藏掉。
 *    「检索」按钮 `bg rgb(16,24,40)` 被采成 `rgb(253,252,248)`（页面底色），
 *    白字对白底 → 报出假的 1.03:1。必须用 `color: transparent`：
 *    只让字形消失，背景/边框/阴影全部保留。
 *
 * 2. **不能用「盒内最亮像素」当背景** —— 那是**字形本身**。文字色
 *    `--foreground-muted` 是 `rgb(138,138,138)`，比背景亮 → 取到的
 *    「最亮像素」就是笔画，比值虚高 2 倍多。
 *    也不能只取「盒内众数」：极光渐变会让众数落在别处。
 *
 * 3. **不能用盒级采样** —— 元素盒里包含文字之外的东西（图标、边框、
 *    相邻元素）。必须逐笔画像素。
 *
 * ── 为什么不用 pngjs ──────────────────────────────────────────
 *
 * 解码 PNG 在**浏览器侧**做（`createImageBitmap` + `OffscreenCanvas`），
 * 不新增依赖。仓库的依赖表是有意精简的，加一个只为解 PNG 的包不值得。
 */

/** sRGB → 相对亮度（WCAG 2.x 定义）。 */
export function relativeLuminance(rgb: readonly [number, number, number]): number {
  const [r, g, b] = rgb.map((v) => {
    const c = v / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

/** WCAG 对比度。 */
export function contrastRatio(
  a: readonly [number, number, number],
  b: readonly [number, number, number],
): number {
  const la = relativeLuminance(a);
  const lb = relativeLuminance(b);
  const hi = Math.max(la, lb);
  const lo = Math.min(la, lb);
  return (hi + 0.05) / (lo + 0.05);
}

/** 把 `rgb(r, g, b)` / `rgba(r, g, b, a)` 解析成三元组；解析不出来返回 null。 */
export function parseCssRgb(css: string): [number, number, number] | null {
  const s = css.trim();
  if (!s.startsWith("rgb(") && !s.startsWith("rgba(")) return null;
  const inner = s.slice(s.indexOf("(") + 1, s.lastIndexOf(")"));
  const parts = inner.replace(/[,/]/g, " ").split(/\s+/).filter(Boolean);
  if (parts.length < 3) return null;
  const out: number[] = [];
  for (const p of parts.slice(0, 3)) {
    const n = Number.parseFloat(p);
    if (!Number.isFinite(n)) return null;
    out.push(Math.max(0, Math.min(255, Math.round(n))));
  }
  return [out[0], out[1], out[2]];
}

/**
 * WCAG 1.4.3 的阈值：普通文本 4.5:1；大号文本 3:1。
 * 大号 = ≥24px，或 ≥18.66px 且加粗。
 */
export function textContrastThreshold(fontSizePx: number, bold: boolean): number {
  const large = fontSizePx >= 24 || (bold && fontSizePx >= 18.66);
  return large ? 3 : 4.5;
}

/** WCAG 1.4.11 非文字对比度阈值。 */
export const NON_TEXT_THRESHOLD = 3;

/**
 * 在浏览器里解码 PNG 并取指定矩形的像素。
 *
 * `rect` 用的是 **CSS 像素**（`getBoundingClientRect` 的坐标系）。
 * PNG 是**设备像素** —— 高 DPR 屏上两者差一个 `deviceScaleFactor`
 * （Pixel 7 是 2.625）。
 *
 * 踩过这个坑：Pixel 7 上 14 条用例全失败，报「元素未能测量」——
 * 因为拿 CSS 坐标去切设备像素的图，切出来的是错位的区域。
 * 桌面项目 dsf=1，所以只有 mobile 挂 —— 看起来像「移动端有问题」，
 * 其实是测量层的坐标系错了。
 *
 * ── 性能 ──────────────────────────────────────────────────────
 *
 * 每调一次就要把整张 PNG 传进浏览器解一遍。一页 40 多个文本元素 →
 * 80+ 次解码，每页要几秒。实测 `/config` 单页 20 秒。
 *
 * 所以这里用**按 PNG 内容缓存**：同一张 PNG 只解一次，之后的取样
 * 都从已解码的 ImageData 里切。缓存挂在 window 上（同一页生命周期内），
 * key 是 PNG 的字节长度 + 前后各 64 字节的哈希 —— 同一页里两帧长度
 * 不同、内容不同，不会撞。
 *
 * 解码结果留在浏览器里（ImageData），不往 Node 侧传整张图 ——
 * 传一次 1440×900×4 = 5MB 的数组会拖慢序列化。
 */
export async function readPixels(
  page: Page,
  png: Buffer,
  rect: { x: number; y: number; w: number; h: number },
): Promise<Uint8ClampedArray | null> {
  const b64 = png.toString("base64");
  return await page.evaluate(
    async ([dataB64, r]) => {
      const w = window as Window & {
        __pngCache?: Map<string, { w: number; h: number; data: Uint8ClampedArray; dpr: number }>;
      };
      if (!w.__pngCache) w.__pngCache = new Map();

      // 缓存 key：长度 + 头尾采样。用完整 base64 当 key 太占内存，
      // 用长度会撞（两帧可能同长），所以再加头尾字节。
      const head = dataB64.slice(0, 64);
      const tail = dataB64.slice(-64);
      const key = `${dataB64.length}:${head}:${tail}`;

      let decoded = w.__pngCache.get(key);
      if (!decoded) {
        const res = await fetch("data:image/png;base64," + dataB64);
        const blob = await res.blob();
        const bmp = await createImageBitmap(blob);
        const cv = new OffscreenCanvas(bmp.width, bmp.height);
        const ctx = cv.getContext("2d");
        if (!ctx) return null;
        ctx.drawImage(bmp, 0, 0);
        const full = ctx.getImageData(0, 0, bmp.width, bmp.height);
        decoded = { w: bmp.width, h: bmp.height, data: full.data, dpr: devicePixelRatio };
        w.__pngCache.set(key, decoded);
      }

      // CSS 像素 → 设备像素。
      const dpr = decoded.dpr || 1;
      const px = Math.round(r.x * dpr);
      const py = Math.round(r.y * dpr);
      const pw = Math.round(r.w * dpr);
      const ph = Math.round(r.h * dpr);
      if (px < 0 || py < 0 || px + pw > decoded.w || py + ph > decoded.h) return null;

      const out = new Uint8ClampedArray(pw * ph * 4);
      for (let row = 0; row < ph; row++) {
        const src = ((py + row) * decoded.w + px) * 4;
        out.set(decoded.data.subarray(src, src + pw * 4), row * pw * 4);
      }
      return Array.from(out);
    },
    [b64, rect] as const,
  );
}

/** 把 RGBA 字节数组转成「每像素一个 [r,g,b]」的数组。 */
export function toRgbPixels(data: Uint8ClampedArray): [number, number, number][] {
  const out: [number, number, number][] = [];
  for (let i = 0; i < data.length; i += 4) {
    out.push([data[i], data[i + 1], data[i + 2]]);
  }
  return out;
}
