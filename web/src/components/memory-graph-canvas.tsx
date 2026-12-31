/** 记忆图谱的力导向画布（Canvas 2D + d3-force）。
 *
 * 为什么用 Canvas 2D 而不是再上一个 WebGL：DESIGN.md §6 把「一屏只一个 WebGL
 * canvas」钉成硬约束（总览 hero 的极光已是那一个）。图谱页要画的是几十个圆点与
 * 连线，Canvas 2D 够用，也不跟那条约束打架。
 *
 * 为什么 d3-force 而不是自己写布局：力导向的收敛与碰撞检测有成熟实现，
 * `d3-force` 是 ISC、零依赖、且它的随机源是固定种子的 LCG（不是 Math.random）
 * —— 同一份数据两次布局逐像素相同，视觉回归基线才稳得住。
 *
 * 无障碍：canvas 是**纯呈现层**（aria-hidden），键盘与读屏走页面右侧的节点
 * 列表 —— 每个节点是一个真按钮。图上看不出对比度之外的信息，列表能读完。
 *
 * reduced-motion：不跑 rAF，直接 `tick(340)` 把模拟推到终态再画一帧。
 */

import { useEffect, useMemo, useRef, useState } from "react";
import { useReducedMotion } from "motion/react";
import {
  forceCenter,
  forceCollide,
  forceLink,
  forceManyBody,
  forceSimulation,
  type SimulationLinkDatum,
  type SimulationNodeDatum,
} from "d3-force";
import { STATUS_COLOR_TOKEN, type GraphNode, type MemoryGraph } from "@/lib/memory-graph";

interface SimNode extends SimulationNodeDatum, GraphNode {}

type SimEdge = SimulationLinkDatum<SimNode> & { kind: "owner" | "slot" | "source" | "attribute" };

interface Palette {
  edge: string;
  edgeStrong: string;
  label: string;
  labelStrong: string;
  hub: string;
  background: string;
  status: Record<string, string>;
}

const FALLBACK_PALETTE: Palette = {
  edge: "#8f8773",
  edgeStrong: "#6a7282",
  label: "#364153",
  labelStrong: "#101828",
  hub: "#7b8494",
  background: "#f8f6f0",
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

    const sim = forceSimulation<SimNode>(nodes)
      .force(
        "link",
        forceLink<SimNode, SimEdge>(edges)
          .id((node) => node.id)
          .distance((edge) => (edge.kind === "owner" ? 46 : 78))
          .strength(0.3),
      )
      // 斥力 -170：-110 时圆点与标签会互相压住；再大就把图撑出画布。
      .force("charge", forceManyBody<SimNode>().strength(-170).distanceMax(360))
      .force("center", forceCenter(size.w / 2, size.h / 2))
      // 碰撞半径把标签也算进去：节点之间至少留出标签高度，否则圆点会盖住字。
      .force("collide", forceCollide<SimNode>((node) => node.radius + 11))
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
      // 网格底纹：48px 步进的极淡格线（与总览 hero 的格栅同一节奏）。
      ctx.strokeStyle = palette.edge;
      ctx.globalAlpha = 0.16;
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

      // 边
      for (const edge of edges) {
        const source = edge.source as SimNode;
        const target = edge.target as SimNode;
        const hot =
          (Boolean(active) && (source.id === active || target.id === active)) ||
          (pathIds.has(source.id) && pathIds.has(target.id));
        ctx.globalAlpha = hot ? 0.9 : faded(source.id) && faded(target.id) ? 0.12 : 0.32;
        ctx.strokeStyle = hot ? palette.edgeStrong : palette.edge;
        ctx.lineWidth = hot ? 1.6 : 1;
        ctx.beginPath();
        ctx.moveTo(source.x ?? 0, source.y ?? 0);
        ctx.lineTo(target.x ?? 0, target.y ?? 0);
        ctx.stroke();
      }

      // 节点
      for (const node of nodes) {
        const isActive = node.id === active;
        const onPath = pathIds.has(node.id);
        const alpha = faded(node.id) ? 0.22 : 1;
        const x = node.x ?? 0;
        const y = node.y ?? 0;
        const r = isActive || onPath ? node.radius + 2 : node.radius;

        ctx.globalAlpha = alpha;
        if (node.kind === "memory") {
          ctx.fillStyle = palette.status[node.status ?? "ACTIVE"] ?? palette.hub;
          ctx.beginPath();
          ctx.arc(x, y, r, 0, Math.PI * 2);
          ctx.fill();
        } else {
          // hub 是空心环：它们只是骨架，不该抢走记忆节点的注意力。
          ctx.strokeStyle = node.kind === "slot" || node.kind === "entity" ? palette.hub : palette.edgeStrong;
          ctx.lineWidth = 1.5;
          ctx.beginPath();
          ctx.arc(x, y, r, 0, Math.PI * 2);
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

      // 标签：hub 常驻，记忆节点只在高亮 / 悬停时出现（几十个常驻标签会糊成一片）。
      // 窄画布（手机）连 hub 标签也不画：326px 宽放不下 6 个 hub 标签（实测互相压住）。
      ctx.font = `500 ${labelFontSize()}px ${LABEL_FAMILY}`;
      ctx.textAlign = "center";
      ctx.textBaseline = "top";
      const showHubLabels = size.w >= 480;
      for (const node of nodes) {
        const isActive = node.id === active;
        const onPath = pathIds.has(node.id);
        const show =
          isActive ||
          onPath ||
          node.id === hoverIdRef.current ||
          (node.kind !== "memory" && showHubLabels);
        if (!show) continue;
        ctx.globalAlpha = faded(node.id) ? 0.3 : 1;
        const labelY = (node.y ?? 0) + node.radius + 5;
        // 先描一圈底色再填字：标签压在连线 / 其他节点上时仍读得出字形。
        ctx.strokeStyle = palette.background;
        ctx.lineWidth = 3;
        ctx.lineJoin = "round";
        ctx.strokeText(node.label, node.x ?? 0, labelY);
        ctx.fillStyle = isActive ? palette.labelStrong : palette.label;
        ctx.fillText(node.label, node.x ?? 0, labelY);
      }
      ctx.globalAlpha = 1;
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
      if (distance <= node.radius + 6 && distance < bestDistance) {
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
