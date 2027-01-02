/** 记忆图谱的数据推导（纯函数，无 DOM）。
 *
 * 后端没有图关系端点：`/admin/api/memories` 只回一页条目（`AdminMemoryItem`）。
 * 图谱不发明关系，只把条目里**已经有**的三个维度显式化成边：
 *
 *   memory → user     归属（每条记忆必有一条）
 *   memory → slot     冲突槽位（`conflict_slot` 非空才有）—— 同槽位记忆互斥：
 *                     新事实进来会把槽位里的旧事实挤成 SUPERSEDED。
 *   memory → session  来源会话（`source_refs[].session_id` 非空才有）
 *
 * 为什么不画「A 取代了 B」：本地索引只存**结果状态**（SUPERSEDED），没有记录
 * 取代者是哪一条。按槽位 + 时间倒推会造出一条后端没说过的事实 —— 治理台里
 * 「看起来有、其实推出来」的关系比没有关系更危险。槽位 hub 只表达「它们在
 * 同一个槽位里」，这是数据里真有的。
 *
 * 编号前缀（`memory:` / `user:` / `slot:` / `session:`）避免三种维度的 ID
 * 撞名 —— 记忆 ID 与用户 ID 都是自由字符串，不加前缀时 d3-force 的 link
 * 索引会把两个不同维度的节点并成一个。
 */

import type { AdminMemoryItem } from "@/api/client";

export type GraphNodeKind = "memory" | "user" | "slot" | "session" | "entity";

export interface GraphNode {
  /** 带维度前缀的唯一 ID（d3-force 的 forceLink 按它建索引）。 */
  id: string;
  kind: GraphNodeKind;
  /** 图上的短标签（canvas 常驻绘制的 hub 标签、列表行标题）。 */
  label: string;
  /** 列表与 tooltip 用的完整文本。 */
  fullLabel: string;
  /** memory 节点才有：对应的记忆条目（点击它打开详情抽屉）。 */
  memory?: AdminMemoryItem;
  /** 记忆状态（memory 节点才有），用于按 `--cat-*` 上色。 */
  status?: string;
  /** 邻居数（决定节点大小与高亮强度）。 */
  degree: number;
  /** 绘制半径（CSS px）。 */
  radius: number;
}

export interface GraphEdge {
  source: string;
  target: string;
  kind: "owner" | "slot" | "source" | "attribute";
}

/** 实体边（后端 `/admin/api/entity-edges` 返回，B7(a) / ADR-0042）。 */
export interface EntityEdge {
  edge_id: string;
  memory_id: string;
  entity_name: string;
  entity_kind: string;
  memory_text: string;
  memory_status: string;
  memory_type: string | null;
}

export interface MemoryGraph {
  nodes: GraphNode[];
  edges: GraphEdge[];
  /** 既没有槽位也没有来源会话的记忆数 —— 它们在图上只连着一个 user 叶子。 */
  unlinked: number;
  counts: Record<GraphNodeKind, number>;
}

/** 标签最长显示字符数：超过就截断（完整文本在列表与 tooltip 里）。 */
const LABEL_MAX = 14;

function shortLabel(text: string): string {
  const trimmed = text.trim();
  if (!trimmed) return "（空）";
  return trimmed.length > LABEL_MAX ? `${trimmed.slice(0, LABEL_MAX)}…` : trimmed;
}

/** memory 节点半径：召回次数越多越大（`sqrt` 压一下长尾，别让常召回的把图撑爆）。 */
function memoryRadius(recallCount: number): number {
  const clamped = Math.max(0, Math.min(recallCount, 100));
  return 5 + Math.min(7, Math.sqrt(clamped));
}

/** hub 节点半径：固定小圆（它们是骨架，不该抢走记忆节点的注意力）。 */
const HUB_RADIUS = 4;

export function buildMemoryGraph(
  memories: readonly AdminMemoryItem[],
  entityEdges: readonly EntityEdge[] = [],
): MemoryGraph {
  const nodes = new Map<string, GraphNode>();
  const edges: GraphEdge[] = [];
  const seenEdge = new Set<string>();

  const ensure = (
    id: string,
    kind: GraphNodeKind,
    label: string,
    extra?: Partial<GraphNode>,
  ): GraphNode => {
    const existing = nodes.get(id);
    if (existing) return existing;
    const node: GraphNode = {
      id,
      kind,
      label,
      fullLabel: label,
      degree: 0,
      radius: kind === "memory" ? memoryRadius(extra?.memory?.recall_count ?? 0) : HUB_RADIUS,
      ...extra,
    };
    nodes.set(id, node);
    return node;
  };

  const link = (source: GraphNode, target: GraphNode, kind: GraphEdge["kind"]) => {
    const key = `${source.id}→${target.id}:${kind}`;
    if (seenEdge.has(key)) return;
    seenEdge.add(key);
    edges.push({ source: source.id, target: target.id, kind });
    source.degree += 1;
    target.degree += 1;
  };

  let unlinked = 0;
  for (const memory of memories) {
    const memoryNode = ensure(`memory:${memory.memory_id}`, "memory", shortLabel(memory.memory_text), {
      fullLabel: memory.memory_text,
      memory,
      status: memory.memory_status,
    });

    const user = ensure(`user:${memory.user_id}`, "user", memory.user_id);
    link(memoryNode, user, "owner");

    const slot = memory.conflict_slot?.trim();
    let linked = false;
    if (slot) {
      const slotNode = ensure(`slot:${slot}`, "slot", slot);
      link(memoryNode, slotNode, "slot");
      linked = true;
    }

    for (const ref of memory.source_refs ?? []) {
      const sessionId = ref.session_id?.trim();
      if (!sessionId) continue;
      // 会话 id **不截断**：渲染层要按「保留尾部」的方式缩写
      // （`education_episode_rewrite_en_003` → `education_003`）。
      //
      // 为什么不在这里截断：通用的「取前 14 字符」会把 32 个字符的会话
      // id 变成 `education_epis…` —— 十个会话的标签长得一模一样，
      // 区分度归零（实测）。会话 id 的信息在**尾部**（领域 + 序号）。
      const sessionNode = ensure(`session:${sessionId}`, "session", sessionId);
      link(memoryNode, sessionNode, "source");
      linked = true;
    }

    if (!linked) unlinked += 1;
  }

  // 实体边（B7(a) / ADR-0042）：memory → entity（这条事实讲哪个实体）。
  //
  // 边来自**独立的后端端点**（`/admin/api/entity-edges`），不是从条目推导 ——
  // 实体关系是后端**显式落库**的事实（`ins_memory_entity_edge`），前端不猜。
  //
  // 只连**本页有的记忆**：图谱的取样是一页（最多 200 条），边指向的��实
  // 不在这一页时，连过去会造出指向不存在节点的边。
  for (const edge of entityEdges) {
    const memoryNode = nodes.get(`memory:${edge.memory_id}`);
    if (!memoryNode) continue;
    const entityNode = ensure(`entity:${edge.entity_name}`, "entity", shortLabel(edge.entity_name), {
      fullLabel: edge.entity_name,
    });
    link(memoryNode, entityNode, "attribute");
  }

  const counts: Record<GraphNodeKind, number> = {
    memory: 0,
    user: 0,
    slot: 0,
    session: 0,
    entity: 0,
  };
  for (const node of nodes.values()) counts[node.kind] += 1;

  return { nodes: [...nodes.values()], edges, unlinked, counts };
}

/** 取某个节点的 1-hop 邻居（含自身）—— 高亮与「关联记忆」列表共用。 */
export function neighborsOf(graph: MemoryGraph, nodeId: string | null): Set<string> {
  const out = new Set<string>();
  if (!nodeId) return out;
  out.add(nodeId);
  for (const edge of graph.edges) {
    if (edge.source === nodeId) out.add(edge.target);
    else if (edge.target === nodeId) out.add(edge.source);
  }
  return out;
}

/** 记忆状态 → 分类色 token（与 `MEMORY_STATUS_ORDER` 同一套，不在组件里另写一份）。 */
export const STATUS_COLOR_TOKEN: Record<string, string> = {
  ACTIVE: "--cat-1",
  SUPERSEDED: "--cat-2",
  DELETED: "--cat-3",
  SUPPRESSED: "--cat-4",
};
