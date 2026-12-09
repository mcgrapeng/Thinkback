/** 站内链接：View Transition 只在「换页面」时开。
 *
 * 背景：`defaultViewTransition: true` 会让**任何**导航都触发整页 root 快照
 * cross-fade，包括同页改 search（实测在筛选框打一个字就跑了 18 帧 VT 动画，
 * 侧栏 / 顶栏 / 主区一起淡入淡出）。
 *
 * 现在 router 默认关掉过渡，由本组件按 pathname 判定：换了页面才开。
 * 同页链接（未来有人写 `<AppLink to="/memories" search={{page:2}}>`）自动不开。
 */
import { Link, useRouterState, type LinkComponentProps } from "@tanstack/react-router";
import { isPathChange } from "@/lib/navigation";

export function AppLink(props: LinkComponentProps) {
  const pathname = useRouterState({ select: (s) => s.location.pathname });
  // 只在「目标路径与当前路径不同」时开过渡；同页改 search 交给 React Query 的
  // placeholderData + 列表原地更新，不做整页快照。
  const viewTransition = isPathChange(pathname, typeof props.to === "string" ? props.to : undefined);
  return <Link viewTransition={viewTransition} {...props} />;
}
