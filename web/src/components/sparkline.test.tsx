/** Sparkline 响应式宽度（E2 续）回归。
 *
 * 真实溢出源不是 hero 数字（clamp 后 48px / 242px，装得下），而是这个组件：
 * `<svg width={260} viewBox="0 0 260 48">` 用硬属性宽度。375px 视口下它撑到
 * right=434，导致 `docScrollW 434 > clientW 375` 横向溢出（实测定位到 svg 本身）。
 *
 * 修法：SVG 改为 `width: 100%` + `max-width: <width>px`，viewBox 保留负责等比缩放。
 * 桌面下宽度不超过原值（视觉不回归），窄屏下跟着容器收缩。
 */
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { Sparkline } from "./sparkline";

function svgOf(): SVGSVGElement {
  return screen.getByRole("img") as unknown as SVGSVGElement;
}

describe("Sparkline 不撑破容器（E2）", () => {
  it("不再用硬 width 属性（那会无视容器宽度）", () => {
    render(<Sparkline data={[1, 2, 3]} width={260} height={48} ariaLabel="t" />);
    const svg = svgOf();
    expect(svg.getAttribute("width")).toBeNull();
  });

  it("viewBox 保留（等比缩放的依据）", () => {
    render(<Sparkline data={[1, 2, 3]} width={260} height={48} ariaLabel="t" />);
    expect(svgOf().getAttribute("viewBox")).toBe("0 0 260 48");
  });

  it("样式里宽度是 100% 且有 max-width 上限", () => {
    render(<Sparkline data={[1, 2, 3]} width={260} height={48} ariaLabel="t" />);
    const svg = svgOf();
    expect(svg.style.width).toBe("100%");
    expect(svg.style.maxWidth).toBe("260px");
  });

  it("高度随宽度等比缩放（不压扁圆点）", () => {
    render(<Sparkline data={[1, 2, 3]} width={260} height={48} ariaLabel="t" />);
    const svg = svgOf();
    // 不设 preserveAspectRatio="none"：那会把末端圆点压成椭圆。
    expect(svg.getAttribute("preserveAspectRatio")).toBeNull();
    expect(svg.style.height).toBe("auto");
  });

  it("不同 width 参数各自生效", () => {
    for (const width of [120, 180, 260]) {
      const { unmount } = render(
        <Sparkline data={[1, 2, 3]} width={width} height={28} ariaLabel={`t${width}`} />,
      );
      expect(svgOf().style.maxWidth).toBe(`${width}px`);
      expect(svgOf().getAttribute("viewBox")).toBe(`0 0 ${width} 28`);
      unmount();
    }
  });

  it("数据不足 2 点时仍返回 null（不回归）", () => {
    const { container } = render(<Sparkline data={[1]} ariaLabel="t" />);
    expect(container).toBeEmptyDOMElement();
  });

  it("aria-label 仍是可访问名称（不回归）", () => {
    render(<Sparkline data={[1, 2, 3]} ariaLabel="过去 24h 趋势" />);
    expect(screen.getByRole("img", { name: "过去 24h 趋势" })).toBeInTheDocument();
  });
});
