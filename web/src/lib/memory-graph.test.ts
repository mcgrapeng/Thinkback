/** 记忆图谱的数据推导（`lib/memory-graph.ts`）回归。
 *
 * 这一层是纯函数：给一页 `AdminMemoryItem`，产出节点与边。页面上画什么完全
 * 由它决定 —— 所以「图上会不会出现一条数据里没有的关系」在这里就钉死。
 */

import { describe, expect, it } from "vitest";
import type { AdminMemoryItem } from "@/api/client";
import { buildMemoryGraph, neighborsOf } from "./memory-graph";

function memory(over: Partial<AdminMemoryItem> & { memory_id: string }): AdminMemoryItem {
  return {
    backend_memory_id: `be_${over.memory_id}`,
    user_id: "u_1",
    memory_scope_id: "scope_a",
    memory_text: "一条记忆",
    memory_status: "ACTIVE",
    memory_type: "fact",
    data_classification: "normal",
    source_refs: [],
    valid_at: null,
    invalid_at: null,
    expires_at: null,
    last_recalled_at: null,
    recall_count: 0,
    conflict_slot: null,
    ...over,
  };
}

describe("buildMemoryGraph", () => {
  it("空输入产出空图（不抛、不编节点）", () => {
    const graph = buildMemoryGraph([]);
    expect(graph.nodes).toEqual([]);
    expect(graph.edges).toEqual([]);
    expect(graph.counts).toEqual({ memory: 0, user: 0, slot: 0, session: 0, entity: 0 });
  });

  it("边只来自条目里已有的字段：归属 / 槽位 / 来源会话", () => {
    const graph = buildMemoryGraph([
      memory({
        memory_id: "m1",
        user_id: "u_1",
        conflict_slot: "dietary",
        source_refs: [{ session_id: "sess_a", round_id: "r1" }],
      }),
    ]);
    expect(graph.edges.map((edge) => edge.kind).sort()).toEqual(["owner", "slot", "source"]);
    // 没有「A 取代了 B」这类边 —— 数据里没有取代者。
    expect(graph.edges.some((edge) => edge.kind as string === "supersede")).toBe(false);
  });

  it("三种维度带上各自前缀，同名字符串不会并成一个节点", () => {
    // 记忆 ID / 用户 ID / 会话 ID 都是自由字符串：不加前缀时 d3 的 link 索引
    // 会把 user:"x" 与 session:"x" 并成同一个节点。
    const graph = buildMemoryGraph([
      memory({ memory_id: "x", user_id: "x", source_refs: [{ session_id: "x" }] }),
    ]);
    const ids = graph.nodes.map((node) => node.id).sort();
    expect(ids).toEqual(["memory:x", "session:x", "user:x"]);
  });

  it("同一用户 / 同一槽位被多条记忆共享时只建一个节点", () => {
    const graph = buildMemoryGraph([
      memory({ memory_id: "m1", user_id: "u_1", conflict_slot: "dietary" }),
      memory({ memory_id: "m2", user_id: "u_1", conflict_slot: "dietary" }),
    ]);
    expect(graph.counts.user).toBe(1);
    expect(graph.counts.slot).toBe(1);
    expect(graph.counts.memory).toBe(2);
    // 槽位 hub 的 degree = 连着的记忆条数
    const slot = graph.nodes.find((node) => node.id === "slot:dietary")!;
    expect(slot.degree).toBe(2);
  });

  it("既无槽位也无来源会话的记忆记入 unlinked（不假装它有关系）", () => {
    const graph = buildMemoryGraph([
      memory({ memory_id: "m1" }),
      memory({ memory_id: "m2", conflict_slot: "dietary" }),
    ]);
    expect(graph.unlinked).toBe(1);
  });

  it("重复的 source_refs（同一会话两条）不会建重边", () => {
    const graph = buildMemoryGraph([
      memory({
        memory_id: "m1",
        source_refs: [{ session_id: "sess_a", round_id: "r1" }, { session_id: "sess_a", round_id: "r2" }],
      }),
    ]);
    expect(graph.edges.filter((edge) => edge.kind === "source")).toHaveLength(1);
  });

  it("没有 session_id 的 source_ref 被忽略（round 引用不建会话节点）", () => {
    const graph = buildMemoryGraph([memory({ memory_id: "m1", source_refs: [{ round_id: "r1" }] })]);
    expect(graph.counts.session).toBe(0);
    expect(graph.unlinked).toBe(1);
  });

  it("记忆节点带状态与记忆本体（详情抽屉要靠它）", () => {
    const item = memory({ memory_id: "m1", memory_status: "SUPERSEDED" });
    const graph = buildMemoryGraph([item]);
    const node = graph.nodes.find((entry) => entry.id === "memory:m1")!;
    expect(node.status).toBe("SUPERSEDED");
    expect(node.memory).toEqual(item);
  });

  it("召回次数越多，记忆节点越大（有上限）", () => {
    const graph = buildMemoryGraph([
      memory({ memory_id: "cold", recall_count: 0 }),
      memory({ memory_id: "warm", recall_count: 9 }),
      memory({ memory_id: "hot", recall_count: 500 }),
    ]);
    const radius = (id: string) => graph.nodes.find((node) => node.id === `memory:${id}`)!.radius;
    expect(radius("cold")).toBeLessThan(radius("warm"));
    expect(radius("hot")).toBeLessThanOrEqual(12);
    expect(radius("hot")).toBeGreaterThanOrEqual(radius("warm"));
  });

  it("超长记忆文本被截断成短标签，完整文本仍在 fullLabel", () => {
    const long = "用户偏好使用极简暗色主题的代码编辑器并且喜欢 TypeScript";
    const graph = buildMemoryGraph([memory({ memory_id: "m1", memory_text: long })]);
    const node = graph.nodes.find((entry) => entry.id === "memory:m1")!;
    expect(node.label.length).toBeLessThan(long.length);
    expect(node.label.endsWith("…")).toBe(true);
    expect(node.fullLabel).toBe(long);
  });

  it("空文本用占位标签（不留一个空串节点）", () => {
    const graph = buildMemoryGraph([memory({ memory_id: "m1", memory_text: "   " })]);
    expect(graph.nodes.find((entry) => entry.id === "memory:m1")!.label).not.toBe("");
  });
});

describe("neighborsOf", () => {
  const graph = buildMemoryGraph([
    memory({ memory_id: "m1", user_id: "u_1", conflict_slot: "dietary" }),
    memory({ memory_id: "m2", user_id: "u_1", conflict_slot: "dietary" }),
  ]);

  it("含自身与 1-hop 邻居（不越过两跳）", () => {
    const set = neighborsOf(graph, "slot:dietary");
    expect(set.has("slot:dietary")).toBe(true);
    expect(set.has("memory:m1")).toBe(true);
    expect(set.has("memory:m2")).toBe(true);
    // user:u_1 与 slot:dietary 之间隔着一层记忆 —— 不是邻居
    expect(set.has("user:u_1")).toBe(false);
  });

  it("空 id 返回空集（不是全图）", () => {
    expect(neighborsOf(graph, null).size).toBe(0);
  });

  it("不存在的 id 只回到它自己（不炸）", () => {
    const set = neighborsOf(graph, "slot:nope");
    expect([...set]).toEqual(["slot:nope"]);
  });
});


describe("实体边（B7(a) / ADR-0042）", () => {
  const edge = (memoryId: string, entityName: string) => ({
    edge_id: `e-${memoryId}-${entityName}`,
    memory_id: memoryId,
    entity_name: entityName,
    entity_kind: "attribute",
    memory_text: "居住城市：上海",
    memory_status: "ACTIVE",
    memory_type: "profile",
  });

  it("实体边连出第四类边（memory → entity）", () => {
    const graph = buildMemoryGraph(
      [memory({ memory_id: "m1", user_id: "u_1" })],
      [edge("m1", "居住城市")],
    );

    const entityNode = graph.nodes.find((n) => n.id === "entity:居住城市");
    expect(entityNode?.kind).toBe("entity");
    expect(graph.edges.some((e) => e.kind === "attribute" && e.target === "entity:居住城市")).toBe(
      true,
    );
    expect(graph.counts.entity).toBe(1);
  });

  it("边指向本页没有的记忆时不连（不造指向不存在节点的边）", () => {
    const graph = buildMemoryGraph(
      [memory({ memory_id: "m1", user_id: "u_1" })],
      [edge("m-not-in-page", "居住城市")],
    );

    expect(graph.nodes.some((n) => n.kind === "entity")).toBe(false);
    expect(graph.edges.some((e) => e.kind === "attribute")).toBe(false);
  });

  it("没有边数据时图与从前一致", () => {
    const graph = buildMemoryGraph([memory({ memory_id: "m1", user_id: "u_1" })]);

    expect(graph.edges.every((e) => e.kind !== "attribute")).toBe(true);
    expect(graph.counts.entity).toBe(0);
  });
});
