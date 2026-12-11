/** 数据新鲜度指示器:从某 timestamp 算 elapsed seconds,每 1s 重渲染。
 * 用于"数据 X 秒前更新"实时滚动显示。
 *
 * F11：时间词改中文。界面 lang="zh-CN"，旧实现却是 just now / 5s ago / 3m ago ——
 * 实测页面上 30 处纯英文片段，数据旁白是其中一类。标签（字段名）仍走 label-latin，
 * 那是既定设计；旁白是给人读的话，与界面语言一致。
 */

import { useEffect, useState } from "react";
import { cn } from "@/lib/utils";

/** 秒数 → 中文相对时间。 */
function formatElapsed(seconds: number): string {
  if (seconds < 5) return "刚刚";
  if (seconds < 60) return `${seconds} 秒前`;
  const m = Math.floor(seconds / 60);
  if (m < 60) return `${m} 分钟前`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h} 小时前`;
  return `${Math.floor(h / 24)} 天前`;
}

export function StaleIndicator({
  updatedAt,
  className,
  prefix = "更新于",
}: {
  updatedAt: number | null | undefined;
  className?: string;
  prefix?: string;
}) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(id);
  }, []);
  if (!updatedAt) return null;
  const elapsed = Math.max(0, Math.floor((now - updatedAt) / 1000));
  const isStale = elapsed > 30;
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 tabular-nums text-xs",
        isStale ? "text-warning" : "text-foreground-muted",
        className,
      )}
      title={new Date(updatedAt).toLocaleString("zh-CN", { hour12: false })}
    >
      <span
        aria-hidden="true"
        className={cn(
          "inline-block size-1.5 rounded-full",
          isStale ? "bg-warning" : "bg-success",
        )}
      />
      {prefix} {formatElapsed(elapsed)}
    </span>
  );
}
