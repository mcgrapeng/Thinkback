/** delta 语义色：把「变化方向 + 指标极性」映射成色调与 Tailwind 类。
 *
 * 存在理由：overview 里有 5 处 delta 角标，旧实现每处各写一遍
 * `delta > 0 ? "text-error" : "text-success"`，把「有效记忆增加」染成红色、
 * 减少染成绿色 —— 语义色与业务含义完全相反（记忆变多是好事）。
 * 分散的三元表达式没人会回头统一改，所以收成一个带极性声明的纯函数。
 */

/** 指标极性：数值变大是好事、坏事，还是无倾向。 */
export type DeltaPolarity = "higher-better" | "lower-better" | "neutral";

/** 变化色调：与语义色 token 一一对应。 */
export type DeltaTone = "positive" | "negative" | "neutral";

/**
 * 由 delta 与极性推导色调。
 *
 * @param delta 变化量（正 = 变大）。0 一律 neutral，不看极性。
 * @param polarity 指标极性。
 */
export function deltaTone(delta: number, polarity: DeltaPolarity): DeltaTone {
  if (delta === 0 || polarity === "neutral") return "neutral";
  const increased = delta > 0;
  if (polarity === "higher-better") return increased ? "positive" : "negative";
  return increased ? "negative" : "positive";
}

/** 色调 → Tailwind 文字色类。 */
export function deltaToneClass(tone: DeltaTone): string {
  switch (tone) {
    case "positive":
      return "text-success";
    case "negative":
      return "text-error";
    case "neutral":
      return "text-foreground-muted";
  }
}

/** 色调 → 屏幕阅读器播报用的方向词。 */
export function deltaAriaDirection(tone: DeltaTone): "增加" | "减少" | "持平" {
  if (tone === "positive" || tone === "negative") {
    // 方向由 delta 符号决定，这里只用于措辞兜底；调用方应传 abs(delta) 作为数值。
    return tone === "positive" ? "增加" : "减少";
  }
  return "持平";
}
