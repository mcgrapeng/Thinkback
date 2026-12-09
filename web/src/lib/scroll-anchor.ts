/** 滚动锚定判定：何时滚、怎么滚。
 *
 * 抽成纯函数是为了可单测 —— 三个缺陷都是「行为难描述、难复现」的类型：
 *
 * 1. 旧实现滚到 `resultsRef` 的 `block: "start"`，而全仓库没有 `scroll-margin`
 *    （grep 0 命中），结果列表顶部贴着视口最上沿，筛选区被推出视口
 *    （实测分页后 scrollY 900 → 425，resultsRef.top === 0）。
 *    现在给容器加 `scroll-mt-6`，落点留出呼吸感。
 *
 * 2. `behavior: "smooth"` 不受 CSS 的 `prefers-reduced-motion` 约束 ——
 *    那条 media query 只覆盖 `scroll-behavior` 属性，覆盖不到 JS 传的对象字面量。
 *    前庭障碍用户会拿到一次不受控的长距离平滑滚动。
 *
 * 3. 筛选框打字也会触发滚动（因为 `applied` 变了）：用户在输入框里打字，
 *    页面自己滚走是干扰。只有「点分页」和「切状态 chip」才是「我要看新结果」。
 */

/** 滚动行为：尊重 prefers-reduced-motion。 */
export function scrollBehaviorFor(prefersReducedMotion: boolean): ScrollBehavior {
  return prefersReducedMotion ? "auto" : "smooth";
}

/** 当前环境是否要求减少动效（读 matchMedia；无该 API 时保守返回 false）。 */
export function prefersReducedMotion(): boolean {
  if (typeof window === "undefined") return false;
  return window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
}

/** 触发滚动的两个用户意图：翻页、切状态。 */
export type ScrollTrigger = "page" | "status";

/** 一次列表状态快照：只含判定滚动所需的字段。 */
export type ListState = {
  userId: string;
  scope: string;
  status: string;
  page: number;
};

/**
 * 判定「这次状态变化要不要滚到结果顶部」。
 *
 * @param prev 上一次的状态；null 表示首次渲染（不滚，否则进页面就被拽走）。
 * @param next 当前状态。
 * @returns 要滚就返回触发原因，否则 null。
 */
export function scrollTriggerFor(
  prev: ListState | null,
  next: ListState,
): ScrollTrigger | null {
  if (prev === null) return null;
  // 分页变化：用户明确要看新一页
  if (prev.page !== next.page) return "page";
  // 状态 chip 变化：同样是「换一批结果」
  if (prev.status !== next.status) return "status";
  // 只有筛选框文本变化（打字中）：列表原地换内容，不滚。
  // 旧实现把 user_id / scope 也算进 filterKey，打字就会把页面拽走。
  return null;
}
