/** 记忆图谱的力导向画布（Canvas 2D + d3-force）。
 *
 * 为什么用 Canvas 2D 而不是再上一个 WebGL：DESIGN.md §8 把「一屏只一个 WebGL
 * canvas」钉成硬约束（总览 hero 的极光已是那一个）。图谱页要画的是几十个圆点与
 * 连线，Canvas 2D 够用，也不跟那条约束打架。
 *
 * 为什么 d3-force 而不是自己写布局：力导向的收敛与碰撞检测有成熟实现，
 * `d3-force` 是 ISC、零依赖、且它的随机源是固定种子的 LCG（不是 Math.random）
 * —— 同一份数据两次布局逐像素相同，视觉回归基线才稳得住。
 *
 * ## 这一版的结构（2027-01-02 重构）
 *
 * 旧版把 200 个记忆 + 73 个用户 + 73 个会话丢进**一个**自由力导向场：
 * 479 个节点挤在 840×480 里（每节点 842px²，而一个带标签的节点需要
 * ~2000px²），结果是毛球 + 标签互相压盖 + 572 条边全是同一种灰线。
 * 那不是配色问题，是**信息架构问题**：渲染层救不了密度。
 *
 * 新版按三条结构性改法走（策略集中在 `lib/memory-graph-visual.ts`，此处只做画）：
 *
 *   1. **分区布局**：用户 / 记忆 / 槽位·会话·实体 分占画布三段，
 *      主体（记忆）在中间，骨架（hub）分列两侧 —— 图有了结构，
 *      不再是互相推挤的一团。
 *   2. **标签预算**：不再对所有 hub 常驻画标签（旧版 73 个 32 字符会话 id
 *      互相压盖成一坨）。改为按度数取前 N 个、且做矩形碰撞剔除。
 *   3. **分类型边**：4 种边 4 种画法（线型 / 粗细 / 端点标记），572 条边
 *      不再是一坨灰线。
 *
 * 无障碍：canvas 是**纯呈现层**（aria-hidden），键盘与读屏走页面右侧的节点
 * 列表 —— 每个节点是一个真按钮。图上看不出对比度之外的信息，列表能读完。
 *
 * reduced-motion：不跑 rAF，直接 `tick(340)` 把模拟推到终态再画一帧。
 */

import { useEffect, useMemo, useRef, useState } from "react";
import { useReducedMotion } from "motion/react";
import {
  forceCollide,
  forceLink,
  forceManyBody,
  forceSimulation,
  type SimulationLinkDatum,
  type SimulationNodeDatum,
} from "d3-force";
import { STATUS_COLOR_TOKEN, type GraphNode, type MemoryGraph } from "@/lib/memory-graph";
import {
  DEFAULT_LABEL_BUDGET,
  EDGE_STYLES,
  HUB_HIT_RADIUS,
  NODE_SHAPES,
  aggregateEdges,
  computeGraphLayout,
  edgeDistance,
  edgeStrength,
  labelBox,
  labelPriority,
  resolveLabelCollisions,
  selectLabelNodes,
  shortenSharedLabel,
  zoneStrength,
  type LabelCandidate,
  type NodeShape,
} from "@/lib/memory-graph-visual";

interface SimNode extends SimulationNodeDatum, GraphNode {}

type SimEdge = SimulationLinkDatum<SimNode> & { kind: "owner" | "slot" | "source" | "attribute" };

interface Palette {
  edge: string;
  edgeStrong: string;
  label: string;
  labelStrong: string;
  hub: string;
  background: string;
  /** 簇底纹用的分区底色（--background-muted：卡内分区色）。 */
  surface: string;
  status: Record<string, string>;
}

const FALLBACK_PALETTE: Palette = {
  edge: "#8f8773",
  edgeStrong: "#6a7282",
  label: "#364153",
  labelStrong: "#101828",
  hub: "#7b8494",
  background: "#f8f6f0",
  surface: "#f5f2ec",
  status: { ACTIVE: "#3b6fd4", SUPERSEDED: "#5b4a9e", DELETED: "#0e7c86", SUPPRESSED: "#9a5b13" },
};

/** 从 `<html>` 上读当前主题的设计令牌（canvas 用不了 `var()`）。 */
function readPalette(): Palette {
  if (typeof document === "undefined") return FALLBACK_PALETTE;
  const styles = getComputedStyle(document.documentElement);
  const token = (name: string, fallback: string) => styles.getPropertyValue(name).trim() || fallback;
  return {
    edge: token("--border-strong", FALLBACK_PALETTE.edge),
    edgeStrong: token("--border-intense", FALLBACK_PALETTE.edgeStrong),
    label: token("--foreground", FALLBACK_PALETTE.label),
    labelStrong: token("--foreground-intense", FALLBACK_PALETTE.labelStrong),
    hub: token("--foreground-soft", FALLBACK_PALETTE.hub),
    background: token("--background-subtle", FALLBACK_PALETTE.background),
    surface: token("--background-muted", FALLBACK_PALETTE.surface),
    status: {
      ACTIVE: token(STATUS_COLOR_TOKEN.ACTIVE!, FALLBACK_PALETTE.status.ACTIVE!),
      SUPERSEDED: token(STATUS_COLOR_TOKEN.SUPERSEDED!, FALLBACK_PALETTE.status.SUPERSEDED!),
      DELETED: token(STATUS_COLOR_TOKEN.DELETED!, FALLBACK_PALETTE.status.DELETED!),
      SUPPRESSED: token(STATUS_COLOR_TOKEN.SUPPRESSED!, FALLBACK_PALETTE.status.SUPPRESSED!),
    },
  };
}

/** 标签字号跟着根字号缩放（200% 根字号下 canvas 里的字也要能放大）。 */
function labelFontSize(): number {
  if (typeof document === "undefined") return 12;
  const root = Number.parseFloat(getComputedStyle(document.documentElement).fontSize);
  return Number.isFinite(root) ? Math.max(12, root * 0.75) : 12;
}

const LABEL_FAMILY = "ui-sans-serif, system-ui, sans-serif";

/**
 * 画一个多边形的节点标记（hub 用形状区分，而不是全靠颜色）。
 *
 * **所有形状的外接尺寸统一是 2r**（r = 外接半径）。
 *
 * 为什么：旧实现按「r 是半径」画多边形，但三角的对角高是 3.5r、菱形是
 * 3.8r —— 形状的实际占位比 r 大得多。共享区的行高只有 14px（一个标签的
 * 高度），三角高 14px 就会与下一行重叠（实测：会话列表里出现「双三角」）。
 *
 * 统一外接尺寸后，形状占位与半径一致，碰撞与行高都对得上。
 */
function drawShape(
  ctx: CanvasRenderingContext2D,
  shape: NodeShape,
  x: number,
  y: number,
  r: number,
): void {
  ctx.beginPath();
  switch (shape) {
    case "disc":
      ctx.arc(x, y, r, 0, Math.PI * 2);
      return;
    case "square": {
      const s = r * 1.42;
      ctx.rect(x - s / 2, y - s / 2, s, s);
      return;
    }
    case "diamond": {
      // 对角 = 2r ⇒ 顶点在 ±r。
      ctx.moveTo(x, y - r);
      ctx.lineTo(x + r, y);
      ctx.lineTo(x, y + r);
      ctx.lineTo(x - r, y);
      ctx.closePath();
      return;
    }
    case "triangle": {
      // 外接圆半径 r ⇒ 高 = 1.5r（正三角形的外接圆半径是高的 2/3）。
      const h = r * 1.5;
      ctx.moveTo(x, y - r);
      ctx.lineTo(x + h * 0.866, y + h * 0.5);
      ctx.lineTo(x - h * 0.866, y + h * 0.5);
      ctx.closePath();
      return;
    }
    case "hexagon": {
      for (let i = 0; i < 6; i += 1) {
        const angle = (Math.PI / 3) * i - Math.PI / 2;
        const px = x + Math.cos(angle) * r;
        const py = y + Math.sin(angle) * r;
        if (i === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      }
      ctx.closePath();
      return;
    }
  }
}

export function MemoryGraphCanvas({
  graph,
  activeId,
  dimOthers,
  highlightIds,
  onActivate,
  onHover,
  className,
}: {
  graph: MemoryGraph;
  /** 当前高亮的节点（悬停或已选中的那条），空串 = 不高亮。 */
  activeId: string | null;
  /** 高亮时把不相邻的节点压暗（选中态的聚焦效果）。 */
  dimOthers: boolean;
  /**
   * 额外高亮的节点集合（路径高亮，ADR-0039 §8.2）。
   *
   * 为什么需要它：1-hop 高亮只能表达「这两个节点相邻」；而「这两条记忆
   * 之间怎么连上的」要表达的是**一条路径**（可能隔着一个用户节点或一个
   * 槽位节点）。路径上的节点与边都要点亮，其余压暗 —— 读者就看见了
   * 「它们怎么连上的」。
   */
  highlightIds?: readonly string[] | null;
  onActivate?: (node: GraphNode | null) => void;
  onHover?: (node: GraphNode | null) => void;
  className?: string;
}) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const reduced = useReducedMotion() ?? false;

  const [size, setSize] = useState({ w: 0, h: 0 });
  const paletteRef = useRef<Palette>(FALLBACK_PALETTE);
  const highlightRef = useRef<string | null>(activeId);
  const dimRef = useRef(dimOthers);
  // 路径高亮的节点集合（ADR-0039 §8.2）。存成 ref：绘制回调是 rAF 里跑的，
  // 不该因为它每帧重建而重跑模拟。
  const highlightIdsRef = useRef<ReadonlySet<string>>(new Set());
  // 节点 / 边的缓存：结构没变（轮询拿回同一批条目）时直接用现成的，
  // 保留已收敛的 x / y —— 否则节点会从现位置重新抖一圈。
  const nodesRef = useRef<SimNode[]>([]);
  const hoverIdRef = useRef<string | null>(null);

  highlightRef.current = activeId;
  dimRef.current = dimOthers;
  highlightIdsRef.current = highlightIds ? new Set(highlightIds) : new Set();

  // 数据指纹：30s 轮询每次都会给一个新的 `MemoryGraph` 对象（哪怕内容一模一样），
  // 没有这道闸就会反复重建模拟、把布局重新抖一遍（实测逐像素相同得靠运气）。
  // 指纹只取「影响布局的字段」——记住 id / 状态 / 半径 / 度，不取记忆正文。
  const signature = useMemo(
    () =>
      graph.nodes
        .map((node) => `${node.id}:${node.status ?? ""}:${node.radius}:${node.degree}`)
        .sort()
        .join("|"),
    [graph],
  );
  const sceneKeyRef = useRef<string | null>(null);
  // 上一轮 effect 的 draw 闭包：结构 / 尺寸 / 动效路径都没变时直接复用，
  // 不重建模拟。
  const lastDrawRef = useRef<(() => void) | null>(null);

  // 容器尺寸：量化到 16px 步进，避免拖动窗口时每帧重建模拟。
  useEffect(() => {
    const wrap = wrapRef.current;
    if (!wrap || typeof ResizeObserver === "undefined") return;
    const apply = () => {
      const w = Math.round(wrap.clientWidth / 16) * 16;
      const h = Math.round(wrap.clientHeight / 16) * 16;
      setSize((prev) => (prev.w === w && prev.h === h ? prev : { w, h }));
    };
    apply();
    const observer = new ResizeObserver(apply);
    observer.observe(wrap);
    return () => observer.disconnect();
  }, []);

  // 主题切换是给 <html> 加 / 去 .dark：重读令牌并重绘。
  const redrawRef = useRef<() => void>(() => {});
  useEffect(() => {
    if (typeof MutationObserver === "undefined" || typeof document === "undefined") return;
    const observer = new MutationObserver(() => {
      paletteRef.current = readPalette();
      redrawRef.current();
    });
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ["class"] });
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || size.w <= 0 || size.h <= 0) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(size.w * dpr);
    canvas.height = Math.round(size.h * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    paletteRef.current = readPalette();

    // 结构、尺寸、动效路径都没变（轮询拿回同一批条目）：只重绘，不重建模拟。
    // 否则节点会从现位置重新抖一圈。
    //
    // 键里必须带尺寸：上一轮的 draw 闭包与 forceCenter / boundForce 都捕获了
    // 旧的 size，尺寸一变就得重建（否则边界还是旧尺寸）。
    const sceneKey = `${signature}|${size.w}x${size.h}|${reduced ? 1 : 0}`;
    const unchanged = sceneKeyRef.current === sceneKey;
    sceneKeyRef.current = sceneKey;
    if (unchanged) {
      // cleanup 已把 redrawRef 置空 —— 这里把上一轮的 draw 接回去。
      const previous = lastDrawRef.current;
      if (previous) {
        redrawRef.current = previous;
        previous();
      }
      return;
    }

    // 深拷贝：d3 会往节点上写 x / y / vx / vy / index。
    const nodes: SimNode[] = graph.nodes.map((node) => ({ ...node }));
    const edges: SimEdge[] = graph.edges.map((edge) => ({
      source: edge.source,
      target: edge.target,
      kind: edge.kind,
    }));
    nodesRef.current = nodes;

    // 边聚合（见 lib/memory-graph-visual.ts 的 aggregateEdges）：常态画
    // 聚合边，高亮时展开成单条边。572 条边全画是一团灰线。
    const aggregated = aggregateEdges(graph);
    // 节点索引：绘制时要按 id 找节点（聚合边的成员、障碍物、标签）。
    const nodeById = new Map(nodes.map((node) => [node.id, node]));

    // ── 分组布局：主区是「用户的簇网格」，右区是共享骨架的泳道 ──
    //
    // 为什么不再用单中心力导向：旧版把 479 个节点丢进一个自由力导向场，
    // 收敛成一团毛球 —— 200 个记忆与 73 个会话在同一片空间互相推挤，
    // 谁也认不出谁。这是信息架构问题，渲染层救不了。
    //
    // 现在的做法（computeGraphLayout 是纯函数、无迭代、无随机）：
    //   主区 66%：每个用户一格，格内是它的记忆 —— 归属边变成短线；
    //   右区 34%：会话 / 槽位 / 实体各占一条纵向泳道 —— 剩下的长边
    //              是共享骨架的边，线型可辨。
    const layout = computeGraphLayout(graph, size.w, size.h);

    // 簇内记忆的集合（斥力屏蔽与锚点强度都要用）。
    const clusteredMemoryIds = new Set(
      layout.clusters.flatMap((cluster) => cluster.memoryIds),
    );
    const inCluster = (id: string) => clusteredMemoryIds.has(id);

    // 锚点力：把节点拉向它在布局里的位置。
    //
    // 强度按 kind 分档（zoneStrength）：共享骨架锚得死（稳定泳道），
    // 簇内记忆锚得死（格子已定好位置），游离记忆锚得松。
    const anchorForce = () => {
      for (const node of nodes) {
        const anchor = layout.anchors.get(node.id);
        if (!anchor) continue;
        const strength = zoneStrength(node, inCluster(node.id));
        const x = node.x ?? anchor.x;
        const y = node.y ?? anchor.y;
        node.x = x + (anchor.x - x) * strength;
        node.y = y + (anchor.y - y) * strength;
      }
    };

    // 边界：把节点夹在画布内（留出标签高度）。没有它时斥力一加大，
    // 边缘节点就被推到画外（实测两侧都裁掉了半拉圆点）。
    //
    // 写成 force 而不是 `sim.on("tick")`：reduced-motion 路径走的是
    // `sim.tick(340)`，而它**不派发 tick 事件** —— 绑在事件上的边界只会
    // 在动画路径生效，静止那一帧照样裁掉边缘。
    const PAD = 26;
    const boundForce = () => {
      for (const node of nodes) {
        const reachX = Math.min(node.radius + PAD, size.w / 2);
        const reachY = Math.min(node.radius + PAD, size.h / 2);
        node.x = Math.min(Math.max(node.x ?? size.w / 2, reachX), size.w - reachX);
        node.y = Math.min(Math.max(node.y ?? size.h / 2, reachY), size.h - reachY);
      }
    };

    // 链接力：只对**归属边**与**聚合边**施加。
    //
    // 为什么不用原图的 572 条边：172 条槽位边会把记忆硬拽向 6 个槽位节点，
    // 簇内网格被拉变形；而会话边（弱引用）本来就不该在布局上起作用。
    // 布局要回答的是「谁归谁」，其余关系交给**视觉**（线型 + 端点）表达。
    const linkEdges: SimEdge[] = [];
    for (const edge of aggregated) {
      const hub = nodeById.get(edge.hubId);
      if (!hub) continue;
      // 聚合边只取**第一个成员**当代表：力导向只需要知道「这个 hub 与
      // 簇区有连接」，不需要逐条拉。
      const memberId = edge.memberIds[0];
      if (!memberId) continue;
      const member = nodeById.get(memberId);
      if (!member) continue;
      linkEdges.push({
        source: member.id,
        target: edge.hubId,
        kind: edge.kind,
      });
    }

    const sim = forceSimulation<SimNode>(nodes)
      .force(
        "link",
        forceLink<SimNode, SimEdge>(linkEdges)
          .id((node) => node.id)
          // 每种边给不同的理想距离与强度：归属边最近最强（硬事实），
          // 来源边最远最弱（弱引用），来源边贴太近会被误读成强关联。
          .distance((edge) => edgeDistance(edge.kind))
          .strength((edge) => edgeStrength(edge.kind)),
      )
      // 斥力 -120：同簇内的节点聚成团但不互相压住（-170 太散，簇会散开）。
      //
      // **簇内的记忆之间不互斥**：它们的锚点已经在簇内网格上定好了，
      // 斥力只会把它们推出格子（实测：9 条记忆的簇装不下时，节点全跑到
      // 邻居簇里，簇底纹与节点完全对不上）。
      //
      // 用 `forceManyBody` 的 strength 回调按节点返回 0 来屏蔽 —— 不引
      // 第二个力（d3-force 没有「按对屏蔽」的 API，而按对屏蔽需要
      // 自己实现 O(n²) 的距离矩阵，479 节点 × 340 tick 不值当）。
      .force(
        "charge",
        forceManyBody<SimNode>()
          .strength((node) => (node.kind === "memory" && inCluster(node.id) ? 0 : -120))
          .distanceMax(240),
      )
      // 碰撞半径把标签也算进去：节点之间至少留出标签高度，否则圆点会盖住字。
      .force("collide", forceCollide<SimNode>((node) => node.radius + 11))
      .force("anchor", anchorForce)
      .force("bounds", boundForce)
      // 入场布局约 3 秒收敛（默认 300 tick ≈ 5s，太拖）：节点从随机位置
      // 聚成结构后停下，之后只有交互才重绘 —— 常驻 rAF 不必要。
      .alphaDecay(1 - Math.pow(0.001, 1 / 170))
      .stop();

    const draw = () => {
      const palette = paletteRef.current;
      const active = highlightRef.current;
      const dim = dimRef.current;
      const pathIds = highlightIdsRef.current;
      const neighbors = new Set<string>();
      if (active) {
        neighbors.add(active);
        for (const edge of edges) {
          const source = edge.source as SimNode;
          const target = edge.target as SimNode;
          if (source.id === active) neighbors.add(target.id);
          else if (target.id === active) neighbors.add(source.id);
        }
      }
      // 路径上的节点与边也参与「不压暗」的集合。
      const faded = (id: string) =>
        (Boolean(active) && dim && !neighbors.has(id)) ||
        (pathIds.size > 0 && !pathIds.has(id) && !neighbors.has(id));

      ctx.clearRect(0, 0, size.w, size.h);

      // 簇底纹：每个用户一块 —— 读者一眼看出「这条记忆归谁」。
      //
      // 为什么画底纹而不是只靠位置：簇内的记忆节点会被力导向轻微推开，
      // 没有底纹时它们的归属关系要靠追归属边才能看出来。
      //
      // 底色用 `--background-muted`（卡内分区色），**不是** `--background-subtle`
      // （画布底色本身）—— 用同色等于没画，实测就是一片看不见的底纹。
      ctx.globalAlpha = 1;
      for (const cluster of layout.clusters) {
        ctx.fillStyle = palette.surface;
        ctx.globalAlpha = 0.85;
        ctx.beginPath();
        ctx.roundRect(cluster.box.x, cluster.box.y, cluster.box.w, cluster.box.h, 8);
        ctx.fill();
        ctx.globalAlpha = 0.22;
        ctx.strokeStyle = palette.edge;
        ctx.lineWidth = 1;
        ctx.stroke();
      }
      ctx.globalAlpha = 1;

      // 共享骨架的分段标题：每段（会话 / 槽位 / 实体）的首行上方写明
      // 这段是什么。
      for (const lane of layout.sharedLanes) {
        ctx.globalAlpha = 0.75;
        ctx.font = `500 11px ${LABEL_FAMILY}`;
        ctx.textAlign = "left";
        ctx.textBaseline = "top";
        ctx.fillStyle = palette.hub;
        ctx.fillText(lane.label, lane.x, lane.y);
        ctx.globalAlpha = 1;
      }

      // 网格底纹：48px 步进的极淡格线（与总览 hero 的格栅同一节奏）。
      ctx.strokeStyle = palette.edge;
      ctx.globalAlpha = 0.1;
      ctx.lineWidth = 1;
      ctx.beginPath();
      for (let x = 24; x < size.w; x += 48) {
        ctx.moveTo(x + 0.5, 0);
        ctx.lineTo(x + 0.5, size.h);
      }
      for (let y = 24; y < size.h; y += 48) {
        ctx.moveTo(0, y + 0.5);
        ctx.lineTo(size.w, y + 0.5);
      }
      ctx.stroke();
      ctx.globalAlpha = 1;

      // 边：**按 hub 聚合**后画。
      //
      // 为什么要聚合（实测）：200 条记忆的图里 172 条槽位边汇聚到 6 个
      // 槽位节点 —— 全画出来是一团从簇区射向右边的灰线，把簇底纹全糊掉。
      // 读者要的信息不是「172 条边」，而是「**这个槽位上有 29 条记忆**」。
      //
      // 聚合后：
      //   - 常态画聚合边：一条线代表一个 hub，粗细编码连接数；
      //   - 高亮（选中 / 悬停 / 路径）时展开成单条边 —— 读者要看清
      //     「这条记忆具体连着谁」时，细节才出来；
      //   - 边类型仍由线型区分（实线 / 虚线 / 点线），不靠颜色。
      for (const edge of aggregated) {
        const hub = nodeById.get(edge.hubId);
        if (!hub) continue;
        const style = EDGE_STYLES[edge.kind];
        const involved =
          (Boolean(active) && (edge.hubId === active || edge.memberIds.includes(active ?? ""))) ||
          (pathIds.size > 0 && edge.memberIds.some((id) => pathIds.has(id)));
        const expanded = involved;

        // 聚合边的粗细编码连接数：1 条 → 基础宽，N 条 → 按 log 增粗。
        // 用 log 而不是线性：连接数跨度是 1–29，线性会让只有 1 条的边细到看不见。
        const count = edge.memberIds.length;
        const widthBoost = expanded
          ? 0
          : Math.min(3.2, Math.log2(count + 1) * 0.75);

        if (expanded) {
          // 展开：逐条画（只画与高亮相关的成员，其余成员不画 —— 那是噪音）。
          for (const memberId of edge.memberIds) {
            const member = nodeById.get(memberId);
            if (!member) continue;
            const memberOnPath = pathIds.has(member.id);
            const memberIsActive = member.id === active;
            if (!memberOnPath && !memberIsActive && edge.hubId !== active) continue;
            ctx.globalAlpha = 0.85;
            ctx.strokeStyle = palette.edgeStrong;
            ctx.lineWidth = style.width + 0.6;
            ctx.setLineDash(style.dash ? style.dash.split(" ").map(Number) : []);
            ctx.beginPath();
            ctx.moveTo(hub.x ?? 0, hub.y ?? 0);
            ctx.lineTo(member.x ?? 0, member.y ?? 0);
            ctx.stroke();
          }
          ctx.setLineDash([]);
          continue;
        }

        // 常态：一条线代表 N 条连接。
        //
        // 线从 hub 画到**成员群的边缘**（成员包围盒上离 hub 最近的那个点），
        // 而不是成员的平均位置 —— 平均位置在图中央（主区正中），线会
        // 横穿整张图（实测：6 条粗灰线从右边一直划到左边）。
        //
        // 画到「汇入口」后，视觉是「右边这一堆节点连着左边这一整片」，
        // 符合事实：槽位是跨用户的聚合点，连接的是**一片**而不是一条。
        let minX = Number.POSITIVE_INFINITY;
        let maxX = Number.NEGATIVE_INFINITY;
        let minY = Number.POSITIVE_INFINITY;
        let maxY = Number.NEGATIVE_INFINITY;
        let members = 0;
        for (const memberId of edge.memberIds) {
          const member = nodeById.get(memberId);
          if (!member) continue;
          const x = member.x ?? 0;
          const y = member.y ?? 0;
          minX = Math.min(minX, x);
          maxX = Math.max(maxX, x);
          minY = Math.min(minY, y);
          maxY = Math.max(maxY, y);
          members += 1;
        }
        if (members === 0) continue;
        const hubX = hub.x ?? 0;
        const hubY = hub.y ?? 0;
        // 成员群的边缘：取包围盒上离 hub 最近的点（按 x 方向对齐）。
        const targetX = hubX < (minX + maxX) / 2 ? minX : maxX;
        const targetY = Math.min(Math.max(hubY, minY), maxY);
        ctx.globalAlpha = style.alpha;
        ctx.strokeStyle = palette.edge;
        ctx.lineWidth = style.width + widthBoost;
        ctx.setLineDash(style.dash ? style.dash.split(" ").map(Number) : []);
        ctx.beginPath();
        ctx.moveTo(hubX, hubY);
        ctx.lineTo(targetX, targetY);
        ctx.stroke();
        ctx.setLineDash([]);

        // 端点标记：标在 hub 那一端（这条边挂住了谁）。
        if (style.cap !== "none") {
          ctx.globalAlpha = 0.9;
          ctx.fillStyle = palette.edge;
          ctx.strokeStyle = palette.background;
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.arc(hub.x ?? 0, hub.y ?? 0, style.capRadius, 0, Math.PI * 2);
          if (style.cap === "ring") ctx.stroke();
          else ctx.fill();
        }
      }

      // 节点：记忆是实心圆（状态色），hub 用不同形状的空心标记。
      //
      // 为什么 hub 用形状而不是只靠颜色：颜色档位有限，而形状是无限档的；
      // 形状在暗色主题与色觉障碍下依然可分。
      for (const node of nodes) {
        // 没有锚点的节点**不画**：共享区放不下的 hub 被合并成
        // 「+N 个来源会话」标记，它们不该在图上留下没有位置的残点。
        if (!layout.anchors.has(node.id)) continue;
        const isActive = node.id === active;
        const onPath = pathIds.has(node.id);
        const alpha = faded(node.id) ? 0.22 : 1;
        const x = node.x ?? 0;
        const y = node.y ?? 0;
        const r = isActive || onPath ? node.radius + 2 : node.radius;

        ctx.globalAlpha = alpha;
        const shape = NODE_SHAPES[node.kind];
        if (node.kind === "memory") {
          ctx.fillStyle = palette.status[node.status ?? "ACTIVE"] ?? palette.hub;
          drawShape(ctx, shape, x, y, r);
          ctx.fill();
        } else {
          // hub 是空心标记：它们只是骨架，不该抢走记忆节点的注意力。
          ctx.strokeStyle = palette.hub;
          ctx.lineWidth = 1.5;
          drawShape(ctx, shape, x, y, r);
          ctx.stroke();
        }
        if (isActive) {
          ctx.globalAlpha = 1;
          ctx.strokeStyle = palette.labelStrong;
          ctx.lineWidth = 2;
          ctx.beginPath();
          ctx.arc(x, y, r + 4, 0, Math.PI * 2);
          ctx.stroke();
        }
      }

      // 标签：**按预算选 + 碰撞剔除 + 障碍物避让**。
      //
      // 旧版对所有 hub 常驻画标签 —— 73 个 32 字符的会话 id 在 840×480 上
      // 互相压盖成一坨糊字（用户截图里那坨）。
      //
      // 新版三件事：
      //   1. **簇标签**（用户 id，7 字符）画在簇底纹上 —— 这是「这条记忆归谁」
      //      的直接答案，比在图上找归属边快得多；
      //   2. **常驻标签按度数取前 N**（会话 / 槽位 / 实体里最核心的那些）；
      //   3. **碰撞剔除 + 节点圆作障碍物** —— 放不下的不画。标签压住
      //      另一个节点圆时，人眼会把它误读成那个节点的标签（cognee 的
      //      洞察），那比标签互相压盖更隐蔽。
      // 选中 / 悬停 / 路径上的标签**无条件放置**（优先级 Infinity）：
      // 它们必须看得见，哪怕压住别的东西。
      const fontSize = labelFontSize();
      ctx.font = `500 ${fontSize}px ${LABEL_FAMILY}`;
      ctx.textAlign = "center";
      ctx.textBaseline = "top";

      const persistent = new Set(
        selectLabelNodes(graph.nodes, DEFAULT_LABEL_BUDGET).map((node) => node.id),
      );
      // 障碍物：**主区**节点的圆（标签压住别的节点圆会被误读成那个节点的
      // 标签）。
      //
      // 共享区排除：那里的节点排成列表、标签画在节点右侧，本来就与邻居
      // 相邻 —— 把它们当障碍物会把所有共享区标签都剔掉。
      const sharedLaneKinds = new Set(layout.sharedLanes.map((lane) => lane.kind));
      const obstacles = nodes
        .filter((node) => !sharedLaneKinds.has(node.kind))
        .map((node) => ({
          x: (node.x ?? 0) - node.radius,
          y: (node.y ?? 0) - node.radius,
          w: node.radius * 2,
          h: node.radius * 2,
        }));

      const candidates: LabelCandidate[] = [];
      for (const node of nodes) {
        const isActive = node.id === active;
        const onPath = pathIds.has(node.id);
        const hovered = node.id === hoverIdRef.current;
        const interactive = isActive || onPath || hovered;
        // 常驻标签的**宽度门**：标签必须放得进它自己的格子。
        //
        // 为什么：共享区的会话节点各占一个小格子（40–70px 宽），而标签是
        // `education_epis…` 这种 14 字符截断串（~90px 宽）—— 不设这道门，
        // 一排会话标签就横跨三个邻居互相压盖（实测）。
        //
        // 交互标签（选中 / 悬停 / 路径）**不受此限**：它们必须看得见，
        // 哪怕越出格子 —— 完整值在右侧列表里，图上给出定位即可。
        if (!interactive) {
          const cell = layout.cellSizes.get(node.id);
          if (cell) {
            // 宽度门用**实际绘制**的文本（共享区是缩写）。
            const labelText = sharedLaneKinds.has(node.kind)
              ? shortenSharedLabel(node.label, node.kind)
              : node.label;
            const labelWidth = labelBox(labelText, 0, 0, fontSize).w;
            // 共享区节点的标签画在**节点右侧**（列表式），可用宽度是
            // 「行宽 - 节点直径」；簇内节点的标签居中在节点下方，可用
            // 宽度是格子宽。
            const sharedLane = sharedLaneKinds.has(node.kind);
            const available = sharedLane
              ? cell.w - node.radius * 2 - 8
              : cell.w + 4;
            if (labelWidth > available) continue;
          }
        }
        const show = interactive || (persistent.has(node.id) && node.kind !== "memory");
        if (!show) continue;
        // 共享区标签画在节点右侧（列表式），其余居中在节点下方 ——
        // 占位框必须与实际绘制位置一致，否则碰撞检测形同虚设。
        const shared = sharedLaneKinds.has(node.kind);
        // 标签文本：共享区用缩写（见 shortenSharedLabel）。
        // 占位框必须与**实际绘制**的文本一致 —— 用原标签算宽度会让框
        // 偏大，把本该放得下的标签挤掉。
        const text = shared ? shortenSharedLabel(node.label, node.kind) : node.label;
        candidates.push({
          node,
          x: shared ? (node.x ?? 0) + node.radius + 5 : node.x ?? 0,
          y: shared
            ? (node.y ?? 0) - fontSize * 0.6
            : (node.y ?? 0) + node.radius + 5,
          align: shared ? "left" : "center",
          text,
          // 交互标签无条件放置；常驻标签按度数优先（度数高的先占位）。
          priority: interactive
            ? Number.POSITIVE_INFINITY
            : labelPriority(node),
        });
      }
      const kept = resolveLabelCollisions(
        candidates,
        fontSize,
        DEFAULT_LABEL_BUDGET,
        obstacles,
      );
      const keptIds = new Set(kept.map((node) => node.id));

      // 共享区（会话 / 槽位 / 实体）的标签**左对齐画在节点右侧** ——
      // 它们排成列表（节点靠左、标签在右），居中会叠回节点上。
      const sharedIds = new Set(layout.sharedLanes.map((lane) => lane.kind));
      const isSharedNode = (node: GraphNode) => sharedIds.has(node.kind);

      for (const node of nodes) {
        if (!layout.anchors.has(node.id)) continue;
        const isActive = node.id === active;
        const onPath = pathIds.has(node.id);
        const show =
          isActive ||
          onPath ||
          node.id === hoverIdRef.current ||
          (persistent.has(node.id) && node.kind !== "memory");
        if (!show || !keptIds.has(node.id)) continue;
        ctx.globalAlpha = faded(node.id) ? 0.3 : 1;
        const shared = isSharedNode(node);
        const labelX = shared ? (node.x ?? 0) + node.radius + 5 : node.x ?? 0;
        const labelY = shared
          ? (node.y ?? 0) - fontSize * 0.6
          : (node.y ?? 0) + node.radius + 5;
        ctx.textAlign = shared ? "left" : "center";
        // 共享区的标签用**缩写**（会话 id 的信息在尾部，见
        // shortenSharedLabel）；其余用原标签。
        const text = shared ? shortenSharedLabel(node.label, node.kind) : node.label;
        // 先描一圈底色再填字：标签压在连线 / 其他节点上时仍读得出字形。
        ctx.strokeStyle = palette.background;
        ctx.lineWidth = 3;
        ctx.lineJoin = "round";
        ctx.strokeText(text, labelX, labelY);
        ctx.fillStyle = isActive ? palette.labelStrong : palette.label;
        ctx.fillText(text, labelX, labelY);
      }
      ctx.globalAlpha = 1;

      // 簇标签：画在簇底纹的左上角，标出这个簇属于哪个用户。
      //
      // 为什么用「簇标签」而不是给用户节点挂标签：簇底纹是一块明确的
      // 区域，标签在区域角上比在节点旁更不容易与节点标签打架。
      //
      // **放不下就不画**：移动端画布 ~330px 宽，48 个簇每个只有 ~50px，
      // 而 `u_8421` 这样的标签约 45px —— 硬画就是一片糊字（实测）。
      // 放不下的簇靠悬停/选中显示，用户 id 在右侧节点列表里可查。
      const clusterFontSize = Math.max(11, fontSize - 1);
      ctx.font = `500 ${clusterFontSize}px ${LABEL_FAMILY}`;
      ctx.textAlign = "left";
      ctx.textBaseline = "top";
      for (const cluster of layout.clusters) {
        if (cluster.memoryIds.length === 0) continue;
        const labelWidth = labelBox(cluster.label, 0, 0, clusterFontSize).w;
        if (labelWidth > cluster.box.w - 8) continue;
        const x = cluster.box.x + 6;
        const y = cluster.box.y + 4;
        ctx.globalAlpha = 0.9;
        ctx.strokeStyle = palette.background;
        ctx.lineWidth = 3;
        ctx.lineJoin = "round";
        ctx.strokeText(cluster.label, x, y);
        ctx.fillStyle = palette.hub;
        ctx.fillText(cluster.label, x, y);
      }
      ctx.globalAlpha = 1;

      // 共享区的**溢出标记**：放不下的 hub 合并成一个「+N 个来源会话」。
      //
      // 它不是图节点（不在 graph.nodes 里），所以单独画：一个小菱形 +
      // 计数标签。合并掉的 hub 仍然以**聚合边**呈现（粗细编码连接数），
      // 完整清单在右侧节点列表里。
      for (const marker of layout.overflowMarkers) {
        const anchor = layout.anchors.get(marker.id);
        if (!anchor) continue;
        ctx.globalAlpha = 0.9;
        ctx.strokeStyle = palette.hub;
        ctx.lineWidth = 1.5;
        drawShape(ctx, NODE_SHAPES[marker.kind], anchor.x, anchor.y, 4);
        ctx.stroke();
        ctx.font = `500 ${fontSize}px ${LABEL_FAMILY}`;
        ctx.textAlign = "left";
        ctx.textBaseline = "top";
        const labelX = anchor.x + 11;
        const labelY = anchor.y - fontSize * 0.6;
        ctx.strokeStyle = palette.background;
        ctx.lineWidth = 3;
        ctx.lineJoin = "round";
        ctx.strokeText(marker.label, labelX, labelY);
        ctx.fillStyle = palette.label;
        ctx.fillText(marker.label, labelX, labelY);
        ctx.globalAlpha = 1;
      }
    };

    redrawRef.current = draw;
    lastDrawRef.current = draw;

    if (reduced) {
      // 直接推到终态：没有 rAF 循环，视觉回归与「减弱动态效果」用户拿到的是同一帧。
      sim.tick(340);
      draw();
    } else {
      sim.on("tick", draw);
      sim.restart();
    }

    return () => {
      sim.on("tick", null);
      sim.stop();
      redrawRef.current = () => {};
    };
  }, [graph, signature, size.w, size.h, reduced]);

  // 高亮变化只重绘，不重建模拟（布局不该因为悬停而跳动）。
  useEffect(() => {
    redrawRef.current();
  }, [activeId, dimOthers]);

  const hitTest = (
    clientX: number,
    clientY: number,
  ): SimNode | null => {
    const canvas = canvasRef.current;
    if (!canvas) return null;
    const rect = canvas.getBoundingClientRect();
    const px = clientX - rect.left;
    const py = clientY - rect.top;
    let best: SimNode | null = null;
    let bestDistance = Number.POSITIVE_INFINITY;
    for (const node of nodesRef.current) {
      const dx = (node.x ?? 0) - px;
      const dy = (node.y ?? 0) - py;
      const distance = Math.hypot(dx, dy);
      // hub 的命中半径放宽到 12px：hub 本身半径只有 4px（10px 直径），
      // 73 个 hub 极难点中（force-graph 的做法：命中区可单独放大）。
      const reach =
        node.kind === "memory" ? node.radius + 6 : Math.max(node.radius + 6, HUB_HIT_RADIUS);
      if (distance <= reach && distance < bestDistance) {
        best = node;
        bestDistance = distance;
      }
    }
    return best;
  };

  return (
    <div ref={wrapRef} className={className}>
      <canvas
        ref={canvasRef}
        // 呈现层：读屏与键盘走页面上的节点列表（每个节点是一个真按钮）。
        aria-hidden="true"
        className="block h-full w-full"
        style={{ cursor: "default" }}
        onPointerMove={(event) => {
          const node = hitTest(event.clientX, event.clientY);
          hoverIdRef.current = node?.id ?? null;
          onHover?.(node ?? null);
          if (canvasRef.current) {
            canvasRef.current.style.cursor = node?.memory ? "pointer" : "default";
          }
          // 入场布局停住之后 rAF 已停，悬停高亮靠这里手动重绘（两种
          // 动效路径都要，不限 reduced）。
          redrawRef.current();
        }}
        onPointerLeave={() => {
          hoverIdRef.current = null;
          onHover?.(null);
          redrawRef.current();
        }}
        onClick={(event) => {
          const node = hitTest(event.clientX, event.clientY);
          // 点空白处等于取消选中（不然只能靠右侧的「取消选中」按钮）。
          onActivate?.(node);
        }}
      />
    </div>
  );
}
