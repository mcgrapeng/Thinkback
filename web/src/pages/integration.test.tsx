/** 集成页冒烟：当前契约参考是**只读**的，不再有任何 API Key 管理写操作。
 *  断言重点：业务/管理端点清单、信任边界说明、异步写入与擦除语义都在页面上。 */

import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { IntegrationPage } from "./integration";

function renderPage(): void {
  render(<IntegrationPage />);
}

describe("IntegrationPage", () => {
  it("展示当前业务端点，且不再出现已下线的 v1 接口", () => {
    renderPage();

    expect(screen.getByText("业务端点")).toBeInTheDocument();
    expect(screen.getAllByText("/v2/memory/events").length).toBeGreaterThan(0);
    expect(screen.getAllByText("/v2/memory/recall").length).toBeGreaterThan(0);
    expect(screen.getAllByText("/v2/memory/erase").length).toBeGreaterThan(0);
    expect(screen.queryByText("/v1/memory/append")).not.toBeInTheDocument();
    expect(screen.queryByText("API Keys")).not.toBeInTheDocument();
  });

  it("说明信任边界是网络边界，管理端点同样免鉴权", () => {
    renderPage();

    expect(screen.getAllByText("业务面免鉴权").length).toBeGreaterThan(0);
    expect(screen.getAllByText("管理面免鉴权").length).toBeGreaterThan(0);
    expect(screen.getAllByText("信任边界 = 网络边界").length).toBeGreaterThan(0);
    expect(screen.getByText("管理端点")).toBeInTheDocument();
    expect(screen.getAllByText("/admin/api/overview").length).toBeGreaterThan(0);
    expect(screen.queryByText("ADMIN_TOKEN")).not.toBeInTheDocument();
  });

  it("写明异步写入返回 accepted、擦除后同一 round 不可重写", () => {
    renderPage();

    expect(screen.getByText("写入语义与幂等")).toBeInTheDocument();
    expect(screen.getByText('status="accepted"')).toBeInTheDocument();
    expect(screen.getByText("擦除后不可重写")).toBeInTheDocument();
    expect(screen.getByText("409")).toBeInTheDocument();
  });

  it("列出标准化错误码", () => {
    renderPage();

    expect(screen.getByText("TB-1005")).toBeInTheDocument();
    expect(screen.getByText("TB-1007")).toBeInTheDocument();
    expect(screen.queryByText("TB-1002")).not.toBeInTheDocument();
  });
});

/** 表格细节契约：长串不折行 / 数字列等宽 / 表头随滚动固定。
 *  实测依据（Playwright）：390px 下 /v2/memory/l3/background-status 这类路径
 *  会被折成两行（180px 宽）；表头在只 overflow-x-auto 的容器里不会粘住。 */
describe("IntegrationPage 表格可读性契约", () => {
  function renderRoot(): HTMLElement {
    const { container } = render(<IntegrationPage />);
    return container;
  }

  it("长串列不折行（表格），正文路径可折行（2026-12-29）", () => {
    const root = renderRoot();

    const ths = [...root.querySelectorAll("thead th")];
    expect(ths.length).toBeGreaterThan(0);
    for (const th of ths) expect(th.className).toContain("whitespace-nowrap");

    const pathCell = [...root.querySelectorAll("td")].find(
      (td) => td.textContent?.trim() === "/v2/memory/l3/background-status",
    );
    expect(pathCell?.className).toContain("whitespace-nowrap");

    const errCell = [...root.querySelectorAll("td")].find(
      (td) => td.textContent?.trim() === "TB-1005",
    );
    expect(errCell?.className).toContain("whitespace-nowrap");

    // 内联 code 里的端点路径本来是 `POST /v2/...`（含空格）—— 会从空格处断开
    //
    // 但**不能是 whitespace-nowrap**：正文的窄列（390px / 200% 根字号）里，
    // nowrap 的路径实测 right=536，把整页横向撑破 146px（WCAG 1.4.10）。
    // 表格列的 nowrap 是另一回事 —— 表格在自己的横向滚动容器里，
    // 那是 WCAG 1.4.10 明确允许的例外。
    //
    // 正文里的路径用 break-words：在空格处断（"GET " 与路径），路径本身
    // 保持完整可读；break-all 不行 —— 它会把路径从中间劈开。
    const inline = [...root.querySelectorAll("dd code")].filter((c) =>
      c.textContent?.startsWith("GET /v2/"),
    );
    expect(inline.length).toBeGreaterThan(0);
    for (const c of inline) {
      expect(c.className).toContain("break-words");
      expect(c.className).not.toContain("whitespace-nowrap");
      expect(c.className).not.toContain("break-all");
    }
  });

  it("数字列等宽对齐：HTTP 状态码列带 tabular-nums", () => {
    const root = renderRoot();

    const httpCells = [...root.querySelectorAll("td")].filter((td) =>
      /^\d{3}$/.test(td.textContent?.trim() ?? ""),
    );
    expect(httpCells.length).toBeGreaterThanOrEqual(9);
    for (const td of httpCells) {
      expect(td.className).toContain("tabular-nums");
      expect(td.className).toContain("whitespace-nowrap");
    }
  });

  it("表格窄列有最小宽度，不被挤成一条", () => {
    const root = renderRoot();

    const methodTh = [...root.querySelectorAll("th")].find((th) => th.textContent === "方法");
    expect(methodTh?.className).toMatch(/min-w-\[/);
    const httpTh = [...root.querySelectorAll("th")].find((th) => th.textContent === "HTTP");
    expect(httpTh?.className).toMatch(/min-w-\[/);
  });

  it("表头 sticky：有纵向滚动上限 + overflow-auto，thead 才粘得住", () => {
    const root = renderRoot();

    const regions = [...root.querySelectorAll<HTMLElement>('[role="region"]')].filter((r) =>
      r.querySelector("thead"),
    );
    expect(regions.length).toBe(3);
    for (const region of regions) {
      expect(region.className).toContain("overflow-auto");
      expect(region.className).toContain("max-h-[70vh]");
      const thead = region.querySelector("thead");
      expect(thead?.className).toContain("sticky");
      expect(thead?.className).toContain("top-0");
    }
  });
});
