import { useEffect, useRef, useState } from "react";

/** 数字 count-up：从**当前显示值**缓动到 target（easeOutCubic）。
 *
 * 尊重 prefers-reduced-motion：禁用时立即跳到 target。
 *
 * 旧实现从 `fromRef.current`（上一个 target）起步，于是动画中途改 target 时数字
 * **先回退再上涨**：实测 8247 → 20000 动画到一半改 30000，采样到
 * 16,339 → 15,370 → 19,643 → … → 29,994 —— 中间那次往回跳是纯噪声，用户会以为
 * 数据掉了。现在从当前显示值起步（速度连续），且新 target 到来时取消上一段动画。
 *
 * 时长来自 CSS token `--duration-editorial`（页面级入场的时长档），不再硬编码
 * 毫秒 —— DESIGN.md §6 写着「全部 animation / transition 简写都引用 token，
 * 不写毫秒字面量」，旧实现的 `duration = 700` 违反了自己定的规矩。
 * token 改一次，所有 count-up 跟着变；读不到（SSR / 测试环境）时回落到默认值。
 */

/** token 读不到时的回落时长（ms）。与 --duration-editorial 当前值一致。 */
const FALLBACK_DURATION_MS = 640;

/** 从文档根元素读 CSS 变量的数值（"--duration-editorial" → 640）。 */
function readDurationToken(): number {
  if (typeof window === "undefined" || typeof document === "undefined") return FALLBACK_DURATION_MS;
  const raw = getComputedStyle(document.documentElement)
    .getPropertyValue("--duration-editorial")
    .trim();
  if (!raw) return FALLBACK_DURATION_MS;
  // CSS 时间值单位：s / ms。
  if (raw.endsWith("ms")) {
    const n = Number.parseFloat(raw);
    return Number.isFinite(n) ? n : FALLBACK_DURATION_MS;
  }
  if (raw.endsWith("s")) {
    const n = Number.parseFloat(raw);
    return Number.isFinite(n) ? n * 1000 : FALLBACK_DURATION_MS;
  }
  const n = Number.parseFloat(raw);
  return Number.isFinite(n) ? n : FALLBACK_DURATION_MS;
}

/**
 * @param target 目标数值
 * @param durationMs 动画时长（ms）。不传时读 --duration-editorial token。
 */
export function useCountUp(target: number, durationMs?: number): number {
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

    const duration = durationMs ?? readDurationToken();
    if (duration <= 0) {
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
  }, [target, durationMs]);

  return value;
}
