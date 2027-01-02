/** 记忆图谱：把一页记忆条目按「用户 / 槽位 / 来源会话」展开成力导向图。
 *
 * 为什么单独一页：现有 7 页都是表格 / 卡片，看不出「同一槽位的记忆互相排斥」
 * 与「一批记忆共享同一个来源会话」这类结构。图谱把这层结构显式化。
 *
 * 诚实边界（页面里写明，不靠用户猜）：
 *   - 取样不是全量：后端一页最多 200 条，图上是最近取到的那一页；
 *   - 边只有三种，全部来自条目里已有的字段（归属 / 槽位 / 来源会话）；
 *     「A 取代了 B」不在数据里，图上没有也不编。
 *
 * 无障碍：canvas 是纯呈现层（aria-hidden）；每个节点在右侧列表里是一个真按钮，
 * 键盘可走完、读屏可读完。图上的颜色只编码记忆状态，与记忆浏览器同一套
 * `--cat-*`。
 */

import { useTranslation } from "react-i18next";
import { useMemo, useState } from "react";
import { useNavigate } from "@tanstack/react-router";
import { AlertTriangle, Database } from "lucide-react";
import { useEntityEdges, useMemoryGraph, GRAPH_SAMPLE_SIZE } from "@/api/queries";
import type { AdminMemoryItem } from "@/api/client";
import { PageHeader } from "@/components/page-header";
import { MemoryGraphCanvas } from "@/components/memory-graph-canvas";
import { MemoryDetail } from "@/components/memory-detail";
import { StaleIndicator } from "@/components/stale-indicator";
import { Sheet, SheetContent } from "@/components/ui/sheet";
import { Button } from "@/components/ui/button";
import { SkeletonLines } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/empty-state";
import { MEMORY_STATUS_ORDER } from "@/components/distribution-bars";
import { useReturnFocus } from "@/lib/use-return-focus";
import { useDocumentTitle } from "@/lib/document-title";
import { buildMemoryGraph, neighborsOf, type GraphNode } from "@/lib/memory-graph";
import { MemoryGraphPanels } from "@/components/memory-graph-panels";
import { shortestPath } from "@/lib/memory-graph-queries";
import { cn } from "@/lib/utils";

const KIND_LABEL: Record<GraphNode["kind"], string> = {
  memory: "记忆",
  user: "用户",
  slot: "槽位",
  session: "来源会话",
  entity: "实体",
};

/** 图上节点的圆点色（列表行上的圆点与 canvas 同一套色）。 */
const KIND_DOT: Record<GraphNode["kind"], string> = {
  memory: "bg-foreground-soft",
  user: "bg-cat-1",
  slot: "bg-cat-5",
  session: "bg-cat-3",
  entity: "bg-cat-4",
};

export function GraphPage() {
  const { t } = useTranslation();
  useDocumentTitle("记忆图谱");
  // `useNavigate` 只用于图上的「去治理台」跳转（带 memory_id 深链）。
  const navigate = useNavigate();
  const { data, isPending, isError, error, dataUpdatedAt, refetch } = useMemoryGraph();
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [hoverId, setHoverId] = useState<string | null>(null);
  // 路径起点（ADR-0039 §8.2）：起点 + 当前选中 ⇒ 最短路径，画布高亮它。
  const [pathFrom, setPathFrom] = useState<string | null>(null);
  const [detail, setDetail] = useState<AdminMemoryItem | null>(null);
  const returnFocus = useReturnFocus();

  const memories = useMemo(() => data?.items ?? [], [data]);
  // 实体边（B7(a) / ADR-0042）：第四类边（memory → entity）。独立端点 ——
  // 实体关系是后端显式落库的事实，前端不推导。
  const { data: entityEdgeData } = useEntityEdges(GRAPH_SAMPLE_SIZE);
  const entityEdges = useMemo(() => entityEdgeData?.edges ?? [], [entityEdgeData]);
  const graph = useMemo(
    () => buildMemoryGraph(memories, entityEdges),
    [memories, entityEdges],
  );

  // 高亮优先级：悬停 > 选中。悬停只是描一下，不压暗其他节点（避免抖动）。
  const activeId = hoverId ?? selectedId;
  const dimOthers = hoverId === null && selectedId !== null;

  const selectedNode = useMemo(
    () => graph.nodes.find((node) => node.id === selectedId) ?? null,
    [graph, selectedId],
  );
  const related = useMemo(() => {
    if (!selectedNode) return [];
    const neighbors = neighborsOf(graph, selectedNode.id);
    neighbors.delete(selectedNode.id);
    return graph.nodes
      .filter((node) => neighbors.has(node.id))
      .sort((a, b) => b.degree - a.degree || a.label.localeCompare(b.label));
  }, [graph, selectedNode]);

  // 路径高亮：起点与当前选中之间的最短路径（图里连不上就是连不上）。
  const pathNodes = useMemo(() => {
    if (!pathFrom || !selectedId || pathFrom === selectedId) return null;
    return shortestPath(graph, pathFrom, selectedId);
  }, [graph, pathFrom, selectedId]);
  const pathIds = useMemo(
    () => (pathNodes ? pathNodes.map((node) => node.id) : null),
    [pathNodes],
  );

  // 有记忆节点才值得画：一条记忆只是一根连到用户的线，图上是空的结构。
  const hasGraph = graph.nodes.length > 0;

  const openDetail = (memory: AdminMemoryItem) => {
    returnFocus.remember();
    setDetail(memory);
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="记忆图谱"
        description="按用户 / 槽位 / 来源会话展开一页记忆的结构 · 点击节点看关联"
        actions={
          <div className="flex flex-wrap items-center gap-3">
            <StaleIndicator updatedAt={dataUpdatedAt} prefix="上次同步" />
            <Button variant="outline" size="sm" onClick={() => refetch()}>
              {t("刷新")}
            </Button>
          </div>
        }
      />

      {isError ? (
        <div className="animate-editorial-fade-up rounded-2xl border border-error/30 bg-error-soft p-6">
          <div className="flex items-start gap-3">
            <AlertTriangle aria-hidden="true" className="mt-0.5 size-5 shrink-0 text-error" />
            <div className="space-y-2">
              <p className="font-medium text-foreground-intense">{t("无法加载记忆图谱")}</p>
              <p className="text-body text-foreground-muted">
                {error instanceof Error ? error.message : t("未知错误")}
              </p>
            </div>
          </div>
        </div>
      ) : isPending ? (
        <div aria-busy="true" className="space-y-4">
          <SkeletonLines count={3} />
          <div className="h-96 rounded-2xl bg-background-muted animate-shimmer" />
        </div>
      ) : !hasGraph ? (
        <EmptyState
          icon={Database}
          title={t("还没有可画的记忆")}
          description={t("本页没有取到记忆条目。先去接入协议页写入一轮对话，再回来看结构。")}
        />
      ) : (
        <>
          {/* 取样边界：这是「一页」不是全库。数值取真实返回值，不编。 */}
          <section className="animate-editorial-fade-up rounded-2xl border border-border bg-card p-5">
            <div className="flex flex-wrap items-center gap-x-6 gap-y-3 text-body">
              <p className="text-foreground-muted">
                {t("本图取样自最近一页记忆（最多 {{limit}} 条）", { limit: GRAPH_SAMPLE_SIZE })}
              </p>
              <p className="font-mono tabular-nums text-foreground-intense">
                {t("{{count}} 条记忆", { count: graph.counts.memory })}
              </p>
              <p className="font-mono tabular-nums text-foreground-emphasis">
                {t("{{count}} 个用户", { count: graph.counts.user })}
              </p>
              <p className="font-mono tabular-nums text-foreground-emphasis">
                {t("{{count}} 个槽位", { count: graph.counts.slot })}
              </p>
              <p className="font-mono tabular-nums text-foreground-emphasis">
                {t("{{count}} 个来源会话", { count: graph.counts.session })}
              </p>
              {/* 实体维度（B7(a)）：**只在有边时显示** —— 没有实体边的部署
                  （没加载 per-type 抽取指令）多一行「0 个实体」是噪音。 */}
              {graph.counts.entity > 0 ? (
                <p className="font-mono tabular-nums text-foreground-emphasis">
                  {t("{{count}} 个实体", { count: graph.counts.entity })}
                </p>
              ) : null}
              {graph.unlinked > 0 ? (
                <p className="font-mono tabular-nums text-foreground-muted">
                  {t("{{count}} 条无槽位、无来源引用", { count: graph.unlinked })}
                </p>
              ) : null}
            </div>
          </section>

          {/* grid-cols-1 不能省：默认的 grid 列是 auto，窄屏下会被内容的 min-content
              撑破视口（实测 390px + 200% 根字号横向溢出 222px）。 */}
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
            {/* 画布容器用固定高度：flex / aspect 在 200% 根字号下会把图挤成一条线。 */}
            <section className="animate-editorial-fade-up rounded-2xl border border-border bg-card p-4">
              {/* 图例：两行 —— 第一行「节点是什么」（颜色 = 记忆状态，形状 = 维度），
                  第二行「边是什么」（线型 = 关系类型）。

                  为什么分两行：旧版把 4 个状态色 + 1 个 hub 说明挤在一行，
                  读者要在一个扁平的列表里同时解码颜色与形状两套语义。
                  分行后每行只解码一件事。 */}
              <div className="mb-3 space-y-2">
                <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
                  <p className="section-label label-latin" aria-hidden="true">
                    NODES
                  </p>
                  <ul className="flex min-w-0 flex-wrap items-center gap-x-4 gap-y-1">
                    {MEMORY_STATUS_ORDER.map((status) => (
                      <li
                        key={status.key}
                        className="flex min-w-0 items-center gap-1.5 text-xs text-foreground-muted"
                      >
                        <span aria-hidden="true" className={cn("size-2.5 shrink-0 rounded-full", status.bar)} />
                        <span className="min-w-0 break-words">{t(status.label)}</span>
                      </li>
                    ))}
                    {/* hub 用**形状**区分维度（用户=方 / 槽位=菱 / 会话=三角 /
                        实体=六边），颜色留空 —— 4 种 hub 全用同一种中性描边，
                        形状是它们唯一的区分维度。 */}
                    <li className="flex min-w-0 items-center gap-1.5 text-xs text-foreground-muted">
                      <span aria-hidden="true" className="size-2.5 shrink-0 rotate-45 border border-foreground-soft" />
                      <span className="min-w-0 break-words">{t("用户")}</span>
                    </li>
                    <li className="flex min-w-0 items-center gap-1.5 text-xs text-foreground-muted">
                      <span aria-hidden="true" className="size-2.5 shrink-0 rotate-45 border border-foreground-soft" />
                      <span className="min-w-0 break-words">{t("槽位")}</span>
                    </li>
                    <li className="flex min-w-0 items-center gap-1.5 text-xs text-foreground-muted">
                      <span aria-hidden="true" className="size-2.5 shrink-0 border border-foreground-soft [clip-path:polygon(50%_0,100%_100%,0_100%)]" />
                      <span className="min-w-0 break-words">{t("来源会话")}</span>
                    </li>
                    {/* 实体维度（B7(a)）：有实体边时才出现在图例里 —— 图例是
                        「图上有什么」的说明，没有的维度不该占一行。 */}
                    {graph.counts.entity > 0 ? (
                      <li className="flex min-w-0 items-center gap-1.5 text-xs text-foreground-muted">
                        <span aria-hidden="true" className="size-2.5 shrink-0 border border-foreground-soft [clip-path:polygon(25%_0,75%_0,100%_50%,75%_100%,25%_100%,0_50%)]" />
                        <span className="min-w-0 break-words">{t("实体")}</span>
                      </li>
                    ) : null}
                  </ul>
                </div>
                <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
                  <p className="section-label label-latin" aria-hidden="true">
                    EDGES
                  </p>
                  <ul className="flex min-w-0 flex-wrap items-center gap-x-4 gap-y-1">
                    <li className="flex min-w-0 items-center gap-1.5 text-xs text-foreground-muted">
                      <span aria-hidden="true" className="h-px w-4 shrink-0 bg-foreground-soft" />
                      <span className="min-w-0 break-words">{t("归属")}</span>
                    </li>
                    <li className="flex min-w-0 items-center gap-1.5 text-xs text-foreground-muted">
                      <span aria-hidden="true" className="h-0.5 w-4 shrink-0 bg-foreground-emphasis" />
                      <span className="min-w-0 break-words">{t("槽位冲突")}</span>
                    </li>
                    <li className="flex min-w-0 items-center gap-1.5 text-xs text-foreground-muted">
                      <span aria-hidden="true" className="h-px w-4 shrink-0 border-t border-dashed border-foreground-soft" />
                      <span className="min-w-0 break-words">{t("来源会话")}</span>
                    </li>
                    {graph.counts.entity > 0 ? (
                      <li className="flex min-w-0 items-center gap-1.5 text-xs text-foreground-muted">
                        <span aria-hidden="true" className="h-px w-4 shrink-0 border-t border-dotted border-foreground-soft" />
                        <span className="min-w-0 break-words">{t("实体")}</span>
                      </li>
                    ) : null}
                  </ul>
                </div>
              </div>
              <MemoryGraphCanvas
                graph={graph}
                activeId={activeId}
                dimOthers={dimOthers}
                highlightIds={pathIds}
                onHover={(node) => setHoverId(node?.id ?? null)}
                onActivate={(node) => setSelectedId(node?.id ?? null)}
                className="h-[480px] w-full overflow-hidden rounded-xl border border-border-muted bg-background-subtle sm:h-[560px]"
              />
              {/* 布局说明：读者需要知道「图是怎么摆的」，否则簇与泳道无从理解。 */}
              <p className="mt-3 text-xs text-foreground-muted">
                {t(
                  "左边每一格是一个用户，格内是它的记忆；右侧泳道是共享骨架（会话 / 槽位 / 实体）。标签按连接数排序，挤不下的不画 —— 完整列表在右侧。",
                )}
              </p>
            </section>

            {/* 右栏：搜索 / 问答 / 路径面板 + 节点列表。
                两者在**同一个栏**里（不是各自一个 grid item）—— 否则 grid 会把
                节点列表挤到画布下面那一行，右栏下半截空着，页面看起来散了。 */}
            <div className="space-y-6">
            {/* 搜索 / 问答 / 路径面板（ADR-0039 §8.2）：把图变成「会教人的图谱」——
                答案全是从图里算出来的结构事实，不引入 LLM。 */}
            <section className="animate-editorial-fade-up rounded-2xl border border-border bg-card p-5">
              <MemoryGraphPanels
                graph={graph}
                selectedId={selectedId}
                pathFrom={pathFrom}
                onSelect={setSelectedId}
                onPathFromChange={setPathFrom}
              />
              {pathFrom ? (
                <button
                  type="button"
                  onClick={() => setPathFrom(null)}
                  className="mt-3 min-h-11 text-body text-foreground-muted underline decoration-border-emphasis underline-offset-2 hover:text-foreground-intense focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
                >
                  {t("取消路径起点")}
                </button>
              ) : null}
            </section>

            {/* 节点列表：canvas 的键盘与读屏等价物。每个节点是一个真按钮。 */}
            <section className="animate-editorial-fade-up space-y-3 rounded-2xl border border-border bg-card p-5">
              <p className="section-label label-latin" aria-hidden="true">
                NODES
              </p>
              {selectedNode ? (
                <div className="space-y-4">
                  <div>
                    <p className="text-xs text-foreground-muted">{t(KIND_LABEL[selectedNode.kind])}</p>
                    <p className="mt-1 break-words text-body font-medium text-foreground-intense">
                      {selectedNode.fullLabel}
                    </p>
                  </div>
                  <p className="font-mono tabular-nums text-body text-foreground-muted">
                    {t("{{count}} 个邻居", { count: selectedNode.degree })}
                  </p>
                  <ul className="flex flex-col gap-1">
                    {related.map((node) => (
                      <li key={node.id}>
                        <button
                          type="button"
                          onClick={() => setSelectedId(node.id)}
                          className="flex min-h-11 w-full items-center gap-2 rounded-lg px-2 text-left text-body text-foreground-emphasis transition-colors hover:bg-background-muted hover:text-foreground-intense focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
                        >
                          <span aria-hidden="true" className={cn("size-2 shrink-0 rounded-full", KIND_DOT[node.kind])} />
                          <span className="min-w-0 break-words">{node.fullLabel}</span>
                        </button>
                      </li>
                    ))}
                  </ul>
                  {selectedNode.memory ? (
                    <div className="flex flex-wrap gap-2">
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => openDetail(selectedNode.memory!)}
                      >
                        {t("查看详情")}
                      </Button>
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() =>
                          void navigate({
                            to: "/govern",
                            search: {
                              tab: "delete",
                              memory_id: selectedNode.memory!.memory_id,
                              user_id: selectedNode.memory!.user_id,
                            },
                          })
                        }
                      >
                        {t("去治理台")}
                      </Button>
                    </div>
                  ) : null}
                  <button
                    type="button"
                    onClick={() => setSelectedId(null)}
                    className="min-h-11 text-body text-foreground-muted underline decoration-border-emphasis underline-offset-2 hover:text-foreground-intense focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
                  >
                    {t("取消选中")}
                  </button>
                </div>
              ) : (
                <p className="text-body text-foreground-muted">
                  {t("点击图上或下面列表里的节点，查看它连着哪些用户、槽位与会话。")}
                </p>
              )}

              <div className="space-y-1.5 border-t border-border-muted pt-4">
                <p className="text-xs text-foreground-muted">{t("全部节点")}</p>
                <ul className="max-h-64 overflow-y-auto">
                  {graph.nodes
                    .slice()
                    .sort((a, b) => b.degree - a.degree || a.kind.localeCompare(b.kind))
                    .map((node) => (
                      <li key={node.id}>
                        <button
                          type="button"
                          aria-pressed={selectedId === node.id}
                          onClick={() => setSelectedId(node.id)}
                          className={cn(
                            "flex min-h-11 w-full items-center gap-2 rounded-lg px-2 text-left text-body transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]",
                            selectedId === node.id
                              ? "bg-background-muted font-medium text-foreground-intense"
                              : "text-foreground-muted hover:bg-background-muted hover:text-foreground-emphasis",
                          )}
                        >
                          <span aria-hidden="true" className={cn("size-2 shrink-0 rounded-full", KIND_DOT[node.kind])} />
                          <span className="min-w-0 flex-1 break-words">{node.label}</span>
                          <span className="shrink-0 font-mono text-xs tabular-nums text-foreground-soft">
                            {node.degree}
                          </span>
                        </button>
                      </li>
                    ))}
                </ul>
              </div>
            </section>
            </div>
          </div>
        </>
      )}

      <Sheet
        open={detail !== null}
        onOpenChange={(open) => {
          if (open) return;
          setDetail(null);
          returnFocus.restore();
        }}
      >
        <SheetContent className="p-0">{detail ? <MemoryDetail memory={detail} /> : null}</SheetContent>
      </Sheet>
    </div>
  );
}
