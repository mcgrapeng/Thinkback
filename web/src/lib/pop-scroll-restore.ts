/** POP（后退/前进）滚动位置恢复。
 *
 * 为什么需要自己实现：`@tanstack/react-router` 1.170.39 的 `scrollRestoration`
 * 只在 PUSH / REPLACE 路径恢复；POP 路径下 `_scroll.hash` 被置 false，`onRendered`
 * 的恢复分支不执行 —— 实测 `page.go_back()` 后 `window.scrollTo` **零调用**，
 * 最终 scrollY 恒为 0（router.js:487 + scroll-restoration.js:150-175 已核对）。
 *
 * router 的缓存仍然有用：它在 `pagehide` 时把 `{key: {window: {scrollX, scrollY}}}`
 * 写进 sessionStorage（实测 `{"/memories":{window:{scrollY:1200}}}`），我们读它即可。
 *
 * 纯函数与副作用分离：读缓存 / 判定恢复是纯函数（可单测），挂监听在 main.tsx。
 */

/** router 写入的缓存形状：key → { window?: {scrollX, scrollY} }。 */
export type ScrollCache = Record<string, { window?: { scrollX: number; scrollY: number } }>;

/** sessionStorage 里缓存 key 的识别特征（带版本后缀，不能硬编码整串）。 */
const CACHE_KEY_MARKER = "scroll-restoration";

/** 目标 scrollY 超过可滚动高度时，等内容加载后再试的最大次数。 */
export const MAX_RESTORE_ATTEMPTS = 3;

/**
 * 从 storage 读滚动缓存。
 *
 * 永不抛错：storage 可能不可用（隐私模式 / 配额满），JSON 可能损坏。
 * 读不到就返回空对象 —— 恢复失败不该让页面崩。
 */
export function readScrollCache(storage: Storage | null): ScrollCache {
  if (!storage) return {};
  try {
    for (let i = 0; i < storage.length; i++) {
      const key = storage.key(i);
      if (!key || !key.includes(CACHE_KEY_MARKER)) continue;
      const raw = storage.getItem(key);
      if (!raw) continue;
      const parsed: unknown = JSON.parse(raw);
      if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
        return parsed as ScrollCache;
      }
    }
  } catch {
    // storage 抛错（配额 / 安全策略）或 JSON 损坏：静默降级
  }
  return {};
}

/**
 * 把当前滚动位置写进缓存。
 *
 * 为什么不用 router 自己的快照：它在 `onBeforeLoad` / `pagehide` 写，但
 * `trackedScrollTargets` 只在**真实 scroll 事件**时填充（scroll-restoration.js:99），
 * 单页应用内导航又不触发 `pagehide`。实测 popstate 时缓存是 `{"\/memories":{}}` —— 空的。
 * 程序化滚动（scrollTo / scrollIntoView / 恢复本身）都不派发事件，所以自己写一份。
 *
 * 永不抛错：写失败只是丢一次恢复机会。
 */
export function writeScrollCache(
  storage: Storage | null,
  key: string,
  position: { scrollX: number; scrollY: number },
): void {
  if (!storage) return;
  try {
    const cache = readScrollCache(storage);
    cache[key] = { window: { scrollX: position.scrollX, scrollY: position.scrollY } };
    let storageKey: string | null = null;
    for (let i = 0; i < storage.length; i++) {
      const candidate = storage.key(i);
      if (candidate && candidate.includes(CACHE_KEY_MARKER)) {
        storageKey = candidate;
        break;
      }
    }
    // router 还没写过缓存时自己起一个同名 key，后续两者共用同一份
    storage.setItem(storageKey ?? `tsr-${CACHE_KEY_MARKER}-v1_3`, JSON.stringify(cache));
  } catch {
    // 配额满 / 隐私模式：静默降级
  }
}

/** 取出某个 key 的目标滚动位置；缺失或形状不对返回 null。 */
export function targetScrollFor(
  cache: ScrollCache,
  key: string,
): { scrollX: number; scrollY: number } | null {
  const entry = cache[key];
  const win = entry?.window;
  if (!win) return null;
  if (!Number.isFinite(win.scrollX) || !Number.isFinite(win.scrollY)) return null;
  return { scrollX: win.scrollX, scrollY: win.scrollY };
}

/**
 * 尝试恢复到目标位置。
 *
 * @param target 目标位置；null 表示无缓存可恢复。
 * @param scrollTo 实际执行滚动的函数（注入以便单测）。
 * @param maxScrollY 当前文档可滚动的最大 Y。目标超过它说明内容还没加载完，
 *   此时滚不动 —— 返回 false 让调用方稍后重试。
 * @returns true = 已恢复（或无需恢复）；false = 内容高度不够，需要重试。
 */
export function tryRestore(
  target: { scrollX: number; scrollY: number } | null,
  scrollTo: (opts: { top: number; left: number; behavior: ScrollBehavior }) => void,
  maxScrollY: number,
): boolean {
  // 无缓存：视为完成，不重试
  if (target === null) return true;
  // 内容还不够高：滚不到目标位置，等下一帧重试
  if (target.scrollY > maxScrollY) return false;
  scrollTo({ top: target.scrollY, left: target.scrollX, behavior: "instant" });
  return true;
}
