/** 展示字号响应式（E2）回归。
 *
 * 旧实现 `.text-display-xl { font-size: 6rem }` 是固定 96px。实测 375px 视口下
 * hero 数字区 `docScrollW 384 > clientW 375` —— 横向溢出；9 字符数字（1,234,567）
 * 按 Geist Mono 0.6em advance 算要 518px，远超 343px 可用宽度。
 *
 * 修法：`clamp(3rem, 12vw, 6rem)` —— 1440px 下 12vw=172.8px 夹到 6rem=96px（保持
 * 现状的视觉锚点），375px 下 12vw=45px 夹到 3rem=48px（9 字符 259px，装得下）。
 */
import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

const CSS = readFileSync(path.resolve(process.cwd(), "src/index.css"), "utf8");

function rule(selector: string): string {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return CSS.match(new RegExp(`${escaped}\\s*\\{[^}]*\\}`))?.[0] ?? "";
}

function fontSizeOf(selector: string): string {
  return rule(selector).match(/font-size:\s*([^;]+);/)?.[1]?.trim() ?? "";
}

/** Geist Mono 等宽数字的 advance ≈ 0.6em。 */
function widthAt(fontPx: number, chars: number): number {
  return fontPx * 0.6 * chars;
}

describe("展示字号不横向溢出（E2）", () => {
  it("text-display-xl 用 clamp 而非固定 6rem", () => {
    const size = fontSizeOf(".text-display-xl");
    expect(size).toMatch(/clamp\(/);
    expect(size).not.toBe("6rem");
  });

  it("clamp 下限保证 375px 视口装得下 9 字符数字", () => {
    const size = fontSizeOf(".text-display-xl");
    const min = size.match(/clamp\(\s*([\d.]+)rem/)?.[1];
    expect(min, `clamp 下限应为 rem: ${size}`).toBeDefined();
    const minPx = Number(min) * 16;
    // 375px 视口减去 main 的 p-4（左右各 16px）= 343px 可用
    expect(widthAt(minPx, 9)).toBeLessThanOrEqual(343);
  });

  it("clamp 上限保持 96px 视觉锚点（1440px 下不回归）", () => {
    const size = fontSizeOf(".text-display-xl");
    const max = size.match(/,\s*([\d.]+)rem\s*\)/)?.[1];
    expect(max, `clamp 上限应为 rem: ${size}`).toBeDefined();
    expect(Number(max) * 16).toBe(96);
  });

  it("text-display-lg / md 同样用 clamp", () => {
    expect(fontSizeOf(".text-display-lg")).toMatch(/clamp\(/);
    expect(fontSizeOf(".text-display-md")).toMatch(/clamp\(/);
  });

  it("clamp 中间值随视口缩放（vw 单位）", () => {
    for (const selector of [".text-display-xl", ".text-display-lg", ".text-display-md"]) {
      expect(fontSizeOf(selector), selector).toMatch(/vw/);
    }
  });

  it("等宽数字特性保留（数字跳动时不抖）", () => {
    for (const selector of [".text-display-xl", ".text-display-lg", ".text-display-md"]) {
      expect(rule(selector), selector).toContain("tabular-nums");
    }
  });

  it("line-height: 1 保留（clamp 改字号不能破坏行高）", () => {
    for (const selector of [".text-display-xl", ".text-display-lg", ".text-display-md"]) {
      expect(rule(selector), selector).toMatch(/line-height:\s*1/);
    }
  });
});

/** 按 clamp(下限, vw, 上限) 算出给定视口下的实际字号（px）。 */
function fontPxAt(selector: string, vw: number): number {
  const size = fontSizeOf(selector);
  const min = Number(size.match(/clamp\(\s*([\d.]+)rem/)?.[1]) * 16;
  const mid = Number(size.match(/clamp\([^,]+,\s*([\d.]+)vw/)?.[1]) / 100 * vw;
  const max = Number(size.match(/,\s*([\d.]+)rem\s*\)/)?.[1]) * 16;
  return Math.min(Math.max(min, mid), max);
}

/**
 * 多列网格里的展示字号容量（2026-12-12）。
 *
 * 上面的单列断言只管「9 字符装得下整行」。但 `.text-display-md` 还用在**多列网格**
 * 里（总览 System Pulse 的 `grid-cols-2 gap-8`、任务页 KPI 的 `grid-cols-2 gap-6`），
 * 那里每列只有一半宽度 —— 旧 `12vw` 从没按多列算过容量。
 *
 * 实测（08-mobile.png，414 CSS px）：48px 字号下「47/1000」占 191.5px，列宽只有
 * 175px，尾部吃进 gap-8，与右侧「4.5d」的间距从 32px 被压到 15px。页面不出横向
 * 滚动条（grid 吸收了），所以是视觉挤压而非溢出 —— 静态扫描发现不了。
 *
 * 修法：新增 `.text-display-md-grid`，中间值 7.2vw 按 2 列反推
 * （font ≤ (vw - 64) / 10.8 ≈ 7.4vw，留裕度取 7.2vw）。md 本身保留 12vw：
 * 它在记忆页当单列 hero 锚点，那里可用宽度是整行，不该被网格约束。
 */
describe("多列网格展示字号不挤压（2026-12-12）", () => {
  const MOBILE_VIEWPORTS = [320, 360, 375, 390, 414, 430];
  /** main 的 p-4（两侧各 16px）+ grid gap-8（32px）。gap-6 的任务页更宽裕，gap-8 是紧的那个。 */
  const columnWidth = (vw: number) => (vw - 32 - 32) / 2;

  it(".text-display-md-grid 存在且用 clamp + vw", () => {
    const size = fontSizeOf(".text-display-md-grid");
    expect(size).toMatch(/clamp\(/);
    expect(size).toMatch(/vw/);
  });

  it("等宽数字与 line-height: 1 保留", () => {
    const r = rule(".text-display-md-grid");
    expect(r).toContain("tabular-nums");
    expect(r).toMatch(/line-height:\s*1/);
  });

  it.each(MOBILE_VIEWPORTS)("%ipx 视口下 9 字符（1000/1000）装得进 2 列", (vw) => {
    const need = widthAt(fontPxAt(".text-display-md-grid", vw), 9);
    expect(need, `${vw}px: 需 ${need.toFixed(1)}px，列宽 ${columnWidth(vw).toFixed(1)}px`).toBeLessThanOrEqual(
      columnWidth(vw),
    );
  });

  it("旧 md 在同样视口下确实装不下（证明这条断言有区分力）", () => {
    // 护栏：若哪天把 md 也改成网格容量级，这条会红 —— 那时要先确认记忆页 hero 的
    // 视觉锚点是否可接受变小，不能静默改掉。
    const vw = 414;
    expect(widthAt(fontPxAt(".text-display-md", vw), 9)).toBeGreaterThan(columnWidth(vw));
  });

  it("768px 以上夹回 48px（桌面视觉锚点不回归）", () => {
    for (const vw of [768, 1024, 1440]) {
      expect(fontPxAt(".text-display-md-grid", vw)).toBe(48);
    }
  });

  it("md 单列语义不变（记忆页 hero 仍是 12vw）", () => {
    expect(fontSizeOf(".text-display-md")).toBe("clamp(1.5rem, 12vw, 3rem)");
  });
});
