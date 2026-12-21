/** 指针跟随的卡片高光（Aceternity「spotlight card」同款做法，纯 CSS 变量）。
 *
 * 指针在卡面上移动时，沿卡片内缘画一圈很淡的品牌色光晕 + 卡面一层极淡的径向高光。
 * 只写 CSS 自定义属性（--spot-x / --spot-y / --spot-on），不触发布局，不进 React state。
 * 仅真悬停设备生效（(hover: hover) + (pointer: fine) —— 触屏没有指针跟随）。
 * 装饰层 aria-hidden，不改变任何文字对比度（最高 8% 透明度）。
 */

import { useRef, type ReactNode } from "react";
import { cn } from "@/lib/utils";

export function SpotlightCard({
  children,
  className,
}: {
  children: ReactNode;
  className?: string;
}) {
  const ref = useRef<HTMLDivElement>(null);

  const move = (event: React.PointerEvent<HTMLDivElement>) => {
    if (event.pointerType !== "mouse") return;
    const node = ref.current;
    if (!node) return;
    const rect = node.getBoundingClientRect();
    node.style.setProperty("--spot-x", `${event.clientX - rect.left}px`);
    node.style.setProperty("--spot-y", `${event.clientY - rect.top}px`);
  };

  return (
    <div
      ref={ref}
      data-spotlight=""
      onPointerMove={move}
      onPointerEnter={move}
      className={cn("spotlight-card relative", className)}
    >
      {children}
    </div>
  );
}
