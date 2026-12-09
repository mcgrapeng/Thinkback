/** 导航助手：View Transition 只给「换页面」，同页改 search 不给。
 *
 * 为什么需要：`defaultViewTransition: true` 时，任何 `navigate` / `<Link>` 都会触发
 * 整页 root 快照 cross-fade —— 包括 `navigate({ search, replace: true })` 这种
 * 「同页改筛选」。实测在筛选框打一个字就跑了 1 次 startViewTransition、18 帧 VT
 * 动画，侧栏 / 顶栏 / 主区一起淡入淡出。
 *
 * 判据用 pathname（与 main.tsx 的焦点移动同一口径）：pathname 变了才是换页面。
 */
import type { LinkComponentProps } from "@tanstack/react-router";

/** 导航目标里能拿到 pathname 的最小形状。 */
type PathLike = { to?: string; pathname?: string };

/**
 * 目标路径与当前位置的 pathname 是否不同。
 *
 * `to` 缺省 / 为 "/" 时按根路径算；带 search 的 `to`（如 `/tasks?tab=failed`）
 * 取 `?` 之前的部分。
 */
export function isPathChange(currentPathname: string, to: PathLike | string | undefined): boolean {
  if (to === undefined) return false;
  const raw = typeof to === "string" ? to : (to.pathname ?? to.to);
  if (raw === undefined) return false;
  const target = raw.split("?")[0]!.split("#")[0]! || "/";
  return target !== currentPathname;
}

/**
 * `<Link>` 的 viewTransition 决策：换页面才开过渡。
 *
 * 用法：`<Link {...props} viewTransition={shouldTransition(props.to)} />`
 */
export function linkViewTransition(
  currentPathname: string,
  to: PathLike | string | undefined,
): boolean {
  return isPathChange(currentPathname, to);
}

/** 从 Link props 里取 `to`，供 linkViewTransition 使用。 */
export function linkToOf(props: Pick<LinkComponentProps, "to">): string | undefined {
  return typeof props.to === "string" ? props.to : undefined;
}
