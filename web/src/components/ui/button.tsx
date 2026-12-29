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
  //
  // 焦点环：ring-inset（box-shadow 实现）而不是 outline。
  // outline 有两个问题，叠在按钮组里很明显：
  //   1. offset-2 时环向外扩 4px —— 侧栏尾部三个控件之间只有 gap-1（4px），
  //      环的上下边正好铺满间隙，三个按钮被割成「被框住的孤岛 + 上下两截」，
  //      中间那个像套了个浮层框，而不是「这个按钮有焦点」；
  //   2. outline 的圆角不跟随元素的 border-radius，rounded-xl 的按钮配 outline
  //      会看到角上轻微外凸。
  // ring-inset 画在按钮内侧、圆角跟随自身，且不侵入相邻控件的间隙。
  // 代价是它占 box-shadow 位 —— 但 box-shadow 支持逗号分隔的多层，
  // 变体里的 shadow-sm / hover:shadow-md 会与它并存（Tailwind 的 ring 与 shadow
  // 在同一层里合并，不会互相覆盖）。
  //
  // focus-visible:outline-none 必须带：index.css 的全局 :focus-visible 给了
  // outline:2px/offset:2px，不关掉的话两套焦点环会同时画（ring 在内、outline
  // 在外），看着像双层描边。
  //
  // 焦点环颜色用 currentColor（= 该变体自己的前景色），不用 --ring：
  // 旧实现用 --ring，而亮色 --ring 与 --primary 同值（都是 #101828）⇒ 主按钮
  // 上的焦点环对比度 **1.00:1** —— 完全不可见；暗色 --ring #7da2ea 对 destructive
  // #ff8a80 只有 1.12:1，「确认执行」这个最危险的按钮同样看不见焦点。
  // （WCAG 2.4.7 Focus Visible）
  //
  // 改用 currentColor 后，每个变体的焦点环都压在**自己的**底色上：
  // 亮色 default 17.75:1 / destructive 4.83:1；暗色 default 19.08:1 /
  // destructive 8.72:1；outline 与 ghost 走前景色对卡面，≥9.6:1。
  // 全部 ≥3:1，且不需要为每个变体单独维护一个焦点环色。
  "inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-xl text-sm font-medium transition-[translate,scale,transform,color,background-color,border-color,box-shadow,opacity] duration-[var(--duration-fast)] ease-[var(--ease-out)] active:scale-[0.98] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-current disabled:pointer-events-none disabled:opacity-50 [&_svg]:pointer-events-none [&_svg]:size-4 [&_svg]:shrink-0",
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
        // 默认尺寸也带触达下限：旧实现 h-10 = 40px，实测「检索」按钮在 390px 触屏上
        // 只有 40px。
        default: "h-10 min-h-11 px-5",
        // 触达尺寸无条件声明 min-h-11（44px），不靠断点也不靠指针类型：
        // 旧实现是 `sm:min-h-11`，在 820px 平板（触屏）上 sm: 已生效，于是又回落成
        // min-h-8 = 32px（实测分页按钮 32px、chip 34px、侧栏链接 40px）。
        //
        // 注意：`min-height` 压过 `height` —— h-8 写的是 height: 2rem，而 min-h-11
        // 写的是 min-height: 2.75rem，所以**所有设备**（含桌面鼠标）实际都是 44px。
        // 旧注释声称「鼠标设备保持 h-8 的紧凑视觉」与实现不符（实测 tasks 页 14 个
        // 按钮全 44px）。h-8 只在内容超过 44px 时才起作用。
        sm: "h-8 px-3 text-xs min-h-11",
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
