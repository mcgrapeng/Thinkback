import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

/** appica 徽章规范：soft 同色相底 + emphasis 文字色，无边框。 */

const badgeVariants = cva(
  "inline-flex items-center gap-1 rounded-md font-medium w-fit whitespace-nowrap",
  {
    variants: {
      variant: {
        default: "bg-primary text-primary-foreground",
        secondary: "bg-secondary text-secondary-foreground",
        outline: "border border-border text-foreground",
        success: "bg-success-soft text-success",
        error: "bg-error-soft text-error",
        info: "bg-info-soft text-info",
        warning: "bg-warning-soft text-warning",
        neutral: "bg-neutral-soft text-neutral",
        violet: "bg-violet-soft text-violet",
      },
      size: {
        // sm 与 default 同字号（12px），只差内边距：sm 是列表行里的紧凑徽章，
        // 旧值 0.6875rem（11px）低于 14px 下限，而 StatusBadge 默认就是 sm，
        // 全站 9 处状态徽章都受影响。行容器是 flex-wrap，不会因提档撑破。
        default: "px-2.5 py-1 text-xs",
        sm: "px-2 py-0.5 text-xs",
      },
    },
    defaultVariants: {
      variant: "default",
      size: "default",
    },
  },
);

function Badge({
  className,
  variant,
  size,
  ...props
}: React.ComponentProps<"span"> & VariantProps<typeof badgeVariants>) {
  return <span data-slot="badge" className={cn(badgeVariants({ variant, size }), className)} {...props} />;
}

export { Badge, badgeVariants };
