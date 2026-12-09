/** delta 语义色（A5）回归。
 *
 * 旧实现把「有效记忆增加」染成红色（text-error）、减少染成绿色：
 *
 *   activeDelta > 0 ? "text-error" : "text-success"
 *
 * 语义色与业务含义完全相反 —— 记忆变多是好事，失败任务变多才是坏事。
 * 修法：显式声明每个指标的极性（higher-better / lower-better / neutral），
 * 由纯函数推导色调，避免每处各写一遍三元表达式再各自漂移。
 */
import { describe, expect, it } from "vitest";

import { deltaTone, deltaToneClass, type DeltaPolarity } from "./delta-tone";

describe("deltaTone", () => {
  it("delta 为 0 一律 neutral，不看极性", () => {
    for (const polarity of ["higher-better", "lower-better", "neutral"] as DeltaPolarity[]) {
      expect(deltaTone(0, polarity)).toBe("neutral");
    }
  });

  it("higher-better：增加为 positive，减少为 negative", () => {
    expect(deltaTone(5, "higher-better")).toBe("positive");
    expect(deltaTone(-5, "higher-better")).toBe("negative");
  });

  it("lower-better：增加为 negative，减少为 positive", () => {
    expect(deltaTone(5, "lower-better")).toBe("negative");
    expect(deltaTone(-5, "lower-better")).toBe("positive");
  });

  it("neutral 极性：任何方向都不着色", () => {
    expect(deltaTone(5, "neutral")).toBe("neutral");
    expect(deltaTone(-5, "neutral")).toBe("neutral");
  });

  it("有效记忆增加必须是 positive（旧实现是 negative，这是 A5 的核心回归）", () => {
    expect(deltaTone(12, "higher-better")).toBe("positive");
    expect(deltaTone(12, "higher-better")).not.toBe("negative");
  });

  it("失败任务增加必须是 negative", () => {
    expect(deltaTone(3, "lower-better")).toBe("negative");
  });
});

describe("deltaToneClass", () => {
  it("positive → 绿，negative → 红，neutral → 灰", () => {
    expect(deltaToneClass("positive")).toBe("text-success");
    expect(deltaToneClass("negative")).toBe("text-error");
    expect(deltaToneClass("neutral")).toBe("text-foreground-muted");
  });

  it("不返回任何 text-warning（避免把常规波动染成告警）", () => {
    for (const tone of ["positive", "negative", "neutral"] as const) {
      expect(deltaToneClass(tone)).not.toContain("warning");
    }
  });
});
