/** 队列水位量表：把「已用百分比」从绝对分数变成「离上限还有多远」。
 *
 * 为什么需要：System Pulse 的 L3 QUEUE 只给了一个分数（47/1000）和一句
 * 「已用 5%」。分数是绝对值，读者不知道水位线在哪 —— 47 在 1000 的上限前
 * 是安全的，那 947 呢？同一张卡长得一样。这是典型的「有数据但没读出来」。
 *
 * 为什么是「刻度 + 指针」而不是「填充条」：
 * 填充条在低水位时几乎不可见（5% × 274px 轨道 = 14px 的一截），
 * 而低水位恰恰是最常见的状态 —— 那样量表等于装饰，数字仍然承担全部信息。
 * 指针式（标记线 + 刻度）在任何水位下都看得见「指针在哪、警戒线在哪」。
 * 这一点与仓库既有的判断一致（分布条同理：真实数据下 9/18 条 < 4px 宽，
 * 条形是装饰）。
 *
 * 刻度档位：
 *   ok       < 80%   正常
 *   warning  ≥ 80%   逼近上限
 *   error    ≥ 95%   即将溢出
 *
 * 无障碍：role="meter" + aria-valuenow（不是纯装饰 div）+ aria-label（可访问名）。
 * 后者是 axe 的 ``aria-meter-name`` 规则（serious）：meter 只有数值没有名字时，
 * 读屏只会念「47」，说不出这是哪个指标。指针位置用 left 百分比，色走 token
 * （亮暗两套自动切换）。
 */

import { useTranslation } from "react-i18next";
import { cn } from "@/lib/utils";

/** 警戒线位置（与 overview.tsx 的分档一致）。 */
const WARNING_AT = 80;
const ERROR_AT = 95;

export function QueueMeter({
  pct,
  level,
  className,
}: {
  /** 占用百分比，0–100。 */
  pct: number;
  level: "ok" | "warning" | "error";
  className?: string;
}) {
  const { t } = useTranslation();
  // 夹在 0–100：并发写入可能超过 max_pending_tasks，指针不能跑出轨道。
  const clamped = Math.max(0, Math.min(100, pct));
  const needleColor =
    level === "error" ? "bg-error" : level === "warning" ? "bg-warning" : "bg-foreground-emphasis";
  return (
    <div
      role="meter"
      aria-label={t("队列水位")}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={Math.round(clamped)}
      aria-valuetext={
        t("队列已用 {{pct}}%", { pct: Math.round(clamped) }) +
        (level === "error" ? t("，即将溢出") : level === "warning" ? t("，逼近上限") : "")
      }
      className={cn("relative h-4 w-full", className)}
    >
      {/* 轨道 */}
      <div className="absolute inset-x-0 top-1/2 h-1 -translate-y-1/2 rounded-full bg-background-strong" />
      {/* 警戒区：80% 之后的一段底色，读者一眼知道「红线在哪」 */}
      <div
        aria-hidden="true"
        className="absolute top-1/2 h-1 -translate-y-1/2 rounded-r-full bg-warning-soft"
        style={{ left: `${WARNING_AT}%`, right: 0 }}
      />
      {/* 指针：一根竖线，低水位下也看得见 */}
      <div
        aria-hidden="true"
        className={cn(
          "absolute top-1/2 h-3 w-0.5 -translate-x-1/2 -translate-y-1/2 rounded-full",
          needleColor,
        )}
        style={{ left: `${clamped}%` }}
      />
      {/* 刻度标记（80% / 95%） */}
      {[WARNING_AT, ERROR_AT].map((at) => (
        <div
          key={at}
          aria-hidden="true"
          className={cn(
            "absolute top-1/2 h-2 w-px -translate-y-1/2",
            at === ERROR_AT ? "bg-error/60" : "bg-warning/60",
          )}
          style={{ left: `${at}%` }}
        />
      ))}
    </div>
  );
}
