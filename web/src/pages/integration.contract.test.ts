/** 接入协议页契约漂移守卫（B7）。
 *
 * 页面的 Quick Start 曾写 `POST /v2/memory/append` —— 该路由已不存在（现为
 * `/events`），照抄会 404。同时 `GET /v2/memory/types` 实际存在却没列。
 *
 * 这份用例把「页面上出现的每个 /v2/memory/* 与 /admin/api/* 路径」与
 * `memory.py` / `admin.py` 里真实注册的路由对账，任何一边漂移都会红。
 * 路由清单从源码正则抽出，不硬编码副本 —— 硬编码两份必然各自漂移。
 */
import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

import { IntegrationPage } from "./integration";

// vitest 从 web/ 启动；后端源码在仓库根的 src/ 下。
const REPO_ROOT = path.resolve(process.cwd(), "..");

/** 从 FastAPI 路由源码里抽出 (method, path)。 */
function backendRoutes(file: string, prefix: string): string[] {
  const source = readFileSync(path.join(REPO_ROOT, "src/thinkback/api", file), "utf8");
  const out: string[] = [];
  const re = /@router\.(get|post|put|delete|patch)\(\s*\n?\s*"([^"]+)"/g;
  for (const match of source.matchAll(re)) {
    out.push(`${match[1]!.toUpperCase()} ${prefix}${match[2]!}`);
  }
  return out;
}

/** 从页面源码里抽出所有写死的端点路径（表格 + curl 示例）。 */
function documentedPaths(): string[] {
  const source = readFileSync(
    path.resolve(process.cwd(), "src/pages/integration.tsx"),
    "utf8",
  );
  const out = new Set<string>();
  for (const match of source.matchAll(/"\/((?:v2\/memory|admin\/api)\/[A-Za-z0-9_{}\/-]*)"/g)) {
    out.add(`/${match[1]!}`);
  }
  for (const match of source.matchAll(/https:\/\/thinkback\.internal(\/(?:v2\/memory|admin\/api)\/[A-Za-z0-9_{}\/-]*)/g)) {
    out.add(match[1]!);
  }
  return [...out];
}

describe("接入协议页与后端路由对账（B7）", () => {
  const business = backendRoutes("memory.py", "/v2/memory");
  const admin = backendRoutes("admin.py", "/admin/api");
  const real = new Set([...business, ...admin]);
  const documented = documentedPaths();

  it("抽取到后端路由（防止正则失效导致对账空转）", () => {
    expect(business.length).toBeGreaterThanOrEqual(10);
    expect(admin.length).toBeGreaterThanOrEqual(10);
  });

  it("页面上没有任何后端不存在的端点（照抄不会 404）", () => {
    const ghost = documented.filter((path) => {
      // curl 示例里用具体 ID（/v2/memory/tasks/task_123）代替占位符 {task_id}，
      // 归一后再对账，否则会误报。
      const normalised = path.replace(/\/task_[A-Za-z0-9_]+$/, "/{task_id}");
      return ![...real].some((route) => route.endsWith(` ${normalised}`));
    });
    expect(ghost).toEqual([]);
  });

  it("不再出现已下线的 /v2/memory/append", () => {
    expect(documented).not.toContain("/v2/memory/append");
    expect(documented).toContain("/v2/memory/events");
  });

  it("业务面端点全部列全（漏列会让接入方少一个能力）", () => {
    const documentedBusiness = documented.filter((p) => p.startsWith("/v2/memory"));
    for (const route of business) {
      const path = route.split(" ")[1]!;
      expect(documentedBusiness, `漏列 ${route}`).toContain(path);
    }
  });

  it("管理面端点全部列全", () => {
    const documentedAdmin = documented.filter((p) => p.startsWith("/admin/api"));
    for (const route of admin) {
      const path = route.split(" ")[1]!;
      expect(documentedAdmin, `漏列 ${route}`).toContain(path);
    }
  });

  it("页面导出的组件仍存在（防止把对账文件改成空壳）", () => {
    expect(typeof IntegrationPage).toBe("function");
  });
});
