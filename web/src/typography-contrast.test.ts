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

/**
 * 最小字号 12px（2026-12-12）。
 *
 * 旧实现有 25 处 `text-[0.625rem]`（10px）/ `text-[0.6875rem]`（11px）：总览吞吐
 * dt、任务详情 pre、审计时间、integration 描述、onboarding 提示，以及全站 9 处
 * StatusBadge（默认 size="sm" 就是 11px）。
 *
 * 提档实测：最宽的 SECRET / HTTP 徽章只增 7.2px，全部在宽容器或 flex-wrap 里，
 * 不撑破。onboarding 的 kbd 有 `min-w-[80px]`，提档后 83px 也不破。
 */
describe("最小字号 12px（2026-12-12）", () => {
  it("src 下没有 10px / 11px 的字号类", () => {
    const offenders: string[] = [];
    for (const file of SRC_FILES) {
      const source = readFileSync(file, "utf8");
      for (const match of source.matchAll(/text-\[(0\.625|0\.6875)rem\]/g)) {
        offenders.push(`${path.relative(process.cwd(), file)}: text-[${match[1]}rem]`);
      }
    }
    expect(offenders).toEqual([]);
  });

  it("Badge 的 sm 与 default 同字号（只差内边距）", () => {
    const badge = readFileSync(path.resolve(process.cwd(), "src/components/ui/badge.tsx"), "utf8");
    const sizeBlock = badge.match(/size:\s*\{[\s\S]*?\n      \}/)?.[0] ?? "";
    expect(sizeBlock).not.toBe("");
    // sm 不得再单独声明小于 text-xs 的字号
    expect(sizeBlock).not.toMatch(/text-\[0\.\d+rem\]/);
    expect(sizeBlock.match(/text-xs/g)?.length).toBe(2);
  });

  it("section-label 不叠 text-* 字号类（产物顺序会让后者静默失效）", () => {
    // `.section-label` 在 @layer utilities，产物里排在 text-* 内置类之后，同特异性
    // 下后者胜 —— `section-label text-[0.625rem]` 实际渲染 12px，小字类被吃掉。
    // 6 处这种写法已删；这里防止复发。
    const offenders: string[] = [];
    for (const file of SRC_FILES) {
      const source = readFileSync(file, "utf8");
      for (const match of source.matchAll(/className="[^"]*\bsection-label\b[^"]*\btext-\[[^\]]+\][^"]*"/g)) {
        offenders.push(`${path.relative(process.cwd(), file)}: ${match[0]}`);
      }
    }
    expect(offenders).toEqual([]);
  });

  it("中文标签不加 uppercase / tracking-wider", () => {
    // uppercase 对汉字无效，tracking-wider 把汉字拉散（实测 0.96px）。
    // 只允许纯拉丁标签用 .label-latin。
    //
    // 正则要覆盖 `className={cn("...")}` 写法 —— 只匹配 `className="..."` 会漏掉
    // 整个 ui/ 目录（实测 table.tsx 因此逃过检查，给假信心）。
    //
    // 排除 web/src/components/ui/table.tsx：它整个文件无人 import（6 个导出全未使用），
    // 是死代码。删文件超出本次范围；启用它之前必须先改成中文安全的写法。
    const offenders: string[] = [];
    for (const file of SRC_FILES) {
      if (file.endsWith(path.join("components", "ui", "table.tsx"))) continue;
      const source = readFileSync(file, "utf8")
        .replace(/\/\*[\s\S]*?\*\//g, "")
        .replace(/^\s*\/\/.*$/gm, "");
      for (const match of source.matchAll(/"([^"\n]*\b(?:uppercase|tracking-wider)\b[^"\n]*)"/g)) {
        offenders.push(`${path.relative(process.cwd(), file)}: ${match[1]!.trim().slice(0, 110)}`);
      }
    }
    expect(offenders).toEqual([]);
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

/**
 * 按钮焦点环的对比度（2026-12-29）。
 *
 * 旧实现的焦点环用 `--ring`，而亮色 `--ring` 与 `--primary` 同值（都是 #101828）
 * ⇒ 主按钮上的焦点环对比度 **1.00:1** —— 键盘用户 Tab 到「检索」「刷新」时
 * 完全看不见焦点在哪。暗色 `--ring` #7da2ea 对 `--destructive` #ff8a80 只有
 * 1.12:1，所以「确认执行」这个最危险的确认按钮同样看不见焦点。
 * 两者都违反 WCAG 2.4.7 Focus Visible。
 *
 * 修法：焦点环改用 `currentColor`（= 变体自己的前景色），压在**自己的**底色上。
 * 于是每个变体的焦点环对比度都可以由下面这组断言算出来 —— 而不是一个
 * 「看起来够醒目」的手感判断。
 *
 * 为什么放在这个文件：`typography-contrast.test.ts` 已经在算 token 对比度，
 * 新增一组「变体前景色 vs 变体底色」的断言成本最低，且这类数字必须有人钉着 ——
 * 原来的 `--ring` 写法之所以能长期存在，正是因为**没有任何一条断言算过它**。
 */
describe("按钮焦点环对比度 ≥3:1（WCAG 2.4.7）", () => {
  /** 每个按钮变体的「前景色 token / 底色 token」配对。 */
  const VARIANTS: Array<{ name: string; fg: string; bg: string }> = [
    { name: "default", fg: "--primary-foreground", bg: "--primary" },
    { name: "destructive", fg: "--destructive-foreground", bg: "--destructive" },
    { name: "secondary", fg: "--secondary-foreground", bg: "--secondary" },
    { name: "outline", fg: "--foreground", bg: "--background" },
    { name: "ghost", fg: "--foreground", bg: "--background" },
    { name: "link", fg: "--primary", bg: "--background" },
  ];

  for (const scope of [":root", ".dark"] as const) {
    for (const variant of VARIANTS) {
      it(`${scope === ":root" ? "亮色" : "暗色"} ${variant.name} 变体的焦点环 ≥3:1`, () => {
        const fg = tokenValue(variant.fg, scope);
        const bg = tokenValue(variant.bg, scope);
        expect(fg, `${variant.fg} 在 ${scope} 下没取到值`).not.toBe("");
        expect(bg, `${variant.bg} 在 ${scope} 下没取到值`).not.toBe("");
        expect(
          contrast(fg, bg),
          `${variant.name} 焦点环 ${fg} on ${bg}`,
        ).toBeGreaterThanOrEqual(3);
      });
    }
  }

  it("焦点环不再用 --ring（旧值在亮色主按钮上是 1.00:1）", () => {
    const button = readFileSync(path.resolve(process.cwd(), "src/components/ui/button.tsx"), "utf8");
    expect(button).toContain("focus-visible:ring-current");
    expect(button).not.toContain("focus-visible:ring-[var(--ring)]");
  });
});
