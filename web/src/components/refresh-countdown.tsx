/** 轮询倒计时：显示「距离下次自动刷新还有几秒」。
 *
 * 为什么独立成组件：倒计时每秒变一次。旧实现把它放在 overview 页面的 state 里，
 * 于是**整个 overview 组件树**每秒重渲染一次 —— 实测空闲 5s 内 18 次
 * characterData 变更（≈3.6 次/秒），其中 hero 数字旁的倒计时和「上次同步」
 * 两个数字在同一屏里同时跳。
 *
 * 独立成组件后，每秒重渲染的范围只有这个 20px 高的数字，页面的其余部分
 * （hero KPI、4 张 pulse 卡、分布条）不再被牵连。
 */

import { useEffect, useState } from "react";
import { Clock } from "lucide-react";
import { cn } from "@/lib/utils";

export function RefreshCountdown({
  startedAt,
  intervalSeconds,
  showIcon = false,
  warnLastSeconds = 0,
  className,
}: {
  /** 本轮数据同步完成的时间戳（ms）。 */
  startedAt: number;
  /** 轮询周期（秒）。 */
  intervalSeconds: number;
  /** 是否在数字前画时钟图标。 */
  showIcon?: boolean;
  /** 剩余秒数 ≤ 该值时高亮警示（0 = 不警示）。 */
  warnLastSeconds?: number;
  className?: string;
}) {
  const [remaining, setRemaining] = useState(() =>
    Math.max(0, intervalSeconds - Math.floor((Date.now() - startedAt) / 1000)),
  );

  useEffect(() => {
    const tick = () => {
      const elapsed = Math.floor((Date.now() - startedAt) / 1000);
      setRemaining(Math.max(0, intervalSeconds - elapsed));
    };
    tick();
    const id = setInterval(tick, 1000);
    return () => clearInterval(id);
  }, [startedAt, intervalSeconds]);

  return (
    <span
      className={cn(
        "flex items-center tabular-nums",
        warnLastSeconds > 0 && remaining <= warnLastSeconds && "animate-pulse-soft text-warning",
        className,
      )}
    >
      {showIcon ? <Clock aria-hidden="true" className="-mt-0.5 mr-1 inline size-3" /> : null}
      {remaining}s
    </span>
  );
}
