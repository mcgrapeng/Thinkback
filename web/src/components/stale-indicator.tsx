/** 数据新鲜度指示器：从某 timestamp 算 elapsed seconds，每 1s 重渲染。
 * 用于"数据 X 秒前更新"实时滚动显示。
 *
 * F11：时间词改中文。界面 lang="zh-CN"，旧实现却是 just now / 5s ago / 3m ago ——
 * 实测页面上 30 处纯英文片段，数据旁白是其中一类。标签（字段名）仍走 label-latin，
 * 那是既定设计；旁白是给人读的话，与界面语言一致。
 */

import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { cn } from "@/lib/utils";
import { currentLocale } from "@/lib/i18n";

/** 秒数 → 相对时间（中文原文即 key，切语言时跟着 t 走）。 */
function formatElapsed(seconds: number, t: (key: string, opts?: Record<string, unknown>) => string): string {
  if (seconds < 5) return t("刚刚");
  if (seconds < 60) return t("{{seconds}} 秒前", { seconds });
  const m = Math.floor(seconds / 60);
  if (m < 60) return t("{{minutes}} 分钟前", { minutes: m });
  const h = Math.floor(m / 60);
  if (h < 24) return t("{{hours}} 小时前", { hours: h });
  return t("{{days}} 天前", { days: Math.floor(h / 24) });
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
  // 旧实现每 1s 无条件 setNow → 整个组件树每秒重渲染一次，即使显示的文字
  // 根本没变（实测：overview 空闲 5s 内 18 次 characterData 变更 ≈ 3.6 次/秒，
  // 其中两个数字在同一屏里跳）。而且 overview 上有两个 StaleIndicator 实例，
  // 全站一共 4 个 1s 定时器。
  //
  // 现在：定时器算出「应该显示的文本」，**只在文本真的变了时才 setState**。
  // React 对相同值（Object.is）的 setState 会直接 bail out，不重渲染。
  // 效果：「刚刚 → N 秒前」阶段每秒变一次（有意义的更新）；
  // 进入「N 分钟前」后粒度变粗，只在跨过分钟边界时重渲染一次。
  const { t } = useTranslation();
  const [label, setLabel] = useState<string | null>(null);
  const updatedAtRef = useRef(updatedAt);
  updatedAtRef.current = updatedAt;
  const tRef = useRef(t);
  tRef.current = t;
  useEffect(() => {
    const compute = () => {
      const ts = updatedAtRef.current;
      if (!ts) {
        setLabel(null);
        return;
      }
      const elapsed = Math.max(0, Math.floor((Date.now() - ts) / 1000));
      const next = formatElapsed(elapsed, tRef.current);
      setLabel((prev) => (prev === next ? prev : next));
    };
    compute();
    const id = setInterval(compute, 1000);
    return () => clearInterval(id);
  }, []);

  if (!updatedAt || label === null) return null;
  const elapsed = Math.max(0, Math.floor((Date.now() - updatedAt) / 1000));
  const isStale = elapsed > 30;
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 tabular-nums text-xs",
        isStale ? "text-warning" : "text-foreground-muted",
        className,
      )}
      title={new Date(updatedAt).toLocaleString(currentLocale(), { hour12: false })}
    >
      <span
        aria-hidden="true"
        className={cn(
          "inline-block size-1.5 rounded-full",
          isStale ? "bg-warning" : "bg-success",
        )}
      />
      {t(prefix)} {label}
    </span>
  );
}
