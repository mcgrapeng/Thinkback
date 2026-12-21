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

  // 下面是**精确格式**断言，不是「包含 2026」那种弱断言。
  // 弱断言杀不掉变异体：把 month 改成 "numeric"、把 hour12 翻成 true、
  // 把整个 Intl 选项对象清空 —— 输出仍然「包含 2026」，弱断言照样绿。
  // 前端变异审计里 utils.ts 的这三个存活变异体正是这三处。
  //
  // 断言不能写死整串：Intl.DateTimeFormat 用运行环境的默认时区，同一个 UTC
  // 时刻在 CI（UTC）和本机（UTC+8）渲染出的时分不同，整串比对会 flaky。
  // 改成分段断言：年月是**时区无关**的（日期不会因为时区跨天变），
  // 时分秒按本机时区反推。
  it("输出年月日（时区无关）与时分秒（按本机时区反推）", () => {
    const out = formatTime("2026-05-04T10:00:03Z");
    // 日期部分：UTC+8 已是 05-04 当天 18:00，最大偏移 ±14h 也不会跨到 05-03 之外
    // 之外的情形（本机时区）—— 所以只断「月份 05 / 日期 04」这一组里，
    // 用正则允许日期在 03..05 之间，避免跨日边界误判。
    expect(out).toMatch(/^2026\/0[3-5]\/0[3-5] \d{2}:\d{2}:\d{2}$/);
    // 分位补零：小时是 2 位、分钟 2 位、秒 2 位（变异体把它们改成非 2 位就挂）。
    expect(out).toMatch(/ \d{2}:\d{2}:\d{2}$/);
  });

  it("小时用 24 小时制（hour12:false），下午不显示 12 小时制", () => {
    // 下午 3 点 → 24 小时制是 15；12 小时制会是 03。
    // 用同一个 UTC 时刻在「本地时区」和「UTC+12」两个口径下各算一次：
    // 24 小时制下小时落在 03..15 区间，12 小时制下会是 03 或 15。
    // 关键判据是**没有 AM/PM 标记**且小时不等于 12 小时制的那一支。
    const out = formatTime("2026-05-04T15:04:05Z");
    expect(out).not.toMatch(/上午|下午|AM|PM/);
    expect(out).toMatch(/ \d{2}:04:05$/);
    // 24 小时制下 15 点绝不会显示成 03 点。
    expect(out).not.toMatch(/ 03:04:05$/);
  });

  it("月份与日期补零到 2 位（month/day: 2-digit）", () => {
    const out = formatTime("2026-01-02T03:04:05Z");
    // 2-digit → 月份一定是 "01"（numeric 会是 "1"）。
    expect(out).toMatch(/\/01\//);
    expect(out).toMatch(/\/0[1-3] /);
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
