/** JS 动效参数：以 CSS 令牌为唯一真源（--duration-* / --ease-out）。
 *
 * Motion / TextAnimate 的 duration 要秒数，Transition.pause 读不了 CSS 变量，
 * 只能运行时从 computed style 取。取不到（jsdom / SSR）时回落成 token 的当前值 ——
 * 与 index.css 的 :root 声明同源，改 token 时这里不用跟着改（浏览器里以读到的为准）。
 */

export type Bezier = [number, number, number, number];
export type MotionTokens = {
  fast: number;
  base: number;
  slow: number;
  editorial: number;
  easeOut: Bezier;
};

const FALLBACK: MotionTokens = {
  fast: 0.15,
  base: 0.2,
  slow: 0.28,
  editorial: 0.64,
  easeOut: [0.16, 1, 0.3, 1],
};

function readSeconds(raw: string, fallback: number): number {
  const value = raw.trim();
  if (!value) return fallback;
  const parsed = Number.parseFloat(value);
  if (!Number.isFinite(parsed)) return fallback;
  return value.endsWith("ms") ? parsed / 1000 : parsed;
}

function readBezier(raw: string, fallback: Bezier): Bezier {
  const match = raw.trim().match(/cubic-bezier\(([^)]+)\)/);
  if (!match) return fallback;
  const parts = match[1]!.split(",").map((part) => Number.parseFloat(part.trim()));
  if (parts.length !== 4 || parts.some((part) => !Number.isFinite(part))) return fallback;
  return parts as Bezier;
}

let cached: MotionTokens | null = null;

/** 读取一次并缓存（令牌在页面生命周期内不变，主题切换只换颜色不换时长）。 */
export function motionTokens(): MotionTokens {
  if (cached) return cached;
  if (typeof window === "undefined" || typeof document === "undefined") return FALLBACK;
  const styles = getComputedStyle(document.documentElement);
  const resolved: MotionTokens = {
    fast: readSeconds(styles.getPropertyValue("--duration-fast"), FALLBACK.fast),
    base: readSeconds(styles.getPropertyValue("--duration-base"), FALLBACK.base),
    slow: readSeconds(styles.getPropertyValue("--duration-slow"), FALLBACK.slow),
    editorial: readSeconds(styles.getPropertyValue("--duration-editorial"), FALLBACK.editorial),
    easeOut: readBezier(styles.getPropertyValue("--ease-out"), FALLBACK.easeOut),
  };
  cached = resolved;
  return resolved;
}

/** 测试用：清掉缓存，让下次调用重新读 computed style。 */
export function resetMotionTokensCache(): void {
  cached = null;
}
