/** 触屏适配（D11 / D12）回归。
 *
 * D11：49 处 `hover:` 无一包在 `@media (hover: hover)` 里（实测 grep = 0）。
 *   触屏上点击后 hover 态「粘住」不消失：`row-hover-warm` 的浅米底会一直留在
 *   刚点过的行上，直到点别处。
 *
 * D12：主要操作按钮 `size="sm"` 是 h-8（32px），`ⓘ` 提示触发器 14×14px，
 *   Sheet 关闭按钮 16×16px —— 远低于 44px 触达指引（实测）。
 */
import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

function src(rel: string): string {
  return readFileSync(path.resolve(process.cwd(), rel), "utf8");
}

const CSS = src("src/index.css");
const BUTTON = src("src/components/ui/button.tsx");
const SHEET = src("src/components/ui/sheet.tsx");
// ⓘ 触发器现在在 memory-detail.tsx 的 Field 组件里（从 pages/memories.tsx 抽出）
const MEMORY_DETAIL = src("src/components/memory-detail.tsx");
const AUDIT = src("src/pages/audit.tsx");
// FormField 已从 pages/govern.tsx 抽到 components/govern-parts.tsx（拆文件）
const GOVERN_PARTS = src("src/components/govern-parts.tsx");

describe("hover 只在真悬停设备上生效（D11）", () => {
  it("CSS 里有 (hover: hover) 媒体查询", () => {
    expect(CSS).toMatch(/@media\s*\(hover:\s*hover\)/);
  });

  it("row-hover-warm 的 :hover 规则被 (hover: hover) 包住", () => {
    const hoverRule = CSS.match(/\.row-hover-warm:hover\s*\{[^}]*\}/)?.[0] ?? "";
    expect(hoverRule).not.toBe("");
    // 找到该规则所在位置，确认它在 media block 内
    const ruleIndex = CSS.indexOf(hoverRule);
    const mediaIndex = CSS.lastIndexOf("@media (hover: hover)", ruleIndex);
    expect(mediaIndex, "row-hover-warm:hover 必须在 @media (hover: hover) 之内").toBeGreaterThan(-1);
  });
});

describe("触达尺寸 ≥44px（D12）", () => {
  it("Button 的 sm 变体在触屏上升到 44px", () => {
    // 旧实现：sm: "h-8 px-3 text-xs"（32px）
    expect(BUTTON).not.toMatch(/sm:\s*"h-8 px-3 text-xs"/);
    // 触屏用 min-h-11 覆盖，鼠标保持 h-8 的紧凑视觉
    expect(BUTTON).toMatch(/min-h-11|min-h-\[44px\]/);
  });

  it("ⓘ 提示触发器有 ≥44px 的热区（min-size 声明，负 margin 抵消占位）", () => {
    // 旧实现：inline-flex size-3.5（14×14px）。
    // 注意 box-sizing: border-box —— size-3.5 + p-4 会被夹到 32px，padding 吃掉固定尺寸，
    // 所以必须用 min-h-11 / min-w-11 显式声明 44px（实测踩过这个坑）。
    for (const [name, source] of [
      ["memory-detail", MEMORY_DETAIL],
      ["audit", AUDIT],
      ["govern", GOVERN_PARTS],
    ] as const) {
      const trigger = source.match(/className="[^"]*rounded-full[^"]*"/)?.[0] ?? "";
      expect(trigger, `${name} 找不到 ⓘ 触发器`).not.toBe("");
      expect(trigger, `${name} ⓘ 触发器缺少 44px 热区`).toMatch(/min-h-11/);
      expect(trigger, `${name} ⓘ 触发器缺少 44px 热区`).toMatch(/min-w-11/);
      expect(trigger, `${name} ⓘ 触发器必须用负 margin 抵消占位`).toMatch(/-m-4/);
      // 不能再有固定 size-*，否则 border-box 下会夹住热区
      expect(trigger, `${name} ⓘ 触发器不应再用固定 size-*`).not.toMatch(/size-3\.5/);
    }
  });

  it("Sheet 关闭按钮有 ≥44px 热区", () => {
    // 旧实现：图标 size-4（16×16px）。
    const closeBtn = SHEET.match(/<SheetPrimitive\.Close[^>]*>/)?.[0] ?? "";
    expect(closeBtn).not.toBe("");
    expect(closeBtn).toMatch(/min-h-11/);
    expect(closeBtn).toMatch(/min-w-11/);
    expect(closeBtn).toMatch(/-m-4/);
  });
});
