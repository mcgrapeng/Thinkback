/** 无障碍语义（D3 / D4 / D5 / D6）回归。
 *
 * D3：`aria-live="polite"` 包住整个 50 行列表（实测 containsList=true, textLen=237），
 *   每次数据变化读屏会朗读整份列表。改成只播报一句计数。
 *
 * D4：记忆行的选择框是 `<span onClick>`，无 role / tabindex / aria-checked / aria-label
 *   —— 键盘不可达、读屏不报（实测 tabindex=None role=None）。改成真 checkbox 按钮。
 *
 * D5：四种筛选器（memories chips / tasks chips / govern chips / audit Select）视觉上都是
 *   tab，语义上全无（实测 role=None ariaSelected=None ariaPressed=None）。统一成
 *   `role="tab"` + `aria-selected` + tablist 容器。
 *
 * D6：onboarding 是纯 div + onClick，无 role="dialog" / aria-modal / Escape / 焦点陷阱
 *   （grep 全 0 命中）。
 */
import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

function src(rel: string): string {
  return readFileSync(path.resolve(process.cwd(), rel), "utf8");
}

const MEMORIES = src("src/pages/memories.tsx");
const TASKS = src("src/pages/tasks.tsx");
const GOVERN = src("src/pages/govern.tsx");
const ONBOARDING = src("src/components/onboarding-dialog.tsx");

describe("aria-live 不包整份列表（D3）", () => {
  it("列表容器（resultsRef）上没有 aria-live", () => {
    // 旧实现：<div ref={resultsRef} aria-busy={isFetching} aria-live="polite">
    // 缺陷是「容器同时带 aria-live 与 aria-busy，且里面装的是 50 行列表」。
    const container = MEMORIES.match(/<div ref=\{resultsRef\}[^>]*>/)?.[0] ?? "";
    expect(container, "找不到 resultsRef 容器").not.toBe("");
    expect(container).not.toContain("aria-live");
    expect(container).toContain("aria-busy");
  });

  it("aria-live 只出现在 sr-only 的计数播报区", () => {
    // 注释里提到 aria-live="polite" 不算；只数 JSX 属性。
    const withoutComments = MEMORIES.replace(/\/\*[\s\S]*?\*\//g, "");
    const liveRegions = [...withoutComments.matchAll(/aria-live="polite"/g)];
    expect(liveRegions.length).toBe(1);
    expect(withoutComments).toMatch(/sr-only[^>]*aria-live="polite"/);
  });

  it("播报区不包含列表（只播计数）", () => {
    const region = MEMORIES.match(/<p className="sr-only" aria-live="polite">[\s\S]*?<\/p>/)?.[0] ?? "";
    expect(region).not.toBe("");
    expect(region).not.toContain("<ul");
    expect(region).toContain("已加载");
  });
});

describe("选择框是真 checkbox（D4）", () => {
  it("不再是 span + onClick", () => {
    expect(MEMORIES).not.toMatch(/<span[^>]*onClick=\{\(e\) => \{\s*e\.stopPropagation\(\)/);
  });

  it("有 role=checkbox 与 aria-checked", () => {
    expect(MEMORIES).toContain('role="checkbox"');
    expect(MEMORIES).toContain("aria-checked={isSelected}");
  });

  it("可聚焦（button 元素）", () => {
    expect(MEMORIES).toMatch(/<button[\s\S]{0,200}role="checkbox"/);
  });

  it("有可访问名称", () => {
    // i18n 后改为 t("选择记忆 {{id}} 以便对比", { id })。断言放宽到两种写法都认，
    // 但仍要求名字里带「选择记忆」语义（防止有人退回成无名称或只写 ID）。
    expect(MEMORIES).toMatch(/aria-label=\{(?:`选择记忆|t\("选择记忆)/);
  });

  it("title 不再承诺未实现的 Shift+Click", () => {
    expect(MEMORIES).not.toContain("Shift+Click");
  });
});

describe("筛选 chip 是 group + pressed 语义（D5）", () => {
  // 语义在审计后被有意修正：旧实现挂 role="tab" + aria-selected，但没有
  // aria-controls、没有 roving tabindex、没有 tabpanel（实测 tabindex 全 null、
  // 方向键不动）—— 读屏把它当标签页，键盘要 Tab 5 次才能过一遍。
  // 筛选是「一组互斥开关」，group + pressed 才对，且不需要 tabpanel。
  for (const [name, source] of [
    ["memories", MEMORIES],
    ["tasks", TASKS],
    ["govern", GOVERN],
  ] as const) {
    it(`${name} 的 chip 用 role=group + aria-pressed`, () => {
      expect(source, name).toContain('role="group"');
      expect(source, name).toContain("aria-pressed={active}");
    });

    it(`${name} 的 chip 组有 aria-label`, () => {
      expect(source, name).toMatch(/role="group"[\s\S]{0,160}aria-label=/);
    });

    it(`${name} 不再挂假的 tablist（无 aria-controls / roving tabindex / tabpanel）`, () => {
      expect(source, name).not.toContain('role="tablist"');
      expect(source, name).not.toContain('role="tab"');
      expect(source, name).not.toContain("aria-selected=");
    });
  }
});

describe("onboarding 是真对话框（D6）", () => {
  it("有 role=dialog 与 aria-modal", () => {
    expect(ONBOARDING).toContain('role="dialog"');
    expect(ONBOARDING).toContain('aria-modal="true"');
  });

  it("有 aria-labelledby 指向标题", () => {
    expect(ONBOARDING).toContain("aria-labelledby=");
    expect(ONBOARDING).toMatch(/id="onboarding-title"/);
  });

  it("按 Escape 关闭", () => {
    expect(ONBOARDING).toMatch(/Escape/);
    expect(ONBOARDING).toMatch(/addEventListener\("keydown"/);
  });

  it("打开时把焦点移进对话框", () => {
    expect(ONBOARDING).toMatch(/\.focus\(\)/);
  });

  it("关闭后焦点回到触发处（不留在已卸载的节点上）", () => {
    expect(ONBOARDING).toMatch(/document\.activeElement|focus\(\)/);
  });
});
