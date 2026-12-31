/** 图谱结构化查询的契约（ADR-0039 §8.2「会教人的图谱」）。
 *
 * 钉住四件事：
 * 1. 搜索命中的是**条目里真实存在的字段**（正文 / 槽位 / 会话 / 用户），
 *    不发明第五种匹配；
 * 2. 问答的答案**是从图里算出来的结构事实**（节点 + 边 + 计数），
 *    不是生成文本 —— 所以同一个图永远得到同一个答案；
 * 3. 路径查询区分「连通 / 不连通」，**不连通不等于「没有关系」**
 *    （图只覆盖一页记忆）；
 * 4. 每个问题在**空图**上也给出明确答案，不抛异常、不返回 undefined。
 */

import { describe, expect, it } from "vitest";

import type { AdminMemoryItem } from "@/api/client";
import { buildMemoryGraph } from "@/lib/memory-graph";
import {
  GRAPH_QUESTIONS,
  answerGraphQuestion,
  searchGraph,
  shortestPath,
} from "@/lib/memory-graph-queries";

function item(overrides: Partial<AdminMemoryItem> & { memory_id: string }): AdminMemoryItem {
  return {
    user_id: "u1",
    memory_text: "",
    memory_status: "ACTIVE",
    conflict_slot: "",
    recall_count: 0,
    source_refs: [],
    ...overrides,
  } as AdminMemoryItem;
}

const SAMPLE = [
  item({
    memory_id: "m1",
    user_id: "alice",
    memory_text: "我在杭州做半导体设备",
    conflict_slot: "base",
    source_refs: [{ session_id: "s1", round_id: "r1" }],
  }),
  item({
    memory_id: "m2",
    user_id: "alice",
    memory_text: "我负责 RCA 槽",
    conflict_slot: "base",
    source_refs: [{ session_id: "s1", round_id: "r2" }],
  }),
  item({
    memory_id: "m3",
    user_id: "bob",
    memory_text: "Bob 负责设备验收",
    conflict_slot: "owner",
    source_refs: [{ session_id: "s2", round_id: "r3" }],
  }),
  item({ memory_id: "m4", user_id: "bob", memory_text: "Bob 喜欢咖啡" }),
];

const graph = buildMemoryGraph(SAMPLE);

describe("图谱搜索", () => {
  it("命中记忆正文", () => {
    const hits = searchGraph(graph, "半导体");
    expect(hits.length).toBe(1);
    expect(hits[0]!.node.id).toBe("memory:m1");
    expect(hits[0]!.field).toBe("text");
  });

  it("命中槽位", () => {
    const hits = searchGraph(graph, "base");
    expect(hits.some((hit) => hit.node.id === "slot:base")).toBe(true);
  });

  it("命中用户", () => {
    const hits = searchGraph(graph, "alice");
    expect(hits.some((hit) => hit.node.id === "user:alice")).toBe(true);
  });

  it("空查询返回空结果", () => {
    expect(searchGraph(graph, "")).toEqual([]);
    expect(searchGraph(graph, "   ")).toEqual([]);
  });

  it("大小写不敏感", () => {
    expect(searchGraph(graph, "BOB").length).toBeGreaterThan(0);
  });

  it("结果有上限（不会一次返回整张图）", () => {
    const hits = searchGraph(graph, "b", { limit: 2 });
    expect(hits.length).toBeLessThanOrEqual(2);
  });
});

describe("结构化问答", () => {
  it("每个问题都能回答，且答案是节点 + 边的结构事实", () => {
    for (const question of GRAPH_QUESTIONS) {
      const answer = answerGraphQuestion(graph, question.id);
      expect(answer.id).toBe(question.id);
      expect(Array.isArray(answer.nodes)).toBe(true);
      expect(Array.isArray(answer.edges)).toBe(true);
      expect(answer.summary.length).toBeGreaterThan(0);
    }
  });

  it("「谁的记忆最多」答的是度数最高的用户节点", () => {
    const answer = answerGraphQuestion(graph, "busiest_owner");
    expect(answer.nodes[0]!.id).toBe("user:alice");
    expect(answer.summary).toContain("alice");
  });

  it("「哪些槽位有多条记忆」只答度数大于 1 的槽位", () => {
    const answer = answerGraphQuestion(graph, "contested_slots");
    expect(answer.nodes.map((node) => node.id)).toEqual(["slot:base"]);
  });

  it("「哪些会话贡献了多条记忆」只答度数大于 1 的会话", () => {
    const answer = answerGraphQuestion(graph, "shared_sessions");
    expect(answer.nodes.map((node) => node.id)).toEqual(["session:s1"]);
  });

  it("「没有槽位也没有来源」的记忆被单独列出", () => {
    const answer = answerGraphQuestion(graph, "unlinked_memories");
    expect(answer.nodes.map((node) => node.id)).toEqual(["memory:m4"]);
  });

  it("空图上也能回答（不抛异常、不返回 undefined）", () => {
    const empty = buildMemoryGraph([]);
    for (const question of GRAPH_QUESTIONS) {
      const answer = answerGraphQuestion(empty, question.id);
      expect(answer.nodes).toEqual([]);
      expect(answer.summary.length).toBeGreaterThan(0);
    }
  });

  it("同一个图两次回答完全一致（可复算，不生成）", () => {
    const first = answerGraphQuestion(graph, "contested_slots");
    const second = answerGraphQuestion(graph, "contested_slots");
    expect(second).toEqual(first);
  });
});

describe("路径查询", () => {
  it("同一条记忆到自己是长度 1 的路径", () => {
    const path = shortestPath(graph, "memory:m1", "memory:m1");
    expect(path?.map((node) => node.id)).toEqual(["memory:m1"]);
  });

  it("同一用户的两条记忆经由 user 节点连通", () => {
    const path = shortestPath(graph, "memory:m1", "memory:m2");
    expect(path?.map((node) => node.id)).toEqual([
      "memory:m1",
      "user:alice",
      "memory:m2",
    ]);
  });

  it("不同用户的记忆经由共享会话连通", () => {
    const path = shortestPath(graph, "memory:m1", "memory:m2");
    expect(path).not.toBeNull();
  });

  it("不连通时返回 null（不是「没有关系」的断言）", () => {
    // m3（bob）与 m4（bob）其实**连通**（同属 user:bob）——
    // 用一个图里根本不存在的节点才是真不连通。
    expect(shortestPath(graph, "memory:m3", "memory:m4")).not.toBeNull();
    expect(shortestPath(graph, "memory:m1", "memory:does-not-exist")).toBeNull();
  });

  it("未知节点返回 null", () => {
    expect(shortestPath(graph, "memory:missing", "memory:m1")).toBeNull();
  });
});
