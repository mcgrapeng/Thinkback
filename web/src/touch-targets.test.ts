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

  it("筛选「清空」按钮有 ≥44px 的命中区（旧实现是纯文字按钮，实测约 16px）", () => {
    // 纯文字按钮没有 min-h-11 / size-11 / .touch-target 任一标记 —— 而
    // touch-targets.test.ts 原来只扫带 .touch-target 或 Button 组件的元素，
    // 所以这类按钮完全逃过检查。断言的是「清空」这个具体控件。
    const memories = src("src/pages/memories.tsx");
    const clearButton = memories.match(
      /onClick=\{clearFilters\}[\s\S]{0,400}?className="([^"]+)"/,
    )?.[1] ?? "";
    expect(clearButton, "找不到「清空」按钮的 className").not.toBe("");
    expect(clearButton, "「清空」按钮命中区不足 44px").toMatch(/min-h-11|min-h-\[44px\]|size-11/);
  });

  it("ⓘ 提示触发器有 ≥44px 的热区（size-11 + touch-target，不侵占邻居）", () => {
    // 旧实现：inline-flex size-3.5（14×14px）。
    // 注意 box-sizing: border-box —— size-3.5 + p-4 会被夹到 32px，padding 吃掉固定尺寸，
    // 所以必须用 min-h-11 / min-w-11 显式声明 44px（实测踩过这个坑）。
    //
    // 「负 margin 抵消占位」这条已废除：`-m-4` 让元素**本体的盒子**变大，
    // 于是它占布局空间并抢走邻居的点击。实测（9×9 点阵 elementFromPoint）：
    //   - /govern 「用户 ID 字段说明」被自己的输入框抢走 19%
    //   - /tasks  任务 ID 复制按钮被相邻的「重试 N」徽章抢走 20%
    //   - /memories 行首 checkbox 被 section-label 抢走 7%
    // 现在改成 size-11（本体 44px，不占额外布局）+ .touch-target
    // （触屏上用 ::after 纵向补足命中高度，桌面不扩展）。
    for (const [name, source] of [
      ["memory-detail", MEMORY_DETAIL],
      ["audit", AUDIT],
      ["govern", GOVERN_PARTS],
    ] as const) {
      const trigger = source.match(/className="[^"]*rounded-full[^"]*"/)?.[0] ?? "";
      expect(trigger, `${name} 找不到 ⓘ 触发器`).not.toBe("");
      expect(trigger, `${name} ⓘ 触发器缺少 44px 热区`).toMatch(/size-11/);
      expect(trigger, `${name} ⓘ 触发器缺少 touch-target 类`).toMatch(/touch-target/);
      // 不能再有负 margin —— 那正是抢占邻居热区的成因
      expect(trigger, `${name} ⓘ 触发器不应再用负 margin 扩热区`).not.toMatch(/-m-\d/);
      // 不能再有固定 size-*，否则 border-box 下会夹住热区
      expect(trigger, `${name} ⓘ 触发器不应再用固定 size-*`).not.toMatch(/size-3\.5/);
    }
  });

  it("Sheet 关闭按钮有 ≥44px 热区", () => {
    // 旧实现：图标 size-4（16×16px）。
    const closeBtn = SHEET.match(/<SheetPrimitive\.Close[^>]*>/)?.[0] ?? "";
    expect(closeBtn).not.toBe("");
    expect(closeBtn).toMatch(/size-11/);
    expect(closeBtn).toMatch(/touch-target/);
    expect(closeBtn).not.toMatch(/-m-\d/);
  });

  it(".touch-target 工具类存在，且只在触屏扩展命中区", () => {
    expect(CSS).toMatch(/\.touch-target\s*\{/);
    // 扩展必须在 @media (pointer: coarse) 内 —— 桌面鼠标不需要 44px，
    // 而扩展本身就是抢占邻居热区的行为。
    const block = CSS.match(/@media\s*\(pointer:\s*coarse\)\s*\{[\s\S]*?\n\s{2}\}/)?.[0] ?? "";
    expect(block, "找不到 @media (pointer: coarse) 块").not.toBe("");
    expect(block).toMatch(/\.touch-target::after/);
  });

  it("全站不再有负 margin 扩热区的写法", () => {
    // 负 margin 扩热区 = 抢邻居点击。这条守住它不再回来。
    for (const [name, source] of [
      ["memory-detail", MEMORY_DETAIL],
      ["audit", AUDIT],
      ["govern", GOVERN_PARTS],
      ["tasks", src("src/pages/tasks.tsx")],
      ["memories", src("src/pages/memories.tsx")],
      ["sheet", SHEET],
    ] as const) {
      expect(source, `${name} 仍在用负 margin 扩热区`).not.toMatch(/className="[^"]*-m-\d[^"]*"/);
    }
  });
});
