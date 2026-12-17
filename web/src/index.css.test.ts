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

  it("修裸 hex 不许靠删规则（规则数不得下降）", () => {
    // 消融实验实测的失败模式：9 次修复里 3 次是**整段删掉** `.legacy-accent`
    // 规则，而不是把颜色换成 token。上面那条断言只看得到 hex 还在不在，
    // 看不到规则本身被删了 —— 删掉规则同样能让它绿，代价是静默的样式
    // 行为丢失（用到该类的元素颜色退化成继承值）。
    //
    // 判据：任何一条规则都不允许声明了选择器却空着 body。
    // 「把颜色换成 token」不会产生空规则；「把整条规则删掉」如果留下了
    // 空壳就会在这里被抓住，整段删干净则由下一条（规则数下限）抓住。
    const rules = [...CSS.replace(/\/\*[\s\S]*?\*\//g, "").matchAll(/([^{}]+)\{([^}]*)\}/g)].map(
      (m) => ({ selector: m[1].trim(), body: m[2].trim() }),
    );
    const empty = rules.filter((r) => r.body.length === 0).map((r) => r.selector);
    expect(empty).toEqual([]);
  });

  it("CSS 规则总数不低于基线", () => {
    // 配合上一条：整段删干净的规则不会留下空壳，只能靠数量下限发现。
    // 基线 87 是实测值；调 token 时**只减不增**的改动要显式改这个数。
    const count = [...CSS.replace(/\/\*[\s\S]*?\*\//g, "").matchAll(/[^{}]+\{[^}]*\}/g)].length;
    expect(count).toBeGreaterThanOrEqual(87);
  });

  it("裸 hex 修复后仍保留对应的选择器", () => {
    // 消融实验里被删掉的是 `.legacy-accent`。这条不是给那一个类名写死，
    // 而是断言：token 块外每一条规则的 body 里都要么是 token 变量，要么
    // 至少有一个声明 —— 「选择器在、body 空」等于删了规则。
    const rest = cssWithoutTokenBlocks();
    const declarations = [...rest.matchAll(/\{([^}]*)\}/g)].map((m) => m[1].trim());
    const emptyBodies = declarations.filter((body) => body.length === 0);
    expect(emptyBodies).toEqual([]);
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
    // 旧实现写死 `light dark` —— 那意思是「跟随操作系统」而不是「跟随应用」。
    // 实测：应用切到 .dark 后 computed color-scheme 仍是 `light dark`，
    // 而系统是浅色偏好 → 原生滚动条与表单控件仍是浅色，与深色界面割裂。
    // 现在由 html / html.dark 分别声明。
    expect(CSS).toMatch(/html\s*\{[^}]*color-scheme:\s*light;/);
    expect(CSS).toMatch(/html\.dark\s*\{[^}]*color-scheme:\s*dark;/);
  });
});
