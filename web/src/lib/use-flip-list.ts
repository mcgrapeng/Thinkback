import { useLayoutEffect, useRef, type RefObject } from "react";

/**
 * FLIP 重排动画：列表项位置变化时平滑滑动，而不是瞬跳。
 *
 * FLIP = First, Last, Invert, Play：
 *   First  记下变化前的位置
 *   Last   布局完成后，记下变化后的位置
 *   Invert 用 transform 把元素「拉回」原位（视觉上没动）
 *   Play   下一帧撤掉 transform，让它过渡到新位置
 *
 * 为什么不用 View Transitions API：它做的是**新旧快照**之间的过渡，适合路由切换。
 * 这里是同一批 DOM 节点换位置，走快照会把整个列表拍成两张图（实测路由切换时
 * `::view-transition-old(root)` 是整页快照，侧栏自己也在淡出淡出）。FLIP 走真实
 * 节点，只动 transform，不拍快照。
 *
 * 为什么只动 transform：DESIGN.md §6 要求「只动 transform / opacity」。
 * transform 位移不触发重排，12 行列表每帧的代价可忽略。
 *
 * 尊重 prefers-reduced-motion：禁用时直接跳到新位置，不做位移动画。
 */

/** 过渡时长与缓动取自 CSS token（DESIGN.md §6 的四档时长）。 */
const TRANSITION = "transform var(--duration-base) var(--ease-out)";

/** 兜底清理延时：过渡没跑起来（标签页在后台）时也要把内联样式清掉。 */
const CLEANUP_FALLBACK_MS = 600;

/** 容器内参与重排的元素靠这个属性标记（值是稳定的业务 key）。 */
export const FLIP_ATTR = "data-flip-key";

/**
 * @param containerRef 列表容器（<ul> / <ol>）
 * @param deps 位置变化的触发条件（如展开状态）
 */
export function useFlipList(containerRef: RefObject<HTMLElement | null>, deps: unknown[]): void {
  // 变化前的位置（视口坐标）。
  const positionsRef = useRef(new Map<string, number>());

  useLayoutEffect(() => {
    const container = containerRef.current;
    if (!container) return;

    const items = [...container.querySelectorAll<HTMLElement>(`[${FLIP_ATTR}]`)];
    if (!items.length) return;

    const reduced =
      typeof window !== "undefined" &&
      window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

    const next = new Map<string, number>();
    for (const el of items) {
      const key = el.getAttribute(FLIP_ATTR);
      if (!key) continue;
      next.set(key, el.getBoundingClientRect().top);
    }

    // First / Last：上一次记的位置 vs 这一次记的位置。
    const prev = positionsRef.current;
    positionsRef.current = next;

    if (reduced) return;

    const moved: { el: HTMLElement; dy: number }[] = [];
    for (const el of items) {
      const key = el.getAttribute(FLIP_ATTR);
      if (!key) continue;
      const before = prev.get(key);
      const after = next.get(key);
      // 新出现的元素没有「之前的位置」——那属于入场动画，不归 FLIP 管
      // （项目已明确移除逐行入场：实测末行有近 0.8s 不可见）。
      if (before === undefined || after === undefined) continue;
      const dy = before - after;
      if (Math.abs(dy) < 1) continue;
      moved.push({ el, dy });
    }

    if (!moved.length) return;

    // Invert：先反向位移，视觉上停在原位。
    for (const { el, dy } of moved) {
      el.style.transform = `translateY(${dy}px)`;
    }

    // Play：下一帧撤掉 transform，让浏览器过渡到新位置。
    const raf = requestAnimationFrame(() => {
      for (const { el } of moved) {
        el.style.transition = TRANSITION;
        el.style.transform = "";
      }
      const cleanup = () => {
        for (const { el } of moved) {
          el.style.transition = "";
          el.style.removeProperty("transform");
        }
      };
      for (const { el } of moved) {
        el.addEventListener("transitionend", cleanup, { once: true });
      }
      // 兜底：过渡没跑起来（标签页在后台 / 元素被移除）时也要清理。
      window.setTimeout(cleanup, CLEANUP_FALLBACK_MS);
    });

    return () => cancelAnimationFrame(raf);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [containerRef, ...deps]);
}
