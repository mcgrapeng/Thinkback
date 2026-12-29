/** 队列水位量表（QueueMeter）行为回归。
 *
 * 背景：System Pulse 的 L3 QUEUE 原来只有一句「已用 5%」和绝对分数 47/1000。
 * 读者无法判断水位线在哪 —— 47 安全，那 947 呢？同一张卡长得一样。
 *
 * 关键设计约束（两条，都是踩过的坑）：
 *  1. 不能用填充条。5% × 274px 轨道 = 14px 的一截，低水位下几乎不可见 ——
 *     而低水位恰恰是最常见状态，那样量表退化成装饰，数字仍承担全部信息。
 *     仓库既有判断一致（分布条在真实数据下 9/18 条 < 4px 宽）。
 *     所以用「指针 + 刻度」：指针在任何水位下都看得见。
 *  2. 指针不能跑出轨道：并发写入可能超过 max_pending_tasks，宽度必须夹在 0–100。
 */

import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { QueueMeter } from "@/components/queue-meter";

describe("QueueMeter 水位指针", () => {
  it("role=meter 且带完整的无障碍数值", () => {
    render(<QueueMeter pct={47} level="ok" />);
    const meter = screen.getByRole("meter");
    expect(meter).toHaveAccessibleName("队列水位");
    expect(meter).toHaveAttribute("aria-valuemin", "0");
    expect(meter).toHaveAttribute("aria-valuemax", "100");
    expect(meter).toHaveAttribute("aria-valuenow", "47");
    expect(meter).toHaveAttribute("aria-valuetext", expect.stringContaining("47%"));
  });

  it("低水位时指针仍然存在（不是填充条）", () => {
    // 5% 是最常见的水位。如果实现退化成填充条，这里就找不到指针了。
    const { container } = render(<QueueMeter pct={5} level="ok" />);
    const needle = container.querySelector(".w-0\\.5");
    expect(needle, "低水位下指针必须仍然渲染").toBeTruthy();
  });

  it("指针位置跟着百分比走", () => {
    const { container: low } = render(<QueueMeter pct={10} level="ok" />);
    const { container: high } = render(<QueueMeter pct={90} level="error" />);
    const leftOf = (c: HTMLElement) => {
      const el = c.querySelector<HTMLElement>(".w-0\\.5");
      return el ? el.style.left : "";
    };
    expect(leftOf(low)).toBe("10%");
    expect(leftOf(high)).toBe("90%");
  });

  it("百分比夹在 0–100（并发超上限时指针不跑出轨道）", () => {
    const { container: over } = render(<QueueMeter pct={140} level="error" />);
    const { container: under } = render(<QueueMeter pct={-20} level="ok" />);
    const leftOf = (c: HTMLElement) => c.querySelector<HTMLElement>(".w-0\\.5")?.style.left;
    expect(leftOf(over)).toBe("100%");
    expect(leftOf(under)).toBe("0%");
  });

  it("aria-valuenow 跟着夹后的值走", () => {
    render(<QueueMeter pct={140} level="error" />);
    expect(screen.getByRole("meter")).toHaveAttribute("aria-valuenow", "100");
  });

  it("警戒档在读屏文案里说出来（不只是颜色变化）", () => {
    const { rerender } = render(<QueueMeter pct={85} level="warning" />);
    expect(screen.getByRole("meter").getAttribute("aria-valuetext")).toContain("逼近上限");
    rerender(<QueueMeter pct={97} level="error" />);
    expect(screen.getByRole("meter").getAttribute("aria-valuetext")).toContain("即将溢出");
    rerender(<QueueMeter pct={10} level="ok" />);
    const okText = screen.getByRole("meter").getAttribute("aria-valuetext");
    expect(okText).not.toContain("逼近上限");
    expect(okText).not.toContain("即将溢出");
  });

  it("警戒线与危险线的刻度标记都在轨道上", () => {
    const { container } = render(<QueueMeter pct={5} level="ok" />);
    const marks = [...container.querySelectorAll<HTMLElement>("[style*='left']")].map(
      (el) => el.style.left,
    );
    expect(marks).toContain("80%");
    expect(marks).toContain("95%");
  });
});
