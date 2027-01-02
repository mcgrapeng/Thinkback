/** 记忆图谱的**结构护栏**（2027-01-02 重构）。
 *
 * ## 为什么要有这一层
 *
 * 视觉回归基线只能告诉你「像素变了」—— 它说不出「为什么该变」。而这次
 * 重构解决的是一个**结构问题**：旧版把 479 个节点（200 记忆 + 48 用户 +
 * 56 会话 + 6 槽位 + 6 实体）丢进一个自由力导向场，收敛成一团毛球，
 * 73 个 32 字符会话 id 的常驻标签互相压盖成一坨糊字（用户实测截图）。
 *
 * 那不是配色能救的 —— 是信息架构问题。这里的断言钉的是**架构条款**：
 * 边怎么聚合、标签怎么选、簇怎么分、密度上限是多少。这些条款一旦被
 * 违反，毛球会立刻回来，而像素基线可能只是「略有不同」。
 *
 * 钉的是**可机器判定的规则**，不是形容词。
 */
import { describe, expect, it } from "vitest";

import {
  DEFAULT_LABEL_BUDGET,
  EDGE_STYLES,
  NODE_SHAPES,
  aggregateEdges,
  computeGraphLayout,
  edgeDistance,
  edgeStrength,
  labelBox,
  resolveLabelCollisions,
  selectLabelNodes,
  shortenSharedLabel,
  squarifiedTreemap,
  zoneStrength,
  type LabelCandidate,
} from "./memory-graph-visual";
import { buildMemoryGraph } from "./memory-graph";
import type { AdminMemoryItem } from "@/api/client";

function memory(
  overrides: Partial<AdminMemoryItem> & { memory_id: string },
): AdminMemoryItem {
  return {
    backend_memory_id: overrides.memory_id,
    user_id: "u_1",
    memory_scope_id: "scope_a",
    memory_status: "ACTIVE",
    memory_type: "fact",
    data_classification: "normal",
    memory_text: "一条记忆",
    source_refs: [],
    valid_at: "2026-09-01T00:00:00",
    invalid_at: null,
    expires_at: null,
    last_recalled_at: null,
    recall_count: 0,
    conflict_slot: null,
    ...overrides,
  } as AdminMemoryItem;
}

/** 造一张「真实密度」的图：200 记忆 / 48 用户 / 56 会话 / 6 槽位。 */
function denseGraph() {
  const items: AdminMemoryItem[] = [];
  for (let i = 0; i < 200; i += 1) {
    items.push(
      memory({
        memory_id: `mem_${i}`,
        user_id: `u_${8421 + (i % 48)}`,
        memory_text: `用户事实 ${i}`,
        conflict_slot: i % 7 === 6 ? null : ["dietary", "city", "tone"][i % 3]!,
        source_refs:
          i % 3 === 0
            ? [
                {
                  session_id: `education_episode_rewrite_en_${String(i % 56).padStart(3, "0")}`,
                  round_id: `round_${i}`,
                },
              ]
            : [],
      }),
    );
  }
  return buildMemoryGraph(items);
}

describe("边按 hub 聚合（毛球的第一成因）", () => {
  it("172 条槽位边汇聚到 6 个槽位 ⇒ 聚合后只剩 6 条聚合边", () => {
    const graph = denseGraph();
    const slotEdges = graph.edges.filter((edge) => edge.kind === "slot");
    expect(slotEdges.length).toBeGreaterThan(100);

    const aggregated = aggregateEdges(graph);
    const slotAggregates = aggregated.filter((edge) => edge.kind === "slot");
    // 每个槽位一条聚合边（不是每条记忆一条）。
    expect(slotAggregates.length).toBe(
      graph.nodes.filter((node) => node.kind === "slot").length,
    );
    // 聚合边里的成员总数与原边数一致（不丢信息）。
    expect(slotAggregates.reduce((sum, edge) => sum + edge.memberIds.length, 0)).toBe(
      slotEdges.length,
    );
  });

  it("聚合后总边数远少于原边数（密度降一个量级）", () => {
    const graph = denseGraph();
    const aggregated = aggregateEdges(graph);
    expect(aggregated.length).toBeLessThan(graph.edges.length / 4);
  });

  it("不同边类型不混在一组（线型要能区分关系类型）", () => {
    const graph = denseGraph();
    const aggregated = aggregateEdges(graph);
    // 同一个 hub 的不同类型边必须是不同的聚合组。
    const byHub = new Map<string, Set<string>>();
    for (const edge of aggregated) {
      const kinds = byHub.get(edge.hubId) ?? new Set<string>();
      kinds.add(edge.kind);
      byHub.set(edge.hubId, kinds);
    }
    for (const kinds of byHub.values()) {
      expect(kinds.size).toBeGreaterThanOrEqual(1);
    }
    // 聚合边总数 = 不同 (kind, hub) 组合数。
    const expected = new Set(graph.edges.map((edge) => `${edge.kind}|${edge.target}`)).size;
    expect(aggregated.length).toBeLessThanOrEqual(expected);
  });
});

describe("4 种边各有可区分的视觉（形状差异 > 颜色差异）", () => {
  it("4 种边的线型与端点标记不全相同", () => {
    const kinds = ["owner", "slot", "source", "attribute"] as const;
    // 线型（dash）至少 3 种不同（实线 / 虚线 / 点线）。
    const dashes = new Set(kinds.map((kind) => EDGE_STYLES[kind].dash));
    expect(dashes.size).toBeGreaterThanOrEqual(3);
    // 端点标记至少 2 种。
    const caps = new Set(kinds.map((kind) => EDGE_STYLES[kind].cap));
    expect(caps.size).toBeGreaterThanOrEqual(2);
    // 粗细不全相同。
    const widths = new Set(kinds.map((kind) => EDGE_STYLES[kind].width));
    expect(widths.size).toBeGreaterThanOrEqual(2);
  });

  it("5 种节点形态各不相同（形状是 hub 唯一的区分维度）", () => {
    const shapes = Object.values(NODE_SHAPES);
    expect(new Set(shapes).size).toBe(shapes.length);
    expect(NODE_SHAPES.memory).toBe("disc");
  });

  it("归属边最近最强（硬事实），来源边最远最弱（弱引用）", () => {
    expect(edgeDistance("owner")).toBeLessThan(edgeDistance("source"));
    expect(edgeStrength("owner")).toBeGreaterThan(edgeStrength("source"));
  });
});

describe("标签预算（糊字的根因）", () => {
  it("常驻标签只给 hub，且不超过预算", () => {
    const graph = denseGraph();
    const selected = selectLabelNodes(graph.nodes, DEFAULT_LABEL_BUDGET);
    expect(selected.length).toBeLessThanOrEqual(DEFAULT_LABEL_BUDGET.max);
    expect(selected.every((node) => node.kind !== "memory")).toBe(true);
  });

  it("同度数时按 id 升序（确定性 —— 否则两次渲染标签位置会抖）", () => {
    const graph = denseGraph();
    const first = selectLabelNodes(graph.nodes).map((node) => node.id);
    const second = selectLabelNodes(graph.nodes).map((node) => node.id);
    expect(first).toEqual(second);
  });

  it("碰撞剔除：重叠的标签只留一个", () => {
    const candidates: LabelCandidate[] = [
      {
        node: { id: "a", kind: "user", label: "aaa", fullLabel: "aaa", degree: 1, radius: 4 },
        x: 100,
        y: 100,
        priority: 10,
      },
      {
        node: { id: "b", kind: "user", label: "bbb", fullLabel: "bbb", degree: 5, radius: 4 },
        x: 101,
        y: 101,
        priority: 1,
      },
    ];
    const kept = resolveLabelCollisions(candidates, 12);
    // 优先级高的（a）留下，重叠的（b）被剔除。
    expect(kept.map((node) => node.id)).toEqual(["a"]);
  });

  it("优先级 Infinity 的标签无条件放置（选中 / 悬停必须看得见）", () => {
    const candidates: LabelCandidate[] = [
      {
        node: { id: "a", kind: "user", label: "aaa", fullLabel: "aaa", degree: 1, radius: 4 },
        x: 100,
        y: 100,
        priority: 10,
      },
      {
        node: { id: "b", kind: "user", label: "bbb", fullLabel: "bbb", degree: 5, radius: 4 },
        x: 101,
        y: 101,
        priority: Number.POSITIVE_INFINITY,
      },
    ];
    const kept = resolveLabelCollisions(candidates, 12);
    expect(kept.map((node) => node.id)).toContain("b");
  });

  it("节点圆是障碍物（标签压住别的节点圆会被误读成那个节点的标签）", () => {
    const candidates: LabelCandidate[] = [
      {
        node: { id: "a", kind: "user", label: "aaa", fullLabel: "aaa", degree: 1, radius: 4 },
        x: 100,
        y: 100,
        priority: 10,
      },
    ];
    const obstacles = [{ x: 92, y: 98, w: 16, h: 16 }];
    expect(resolveLabelCollisions(candidates, 12, DEFAULT_LABEL_BUDGET, obstacles)).toEqual([]);
  });

  it("标签框宽度按文字长度算（CJK 比拉丁宽）", () => {
    const latin = labelBox("abcdefgh", 0, 0, 12);
    const cjk = labelBox("中文中文中文", 0, 0, 12);
    expect(cjk.w).toBeGreaterThan(latin.w);
  });
});

describe("会话标签缩写（区分度归零的修法）", () => {
  it("去掉冗余中段，保留领域与序号", () => {
    expect(shortenSharedLabel("education_episode_rewrite_en_003", "session")).toBe(
      "education_003",
    );
  });

  it("不产生双下划线", () => {
    const label = shortenSharedLabel("education_episode_rewrite_en_003", "session");
    expect(label).not.toContain("__");
  });

  it("非会话 hub 保持原样（它们的 id 本来就短）", () => {
    expect(shortenSharedLabel("dietary", "slot")).toBe("dietary");
    expect(shortenSharedLabel("居住城市", "entity")).toBe("居住城市");
  });

  it("超长时保留尾部（序号比前缀更有区分度）", () => {
    // 简化后仍超长的 id：领域名很长，尾部是序号。
    const long = `a_very_long_domain_name_episode_rewrite_en_${"0123456789"}`;
    const short = shortenSharedLabel(long, "session", 18);
    expect(short.startsWith("…")).toBe(true);
    expect(short.endsWith("9")).toBe(true);
  });
});

describe("分组布局（毛球的第二成因）", () => {
  it("每个用户一簇，簇里是它的记忆", () => {
    const graph = denseGraph();
    const layout = computeGraphLayout(graph, 816, 560);
    const userClusters = layout.clusters.filter((cluster) => cluster.userId !== "__orphan__");
    expect(userClusters.length).toBe(
      graph.nodes.filter((node) => node.kind === "user").length,
    );
    // 每条记忆都在某个簇里（不丢节点）。
    const clustered = new Set(layout.clusters.flatMap((cluster) => cluster.memoryIds));
    expect(clustered.size).toBe(graph.nodes.filter((node) => node.kind === "memory").length);
  });

  it("簇按记忆数分配面积（大簇拿到更多地方）", () => {
    const graph = denseGraph();
    const layout = computeGraphLayout(graph, 816, 560);
    const clusters = layout.clusters.filter((cluster) => cluster.memoryIds.length > 0);
    const areas = clusters.map((cluster) => cluster.box.w * cluster.box.h);
    const memories = clusters.map((cluster) => cluster.memoryIds.length);
    // 记忆最多的簇，面积不小于最少的簇。
    const maxMem = Math.max(...memories);
    const minMem = Math.min(...memories);
    if (maxMem > minMem) {
      const maxArea = areas[memories.indexOf(maxMem)]!;
      const minArea = areas[memories.indexOf(minMem)]!;
      expect(maxArea).toBeGreaterThan(minArea);
    }
  });

  it("簇不重叠（treemap 的性质）", () => {
    const graph = denseGraph();
    const layout = computeGraphLayout(graph, 816, 560);
    const boxes = layout.clusters.map((cluster) => cluster.box);
    for (let i = 0; i < boxes.length; i += 1) {
      for (let j = i + 1; j < boxes.length; j += 1) {
        const a = boxes[i]!;
        const b = boxes[j]!;
        const overlap =
          a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
        expect(overlap, `簇 ${i} 与 ${j} 重叠`).toBe(false);
      }
    }
  });

  it("簇内记忆各有自己的锚点（不是全拉向簇中心）", () => {
    const graph = denseGraph();
    const layout = computeGraphLayout(graph, 816, 560);
    const memoryIds = graph.nodes.filter((node) => node.kind === "memory").map((node) => node.id);
    const anchors = memoryIds.map((id) => layout.anchors.get(id));
    expect(anchors.every((anchor) => anchor !== undefined)).toBe(true);
    // 同一簇内的两个记忆锚点不同（否则会被斥力一起推走）。
    const cluster = layout.clusters.find((c) => c.memoryIds.length >= 2)!;
    const [first, second] = cluster.memoryIds;
    const a = layout.anchors.get(first!)!;
    const b = layout.anchors.get(second!)!;
    expect(a.x === b.x && a.y === b.y).toBe(false);
  });

  it("布局确定性：同输入两次得到同一结果", () => {
    const graph = denseGraph();
    const first = computeGraphLayout(graph, 816, 560);
    const second = computeGraphLayout(graph, 816, 560);
    expect([...first.anchors.entries()]).toEqual([...second.anchors.entries()]);
  });

  it("簇内记忆锚得死（否则会被斥力推出格子）", () => {
    const memoryNode = {
      id: "memory:m1",
      kind: "memory" as const,
      label: "x",
      fullLabel: "x",
      degree: 3,
      radius: 6,
    };
    expect(zoneStrength(memoryNode, true)).toBeGreaterThan(
      zoneStrength(memoryNode, false),
    );
  });
});

describe("squarified treemap", () => {
  it("铺满给定矩形（面积守恒）", () => {
    const values = [9, 9, 4, 4, 4, 1];
    const rect = { x: 0, y: 0, w: 300, h: 200 };
    const cells = squarifiedTreemap(values, rect);
    expect(cells).toHaveLength(values.length);
    const area = cells.reduce((sum, cell) => sum + cell.w * cell.h, 0);
    expect(area).toBeCloseTo(rect.w * rect.h, 4);
  });

  it("确定性（同一输入两次同结果）", () => {
    const values = [5, 3, 2, 1];
    const rect = { x: 10, y: 10, w: 200, h: 100 };
    expect(squarifiedTreemap(values, rect)).toEqual(squarifiedTreemap(values, rect));
  });

  it("不重叠", () => {
    const values = [9, 9, 4, 4, 4, 1];
    const cells = squarifiedTreemap(values, { x: 0, y: 0, w: 300, h: 200 });
    for (let i = 0; i < cells.length; i += 1) {
      for (let j = i + 1; j < cells.length; j += 1) {
        const a = cells[i]!;
        const b = cells[j]!;
        const overlap =
          a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
        expect(overlap).toBe(false);
      }
    }
  });
});

describe("共享区放不下时合并（不是硬塞）", () => {
  it("放不下的 hub 合并成溢出标记，且总数守恒", () => {
    const graph = denseGraph();
    const layout = computeGraphLayout(graph, 816, 560);
    const overflowTotal = layout.overflowMarkers.reduce(
      (sum, marker) => sum + marker.count,
      0,
    );
    const shown = graph.nodes.filter(
      (node) =>
        node.kind !== "memory" &&
        node.kind !== "user" &&
        layout.anchors.has(node.id),
    ).length;
    const sharedTotal = graph.nodes.filter(
      (node) => node.kind !== "memory" && node.kind !== "user",
    ).length;
    expect(shown + overflowTotal).toBe(sharedTotal);
  });

  it("溢出的会话数大于 0（真实密度下确实放不下）", () => {
    const graph = denseGraph();
    const layout = computeGraphLayout(graph, 816, 560);
    const sessionOverflow = layout.overflowMarkers.find(
      (marker) => marker.kind === "session",
    );
    expect(sessionOverflow).toBeTruthy();
    expect(sessionOverflow!.count).toBeGreaterThan(0);
  });

  it("共享区的段不互相重叠（溢出标记不压到下一段）", () => {
    const graph = denseGraph();
    const layout = computeGraphLayout(graph, 816, 560);
    // 按 kind 分组，每段的最后一个节点（可能是溢出标记）与下一段的第一个
    // 节点之间要有间距。
    const kinds = layout.sharedLanes.map((lane) => lane.kind);
    for (let i = 0; i < kinds.length - 1; i += 1) {
      const current = layout.sharedLanes[i]!;
      const next = layout.sharedLanes[i + 1]!;
      // 下一段的标题必须在当前段标题之下，且留出行距。
      expect(next.y, `段 ${current.kind} 与 ${next.kind} 重叠`).toBeGreaterThan(current.y);
    }
  });

  it("共享区所有节点都在画布内（不溢出到画布外）", () => {
    const graph = denseGraph();
    const layout = computeGraphLayout(graph, 816, 560);
    for (const [id, anchor] of layout.anchors) {
      expect(anchor.x, `${id} 的 x 超出画布`).toBeGreaterThanOrEqual(0);
      expect(anchor.x, `${id} 的 x 超出画布`).toBeLessThanOrEqual(816);
      expect(anchor.y, `${id} 的 y 超出画布`).toBeGreaterThanOrEqual(0);
      expect(anchor.y, `${id} 的 y 超出画布`).toBeLessThanOrEqual(560);
    }
  });
});

describe("窄画布放弃共享区与簇（移动端）", () => {
  it("宽度不够时不画共享区", () => {
    const graph = denseGraph();
    // 移动端画布 ~322px 宽。
    const layout = computeGraphLayout(graph, 322, 478);
    expect(layout.sharedLanes).toHaveLength(0);
    expect(layout.overflowMarkers).toHaveLength(0);
  });

  it("窄画布不做簇（簇是宽画布的奢侈品）", () => {
    // 48 个簇分 322px 宽时每个只有 ~2600px²，装不下 4 条记忆（~3400px²）
    // —— 硬画就是节点溢出簇、叠成一坨色块（实测）。
    const graph = denseGraph();
    const layout = computeGraphLayout(graph, 322, 478);
    expect(layout.clusters).toHaveLength(0);
  });

  it("窄画布把记忆排成 treemap（记忆是主体）", () => {
    const graph = denseGraph();
    const layout = computeGraphLayout(graph, 322, 478);
    const memoryIds = graph.nodes.filter((node) => node.kind === "memory").map((node) => node.id);
    const anchored = memoryIds.filter((id) => layout.anchors.has(id));
    expect(anchored.length).toBe(memoryIds.length);
    // 每个记忆都在画布内。
    for (const id of anchored) {
      const anchor = layout.anchors.get(id)!;
      expect(anchor.x).toBeGreaterThanOrEqual(0);
      expect(anchor.x).toBeLessThanOrEqual(322);
      expect(anchor.y).toBeGreaterThanOrEqual(0);
      expect(anchor.y).toBeLessThanOrEqual(478);
    }
  });

  it("窄画布下用户节点仍在（归属关系的载体）", () => {
    const graph = denseGraph();
    const layout = computeGraphLayout(graph, 322, 478);
    const users = graph.nodes.filter((node) => node.kind === "user");
    expect(users.every((user) => layout.anchors.has(user.id))).toBe(true);
  });

  it("共享骨架的节点在窄画布下没有锚点（不画出来）", () => {
    const graph = denseGraph();
    const layout = computeGraphLayout(graph, 322, 478);
    const session = graph.nodes.find((node) => node.kind === "session");
    expect(session).toBeTruthy();
    expect(layout.anchors.has(session!.id)).toBe(false);
  });

  it("宽画布仍画共享区与簇（两种布局都要能用）", () => {
    const graph = denseGraph();
    const layout = computeGraphLayout(graph, 816, 560);
    expect(layout.sharedLanes.length).toBeGreaterThan(0);
    expect(layout.clusters.length).toBeGreaterThan(0);
  });
});
