/** 记忆图谱的结构化查询（纯函数，无 DOM、无 LLM）。
 *
 * 为什么是「结构化查询」而不是问答模型（ADR-0039 §8.2）
 *
 * 治理台不是聊天产品。图谱的「答案」是**图里的结构事实** —— 哪些记忆在
 * 同一个槽位、这条记忆来自哪些会话、谁的记忆最多、这两个节点之间通不通。
 * 那些事实本来就能从图里算出来，**算出来的是真的**，而模型生成的是
 * 「听起来像答案的话」。把结构事实包装成一句话就够了，不需要生成。
 *
 * 而且**没有 LLM 依赖**带来三个直接好处：① 治理台不引入推理成本与不确定性；
 * ② 结果**可复算**（同样的图 ⇒ 同样的答案）；③ 不用在管理台里处理
 * 「模型说了但图里没有」这种情况 —— 那正是 ADR-0022 反复强调的
 * 「看起来有、其实推出来」的风险。
 *
 * 所有查询都只读图本身（``MemoryGraph``），不读后端、不发请求。
 */

import type { GraphEdge, GraphNode, MemoryGraph } from "@/lib/memory-graph";

/** 一条搜索命中。 */
export interface GraphMatch {
  node: GraphNode;
  /** 命中在哪个字段（决定结果里怎么写「为什么匹配」）。 */
  field: "text" | "slot" | "session" | "user";
}

/** 结构化问题的一���答案。 */
export interface GraphAnswer {
  /** 问题的标识（用于测试与 i18n）。 */
  id: string;
  /** 答案的**结构化内容**：节点集合 + 计数 + 说明。 */
  nodes: GraphNode[];
  edges: GraphEdge[];
  /** 一句话摘要（由结构算出的事实，不是生成的文本）。 */
  summary: string;
}

/**
 * 关键词搜索：匹配记忆正文、槽位、来源会话、用户。
 *
 * **大小写不敏感**；中文直接子串匹配（不引入分词器 —— 图谱这一页的
 * 规模是一页 200 条，子串足够；分词器是检索引擎的事）。
 *
 * 匹配顺序按「具体优先」：正文 → 槽位 → 会话 → 用户。同一节点只在
 * **最强**的那个字段里出现一次（不重复计数）。
 */
export function searchGraph(
  graph: MemoryGraph,
  query: string,
  options: { readonly limit?: number } = {},
): GraphMatch[] {
  const needle = query.trim().toLowerCase();
  if (!needle) return [];
  const limit = options.limit ?? 50;
  const matches: GraphMatch[] = [];

  for (const node of graph.nodes) {
    const field = matchField(node, needle);
    if (field) matches.push({ node, field });
    if (matches.length >= limit) break;
  }
  return matches;
}

function matchField(node: GraphNode, needle: string): GraphMatch["field"] | null {
  if (node.kind === "memory") {
    if (node.fullLabel.toLowerCase().includes(needle)) return "text";
    return null;
  }
  if (node.kind === "slot") {
    if (node.fullLabel.toLowerCase().includes(needle)) return "slot";
    return null;
  }
  if (node.kind === "session") {
    if (node.fullLabel.toLowerCase().includes(needle)) return "session";
    return null;
  }
  if (node.kind === "user") {
    if (node.fullLabel.toLowerCase().includes(needle)) return "user";
    return null;
  }
  return null;
}

/**
 * 结构化问题的清单 —— 每条都能**从图里算出来**。
 *
 * 「谁的记忆最多」这类问题看起来像统计，其实就是度数：记忆节点的度数
 * 恒为 1（只连着属主），所以「某用户的记忆数」= 该 user 节点的度数。
 * 「哪些记忆在同一个槽位」= 槽位节点的邻居里的记忆节点。
 */
export const GRAPH_QUESTIONS = [
  { id: "busiest_owner", label: "谁的记忆最多？" },
  { id: "contested_slots", label: "哪些槽位有多条记忆？" },
  { id: "shared_sessions", label: "哪些会话贡献了多条记忆？" },
  { id: "unlinked_memories", label: "哪些记忆没有槽位也没有来源？" },
] as const;

export type GraphQuestionId = (typeof GRAPH_QUESTIONS)[number]["id"];

/**
 * 回答一个结构化问题。**只读图**，不生成文本。
 *
 * 答案里的 ``nodes`` 是「被问题命中的节点」，``edges`` 是这些节点**之间**
 * 以及它们与图的关系边（画布据此高亮）。
 */
export function answerGraphQuestion(
  graph: MemoryGraph,
  questionId: GraphQuestionId,
): GraphAnswer {
  switch (questionId) {
    case "busiest_owner":
      return busiestOwner(graph);
    case "contested_slots":
      return contestedSlots(graph);
    case "shared_sessions":
      return sharedSessions(graph);
    case "unlinked_memories":
      return unlinkedMemories(graph);
  }
}

function busiestOwner(graph: MemoryGraph): GraphAnswer {
  const owners = graph.nodes
    .filter((node) => node.kind === "user")
    .sort((a, b) => b.degree - a.degree || a.label.localeCompare(b.label));
  const top = owners[0];
  const nodes = top ? [top] : [];
  return {
    id: "busiest_owner",
    nodes,
    edges: edgesOf(graph, nodes),
    summary: top
      ? `「${top.label}」名下有 ${top.degree} 条记忆（图中最多）。`
      : "图里没有用户节点。",
  };
}

function contestedSlots(graph: MemoryGraph): GraphAnswer {
  const slots = graph.nodes
    .filter((node) => node.kind === "slot" && node.degree > 1)
    .sort((a, b) => b.degree - a.degree || a.label.localeCompare(b.label));
  return {
    id: "contested_slots",
    nodes: slots,
    edges: edgesOf(graph, slots),
    summary: slots.length
      ? `有 ${slots.length} 个槽位存在多条记忆（同槽位的记忆互相排斥，冲突时新事实会取代旧事实）。`
      : "没有槽位存在多条记忆。",
  };
}

function sharedSessions(graph: MemoryGraph): GraphAnswer {
  const sessions = graph.nodes
    .filter((node) => node.kind === "session" && node.degree > 1)
    .sort((a, b) => b.degree - a.degree || a.label.localeCompare(b.label));
  return {
    id: "shared_sessions",
    nodes: sessions,
    edges: edgesOf(graph, sessions),
    summary: sessions.length
      ? `有 ${sessions.length} 个会话贡献了多条记忆。`
      : "没有会话贡献多条记忆。",
  };
}

function unlinkedMemories(graph: MemoryGraph): GraphAnswer {
  const memoryIds = new Set(
    graph.nodes.filter((node) => node.kind === "memory").map((node) => node.id),
  );
  const linked = new Set<string>();
  for (const edge of graph.edges) {
    if (edge.kind !== "owner") {
      linked.add(edge.source);
      linked.add(edge.target);
    }
  }
  const nodes = graph.nodes.filter(
    (node) => memoryIds.has(node.id) && !linked.has(node.id),
  );
  return {
    id: "unlinked_memories",
    nodes,
    edges: edgesOf(graph, nodes),
    summary: nodes.length
      ? `${nodes.length} 条记忆既没有冲突槽位也没有来源引用 —— 它们在图上只连着属主。`
      : "每条记忆都有槽位或来源引用。",
  };
}

/** 取与给定节点集合相关的边（两端都在集合里，或一端在集合里）。 */
function edgesOf(graph: MemoryGraph, nodes: readonly GraphNode[]): GraphEdge[] {
  const ids = new Set(nodes.map((node) => node.id));
  return graph.edges.filter((edge) => ids.has(edge.source) || ids.has(edge.target));
}

/**
 * 两个节点之间的**最短路径**（BFS，只走图的边）。
 *
 * 「这条记忆和那条记忆有关系吗」是图谱最自然的提问，而答案不是生成的 ——
 * **通**（有路径）还是**不通**（没路径）是图的拓扑事实。找到路径后画布
 * 高亮它，读者就看见了「它们怎么连上的」。
 *
 * 返回 ``null`` 表示不连通（**别把它说成「没有关系」** —— 图只覆盖了一页
 * 记忆，不连通可能只是因为不在同一页）。
 */
export function shortestPath(
  graph: MemoryGraph,
  fromId: string,
  toId: string,
): GraphNode[] | null {
  if (fromId === toId) {
    const self = graph.nodes.find((node) => node.id === fromId);
    return self ? [self] : null;
  }
  const adjacency = new Map<string, string[]>();
  for (const edge of graph.edges) {
    if (!adjacency.has(edge.source)) adjacency.set(edge.source, []);
    if (!adjacency.has(edge.target)) adjacency.set(edge.target, []);
    adjacency.get(edge.source)!.push(edge.target);
    adjacency.get(edge.target)!.push(edge.source);
  }
  const previous = new Map<string, string>();
  const queue: string[] = [fromId];
  const visited = new Set<string>([fromId]);
  while (queue.length > 0) {
    const current = queue.shift()!;
    for (const next of adjacency.get(current) ?? []) {
      if (visited.has(next)) continue;
      visited.add(next);
      previous.set(next, current);
      if (next === toId) {
        const chain: string[] = [toId];
        let cursor = toId;
        while (previous.has(cursor)) {
          cursor = previous.get(cursor)!;
          chain.unshift(cursor);
        }
        return chain
          .map((id) => graph.nodes.find((node) => node.id === id))
          .filter((node): node is GraphNode => Boolean(node));
      }
      queue.push(next);
    }
  }
  return null;
}
