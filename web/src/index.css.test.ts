/** 暗色模式 token 化（D8）回归。
 *
 * 旧实现里 `.row-hover-warm` 与 `.editorial-rule` 硬编码浅色值：
 *   - `.row-hover-warm:hover { background-color: #fdf8ed }` — 暗色下悬停行变成
 *     浅米底，白字压在上面，对比度 1.39:1（实测），整行不可读。
 *   - `.editorial-rule { border-top: 1px solid #e8e2d4 }` — 暗色下是亮线。
 *   - 滚动条 thumb 硬编码 `#d6cfbe` / `#99a1af`，暗色下是亮条。
 * `--hover-warm` / `--border-warm` 两个 token 本来就有暗色值，只是没人用。
 *
 * 静态断言：CSS 里的颜色必须来自 token，不能是裸 hex。
 */
import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

const CSS = readFileSync(path.resolve(process.cwd(), "src/index.css"), "utf8");

/** 去掉 :root / .dark 两块 token 定义与全部注释后的 CSS。
 *
 * token 定义里当然允许裸 hex；注释里的 hex（解释旧实现的写法）也不是颜色。
 */
function cssWithoutTokenBlocks(): string {
  return CSS.replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/:root\s*\{[\s\S]*?\n\}/, "")
    .replace(/\.dark\s*\{[\s\S]*?\n\}/, "");
}

describe("index.css 暗色 token 化（D8）", () => {
  it("token 块之外没有裸 hex 颜色", () => {
    const rest = cssWithoutTokenBlocks();
    const hexes = [...rest.matchAll(/#[0-9a-fA-F]{3,8}\b/g)].map((m) => m[0]);
    expect(hexes).toEqual([]);
  });

  it("row-hover-warm 用 --hover-warm token，不用硬编码", () => {
    const rule = CSS.match(/\.row-hover-warm:hover\s*\{[^}]*\}/)?.[0] ?? "";
    expect(rule).toContain("var(--hover-warm)");
    expect(rule).not.toMatch(/#[0-9a-fA-F]{3,8}/);
  });

  it("editorial-rule 用 --border-warm token", () => {
    const rule = CSS.match(/\.editorial-rule\s*\{[^}]*\}/)?.[0] ?? "";
    expect(rule).toContain("var(--border-warm)");
    expect(rule).not.toMatch(/#[0-9a-fA-F]{3,8}/);
  });

  it("滚动条 thumb 用 token，不用硬编码", () => {
    const thumb = CSS.match(/::-webkit-scrollbar-thumb\s*\{[^}]*\}/)?.[0] ?? "";
    expect(thumb).toContain("var(--");
    expect(thumb).not.toMatch(/#[0-9a-fA-F]{3,8}/);
  });

  it("滚动条 scrollbar-color 用 token", () => {
    const rule = CSS.match(/scrollbar-color:[^;]+;/)?.[0] ?? "";
    expect(rule).toContain("var(--");
    expect(rule).not.toMatch(/#[0-9a-fA-F]{3,8}/);
  });

  it("--hover-warm / --border-warm 在 .dark 里有覆盖值", () => {
    const dark = CSS.match(/\.dark\s*\{[\s\S]*?\n\}/)?.[0] ?? "";
    expect(dark).toContain("--hover-warm:");
    expect(dark).toContain("--border-warm:");
  });

  it("声明 color-scheme（原生控件/滚动条跟随主题）", () => {
    expect(CSS).toMatch(/color-scheme:\s*light dark/);
  });
});
