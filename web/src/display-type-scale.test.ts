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
