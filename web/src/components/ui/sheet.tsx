import * as React from "react";
import * as SheetPrimitive from "@radix-ui/react-dialog";
import { X } from "lucide-react";
import { cn } from "@/lib/utils";
import i18n from "@/lib/i18n";

const Sheet = SheetPrimitive.Root;
const SheetTrigger = SheetPrimitive.Trigger;
const SheetClose = SheetPrimitive.Close;
const SheetPortal = SheetPrimitive.Portal;

const SheetOverlay = React.forwardRef<
  React.ComponentRef<typeof SheetPrimitive.Overlay>,
  React.ComponentPropsWithoutRef<typeof SheetPrimitive.Overlay>
>(({ className, ...props }, ref) => (
  <SheetPrimitive.Overlay
    className={cn(
      // 旧实现用 `data-[state=open]:animate-in` 等类名，但项目没装
      // tailwindcss-animate / tw-animate-css，Tailwind v4 也不内置它们 —— 构建产物
      // 里 0 命中，遮罩与面板的入场 / 出场动画实际不存在（瞬切）。
      // 改用 index.css 里自己定义的 keyframes（.sheet-overlay / .sheet-panel）。
      "sheet-overlay fixed inset-0 z-50 bg-black/60",
      className,
    )}
    {...props}
    ref={ref}
  />
));
SheetOverlay.displayName = SheetPrimitive.Overlay.displayName;

const SheetContent = React.forwardRef<
  React.ComponentRef<typeof SheetPrimitive.Content>,
  React.ComponentPropsWithoutRef<typeof SheetPrimitive.Content> & { side?: "top" | "bottom" | "left" | "right" }
>(({ side = "right", className, children, ...props }, ref) => (
  <SheetPortal>
    {/* 旧实现定义了 SheetOverlay 但从未渲染：实测打开详情抽屉 / 移动导航时
        scrims=[]，面板直接浮在内容上，没有遮罩。 */}
    <SheetOverlay />
    {/* aria-modal：Radix 1.1.23 的 Content 只设 role="dialog" / aria-labelledby /
        data-state，不设 aria-modal（实测 alertdialog / sheet / dialog 三处都为 null）。
        不设它时读屏不知道「模态」语义，加上背景 #root 未被 hideOthers 遮蔽
        （实测 rootAriaHidden=null），读屏会读穿到抽屉后面的内容。
        手写的 onboarding-dialog.tsx 显式写了 aria-modal="true"，这里补齐使全站弹层一致。 */}
    <SheetPrimitive.Content
      ref={ref}
      aria-modal="true"
      data-side={side}
      className={cn(
        "sheet-panel fixed z-50 flex flex-col gap-4 bg-background shadow-lg",
        // F15：动画不再用 Tailwind 变体挂自定义类名。
        // 旧写法 `data-[state=open]:sheet-panel-from-right` —— Tailwind v4 只为
        // 它自己认识的工具类生成变体规则，`sheet-panel-from-right` 是 index.css
        // 手写的类，框架不认，整条变体规则**根本没生成**：构建产物里有
        // `.sheet-panel-from-right{...}`，却没有带 data-state 前缀的版本。
        // 实测面板 animation-name=none（入场出场都是瞬切），而遮罩（走手写
        // `.sheet-overlay[data-state="open"]`）正常有动画。
        // 现在方向交给 data-side 属性，由 index.css 的
        // `.sheet-panel[data-state=...][data-side=...]` 选择器接管。
        side === "right" &&
          "inset-y-0 right-0 h-full w-full rounded-l-3xl border-l border-border bg-background p-8 sm:max-w-[480px]",
        side === "left" &&
          "inset-y-0 left-0 h-full w-full rounded-r-3xl border-r border-border bg-background p-8 sm:max-w-[480px]",
        side === "top" &&
          "inset-x-0 top-0 rounded-b-3xl border-b border-border bg-background p-8",
        side === "bottom" &&
          "inset-x-0 bottom-0 rounded-t-3xl border-t border-border bg-background p-8",
        className,
      )}
      {...props}
    >
      {children}
      {/* 关闭按钮：图标只有 16×16px，用 p-3 -m-2 扩出 44px 热区而不撑开布局 */}
      <SheetPrimitive.Close className="touch-target absolute right-4 top-4 flex size-11 items-center justify-center rounded-sm opacity-70 transition-opacity hover:opacity-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)] disabled:pointer-events-none">
        <X aria-hidden="true" className="size-4" />
        <span className="sr-only">{i18n.t("关闭")}</span>
      </SheetPrimitive.Close>
    </SheetPrimitive.Content>
  </SheetPortal>
));
SheetContent.displayName = SheetPrimitive.Content.displayName;

function SheetHeader({ className, ...props }: React.ComponentProps<"div">) {
  return <div className={cn("flex flex-col space-y-1.5 p-4", className)} {...props} />;
}

function SheetTitle({ className, ...props }: React.ComponentProps<"h2">) {
  return (
    <SheetPrimitive.Title
      className={cn("text-base font-semibold text-foreground", className)}
      {...props}
    />
  );
}

function SheetDescription({ className, ...props }: React.ComponentProps<"p">) {
  return (
    <SheetPrimitive.Description
      className={cn("text-xs text-foreground-muted", className)}
      {...props}
    />
  );
}

export {
  Sheet,
  SheetPortal,
  SheetOverlay,
  SheetTrigger,
  SheetClose,
  SheetContent,
  SheetHeader,
  SheetTitle,
  SheetDescription,
};
