/** 总览页的小组件与纯函数。
 *
 * 从 pages/overview.tsx 抽出（原文件 808 行，超出项目 500 行约定）。
 * 行为零改变。
 */

import type * as React from "react";
import { useTranslation } from "react-i18next";
import { cn } from "@/lib/utils";

/** 秒数 → 人类可读的运行时长。 */
export function formatUptime(seconds: number): string {
  if (seconds < 60) return `${Math.round(seconds)}s`;
  if (seconds < 3600) return `${Math.round(seconds / 60)}m`;
  if (seconds < 86400) return `${(seconds / 3600).toFixed(1)}h`;
  return `${(seconds / 86400).toFixed(1)}d`;
}

/** 中间截断长 ID（保留头尾，便于识别）。 */
export function truncateMiddle(value: string, head: number, tail: number): string {
  if (value.length <= head + tail + 3) return value;
  return `${value.slice(0, head)}…${value.slice(-tail)}`;
}

export function Row({ label, children }: { label: string; children: React.ReactNode }) {
  // label 是中文原文（i18n key），翻译在组件内做：调用点保持原样。
  const { t } = useTranslation();
  return (
    <div className="flex items-center gap-3 overflow-hidden">
      {/* 键与值同字号（15px）：旧实现 dt 是 text-xs(12px) 而 dd 是 14px —— 键值表里
          键比值还弱，25 处配置项标签（应用版本 / Alembic / 写模式 / worker…）读起来
          像注脚。 */}
      <dt className="min-w-[6ch] shrink-0 text-body text-foreground-muted">{t(label)}</dt>
      <dd className="min-w-0 flex-1 overflow-hidden text-foreground-emphasis">{children}</dd>
    </div>
  );
}

export function Mini({
  label,
  value,
  suffix,
  mono = false,
  warn = false,
  error = false,
}: {
  label: string;
  value: string;
  suffix?: string;
  mono?: boolean;
  warn?: boolean;
  error?: boolean;
}) {
  const { t } = useTranslation();
  return (
    <div>
      <dt className="text-xs text-foreground-muted">{t(label)}</dt>
      <dd
        className={cn(
          "mt-0.5 text-base font-medium tabular-nums",
          mono && "font-mono",
          warn && "text-warning",
          error && "text-error",
        )}
      >
        {value}
        {suffix ? (
          <span className="ml-1.5 text-xs font-normal text-foreground-muted">{suffix}</span>
        ) : null}
      </dd>
    </div>
  );
}
