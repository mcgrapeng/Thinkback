import { useEffect, useRef, useState } from "react";

/** 数字 count-up：从**当前显示值**缓动到 target（easeOutCubic, 默认 700ms）。
 *
 * 尊重 prefers-reduced-motion：禁用时立即跳到 target。
 *
 * 旧实现从 `fromRef.current`（上一个 target）起步，于是动画中途改 target 时数字
 * **先回退再上涨**：实测 8247 → 20000 动画到一半改 30000，采样到
 * 16,339 → 15,370 → 19,643 → … → 29,994 —— 中间那次往回跳是纯噪声，用户会以为
 * 数据掉了。现在从当前显示值起步（速度连续），且新 target 到来时取消上一段动画。
 */
export function useCountUp(target: number, duration = 700): number {
  const [value, setValue] = useState(target);
  // 当前显示值的镜像：动画帧里读它作为起点，不进依赖数组（否则每帧重启）。
  const valueRef = useRef(target);
  valueRef.current = value;
  const rafRef = useRef(0);

  useEffect(() => {
    const reduced =
      typeof window !== "undefined" &&
      window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    if (reduced) {
      setValue(target);
      return;
    }

    const from = valueRef.current;
    if (from === target) return;

    const startTime = performance.now();
    const easeOutCubic = (t: number) => 1 - Math.pow(1 - t, 3);
    const step = (now: number) => {
      const elapsed = now - startTime;
      const t = Math.min(1, elapsed / duration);
      setValue(Math.round(from + (target - from) * easeOutCubic(t)));
      if (t < 1) {
        rafRef.current = requestAnimationFrame(step);
      }
    };
    rafRef.current = requestAnimationFrame(step);
    return () => cancelAnimationFrame(rafRef.current);
  }, [target, duration]);

  return value;
}
