/** 列表重排动画（F17）回归。
 *
 * F17：tasks 页展开一行时，下面的行被瞬间推开（实测后续行 y 从 539 直接变 706，
 * 中间没有一帧过渡；CDP Animation 事件 0 个）。审美报告
 * （docs/report/深度审美报告-记忆治理台-2026-09.md S5）要求「150ms ease-out
 * 高度动画」，一直没实现。
 *
 * 现在只有一层动画：详情区高度用 CSS grid-template-rows 0fr → 1fr（不测高）。
 *
 * **FLIP 已删**：旧实现叠了第二层 FLIP（useFlipList），但它测的是 grid 过渡
 * 的**第一帧**（详情区还没收缩），于是算出 dy=202 并把下一行「拉回原位」——
 * 此时目标行还没收缩，视觉上两行重叠 202px。实测（逐帧采样）：
 *   收起时 t=74ms  gap=-202  t=79ms gap=-202（transform 只存活一帧）
 *   展开时 styleMutations=0（FLIP 根本没介入）
 * 也就是说 FLIP 造成的是「收起时内容重叠 ~150ms、展开时无动画」的不对称。
 *
 * 删掉后实测（同样逐帧采样）：
 *   展开 nextTop 555 → 758（约 120ms 平滑），gap 恒为 0
 *   收起 nextTop 758 → 555（约 120ms 平滑），gap 恒为 0
 * grid 过渡本身就已经在推移后续行 —— 第二层是重复且有害的。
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
const CSS = code("src/index.css");

describe("重排动画只有一层（FLIP 已删，F17）", () => {
  it("tasks 页不再挂 FLIP", () => {
    expect(TASKS).not.toMatch(/useFlipList/);
    expect(TASKS).not.toMatch(/use-flip-list/);
  });

  it("FLIP 模块已从仓库移除", () => {
    // 保留文件会让人以为它还在生效 —— 它测的是 grid 过渡的第一帧，
    // 只会制造重叠。钉住它不再回来。
    expect(() => src("src/lib/use-flip-list.ts")).toThrow();
  });

  it("行上不再有 data-flip-key", () => {
    expect(TASKS).not.toMatch(/data-flip-key/);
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
  it("reduced-motion 块压掉 transition-duration", () => {
    const start = CSS.indexOf("@media (prefers-reduced-motion: reduce)");
    expect(start, "缺少 prefers-reduced-motion media block").toBeGreaterThan(-1);
    const block = CSS.slice(start, start + 800);
    expect(block).toMatch(/transition-duration:\s*0\.01ms\s*!important/);
  });
});
