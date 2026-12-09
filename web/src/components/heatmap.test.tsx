/** Heatmap 回归：A1 缺字段降级 + A6 零值编码。
 *
 * A1：真实后端 `/admin/api/overview` 的 metrics.snapshot() 只返回 {count, per_minute}，
 *   全仓库没有任何 Python 代码产出 timeline（只有 vite-mock-plugin 有）。旧实现
 *   `data.slice(...)` 对 undefined 直接抛 TypeError → 路由级 CatchBoundary 吃掉整个
 *   应用外壳（导航 / 主题切换 / 跳到主内容全部消失）。
 *
 * A6：旧实现的类名顺序是 `v === 0 ? "bg-background-muted" : "bg-info"` 后面再无条件
 *   拼上 `cellClassName`（调用方传 "bg-success"）。twMerge 判定后者胜出，零值格的灰底
 *   被删掉 → 60 格全部同色，「0 次」和「1 次」视觉上无法区分。
 *
 * 断言落在 class 名与 inline style 上（jsdom 不计算 Tailwind 的实际颜色）。
 */
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Heatmap } from "./heatmap";

describe("Heatmap 缺字段降级（A1）", () => {
  it("data 为 undefined 时渲染 emptyHint，不抛错", () => {
    // 故意传 undefined：模拟真实后端缺失 timeline
    expect(() =>
      render(<Heatmap data={undefined as unknown as number[]} emptyHint="过去 5min 无数据" />),
    ).not.toThrow();
    expect(screen.getByText("过去 5min 无数据")).toBeInTheDocument();
  });

  it("data 为空数组时渲染 emptyHint，不渲染网格", () => {
    render(<Heatmap data={[]} emptyHint="空" />);
    expect(screen.getByText("空")).toBeInTheDocument();
    expect(screen.queryByRole("img")).not.toBeInTheDocument();
  });

  it("data 正常时仍渲染 rows*cols 个单元格", () => {
    render(<Heatmap data={[1, 2, 3]} rows={2} cols={3} ariaLabel="测试热力图" />);
    expect(screen.getByRole("img", { name: "测试热力图" }).children).toHaveLength(6);
  });
});

describe("Heatmap 零值编码（A6）", () => {
  it("零值格保留 bg-background-muted，不被 cellClassName 覆盖", () => {
    render(<Heatmap data={[0, 5]} rows={1} cols={2} cellClassName="bg-success" ariaLabel="h" />);
    const grid = screen.getByRole("img", { name: "h" });
    const [zeroCell, filledCell] = Array.from(grid.children) as HTMLElement[];

    expect(zeroCell!.className).toContain("bg-background-muted");
    expect(zeroCell!.className).not.toContain("bg-success");
    expect(zeroCell!.className).not.toContain("bg-info");
    // 零值格不走 opacity 编码
    expect(zeroCell!.getAttribute("style")).toBeNull();

    expect(filledCell!.className).toContain("bg-success");
  });

  it("非零格使用 cellClassName，并按强度设 opacity", () => {
    render(<Heatmap data={[0, 5]} rows={1} cols={2} cellClassName="bg-success" ariaLabel="h" />);
    const filledCell = screen.getByRole("img", { name: "h" }).children[1] as HTMLElement;

    expect(filledCell.className).toContain("bg-success");
    expect(filledCell.className).not.toContain("bg-background-muted");
    // max = 5 → intensity 1 → opacity 0.15 + 1 * 0.85 = 1
    expect(filledCell.style.opacity).toBe("1");
  });

  it("不传 cellClassName 时非零格回落到 bg-info", () => {
    render(<Heatmap data={[3]} rows={1} cols={1} ariaLabel="h" />);
    const cell = screen.getByRole("img", { name: "h" }).children[0] as HTMLElement;
    expect(cell.className).toContain("bg-info");
  });

  it("全零数据时所有格都是零值编码", () => {
    render(
      <Heatmap data={[0, 0, 0, 0]} rows={1} cols={4} cellClassName="bg-success" ariaLabel="h" />,
    );
    const cells = Array.from(
      screen.getByRole("img", { name: "h" }).children,
    ) as HTMLElement[];
    for (const cell of cells) {
      expect(cell.className).toContain("bg-background-muted");
      expect(cell.className).not.toContain("bg-success");
    }
  });
});
