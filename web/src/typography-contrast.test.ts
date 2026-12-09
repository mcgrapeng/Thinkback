/** 字号与对比度（D7 / D9 / D10）回归。
 *
 * D7：旧实现有 26 处 `text-[10px]` / `text-[11px]` 硬编码 px。WCAG 1.4.4 要求
 *   文字能随用户字号缩放；px 值在 200% 根字号下**不放大**（实测：200% 后
 *   "失败"/"append ok"/"少" 仍是 10–11px），视障用户读不到。
 *
 * D9：输入框边框 `--input #d1d5dc` on 白卡 1.47:1，暗色 1.88:1 —— WCAG 1.4.11
 *   要求非文字对比 ≥3:1，表单边界几乎不可见。
 *
 * D10：暗色 `--foreground-soft #6a7282` 在底色上 4.16:1、卡面上 4.01:1，
 *   低于 AA 4.5:1。
 */
import { readFileSync, readdirSync, statSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

const CSS = readFileSync(path.resolve(process.cwd(), "src/index.css"), "utf8");

function walk(dir: string): string[] {
  const out: string[] = [];
  for (const entry of readdirSync(dir)) {
    const full = path.join(dir, entry);
    if (statSync(full).isDirectory()) out.push(...walk(full));
    else if (/\.tsx?$/.test(entry)) out.push(full);
  }
  return out;
}

/** 只扫生产源码：测试文件里本来就含被禁的模式字符串（正则字面量 / 断言消息）。 */
const SRC_FILES = walk(path.resolve(process.cwd(), "src")).filter(
  (f) => !/\.test\.tsx?$/.test(f) && !f.endsWith("typography-contrast.test.ts"),
);

/** 相对亮度与对比度（WCAG 2.x 公式）。 */
function luminance(hex: string): number {
  const h = hex.replace("#", "").slice(0, 6);
  const [r, g, b] = [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16) / 255);
  const lin = (c: number) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
  return 0.2126 * lin(r!) + 0.7152 * lin(g!) + 0.0722 * lin(b!);
}

function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi! + 0.05) / (lo! + 0.05);
}

function tokenValue(name: string, scope: ":root" | ".dark"): string {
  const block = CSS.match(new RegExp(`${scope.replace(".", "\\.")}\\s*\\{[\\s\\S]*?\\n\\}`))?.[0] ?? "";
  return block.match(new RegExp(`${name}:\\s*(#[0-9a-fA-F]{3,8})`))?.[1] ?? "";
}

describe("字号不用硬编码 px（D7）", () => {
  it("src 下没有 text-[Npx] 形式的字号", () => {
    const offenders: string[] = [];
    for (const file of SRC_FILES) {
      const source = readFileSync(file, "utf8");
      for (const match of source.matchAll(/text-\[(\d+(?:\.\d+)?)px\]/g)) {
        offenders.push(`${path.relative(process.cwd(), file)}: text-[${match[1]}px]`);
      }
    }
    expect(offenders).toEqual([]);
  });

  it("CSS 里没有裸 px 的 font-size（全部走 rem，随根字号缩放）", () => {
    const pxFontSizes = [...CSS.matchAll(/font-size:\s*(\d+(?:\.\d+)?)px/g)].map((m) => m[1]);
    expect(pxFontSizes).toEqual([]);
  });
});

describe("非文字对比度 ≥3:1（D9）", () => {
  it("亮色输入框边框对卡面 ≥3:1", () => {
    expect(contrast(tokenValue("--input", ":root"), tokenValue("--card", ":root"))).toBeGreaterThanOrEqual(3);
  });

  it("暗色输入框边框对卡面 ≥3:1", () => {
    expect(contrast(tokenValue("--input", ".dark"), tokenValue("--card", ".dark"))).toBeGreaterThanOrEqual(3);
  });
});

describe("正文对比度 ≥4.5:1（D10）", () => {
  it("亮色 foreground-soft 对主底 ≥4.5:1", () => {
    expect(
      contrast(tokenValue("--foreground-soft", ":root"), tokenValue("--background", ":root")),
    ).toBeGreaterThanOrEqual(4.5);
  });

  it("暗色 foreground-soft 对主底 ≥4.5:1（旧值 4.16:1 不达标）", () => {
    expect(
      contrast(tokenValue("--foreground-soft", ".dark"), tokenValue("--background", ".dark")),
    ).toBeGreaterThanOrEqual(4.5);
  });

  it("暗色 foreground-soft 对卡面 ≥4.5:1（旧值 4.01:1 不达标）", () => {
    expect(
      contrast(tokenValue("--foreground-soft", ".dark"), tokenValue("--card", ".dark")),
    ).toBeGreaterThanOrEqual(4.5);
  });

  it("暗色 foreground-muted 对主底仍 ≥4.5:1（回归护栏）", () => {
    expect(
      contrast(tokenValue("--foreground-muted", ".dark"), tokenValue("--background", ".dark")),
    ).toBeGreaterThanOrEqual(4.5);
  });

  it("亮色前景五档不因本次调整而退化", () => {
    for (const name of ["--foreground-intense", "--foreground-emphasis", "--foreground", "--foreground-muted", "--foreground-soft"]) {
      expect(
        contrast(tokenValue(name, ":root"), tokenValue("--background", ":root")),
        `${name} 亮色`,
      ).toBeGreaterThanOrEqual(4.5);
    }
  });
});
