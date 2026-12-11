/** 命令面板键盘选中项必须有视觉反馈（F2）回归。
 *
 * 根因：`command-palette.tsx` 的 option 上设了 `aria-selected={i === activeIndex}`，
 * 但 CSS 里对 `aria-selected` 零命中（构建产物 count=0）—— 语义有，视觉没有。
 *
 * 实测（Playwright）：按两次 ArrowDown，`aria-selected` 正确从第 1 项移到第 3 项，
 * 而三项的 `backgroundColor` 全是 `rgba(0,0,0,0)`、`outline` 全是 `none`。
 * 键盘用户看不到自己在哪一项。底部提示写着「↑↓ 选择」，读屏能收到，视觉收不到。
 *
 * 修法：选中态同时走 ARIA 属性选择器与显式类名 —— 两者都覆盖，
 * 因为 `aria-selected:bg-*` 依赖 Tailwind 的 aria 变体，而显式类名不依赖。
 */
import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

const PALETTE = readFileSync(path.resolve(process.cwd(), "src/components/command-palette.tsx"), "utf8")
  .replace(/\/\*[\s\S]*?\*\//g, "")
  .replace(/^\s*\/\/.*$/gm, "");

/** 取出 `role="option"` 那个 button 的开标签（含 className）。 */
function optionOpenTag(): string {
  const anchor = PALETTE.indexOf('role="option"');
  expect(anchor, "找不到 role=option").toBeGreaterThan(-1);
  const open = PALETTE.lastIndexOf("<button", anchor);
  let depth = 0;
  let quote: string | null = null;
  for (let i = open; i < PALETTE.length; i++) {
    const ch = PALETTE[i]!;
    if (quote) {
      if (ch === quote) quote = null;
      continue;
    }
    if (ch === '"' || ch === "'" || ch === "`") {
      quote = ch;
      continue;
    }
    if (ch === "{") depth++;
    else if (ch === "}") depth--;
    else if (ch === ">" && depth === 0) return PALETTE.slice(open, i + 1);
  }
  throw new Error("option 的 <button> 开标签没有闭合");
}

describe("option 选中态有视觉反馈（F2）", () => {
  const tag = optionOpenTag();

  it("aria-selected 仍保留（读屏语义不丢）", () => {
    expect(tag).toContain("aria-selected={i === activeIndex}");
  });

  it("选中态走 aria-selected 变体", () => {
    expect(tag, "缺少 aria-selected: 视觉样式").toMatch(/aria-selected:/);
  });

  it("aria-selected 变体给的是可见底色（不是透明 / none）", () => {
    const match = tag.match(/aria-selected:(bg-[a-z-]+)/);
    expect(match, "aria-selected 变体必须改底色").not.toBeNull();
    expect(match![1]).not.toMatch(/transparent|none/);
  });

  it("未选中态不残留选中底色（默认无底色，靠变体加）", () => {
    // 先把 aria-selected: 变体的整个 token 剥掉，再看默认态有没有常驻底色。
    const bare = tag.replace(/aria-selected:[\w-]+/g, "");
    expect(bare, "默认态不应带常驻底色").not.toMatch(/(?:^|[\s"])bg-[a-z]/);
  });

  it("鼠标悬停不另画一层底色（悬停已同步 activeIndex，选中态只有一处来源）", () => {
    // 两个高亮来源会同时点亮两项（鼠标停在一项上、键盘移到另一项）。
    expect(tag, "悬停不应再改底色").not.toMatch(/hover:bg-/);
  });
});

describe("键盘选中与鼠标悬停不打架（F2）", () => {
  it("onMouseEnter 仍同步 activeIndex（鼠标移动时选中项跟着走）", () => {
    expect(PALETTE).toMatch(/onMouseEnter=\{\(\) => setActiveIndex\(i\)\}/);
  });

  it("option 仍可聚焦但不自绘焦点环（焦点在 input 上，靠 activedescendant）", () => {
    const tag = optionOpenTag();
    expect(tag).toContain("focus-visible:outline-none");
  });
});
