/** 列表重排动画（F17）回归。
 *
 * F17：tasks 页展开一行时，下面的行被瞬间推开（实测后续行 y 从 539 直接变 706，
 * 中间没有一帧过渡；CDP Animation 事件 0 个）。审美报告
 * （docs/report/深度审美报告-记忆治理台-2026-09.md S5）要求「150ms ease-out
 * 高度动画」，一直没实现。
 *
 * 现在两层动画：
 *   1. 详情区高度：CSS grid-template-rows 0fr → 1fr（不测高）
 *   2. 后续行位移：FLIP（useFlipList），只动 transform
 *
 * 本测试钉住实现结构与动效约束；实际位移效果由 Playwright 实测验证
 * （web/src/ 下的 vitest 跑不了真实布局）。
 */
import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

function src(rel: string): string {
  return readFileSync(path.resolve(process.cwd(), rel), "utf8");
}

function code(rel: string): string {
  return src(rel)
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/\/\/[^\n]*/g, "");
}

const TASKS = code("src/pages/tasks.tsx");
const FLIP = code("src/lib/use-flip-list.ts");
const CSS = code("src/index.css");

describe("FLIP hook 的实现约束（F17）", () => {
  it("只动 transform（不碰 top / left / height —— 那些会触发重排）", () => {
    // FLIP 只设置 transform
    expect(FLIP).toMatch(/el\.style\.transform\s*=/);
    expect(FLIP).not.toMatch(/el\.style\.(top|left|bottom|right|marginTop|height)\s*=/);
  });

  it("过渡时长与缓动走 CSS token（不写毫秒字面量）", () => {
    expect(FLIP).toContain("var(--duration-base)");
    expect(FLIP).toContain("var(--ease-out)");
    expect(FLIP).not.toMatch(/transform[^;]*\d+ms/);
  });

  it("尊重 prefers-reduced-motion（禁用时不播位移动画）", () => {
    expect(FLIP).toMatch(/prefers-reduced-motion/);
    // reduced 时直接返回，不进入 Invert / Play
    expect(FLIP).toMatch(/if \(reduced\) return;/);
  });

  it("新出现的元素不参与 FLIP（入场动画归项目另行决策）", () => {
    expect(FLIP).toMatch(/before === undefined \|\| after === undefined/);
  });

  it("过渡结束后清理内联样式（有兜底定时器）", () => {
    expect(FLIP).toMatch(/transitionend/);
    expect(FLIP).toMatch(/setTimeout\(cleanup/);
    expect(FLIP).toMatch(/removeProperty\("transform"\)/);
  });
});

describe("tasks 页挂上 FLIP（F17）", () => {
  it("列表容器有 ref 且传给 useFlipList", () => {
    expect(TASKS).toMatch(/useFlipList\(listRef/);
    expect(TASKS).toMatch(/ref=\{listRef\}/);
  });

  it("每一行带 data-flip-key（FLIP 靠它匹配前后位置）", () => {
    expect(TASKS).toMatch(/data-flip-key=\{task\.task_id\}/);
  });

  it("FLIP 的触发条件是展开状态（只有展开 / 收起会改变行位置）", () => {
    expect(TASKS).toMatch(/useFlipList\(listRef, \[expanded\]\)/);
  });

  it("行上仍不挂入场动画（逐条 stagger 会让末行近 0.8s 不可见）", () => {
    // 行 class 里不应出现 animate-* / stagger
    const li = TASKS.match(/<li[\s\S]{0,400}?>/)?.[0] ?? "";
    expect(li).not.toMatch(/animate-/);
    expect(li).not.toMatch(/stagger/);
  });
});

describe("详情区高度动画（F17）", () => {
  it("用 grid-template-rows 0fr / 1fr（不测高，不需要 JS）", () => {
    expect(TASKS).toMatch(/grid-rows-\[1fr\]/);
    expect(TASKS).toMatch(/grid-rows-\[0fr\]/);
  });

  it("内层 overflow-hidden（grid 行高过渡才有裁剪效果）", () => {
    expect(TASKS).toMatch(/overflow-hidden/);
  });

  it("收起态对辅助技术隐藏（aria-hidden）", () => {
    expect(TASKS).toMatch(/aria-hidden=\{!expanded\}/);
  });

  it("高度过渡的时长与缓动走 token", () => {
    expect(TASKS).toMatch(/duration-\[var\(--duration-base\)\]/);
    expect(TASKS).toMatch(/ease-\[var\(--ease-out\)\]/);
  });

  it("没有硬编码毫秒时长", () => {
    const durations = [...TASKS.matchAll(/duration-\[(\d+)ms\]/g)].map((m) => m[1]);
    expect(durations, `仍硬编码时长: ${durations.join(", ")}`).toEqual([]);
  });
});

describe("reduced-motion 覆盖新增动画（F17）", () => {
  it("reduced-motion 块压掉 transition-duration（FLIP 用内联 transition）", () => {
    const start = CSS.indexOf("@media (prefers-reduced-motion: reduce)");
    expect(start, "缺少 prefers-reduced-motion media block").toBeGreaterThan(-1);
    const block = CSS.slice(start, start + 800);
    expect(block).toMatch(/transition-duration:\s*0\.01ms\s*!important/);
  });
});
