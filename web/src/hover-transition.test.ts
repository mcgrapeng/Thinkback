/** 悬停与过渡（C1 / C2）回归。
 *
 * C1：触屏上不应用悬停样式。
 *   旧实现只有 `.row-hover-warm` / `.kpi-tile-hover` 两条自写规则包在 (hover: hover)
 *   里，其余 48 处 `hover:` 工具类全裸（构建产物 17 条 :hover，只有 2 组在 media
 *   内）—— 触屏点完按钮「粘住」上浮 / 底色，直到点别处。
 *
 *   中间方案（已废弃）：文件末尾的 `@media (hover: none)` 复位位移 / 阴影。
 *   F8 实测它多余且有害 —— Tailwind v4.3.3 的内置 hover 变体自带 `(hover: hover)`
 *   守卫（源码 `i.static("hover", p => { p.nodes = [H("&:hover", [B("@media",
 *   "(hover: hover)", p.nodes)])] })`），11 条 hover: 工具类全在 media 块内；而未分层
 *   的复位块会误伤常驻声明（对话框 shadow-lg、govern 链接的常驻 underline、
 *   -translate-x/y-1/2 居中）。已删除，现在只靠内置守卫 + 自写规则包 media。
 *
 *   踩过的坑：想用 `@custom-variant hover (@media (hover: hover) { &:hover })`
 *   一次性覆盖，但 Tailwind v4.3.3 不支持在 custom-variant 选择器里嵌 @media ——
 *   实测四种写法生成的 `hover:` 规则数都是 **0**，等于把悬停整体删掉（比原问题更糟）。
 *
 * C2：`transition-[transform,colors,box-shadow]` 里的 `colors` 不是合法
 *   transition-property 值（getComputedStyle 原样返回、浏览器忽略），而 v4 的上浮
 *   走 `translate`、按压走 `scale` —— 实测悬停上浮与按压反馈都是瞬切。
 */
import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

const CSS = readFileSync(path.resolve(process.cwd(), "src/index.css"), "utf8");
const BUTTON = readFileSync(path.resolve(process.cwd(), "src/components/ui/button.tsx"), "utf8");

/** 去掉注释：注释里会提到旧类名（那不是代码里还有）。 */
function code(source: string): string {
  return source.replace(/\/\*[\s\S]*?\*\//g, "").replace(/^\s*\/\/.*$/gm, "");
}

describe("C1 触屏不应用悬停样式", () => {
  it("没有 (hover: none) 复位块（F8：它误伤常驻声明，Tailwind v4.3.3 已自带守卫）", () => {
    // 旧实现靠未分层的 `@media (hover: none) { *:hover { translate: none;
    // box-shadow: none; text-decoration-line: none } }` 盖住 hover: 工具类。
    // 实测 Tailwind v4.3.3 的内置 hover 变体自带 `(hover: hover)` 守卫（11 条
    // hover: 工具类全在 media 块内、裸露 0 条）—— 复位块多余，而它自己误伤三类
    // 常驻声明：对话框 shadow-lg、govern 链接的常驻 underline、-translate-x/y-1/2 居中。
    expect(code(CSS)).not.toMatch(/@media\s*\(hover:\s*none\)/);
  });

  it("没有用 *:hover 全局复位（那会抹掉常驻的 translate / box-shadow / underline）", () => {
    const css = code(CSS);
    expect(css).not.toMatch(/\*:hover\s*\{/);
  });

  it("没有把 hover 变体改坏（@custom-variant hover 会让悬停整体消失）", () => {
    // 这条是护栏：一旦有人再写 custom-variant 形式的 hover，hover: 工具类会全部不生成。
    // 注释里会提到那个写法（解释为什么不这么写），所以先剥注释。
    expect(code(CSS)).not.toMatch(/@custom-variant\s+hover\b/);
  });

  it("自写的 row-hover-warm 仍包在 (hover: hover) 里", () => {
    const rule = CSS.match(/\.row-hover-warm:hover\s*\{[^}]*\}/)?.[0] ?? "";
    expect(rule).not.toBe("");
    const ruleIndex = CSS.indexOf(rule);
    const mediaIndex = CSS.lastIndexOf("@media (hover: hover)", ruleIndex);
    expect(mediaIndex, "row-hover-warm:hover 必须在 @media (hover: hover) 之内").toBeGreaterThan(-1);
  });

  it("row-hover-warm 悬停不再改左边框（与选中态的 info 蓝撞色）", () => {
    const rule = CSS.match(/\.row-hover-warm:hover\s*\{[^}]*\}/)?.[0] ?? "";
    expect(rule).not.toContain("border-left-color");
  });
});

describe("C2 按钮过渡属性合法", () => {
  const variants = code(BUTTON);

  it("不再用 colors（不是合法 transition-property 值）", () => {
    expect(variants).not.toMatch(/transition-\[[^\]]*\bcolors\b[^\]]*\]/);
  });

  it("覆盖 v4 实际做动画的属性（translate / scale）", () => {
    const decl = variants.match(/transition-\[([^\]]+)\]/)?.[1] ?? "";
    expect(decl, "找不到 transition-[...] 声明").not.toBe("");
    for (const prop of ["translate", "scale", "box-shadow", "color", "background-color"]) {
      expect(decl, `缺 ${prop}`).toContain(prop);
    }
  });

  it("按压反馈仍在（active:scale）", () => {
    expect(variants).toContain("active:scale-[0.98]");
  });

  it("过渡有显式时长与缓动（不靠 Tailwind 默认值）", () => {
    // 时长走 --duration-fast 令牌（150ms）而不是写死 duration-150：
    // DESIGN.md §6「全部 animation / transition 简写都引用 token，不写毫秒字面量」。
    // 缓动同理走 --ease-out。
    //
    // 断言的是「有显式时长与显式缓动」这件事，不是某个字面量 ——
    // 旧写法 /duration-150/ 钉的是具体数字，改一次令牌就得改一次测试，
    // 而那条断言并不检查颜色对比度之类的真问题。
    expect(variants).toMatch(/duration-\[var\(--duration-[a-z]+\)\]/);
    expect(variants).toMatch(/ease-\[var\(--ease-[a-z]+\)\]/);
  });
});

describe("C2 注释里不写类名字面量（Tailwind 会扫源码文本生成无用规则）", () => {
  it("button.tsx 的注释不含 transition-[...] 字面量", () => {
    const comments = [...BUTTON.matchAll(/\/\/[^\n]*|\/\*[\s\S]*?\*\//g)].map((m) => m[0]);
    for (const comment of comments) {
      expect(comment, `注释里出现了类名字面量：${comment.slice(0, 60)}`).not.toMatch(
        /transition-\[[^\]]+\]/,
      );
    }
  });
});
