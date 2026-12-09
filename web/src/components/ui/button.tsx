import * as React from "react";
import { Slot } from "@radix-ui/react-slot";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

const buttonVariants = cva(
  // 过渡属性必须逐个列名：旧实现写的 `colors` 不是合法 transition-property 值
  // （getComputedStyle 原样返回、浏览器直接忽略），而 Tailwind v4 的上浮走
  // `translate`、按压走 `scale` —— 实测 hover 40ms 时 translate 已变而动画列表里
  // 只有 box-shadow：悬停上浮与按压反馈都是瞬切。
  //
  // 注意：注释里不要写旧类名的字面量 —— Tailwind 会扫源码文本，注释里的类名也会
  // 被生成成无用规则（构建产物里出现过一条指向不存在元素的 transition 规则）。
  "inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-xl text-sm font-medium transition-[translate,scale,transform,color,background-color,border-color,box-shadow,opacity] duration-150 ease-out active:scale-[0.98] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)] disabled:pointer-events-none disabled:opacity-50 [&_svg]:pointer-events-none [&_svg]:size-4 [&_svg]:shrink-0",
  {
    variants: {
      variant: {
        default:
          "bg-primary text-primary-foreground shadow-sm hover:-translate-y-px hover:shadow-md",
        destructive:
          "bg-destructive text-destructive-foreground shadow-sm hover:-translate-y-px hover:shadow-md",
        outline:
          "border border-border-strong bg-background hover:bg-background-muted hover:text-foreground-intense hover:-translate-y-px",
        secondary: "bg-secondary text-secondary-foreground hover:bg-secondary/80",
        ghost: "text-foreground hover:bg-background-muted hover:text-foreground-intense",
        link: "text-primary underline-offset-4 hover:underline",
      },
      size: {
        // 默认尺寸也带触屏下限：旧实现 h-10 = 40px，实测「检索」按钮在 390px 触屏上
        // 只有 40px。鼠标设备视觉不变。
        default: "h-10 min-h-11 pointer-coarse:min-h-11 px-5",
        // 触达尺寸用 pointer: coarse 判定，而不是 Tailwind 的 sm: 断点：
        // 旧实现是 `sm:min-h-11`，在 820px 平板（触屏）上 sm: 已生效，于是又回落成
        // min-h-8 = 32px（实测分页按钮 32px、chip 34px、侧栏链接 40px）。
        // 鼠标设备保持 h-8 的紧凑视觉，触屏一律 44px。
        sm: "h-8 px-3 text-xs min-h-11 pointer-coarse:min-h-11",
        lg: "h-12 px-7 text-base",
        icon: "size-11",
      },
    },
    defaultVariants: {
      variant: "default",
      size: "default",
    },
  },
);

function Button({
  className,
  variant,
  size,
  asChild = false,
  ...props
}: React.ComponentProps<"button"> &
  VariantProps<typeof buttonVariants> & { asChild?: boolean }) {
  const Comp = asChild ? Slot : "button";
  return (
    <Comp
      data-slot="button"
      className={cn(buttonVariants({ variant, size, className }))}
      {...props}
    />
  );
}

export { Button, buttonVariants };
