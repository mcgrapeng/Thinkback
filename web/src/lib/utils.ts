import { clsx, type ClassValue } from "clsx";
import { extendTailwindMerge } from "tailwind-merge";

/**
 * 告诉 twMerge：`text-display-*` 是**字号**工具类，不是颜色。
 *
 * 根因：twMerge 按 `text-` 前缀把 `text-display-md` 归到「文字颜色」组，于是同一
 * 元素上只要有 `text-foreground-intense` / `text-error` 这类颜色类，字号类就被
 * 当成冲突项**删掉**。实测 4 处展示数字全部受害：
 *   - 总览 4 张 pulse KPI：class 只剩 `tabular-nums leading-none text-foreground-intense`，
 *     实际渲染 15px 而不是 48px —— 「48px 副 KPI」的设计静默失效；
 *   - 任务监控 4 张 KPI、同理。
 * （hero 的 text-display-xl 没受害，只因为它用裸 className 而不是 cn()。）
 *
 * `display-md-grid` 是 md 的多列变体（总览 System Pulse / 任务页 KPI 的 2 列网格），
 * 同样必须登记进 font-size 组 —— 否则它与 text-error / text-foreground-intense
 * 出现在同一个 cn() 里时会被当颜色类删掉，复现上面那个静默失效。
 */
const twMerge = extendTailwindMerge({
  extend: {
    classGroups: {
      // `body` 是 index.css @theme 里的 --text-body（15px 正文），同属字号组：
      // 不登记的话 `cn("text-body text-foreground-muted")` 会把 text-body 当颜色删掉。
      "font-size": [
        { text: ["display-xl", "display-lg", "display-md", "display-md-grid", "body"] },
      ],
    },
  },
});

/** shadcn 标准 cn：类合并 + tailwind 冲突消解。 */
export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

/** 时间戳统一展示（zh-CN）。无效值返回占位符，不抛错。 */
export function formatTime(value: string | number | Date | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  const date = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return new Intl.DateTimeFormat("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  }).format(date);
}
