/** 记忆图谱的**视觉策略与布局**（纯函数，无 DOM、无 canvas）。
 *
 * 为什么单独一个文件：画布组件原本同时塞着「布局」「配色」「标签策略」
 * 三件事，任何一处要改都得在 440 行的组件里翻。而这三件事**每一件都是
 * 可测的契约**：
 *
 *   - 分组布局：不同 kind 的节点必须在不同的空间区域，且**同一用户的记忆
 *     聚成簇** —— 否则 200 个记忆与 73 个会话挤在同一团里，谁也认不出谁；
 *   - 标签预算：同时显示几个标签、给谁显示 —— 这是「200 条记忆里那 73 个
 *     32 字符会话 id 互相压盖」的根因所在；
 *   - 边的类型视觉：4 种边（归属 / 槽位 / 来源 / 实体）必须有 4 种可区分
 *     的画法，否则 572 条边全是同一种灰线，读不出结构。
 *
 * 这些都是**纯计算**（给定坐标与尺寸算出该画什么），所以可以脱离浏览器
 * 断言 —— 视觉回归基线只能告诉你「像素变了」，护栏要告诉你「为什么该变」。
 *
 * 不引入任何依赖：布局力来自已在用的 `d3-force`（ISC，零依赖，固定种子
 * LCG）；分组网格是自实现的两趟遍历（照 d3-hierarchy `cluster()` 的范式：
 * 先算尺寸再归一化，无迭代、无随机）。
 *
 * ## 上游借鉴（见 docs/research/2026-12-31-admin-console-ui-research.md）
 *
 *   - cognee 的 `pickNonOverlappingLabels()`：优先级降序贪心剔除 + 节点圆
 *     本身作为障碍物（标签压住**别的**节点圆会被误读成那个节点的标签）；
 *   - PortOS `GraphCanvas.jsx`：按边类型分组渲染 + 端点标记；
 *   - force-graph：命中区可单独放大（hub 半径 4px 时实际只有 10px 直径，
 *     73 个 hub 极难点中）。
 */

import { hierarchy, treemap } from "d3-hierarchy";
import type { HierarchyRectangularNode } from "d3-hierarchy";
import type { GraphEdge, GraphNode, GraphNodeKind, MemoryGraph } from "@/lib/memory-graph";

/** 边的 4 种类型各自怎么画（线型 + 粗细 + 端点）。 */
export interface EdgeStyle {
  /** 虚线：`.` / `-` / `""`（实线）。 */
  readonly dash: string;
  /** 线宽（CSS px）。 */
  readonly width: number;
  /** 透明度基准（高亮时另算）。 */
  readonly alpha: number;
  /** 端点标记：`none` / `dot`（实心小点）/ `ring`（空心环）。 */
  readonly cap: "none" | "dot" | "ring";
  /** 端点标记半径（cap 不为 none 时有效）。 */
  readonly capRadius: number;
}

/**
 * 4 种边的视觉区分。
 *
 * 为什么这样分：**形状差异 > 颜色差异**。颜色只有 6 档分类色，而边有 4 类；
 * 线型 + 端点标记是无限档的，且在暗色主题与色觉障碍下依然可分。
 *
 * 归属边（owner）最密（每条记忆都有一条），所以最细最淡；
 * 槽位边（slot）是治理语义的核心（互斥），所以最粗最实；
 * 来源边（source）用虚线，实体边（attribute）用点线 + 端点环。
 */
export const EDGE_STYLES: Record<GraphEdge["kind"], EdgeStyle> = {
  owner: { dash: "", width: 1, alpha: 0.28, cap: "none", capRadius: 0 },
  slot: { dash: "", width: 2, alpha: 0.75, cap: "dot", capRadius: 2.5 },
  source: { dash: "4 3", width: 1.2, alpha: 0.5, cap: "none", capRadius: 0 },
  attribute: { dash: "1 3", width: 1.4, alpha: 0.65, cap: "ring", capRadius: 3.5 },
};

/**
 * 每种节点类型的**形态**。
 *
 * 为什么用形态而不是只靠颜色编码：图上 5 种 kind（记忆 / 用户 / 槽位 /
 * 来源会话 / 实体），其中 4 种是 hub。颜色档位有限（6 档分类色，且状态色
 * 已被记忆状态占用），而形态是无限档的 —— 形状能在暗色主题、灰度打印、
 * 色觉障碍下继续区分。
 *
 * `memory` 的状态色留给**实心圆**（它本来就是实心的），其余 4 种 hub
 * 用不同形状的空心标记，视觉重量都低于记忆节点 —— hub 是骨架，不该抢
 * 注意力。
 */
export type NodeShape = "disc" | "square" | "diamond" | "triangle" | "hexagon";

export const NODE_SHAPES: Record<GraphNodeKind, NodeShape> = {
  memory: "disc",
  user: "square",
  slot: "diamond",
  session: "triangle",
  entity: "hexagon",
};

/**
 * 标签的显示预算。
 *
 * 根因：旧实现对 **所有 hub** 常驻绘制标签（`node.kind !== "memory" &&
 * showHubLabels`），而 hub 里包含 73 个 32 字符的会话 id —— 在 840×480
 * 的画布上，它们互相压盖成一团糊字（用户截图里那坨）。
 *
 * 新策略：**按重要度排序取前 N 个**，其余只在悬停 / 选中 / 路径上出现。
 * 「重要度」= 度数（连接数），这是图里已有的结构事实，不需要新数据。
 */
export interface LabelBudget {
  /** 最多同时显示的标签数。 */
  readonly max: number;
  /** 标签之间的最小间距（CSS px）。用于剔除重叠。 */
  readonly minGap: number;
}

export const DEFAULT_LABEL_BUDGET: LabelBudget = {
  max: 96,
  minGap: 2,
};

/** 标签候选的优先级打分：度数越高越优先，同度数按 id 稳定排序。 */
export function labelPriority(node: GraphNode): number {
  return node.degree;
}

/**
 * 选出要常驻显示标签的节点。
 *
 * 规则：
 *   1. 只考虑 hub（记忆节点的标签本来就要靠悬停才出）；
 *   2. 按度数降序，度数相同按 id 升序（**确定性**：同分必须有稳定序，
 *      否则布局/标签会在两次渲染间抖动，视觉回归门禁直接红）；
 *   3. 取前 `budget.max` 个。
 *
 * 记忆节点不参与常驻标签 —— 它们有 200 个，任何一个常驻都会挤掉别人。
 */
export function selectLabelNodes(
  nodes: readonly GraphNode[],
  budget: LabelBudget = DEFAULT_LABEL_BUDGET,
): GraphNode[] {
  const hubs = nodes.filter((node) => node.kind !== "memory");
  return hubs
    .slice()
    .sort(
      (a, b) =>
        labelPriority(b) - labelPriority(a) || a.id.localeCompare(b.id),
    )
    .slice(0, budget.max);
}

/**
 * 标签占位框（以节点中心为原点的矩形）。
 *
 * 尺寸按**实际文字长度**算而不是固定值：中文与拉丁字母的宽度差很大，
 * 固定框会把短标签也占成一整块，白白挤掉邻居。
 *
 * `align` 决定 x 是**中心**（居中标签）还是**左边缘**（左对齐标签）。
 */
export function labelBox(
  text: string,
  x: number,
  y: number,
  fontSize: number,
  align: "center" | "left" = "center",
): Box {
  // 粗略字宽：CJK 约 1.0em，拉丁/数字约 0.55em。
  let units = 0;
  for (const char of text) {
    units += /[⺀-鿿　-〿＀-￯]/.test(char) ? 1 : 0.55;
  }
  const w = Math.max(12, units * fontSize);
  const h = fontSize * 1.2;
  return { x: align === "left" ? x : x - w / 2, y, w, h };
}

/** 一个矩形。 */
export interface Box {
  x: number;
  y: number;
  w: number;
  h: number;
}

/** 两个矩形是否重叠（含 minGap 的安全间距）。 */
function overlaps(a: Box, b: Box, gap: number): boolean {
  return !(
    a.x + a.w + gap <= b.x ||
    b.x + b.w + gap <= a.x ||
    a.y + a.h + gap <= b.y ||
    b.y + b.h + gap <= a.y
  );
}

/** 一个待画标签。 */
export interface LabelCandidate {
  readonly node: GraphNode;
  readonly x: number;
  readonly y: number;
  /** 越大越优先。`Infinity` = 无条件放置（选中 / 悬停的节点）。 */
  readonly priority: number;
  /** 标签的对齐方式（决定占位框的 x 是中心还是左边缘）。 */
  readonly align?: "center" | "left";
  /**
   * 实际绘制的文本。
   *
   * 为什么单独给：占位框必须与**画出来的字**同宽。共享区的标签用缩写
   * （会话 id 的信息在尾部），若用原标签算宽度，框会偏大，把本该放得下
   * 的标签挤掉。
   */
  readonly text?: string;
}

/**
 * 按优先级剔除互相重叠的标签。
 *
 * 贪心：优先级高的先占位，后来的若与之重叠就放弃。
 *
 * 为什么贪心够用：标签预算只有几十个，冲突图是稀疏的，O(n²) 的贪心
 * 在这个量级上可忽略。而贪心的结果**完全确定**（同优先级有稳定序），
 * 不引入随机。
 *
 * `obstacles` 是**别的节点的圆**（cognee 的做法）：标签压住另一个节点圆时，
 * 人眼会把它误读成那个节点的标签 —— 那是比标签互相压盖更隐蔽的错误。
 */
export function resolveLabelCollisions(
  candidates: readonly LabelCandidate[],
  fontSize: number,
  budget: LabelBudget = DEFAULT_LABEL_BUDGET,
  obstacles: readonly Box[] = [],
): GraphNode[] {
  const placed: Box[] = [];
  const kept: GraphNode[] = [];
  const ordered = candidates
    .slice()
    .sort((a, b) => b.priority - a.priority || a.node.id.localeCompare(b.node.id));
  for (const candidate of ordered) {
    if (kept.length >= budget.max) break;
    const box = labelBox(
      candidate.text ?? candidate.node.label,
      candidate.x,
      candidate.y,
      fontSize,
      candidate.align ?? "center",
    );
    // 优先级 Infinity 的标签（选中 / 悬停）无条件放置：它必须看得见，
    // 哪怕压住别的东西。
    if (candidate.priority !== Number.POSITIVE_INFINITY) {
      if (placed.some((other) => overlaps(box, other, budget.minGap))) continue;
      if (obstacles.some((other) => overlaps(box, other, 1))) continue;
    }
    placed.push(box);
    kept.push(candidate.node);
  }
  return kept;
}

/**
 * 一个分组（簇）：一个用户 + 它的记忆。
 *
 * 为什么按用户分组：这是图里**唯一真实存在的、且数量合适的分组单位** ——
 * 「这条记忆属于谁」是条目里的字段（`memory-graph.ts` 的 owner 边），
 * 不是前端推导的。而簇的规模天然小（一个用户几条记忆），所以**每个簇
 * 放得下一个标签** —— 这是把「73 个 32 字符会话 id 挤成一坨」变成
 * 「73 个 7 字符用户 id 排得开」的关键。
 */
export interface GraphCluster {
  /** 簇的用户节点 id。 */
  readonly userId: string;
  /** 簇内记忆节点 id。 */
  readonly memoryIds: readonly string[];
  /** 簇标签（用户 id）。 */
  readonly label: string;
  /** 簇的锚点（簇中心）。 */
  x: number;
  y: number;
  /** 簇的包围盒（画淡底纹用）。 */
  box: Box;
}

/** 布局结果：每个节点的目标锚点 + 簇 + 共享骨架的分区。 */
export interface GraphLayout {
  /** 节点 id → 目标锚点。 */
  readonly anchors: Map<string, { x: number; y: number }>;
  /** 簇（按锚点排序，画底纹用）。 */
  readonly clusters: readonly GraphCluster[];
  /** 共享骨架（会话 / 槽位 / 实体）的分区名，用于画分区标题。 */
  readonly sharedLanes: readonly {
    kind: GraphNodeKind;
    label: string;
    /** 段的左边缘 x（标题与节点都从这里起算）。 */
    x: number;
    /** 段标题的 y（段首行上方）。 */
    y: number;
  }[];
  /**
   * 节点 id → 它所属格子的宽高。
   *
   * 为什么需要：共享区的会话节点各占一个小格子，格子宽度决定它的标签
   * **能不能画**（`education_episode_rewrite_en_003` 这种 32 字符 id 在
   * 40px 宽的格子里横跨三个邻居 —— 实测一排 `education_epis…` 互相压盖）。
   * 格子够宽才画标签，是这条约束的落点。
   */
  readonly cellSizes: Map<string, { w: number; h: number }>;
  /**
   * 共享区里**放不下而合并**的 hub 标记。
   *
   * 为什么有合并：56 个会话在一页 200 条记忆里，物理上放不下 56 行
   * 可读标签（实测行高只有 7.4px）。合并成一个「+N 个来源会话」的标记，
   * 它们的连接由**聚合边**表达（粗细编码连接数），完整清单在右侧节点
   * 列表里。
   */
  readonly overflowMarkers: readonly {
    id: string;
    kind: GraphNodeKind;
    count: number;
    label: string;
  }[];
}

/** 分区名（画布上的分区标题）。 */
export const ZONE_LABEL: Record<GraphNodeKind, string> = {
  memory: "记忆",
  user: "用户",
  slot: "槽位",
  session: "来源会话",
  entity: "实体",
};

/** 一个矩形。 */
export interface Rect {
  x: number;
  y: number;
  w: number;
  h: number;
}

/**
 * Squarified treemap（Bruls, Huizing & van Wijk, 2000）。
 *
 * 用 `d3-hierarchy` 的 `treemap()`（ISC，零依赖，105KB）而不是自实现：
 * 自己推导 squarified 的「行厚度 / 最扁平度」公式**推错过两次**
 * （第一版把行厚度算成 `rowSum * shortSide / remainingArea`，导致所有簇
 * 高度为 0、挤成顶部一条带；第二版面积只填了 37%）。squarified 的
 * 边界条件多，写错不报错、只是画得歪 —— 这正是该用成熟实现的场景。
 *
 * 与仓库既有依赖同源：`d3-force` 与 `d3-hierarchy` 都是 Mike Bostock 的
 * ISC 模块，风格与确定性（无随机、无迭代）一致。
 */
export function squarifiedTreemap(values: readonly number[], rect: Rect): Rect[] {
  if (values.length === 0) return [];
  // 每个值一个子节点（平铺一层）：d3 的 hierarchy 需要树结构。
  const flat = hierarchy<{ name: string; value: number }>({
    name: "root",
    value: 0,
    children: values.map((value, index) => ({
      name: String(index),
      value: Math.max(0, value),
    })),
  } as { name: string; value: number; children?: { name: string; value: number }[] })
    .sum((node) => node.value)
    .sort((a, b) => (b.value ?? 0) - (a.value ?? 0));
  const laid = treemap<{ name: string; value: number }>()
    .size([rect.w, rect.h])
    .padding(0)(flat) as unknown as HierarchyRectangularNode<
    { name: string; value: number }
  >;
  return (laid.children ?? []).map((child) => ({
    x: rect.x + child.x0,
    y: rect.y + child.y0,
    w: child.x1 - child.x0,
    h: child.y1 - child.y0,
  }));
}

/**
 * 计算图谱的分组布局（纯函数，**无迭代、无随机**）。
 *
 * 做法照 d3-hierarchy `cluster()` 的范式（两趟遍历：先算尺寸，再归一化）：
 *
 *   主区（左 ~66%）：**用户的簇网格**。每个用户一格，格内是它的记忆。
 *   共享区（右 ~34%）：会话 / 槽位 / 实体各占一条纵向泳道。
 *
 * 为什么主区放「用户 + 它的记忆」而不是把用户单独摆一列：归属边是图里
 * 最多的边（每条记忆一条），让归属两端挨着，归属边就是**短线**；长的
 * 只剩共享骨架的边（会话 / 槽位），它们有线型可辨。
 *
 * 网格列数按**画布长宽比**算（`cols ≈ √(n·宽/高)`），否则 73 个簇会被
 * 排成一条细长条。
 */
export function computeGraphLayout(
  graph: MemoryGraph,
  width: number,
  height: number,
): GraphLayout {
  const anchors = new Map<string, { x: number; y: number }>();
  const cellSizes = new Map<string, { w: number; h: number }>();
  const overflowMarkers: {
    id: string;
    kind: GraphNodeKind;
    count: number;
    label: string;
  }[] = [];

  // ── 第一趟：按 owner 边把记忆归到用户 ──
  const ownerOf = new Map<string, string>();
  for (const edge of graph.edges) {
    if (edge.kind !== "owner") continue;
    const source = edge.source;
    const target = edge.target;
    // owner 边是 memory → user；哪端是 user 由 kind 决定。
    const sourceNode = graph.nodes.find((node) => node.id === source);
    const targetNode = graph.nodes.find((node) => node.id === target);
    if (!sourceNode || !targetNode) continue;
    if (sourceNode.kind === "memory" && targetNode.kind === "user") {
      ownerOf.set(source, target);
    } else if (targetNode.kind === "memory" && sourceNode.kind === "user") {
      ownerOf.set(target, source);
    }
  }

  const users = graph.nodes.filter((node) => node.kind === "user");
  const memories = graph.nodes.filter((node) => node.kind === "memory");

  // 簇：每个用户一簇（含它的记忆）。没有记忆的用户也成一簇（空簇）。
  const clusters: GraphCluster[] = users.map((user) => {
    const memoryIds = memories
      .filter((memory) => ownerOf.get(memory.id) === user.id)
      .map((memory) => memory.id);
    return { userId: user.id, memoryIds, label: user.label, x: 0, y: 0, box: { x: 0, y: 0, w: 0, h: 0 } };
  });
  // 没有 owner 边的孤儿记忆（后端条目必有归属，理论上不会有；防御性归到
  // 一个匿名簇里，不丢节点）。
  const orphans = memories.filter((memory) => !ownerOf.has(memory.id));
  if (orphans.length > 0) {
    clusters.push({
      userId: "__orphan__",
      memoryIds: orphans.map((memory) => memory.id),
      label: "未归属",
      x: 0,
      y: 0,
      box: { x: 0, y: 0, w: 0, h: 0 },
    });
  }

  // 簇的排序：**确定性**。按簇规模降序，同规模按 id 升序。
  clusters.sort((a, b) => b.memoryIds.length - a.memoryIds.length || a.userId.localeCompare(b.userId));

  // 共享骨架（会话 / 槽位 / 实体）：不属于任何簇，单独占右区。
  //
  // 三段各占一段、上下排列 —— 不是「一维泳道」。
  //
  // 为什么不用一维泳道：56 个会话节点挤在 50px 宽的竖条里，纵向只有
  // 9px 间距 —— 节点直接叠在一起（实测：泳道里只看得见 6 个三角）。
  const sharedKinds: GraphNodeKind[] = ["session", "slot", "entity"];
  const sharedNodes = graph.nodes.filter((node) => sharedKinds.includes(node.kind));

  // ── 第二趟：把簇摆进主区 ──
  //
  // 簇**按记忆数分配面积**（squarified treemap）。
  //
  // 为什么不用等分网格：48 个用户簇里，有的有 9 条记忆、有的只有 1 条。
  // 等分格子时，9 条记忆的簇装不下（每条记忆需要 ~1300px²，而等分格只有
  // ~5500px² / 4 条），节点被斥力挤出格子、跑到邻居簇里 —— 簇底纹形同虚设
  // （实测：簇底纹与节点完全对不上）。
  //
  // squarified treemap（Bruls 等 2000）：每轮挑「最扁平」的一行/列，
  // 让矩形的宽高比尽量接近 1。
  const padding = 18;
  // 主区 62% / 共享区 38%：共享区的行要放得下 14 字符的会话 id
  // （~90px 标签 + 节点 + 间距 ≈ 130px 起），太窄就只剩「education_epis…」
  // 这种截断串；而主区是记忆（主体），簇的底纹与标签能读就行。
  //
  // 两区的宽度**必须铺满画布**（旧版 `width*0.66 - padding` 与
  // `width - mainLeft - mainWidth - padding` 各扣一次 padding，右边空出
  // 1/5 画布 —— 实测右侧一大片空白）。
  const gutter = padding * 2;
  // **窄画布放弃共享区**：宽度不够放一行可读的会话标签时，把共享区砍掉，
  // 主区占满整个画布。
  //
  // 为什么：移动端画布只有 ~330px 宽，分成 62/38 之后主区只剩 205px ——
  // 48 个簇挤在里面，簇标签糊成一片（实测）。共享骨架的完整清单在右侧
  // 节点列表里（canvas 是 aria-hidden 的纯呈现层，列表才是无障碍等价物），
  // 所以砍掉它**不丢信息**。
  const SHARED_MIN_WIDTH = 200;
  const hasSharedArea = width - gutter - SHARED_MIN_WIDTH >= 140;
  const mainWidth = hasSharedArea ? (width - gutter) * 0.62 : width - gutter;
  const mainLeft = padding;
  const mainHeight = height - padding * 2;

  const squarify = squarifiedTreemap(
    clusters.map((cluster) => cluster.memoryIds.length || 1),
    { x: mainLeft, y: padding, w: mainWidth, h: mainHeight },
  );

  // **窄画布：主区直接排布记忆节点，不做簇。**
  //
  // 为什么：移动端画布 ~322px 宽。48 个用户簇每个只分到 ~2600px²，而
  // 4 条记忆需要 ~3400px² —— 硬画就是节点溢出簇、互相叠成一坨色块
  // （实测）。簇是**宽画布的奢侈品**：它要占面积才能表达「归属」。
  //
  // 窄画布的正确取舍：**放弃簇，直接把记忆排成 treemap**（记忆是主体，
  // 它们才是要看的），归属关系靠「每个记忆节点连到它的用户节点」表达 ——
  // 用户节点在窄画布下退化成每簇一个小方块。
  if (!hasSharedArea) {
    const memoryNodes = graph.nodes
      .filter((node) => node.kind === "memory")
      .sort((a, b) => a.id.localeCompare(b.id));
    if (memoryNodes.length > 0) {
      // **只画放得下的记忆节点**（按召回次数从多到少放，装不下就停）。
      //
      // 为什么：treemap 把画布分成等大的小格，而记忆节点的直径随召回
      // 次数变（5–12px 半径 ⇒ 10–24px 直径），格子装不下就必然重叠
      // （实测：322px 宽放 200 个记忆，格子 ~30px，一半节点重叠）。
      //
      // 优先放**召回最多的**那些 —— 它们是最常被用到的记忆（召回次数是
      // 后端给的真实字段）。
      //
      // 容量**按节点自身尺寸逐个累加**决定，不用「格子面积 ÷ 平均需求」
      // 估算 —— 后者对大小悬殊的节点不准（实测按最大节点算只剩 2 个，
      // 按平均算会放进装不下的节点）。
      const totalArea = mainWidth * mainHeight;
      const ordered = memoryNodes
        .slice()
        .sort((a, b) => (b.memory?.recall_count ?? 0) - (a.memory?.recall_count ?? 0));
      const shown: GraphNode[] = [];
      let usedArea = 0;
      for (const node of ordered) {
        const need = (node.radius * 2 + 4) ** 2;
        if (usedArea + need > totalArea) break;
        usedArea += need;
        shown.push(node);
      }
      shown.sort((a, b) => a.id.localeCompare(b.id));
      const cells = squarifiedTreemap(
        shown.map(() => 1),
        { x: mainLeft, y: padding, w: mainWidth, h: mainHeight },
      );
      shown.forEach((node, nodeIndex) => {
        const cell = cells[nodeIndex];
        if (!cell) return;
        anchors.set(node.id, { x: cell.x + cell.w / 2, y: cell.y + cell.h / 2 });
        cellSizes.set(node.id, { w: cell.w, h: cell.h });
      });
      // 用户节点：放在它的**第一条记忆**旁边（不是质心 —— 48 个用户的
      // 质心都在画布中央，会聚成一坨方块，实测）。
      const seenUsers = new Set<string>();
      for (const node of shown) {
        const owner = ownerOf.get(node.id);
        if (!owner || seenUsers.has(owner)) continue;
        seenUsers.add(owner);
        const anchor = anchors.get(node.id)!;
        anchors.set(owner, { x: anchor.x - 14, y: anchor.y });
      }
    }
    return { anchors, clusters: [], sharedLanes: [], cellSizes, overflowMarkers: [] };
  }

  clusters.forEach((cluster, index) => {
    const rect = squarify[index]!;
    cluster.x = rect.x + rect.w / 2;
    cluster.y = rect.y + rect.h / 2;
    cluster.box = { x: rect.x + 2, y: rect.y + 2, w: rect.w - 4, h: rect.h - 4 };
    anchors.set(cluster.userId, { x: cluster.x, y: cluster.y });

    // 簇内记忆**各有自己的锚点**（簇内小网格），不是全部拉向簇中心。
    //
    // 为什么：全部拉向簇中心时，斥力会把它们推到相邻簇里 —— 簇底纹就
    // 形同虚设，「这条记忆归谁」又得靠追归属边才能看出来（实测：簇底纹
    // 与节点完全对不上）。
    const memoryNodes = cluster.memoryIds
      .map((id) => graph.nodes.find((node) => node.id === id))
      .filter((node): node is GraphNode => node !== undefined)
      .sort((a, b) => a.id.localeCompare(b.id));
    if (memoryNodes.length === 0) return;

    // 每格至少放得下一个最大记忆节点的直径。
    const nodeSize = Math.max(...memoryNodes.map((node) => node.radius * 2)) + 5;
    const availW = rect.w - 12;
    const availH = rect.h - 18;
    // **格子装不下这些记忆就不画这个簇**（窄画布的常态）。
    //
    // 为什么：移动端画布 ~322px 宽，48 个簇每个只有 ~2600px²，而 4 条
    // 记忆需要 ~3400px² —— 硬画就是节点溢出簇、互相叠成一坨色块
    // （实测）。放不下的簇**整个不画**（含它的记忆节点），信息由右侧
    // 节点列表承担（canvas 是 aria-hidden 的纯呈现层，列表才是无障碍
    // 等价物）。
    const needed = memoryNodes.length * nodeSize * nodeSize;
    const available = availW * availH;
    if (needed > available) return;

    const cols = Math.max(1, Math.min(memoryNodes.length, Math.floor(availW / nodeSize)));
    const rows = Math.ceil(memoryNodes.length / cols);
    const cellW = availW / cols;
    const cellH = availH / rows;
    // 簇内网格居中，并给顶部让出簇标签的位置。
    const originX = rect.x + 6 + (availW - cols * cellW) / 2;
    const originY = rect.y + 16 + Math.max(0, (availH - rows * cellH) / 2);
    memoryNodes.forEach((node, nodeIndex) => {
      const nodeCol = nodeIndex % cols;
      const nodeRow = Math.floor(nodeIndex / cols);
      anchors.set(node.id, {
        x: originX + (nodeCol + 0.5) * cellW,
        y: originY + (nodeRow + 0.5) * cellH,
      });
    });
  });

  // 共享区：**列表式布局** —— 每种 kind 一段，段内每个 hub 一行。
  //
  // 为什么不用 treemap：实测会话 treemap 的格子只有 28–60px 宽，装不下
  // `education_episode_rewrite_en_003` 的标签（~90px）—— 56 个会话
  // 一个标签都画不出来（实测）。而「这条记忆来自哪个会话」恰恰是这页
  // 要讲的核心信息，不能没有标签。
  //
  // **行高固定 ≥14px**（一行放得下一个 12px 标签）：放不下的 hub **合并成
  // 一个聚合标记**（「+N 个来源会话」），不硬塞。硬塞的实测后果是 56 个
  // 会话挤在 432px 高的段里（行高 7.4px），标签互相压盖 —— 正是这次
  // 要消灭的问题换了个位置出现。
  //
  // **各段高度之和必须等于可用高度**：旧版按节点数比例分配却不管总量，
  // 三段加起来超出画布，底部的槽位 / 实体段整体溢出到画布外，节点全叠
  // 在右下角（实测：`commute` / `city` / `nickname` 挤成一坨）。
  //
  // 合并掉的 hub 不是信息丢失：它们的连接以**聚合边**呈现（粗细编码
  // 连接数），完整清单在右侧节点列表里（canvas 是纯呈现层，列表才是
  // 无障碍等价物）。
  const sharedWidth = hasSharedArea ? width - gutter - mainWidth : 0;
  const sharedX = mainLeft + mainWidth + gutter * 0.5;
  const MIN_ROW_HEIGHT = 14;
  const TITLE_HEIGHT = 16;
  const lanes = hasSharedArea
    ? sharedKinds
        .map((kind) => ({
          kind,
          nodes: sharedNodes
            .filter((node) => node.kind === kind)
            .sort((a, b) => b.degree - a.degree || a.id.localeCompare(b.id)),
        }))
        .filter((lane) => lane.nodes.length > 0)
    : [];
  const totalShared = lanes.reduce((sum, lane) => sum + lane.nodes.length, 0);
  const available = height - padding * 2;

  // 第一趟：按节点数比例分高度，但每段**至少**放得下标题 + 几行
  // （`MIN_ROWS_PER_LANE`），且**总量不超过**可用高度。放不下的节点在
  // 这一趟就标记为溢出。
  //
  // 「至少几行」的理由：槽位只有 6 个但它是治理语义的核心（互斥槽位，
  // 「哪些槽位有多条记忆」是这页的正式问题之一）。纯按比例分的话它只
  // 拿到 1 行的空间，读者看不到几个槽位 —— 段的存在就没意义了。
  const MIN_ROWS_PER_LANE = 4;
  const rawHeights = lanes.map((lane) =>
    Math.max(
      TITLE_HEIGHT + MIN_ROWS_PER_LANE * MIN_ROW_HEIGHT,
      (available * lane.nodes.length) / Math.max(1, totalShared),
    ),
  );
  const rawTotal = rawHeights.reduce((sum, value) => sum + value, 0);
  // 超了就在**每一段**按比例收缩（而不是砍掉最后一段 —— 那会让底部段
  // 整体溢出画布）。收缩后行高不足 14px 的节点合并成溢出标记。
  const scale = rawTotal > available ? available / rawTotal : 1;

  const sharedLanes: {
    kind: GraphNodeKind;
    label: string;
    x: number;
    y: number;
  }[] = [];
  let laneTop = padding;
  lanes.forEach((lane, laneIndex) => {
    const laneHeight = rawHeights[laneIndex]! * scale;
    // 能放下几行（行高至少 MIN_ROW_HEIGHT）。
    const capacity = Math.max(
      1,
      Math.floor((laneHeight - TITLE_HEIGHT) / MIN_ROW_HEIGHT),
    );
    // **行高按 capacity 算**，不是按节点总数 —— 否则节点数多于 capacity 时
    // 行高被摊薄（56 个节点分 30 行 ⇒ 行高 7px），放不下的节点仍占位，
    // 标签互相压盖（实测：溢出标记与最后一行标签叠在一起）。
    const rowHeight = (laneHeight - TITLE_HEIGHT) / capacity;
    // 溢出标记**独占一行，且必须在段内**：标记行的中心落在
    // `laneTop + TITLE_HEIGHT + (capacity - 0.5) * rowHeight` ——
    // 比段底高半行（否则它会压到下一段的第一个节点，实测：
    // 槽位段的「+3 个槽位」压在实体段的 `commute` 上）。
    const hasOverflow = lane.nodes.length > capacity;
    sharedLanes.push({
      kind: lane.kind,
      label: ZONE_LABEL[lane.kind],
      x: sharedX,
      y: laneTop + 2,
    });
    const shownCount = hasOverflow ? Math.max(1, capacity - 1) : capacity;
    const shown = lane.nodes.slice(0, shownCount);
    const overflow = lane.nodes.length - shown.length;
    shown.forEach((node, nodeIndex) => {
      const rowTop = laneTop + TITLE_HEIGHT + nodeIndex * rowHeight;
      anchors.set(node.id, {
        x: sharedX + 10,
        y: rowTop + rowHeight / 2,
      });
      cellSizes.set(node.id, { w: sharedWidth - 20, h: rowHeight });
    });
    if (overflow > 0) {
      // 标记行占**最后一行**的位置（而不是追加一行）—— 段高只够
      // capacity 行，追加会溢出段底压到下一段（实测：槽位段的「+3 个槽位」
      // 压在实体段的 `commute` 上）。代价：少显示一个 hub（进了「+N」计数，
      // 信息不丢）。
      const markerRowTop = laneTop + TITLE_HEIGHT + shownCount * rowHeight;
      const markerId = `__overflow__:${lane.kind}`;
      anchors.set(markerId, {
        x: sharedX + 10,
        y: markerRowTop + rowHeight / 2,
      });
      cellSizes.set(markerId, { w: sharedWidth - 20, h: rowHeight });
      overflowMarkers.push({
        id: markerId,
        kind: lane.kind,
        count: overflow,
        label: `+${overflow} 个${ZONE_LABEL[lane.kind]}`,
      });
    }
    laneTop += laneHeight;
  });

  return { anchors, clusters, sharedLanes, cellSizes, overflowMarkers };
}
/**
 * 分区力强度：把节点拉向自己的锚点。
 *
 * 强度**按 kind 分档**：共享骨架（会话 / 槽位 / 实体）锚得死（它们是
 * 稳定的泳道），用户锚得也死（它是簇的锚点）。
 *
 * 记忆分两种：**簇内**的记忆锚得死（它们的锚点已经在簇内网格上定好，
 * 再松就会被斥力推出格子）；**游离**的记忆（没有归属）锚得松（它们
 * 只能在主区里找位置）。
 */
export function zoneStrength(node: GraphNode, clustered = false): number {
  switch (node.kind) {
    case "user":
      return 0.85;
    case "memory":
      if (clustered) return 0.6;
      // 游离记忆：锚得松一点，让它们能在主区里找位置。
      return 0.12;
    default:
      return 0.8;
  }
}

/**
 * 共享区 hub 的标签缩写。
 *
 * 为什么需要：`education_episode_rewrite_en_003` 这种会话 id 有 32 个
 * 字符，按「取前 14 字符」的通用截断会得到 `education_epis…` ——
 * **十个会话的标签长得一模一样**，读者分不出谁是谁，信息量归零。
 *
 * 做法：会话 id 的结构是 `<领域>_episode_rewrite_en_<序号>`，信息在
 * **尾部**（领域 + 序号）。所以：
 *   - 去掉冗长的中段（`episode_rewrite_en`）→ `education_003`
 *   - 仍超长时**保留尾部**（序号比前缀更有区分度）
 *
 * 非会话的 hub（槽位 / 实体 / 用户）保持原样 —— 它们的 id 本来就短。
 */
export function shortenSharedLabel(
  label: string,
  kind: GraphNodeKind,
  maxLength = 18,
): string {
  if (kind !== "session") return label;
  // 中段冗余：`<domain>_episode_rewrite_en_<序号>` → `<domain>_<序号>`。
  // 用「整段替换」而不是「删掉一段再补下划线」—— 后者会留下双下划线
  // （`education__000`）。
  const simplified = label
    .replace(/_episode_rewrite_en_/, "_")
    .replace(/_rewrite_en_/, "_")
    .replace(/_episode_/, "_");
  if (simplified.length <= maxLength) return simplified;
  // 仍超长：保留尾部（尾部是序号 / 最有区分度的部分）。
  return `…${simplified.slice(-(maxLength - 1))}`;
}

/**
 * 边的目标长度：按类型给不同的理想距离。
 *
 * 归属边最近（记忆就该贴着它的用户），槽位边更远（槽位是共享的聚合点），
 * 来源边最远（会话是弱关联，贴太近会误读成强关联）。
 */
export function edgeDistance(kind: GraphEdge["kind"]): number {
  switch (kind) {
    case "owner":
      return 34;
    case "slot":
      return 96;
    case "source":
      return 120;
    case "attribute":
      return 88;
  }
}

/** 边的强度：归属边最强（它是硬事实），来源边最弱（它是弱引用）。 */
export function edgeStrength(kind: GraphEdge["kind"]): number {
  switch (kind) {
    case "owner":
      return 0.7;
    case "slot":
      return 0.3;
    case "attribute":
      return 0.3;
    case "source":
      return 0.08;
  }
}

/** hub 的命中半径下限：4px 的节点实际只有 10px 直径，73 个 hub 极难点中。 */
export const HUB_HIT_RADIUS = 12;

/**
 * 一条**聚合边**：多条同类型的边合并成一条，画成一条带粗细的线。
 *
 * 为什么需要：实测 200 条记忆的图里，**172 条槽位边汇聚到 6 个槽位节点**
 * —— 全画出来就是一团从簇区射向右边的灰线，把簇的底纹全糊掉了。
 * 而读者要的信息不是「172 条边」，是「**这个槽位上有 29 条记忆**」。
 *
 * 聚合后：6 条槽位边（一条一个槽位），粗细编码连接数（8–29 条记忆），
 * 悬停 / 选中时再展开成单条边。信息没丢，密度降一个量级。
 */
export interface AggregatedEdge {
  /** 聚合边的中心节点（hub 那一端）。 */
  readonly hubId: string;
  /** 连到 hub 的节点 id。 */
  readonly memberIds: readonly string[];
  readonly kind: GraphEdge["kind"];
}

/**
 * 把边按「hub 端点 + 边类型」聚合。
 *
 * 只聚合**指向 hub 的边**（归属 / 槽位 / 来源 / 实体都是 memory→hub），
 * 记忆之间的边（若有）不聚合 —— 记忆节点是主体，它们之间的连线是
 * 信息本身。
 *
 * 聚合键：`${kind}|${hubId}`。同类型才聚合 —— 不同类型的边视觉上不同
 * （线型 / 端点标记），混在一起会让读者读不出关系类型。
 */
export function aggregateEdges(graph: MemoryGraph): AggregatedEdge[] {
  const groups = new Map<string, { hubId: string; kind: GraphEdge["kind"]; memberIds: string[] }>();
  const kindOf = new Map(graph.nodes.map((node) => [node.id, node.kind]));
  for (const edge of graph.edges) {
    const sourceKind = kindOf.get(edge.source);
    const targetKind = kindOf.get(edge.target);
    // 只聚合「memory → hub」的边：hub 那一端才是聚合点。
    let hubId: string | undefined;
    let memberId: string | undefined;
    if (sourceKind === "memory" && targetKind !== "memory" && targetKind !== undefined) {
      hubId = edge.target;
      memberId = edge.source;
    } else if (targetKind === "memory" && sourceKind !== "memory" && sourceKind !== undefined) {
      hubId = edge.source;
      memberId = edge.target;
    }
    if (!hubId || !memberId) continue;
    const key = `${edge.kind}|${hubId}`;
    const group = groups.get(key);
    if (group) {
      group.memberIds.push(memberId);
    } else {
      groups.set(key, { hubId, kind: edge.kind, memberIds: [memberId] });
    }
  }
  return [...groups.values()].map((group) => ({
    hubId: group.hubId,
    memberIds: group.memberIds,
    kind: group.kind,
  }));
}
