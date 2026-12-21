/** 数字翻牌（@number-flow/react，MIT）。
 *
 * 位数滚动而非数值缓动：8,247 → 8,251 时只有末位滚，读者的眼睛不用重扫整块。
 * 值是数字时用翻牌，字符串（「47/1000」「4.5d」）原样渲染。
 * reduced-motion：库内部 respectMotionPreference 默认 true，直接落终态。
 */

import NumberFlow from "@number-flow/react";

export function Odometer({
  value,
  className,
}: {
  value: number | string;
  className?: string;
}) {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    return <span className={className}>{value}</span>;
  }
  return (
    <NumberFlow
      value={value}
      locales="zh-CN"
      className={className}
    />
  );
}
