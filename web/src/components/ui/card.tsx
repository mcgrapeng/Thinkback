import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

const cardVariants = cva("rounded-2xl border bg-card text-card-foreground", {
  variants: {
    variant: {
      default: "border-border shadow-xs",
      // 旧实现的 elevated 带 `transition-shadow hover:shadow-lg`，但卡片本身不可点 ——
      // 悬停暗示「可点」却没有任何动作（8 处在用）。静态卡片不该对指针有反应，
      // 阴影层级已经承担了「浮起」的表达。
      elevated: "rounded-3xl border-border shadow-md",
    },
  },
  defaultVariants: {
    variant: "default",
  },
});

function Card({
  className,
  variant,
  ...props
}: React.ComponentProps<"div"> & VariantProps<typeof cardVariants>) {
  return (
    <div
      data-slot="card"
      data-variant={variant ?? "default"}
      className={cn(cardVariants({ variant }), className)}
      {...props}
    />
  );
}

function CardHeader({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="card-header"
      className={cn("flex flex-col gap-1.5 p-6", className)}
      {...props}
    />
  );
}

function CardTitle({ className, ...props }: React.ComponentProps<"h2">) {
  // 旧实现是 <div>：卡片标题在读屏的标题列表里根本不存在（实测全部 DIV）。
  // 用 h2：卡片标题都直接跟在页面 h1 之后（govern / overview 里没有中间层 h2），
  // 用 h3 会被 axe 判 heading-order 跳级。
  return (
    <h2
      data-slot="card-title"
      // 卡片标题统一 16px（text-base）：旧实现默认 18px 而 8/11 处调用点手写
      // text-base 覆盖、1 处写 text-sm、接入协议另有 6 处裸 h2 写 text-lg ——
      // 同一层级实测并存 14/16/18 三档。默认定在 16，调用点不再逐处覆盖。
      className={cn("text-base font-semibold leading-snug", className)}
      {...props}
    />
  );
}

function CardDescription({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="card-description"
      className={cn("text-sm text-foreground-muted leading-relaxed", className)}
      {...props}
    />
  );
}

function CardContent({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div data-slot="card-content" className={cn("p-6 pt-0", className)} {...props} />
  );
}

function CardFooter({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="card-footer"
      className={cn("flex items-center p-6 pt-0", className)}
      {...props}
    />
  );
}

export {
  Card,
  CardHeader,
  CardTitle,
  CardDescription,
  CardContent,
  CardFooter,
  cardVariants,
};
