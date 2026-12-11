/** 站内链接：View Transition 只在「换页面」时开。
 *
 * 背景：`defaultViewTransition: true` 会让**任何**导航都触发整页 root 快照
 * cross-fade，包括同页改 search（实测在筛选框打一个字就跑了 18 帧 VT 动画，
 * 侧栏 / 顶栏 / 主区一起淡入淡出）。
 *
 * 现在 router 默认关掉过渡，由本组件按 pathname 判定：换了页面才开。
 * 同页链接（未来有人写 `<AppLink to="/memories" search={{page:2}}>`）自动不开。
 *
 * `transition={false}` 是给高频导航的 opt-out（侧栏）：实测点一次侧栏链接触发 1 次
 * startViewTransition，动画持续约 420ms，且是整页 root 快照 —— 侧栏自己也在淡出
 * 淡入。侧栏导航是运维台最高频操作（每天几十上百次），按动画频率原则这种操作不该
 * 有动效；即使要过渡也该只过渡主区（给侧栏 view-transition-name），而不是整页。
 */
import { Link, useRouterState, type LinkComponentProps } from "@tanstack/react-router";
import { isPathChange } from "@/lib/navigation";

export function AppLink({
  transition,
  ...props
}: LinkComponentProps & { /** 显式关掉 View Transition（高频导航用） */ transition?: boolean }) {
  const pathname = useRouterState({ select: (s) => s.location.pathname });
  // 只在「目标路径与当前路径不同」时开过渡；同页改 search 交给 React Query 的
  // placeholderData + 列表原地更新，不做整页快照。
  const viewTransition =
    transition === false ? false : isPathChange(pathname, typeof props.to === "string" ? props.to : undefined);
  return <Link viewTransition={viewTransition} {...props} />;
}
