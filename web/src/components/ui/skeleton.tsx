import { cn } from "@/lib/utils";

/** 骨架占位(加载态);配合 aria-busy 由使用方声明。
 *
 * Skeleton: 单行占位(任意宽高,rounded)。
 * SkeletonLines: 多行占位,自动按 100% / 85% / 70% / 55% 错位,模拟真实文本行。 */
function Skeleton({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      className={cn("animate-shimmer rounded-md bg-background-strong/60", className)}
      {...props}
    />
  );
}

const LINE_WIDTHS = ["w-full", "w-[85%]", "w-[70%]", "w-[55%]", "w-[40%]", "w-[92%]", "w-[65%]"];

/**
 * 间距的显式映射。
 *
 * 旧实现用模板字符串动态拼类名 —— Tailwind 扫源码时看不到拼接结果，只能靠别的
 * 地方恰好用到才生成对应规则，实测超出 1..4 的取值会静默解析成 `normal`（没有
 * 任何报错，间距直接消失）。写成映射表让类名是字面量，Tailwind 扫得到。
 *
 * 注意：注释里不要写具体类名字面量 —— Tailwind 会扫源码文本，注释里的类名也会
 * 被生成成无用规则。
 */
const GAP_CLASSES = {
  1: "gap-1",
  2: "gap-2",
  3: "gap-3",
  4: "gap-4",
} as const;

function SkeletonLines({
  count = 3,
  gap = 2,
  lastShort = true,
  className,
}: {
  count?: number;
  gap?: 1 | 2 | 3 | 4;
  lastShort?: boolean;
  className?: string;
}) {
  return (
    <div
      aria-hidden="true"
      className={cn("flex flex-col", GAP_CLASSES[gap], className)}
    >
      {Array.from({ length: count }).map((_, i) => {
        const w = LINE_WIDTHS[i % LINE_WIDTHS.length]!;
        return (
          <Skeleton
            key={i}
            className={cn("h-3", w, lastShort && i === count - 1 && "w-1/2")}
          />
        );
      })}
    </div>
  );
}

export { Skeleton, SkeletonLines };
