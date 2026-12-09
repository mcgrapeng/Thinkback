/** reduced-motion 完整性（D1）回归。
 *
 * 旧实现的 media block 只把 `animation-duration` 压到 0.01ms，**没管
 * `animation-delay`**。入场动画用 `animation-fill-mode: both`，延迟期间套用
 * 0% 关键帧（opacity: 0），于是：
 *
 *   - 正常模式：列表最后一行（delay 1.96s）有 ~2s 不可见（这是设计意图，可争论）
 *   - reduced-motion：同样的 1.87s 空白 —— 恰恰是对动效敏感的用户拿到了更长的空白
 *     （实测：reduce 下 lastOp "0" 持续 19/40 个采样，跨度 1874ms，与正常模式 1878ms 相同）
 *
 * 修法：reduced-motion 下 delay 也归零，动画直接落到终态。
 */
import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

const CSS = readFileSync(path.resolve(process.cwd(), "src/index.css"), "utf8");

function reducedMotionBlock(): string {
  const start = CSS.indexOf("@media (prefers-reduced-motion: reduce)");
  expect(start, "缺少 prefers-reduced-motion media block").toBeGreaterThan(-1);
  // 从 media 起点做括号配对，取整块
  let depth = 0;
  let i = CSS.indexOf("{", start);
  const open = i;
  for (; i < CSS.length; i++) {
    if (CSS[i] === "{") depth++;
    else if (CSS[i] === "}") {
      depth--;
      if (depth === 0) break;
    }
  }
  return CSS.slice(open, i + 1);
}

describe("reduced-motion 完整性（D1）", () => {
  const block = reducedMotionBlock();

  it("覆盖 animation-duration", () => {
    expect(block).toMatch(/animation-duration:\s*0\.01ms\s*!important/);
  });

  it("覆盖 animation-delay —— 延迟期间的 opacity:0 是空白屏的根因", () => {
    expect(block).toMatch(/animation-delay:\s*0s?\s*!important|animation-delay:\s*0(?:ms)?\s*!important/);
  });

  it("覆盖 transition-delay", () => {
    expect(block).toMatch(/transition-delay:\s*0s?\s*!important|transition-delay:\s*0(?:ms)?\s*!important/);
  });

  it("覆盖 transition-duration", () => {
    expect(block).toMatch(/transition-duration:\s*0\.01ms\s*!important/);
  });

  it("覆盖 scroll-behavior", () => {
    expect(block).toMatch(/scroll-behavior:\s*auto\s*!important/);
  });

  it("选择器覆盖伪元素（::before / ::after 也带动画）", () => {
    expect(block).toContain("*::before");
    expect(block).toContain("*::after");
  });
});
