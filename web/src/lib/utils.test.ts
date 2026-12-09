import { describe, expect, it } from "vitest";

import { cn, formatTime } from "./utils";

describe("cn 不吞掉展示字号（text-display-*）", () => {
  // twMerge 默认按 `text-` 前缀把 text-display-md 归到「文字颜色」组，于是同一元素
  // 上有颜色类时字号类被当冲突删掉 —— 实测总览 4 张 pulse KPI 渲染成 15px 而不是
  // 48px，「48px 副 KPI」的设计静默失效。
  it("字号类与颜色类共存", () => {
    for (const color of ["text-foreground-intense", "text-error", "text-foreground-muted"]) {
      const out = cn("text-display-md tabular-nums leading-none", color);
      expect(out, color).toContain("text-display-md");
      expect(out, color).toContain(color);
    }
  });

  it("三档展示字号都不会被颜色类删掉", () => {
    for (const size of ["text-display-xl", "text-display-lg", "text-display-md"]) {
      expect(cn(size, "text-foreground-intense"), size).toContain(size);
    }
  });

  it("真正的颜色冲突仍然消解（不回归）", () => {
    expect(cn("text-error", "text-success")).toBe("text-success");
  });

  it("真正的字号冲突仍然消解（text-sm vs text-lg）", () => {
    expect(cn("text-sm", "text-lg")).toBe("text-lg");
  });
});

describe("formatTime", () => {
  it("格式化有效时间戳为 zh-CN 展示", () => {
    const out = formatTime("2026-05-04T10:00:03Z");
    expect(out).toContain("2026");
    expect(out).not.toBe("—");
  });

  it("接受 Date 与毫秒时间戳", () => {
    expect(formatTime(new Date("2026-05-04T10:00:03Z"))).not.toBe("—");
    expect(formatTime(1778000000000)).not.toBe("—");
  });

  it("无效输入统一返回占位符", () => {
    expect(formatTime(null)).toBe("—");
    expect(formatTime(undefined)).toBe("—");
    expect(formatTime("")).toBe("—");
    expect(formatTime("not-a-date")).toBe("—");
  });
});
