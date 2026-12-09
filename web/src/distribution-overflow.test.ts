/** 分布条与定义列表在 200% 字号下不横向溢出（E2 续）回归。
 *
 * 实测（1280px 视口 + 根字号 200%）：`docScrollW 1396 > clientW 1280`，
 * 11 个溢出元素全部来自 `DistributionBars` 与 `Row` 里的固定列宽：
 *   - `w-20`（80px）装不下 `1,234 (56%)`（需 72px @ 2x 字号）
 *   - `w-24`（96px）标签列同理
 *
 * 修法：固定宽度改 min-width + 允许收缩 / 换行。
 * WCAG 1.4.4 要求文字放大到 200% 不丢失内容、不出现横向滚动。
 */
import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

const OVERVIEW = readFileSync(path.resolve(process.cwd(), "src/pages/overview.tsx"), "utf8")
  .replace(/\/\*[\s\S]*?\*\//g, "")
  .replace(/^\s*\/\/.*$/gm, "");
// DistributionBars 已从 overview.tsx 抽到 components/distribution-bars.tsx（拆文件）
const DISTRIBUTION = readFileSync(
  path.resolve(process.cwd(), "src/components/distribution-bars.tsx"),
  "utf8",
)
  .replace(/\/\*[\s\S]*?\*\//g, "")
  .replace(/^\s*\/\/.*$/gm, "");

describe("分布条列宽不锁死（E2 续）", () => {
  it("数值列不用固定 w-20（200% 字号下装不下）", () => {
    // 旧实现：className="w-20 text-right font-mono text-xs tabular-nums ..."
    expect(OVERVIEW).not.toMatch(/className="w-20 text-right/);
  });

  it("标签列不用固定 w-24", () => {
    // 旧实现：className="w-24 shrink-0 text-xs text-foreground-muted"
    expect(OVERVIEW).not.toMatch(/className="w-24 shrink-0/);
  });

  it("数值列改用 min-w（可增长，不锁死）", () => {
    expect(DISTRIBUTION).toMatch(/min-w-\[?\d+(\.\d+)?(ch|rem)\]?[^"]*text-right/);
  });

  it("标签列改用 min-w + shrink-0（不被挤压，但可按内容增长）", () => {
    expect(DISTRIBUTION).toMatch(/min-w-\[?\d+(\.\d+)?(ch|rem)\]?[^"]*shrink-0/);
  });

  it("分布条行允许换行（极端字号下不硬挤）", () => {
    // 行的 flex 容器要能 wrap，否则 min-w 也会把整行撑出视口
    expect(DISTRIBUTION).toMatch(/flex flex-wrap|flex-wrap/);
  });
});
