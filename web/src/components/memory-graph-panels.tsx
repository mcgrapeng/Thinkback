/** 记忆图谱的搜索 / 问答 / 路径面板（ADR-0039 §8.2「会教人的图谱」）。
 *
 * 三个面板，一个组件 —— 它们共用同一份图与同一套选中状态，拆成三个文件
 * 只会让「点搜索结果要不要同步选中节点」这类跨面板问题散在多处。
 *
 * **不引入 LLM**：问答的答案是**从图里算出来的结构事实**（哪些槽位有多条
 * 记忆、谁的记忆最多、两个节点之间通不通），不是生成文本。理由见
 * ``lib/memory-graph-queries.ts`` 的模块说明。
 *
 * 骨架面纪律（DESIGN.md §1）：这是治理工具面板 —— 高密度、零干扰、动效只
 * 服务状态反馈。
 */

import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Search, X } from "lucide-react";

import type { GraphNode, MemoryGraph } from "@/lib/memory-graph";
import {
  GRAPH_QUESTIONS,
  answerGraphQuestion,
  searchGraph,
  shortestPath,
  type GraphQuestionId,
} from "@/lib/memory-graph-queries";
import { cn } from "@/lib/utils";

const KIND_LABEL: Record<GraphNode["kind"], string> = {
  memory: "记忆",
  user: "用户",
  slot: "槽位",
  session: "来源会话",
  entity: "实体",
};

/** 命中字段 → 「在哪匹配到的」的说法（结果列表里写明，不是只给个标签）。 */
const FIELD_LABEL: Record<"text" | "slot" | "session" | "user", string> = {
  text: "正文匹配",
  slot: "槽位匹配",
  session: "会话匹配",
  user: "用户匹配",
};

export function MemoryGraphPanels({
  graph,
  selectedId,
  pathFrom,
  onSelect,
  onPathFromChange,
}: {
  graph: MemoryGraph;
  selectedId: string | null;
  /** 路径起点（**状态在页面层**：画布的高亮也要用它）。 */
  pathFrom: string | null;
  onSelect: (nodeId: string | null) => void;
  onPathFromChange: (nodeId: string | null) => void;
}) {
  const { t } = useTranslation();
  const [query, setQuery] = useState("");
  const [question, setQuestion] = useState<GraphQuestionId | null>(null);

  const matches = useMemo(() => searchGraph(graph, query), [graph, query]);
  const answer = useMemo(
    () => (question ? answerGraphQuestion(graph, question) : null),
    [graph, question],
  );

  // 路径：起点 + 当前选中 → 最短路径。起点与终点相同则不显示路径
  // （那是「选中自己」，没有路径可言）。
  const path = useMemo(() => {
    if (!pathFrom || !selectedId || pathFrom === selectedId) return null;
    return shortestPath(graph, pathFrom, selectedId);
  }, [graph, pathFrom, selectedId]);

  return (
    <div className="space-y-5">
      {/* ── 搜索 ─────────────────────────────────────────────────── */}
      <section aria-labelledby="graph-search-label" className="space-y-2">
        <p id="graph-search-label" className="section-label label-latin" aria-hidden="true">
          SEARCH
        </p>
        <div className="relative">
          <Search
            aria-hidden="true"
            className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-foreground-soft"
          />
          <input
            type="search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder={t("搜记忆正文 / 槽位 / 会话 / 用户")}
            aria-label={t("在图谱里搜索")}
            className="min-h-11 w-full rounded-lg border border-border bg-background pl-9 pr-3 text-body text-foreground-intense placeholder:text-foreground-soft focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
          />
        </div>
        {query.trim() ? (
          matches.length > 0 ? (
            <ul className="max-h-48 overflow-y-auto" data-testid="graph-search-results">
              {matches.map((match) => (
                <li key={match.node.id}>
                  <button
                    type="button"
                    onClick={() => onSelect(match.node.id)}
                    className="flex min-h-11 w-full items-center gap-2 rounded-lg px-2 text-left text-body text-foreground-emphasis transition-colors hover:bg-background-muted hover:text-foreground-intense focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
                  >
                    <span className="min-w-0 flex-1 break-words">{match.node.label}</span>
                    <span className="shrink-0 text-xs text-foreground-soft">
                      {t(FIELD_LABEL[match.field])}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-body text-foreground-muted">{t("图里没有匹配「{{query}}」的节点。", { query })}</p>
          )
        ) : null}
      </section>

      {/* ── 问答（结构化） ───────────────────────────────────────── */}
      <section aria-labelledby="graph-question-label" className="space-y-2">
        <p id="graph-question-label" className="section-label label-latin" aria-hidden="true">
          QUESTIONS
        </p>
        <div className="flex flex-wrap gap-2">
          {GRAPH_QUESTIONS.map((item) => (
            <button
              key={item.id}
              type="button"
              aria-pressed={question === item.id}
              onClick={() => setQuestion(question === item.id ? null : item.id)}
              className={cn(
                "min-h-11 rounded-lg border px-3 text-left text-body transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]",
                question === item.id
                  ? "border-border-emphasis bg-background-muted font-medium text-foreground-intense"
                  : "border-border text-foreground-muted hover:bg-background-muted hover:text-foreground-emphasis",
              )}
            >
              {t(item.label)}
            </button>
          ))}
        </div>
        {answer ? (
          <div className="space-y-2" data-testid="graph-question-answer">
            <p className="text-body text-foreground-emphasis">{answer.summary}</p>
            {answer.nodes.length > 0 ? (
              <ul className="max-h-48 overflow-y-auto">
                {answer.nodes.map((node) => (
                  <li key={node.id}>
                    <button
                      type="button"
                      onClick={() => onSelect(node.id)}
                      className="flex min-h-11 w-full items-center gap-2 rounded-lg px-2 text-left text-body text-foreground-emphasis transition-colors hover:bg-background-muted hover:text-foreground-intense focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
                    >
                      <span className="shrink-0 text-xs text-foreground-soft">
                        {t(KIND_LABEL[node.kind])}
                      </span>
                      <span className="min-w-0 flex-1 break-words">{node.label}</span>
                      <span className="shrink-0 font-mono text-xs tabular-nums text-foreground-soft">
                        {node.degree}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            ) : null}
          </div>
        ) : (
          <p className="text-body text-foreground-muted">
            {t("这些问题都能从图里直接算出来 —— 答案不是生成的，是结构事实。")}
          </p>
        )}
      </section>

      {/* ── 路径 ─────────────────────────────────────────────────── */}
      <section aria-labelledby="graph-path-label" className="space-y-2">
        <p id="graph-path-label" className="section-label label-latin" aria-hidden="true">
          PATH
        </p>
        <div className="flex flex-wrap items-center gap-2">
          {pathFrom ? (
            <span className="min-h-11 inline-flex items-center gap-2 rounded-lg border border-border px-3 text-body text-foreground-emphasis">
              {t("起点")}：{graph.nodes.find((node) => node.id === pathFrom)?.label ?? pathFrom}
              <button
                type="button"
                onClick={() => onPathFromChange(null)}
                aria-label={t("取消起点")}
                className="inline-flex size-6 items-center justify-center rounded text-foreground-soft hover:text-foreground-intense focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
              >
                <X aria-hidden="true" className="size-3.5" />
              </button>
            </span>
          ) : (
            <button
              type="button"
              onClick={() => onPathFromChange(selectedId)}
              disabled={!selectedId}
              className="min-h-11 rounded-lg border border-border px-3 text-body text-foreground-muted transition-colors hover:bg-background-muted hover:text-foreground-emphasis disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
            >
              {t("把当前选中设为路径起点")}
            </button>
          )}
          {pathFrom ? (
            <button
              type="button"
              onClick={() => onPathFromChange(null)}
              className="min-h-11 rounded-lg px-3 text-body text-foreground-muted underline decoration-border-emphasis underline-offset-2 hover:text-foreground-intense focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
            >
              {t("取消路径")}
            </button>
          ) : null}
        </div>
        {path ? (
          <ol className="space-y-1" data-testid="graph-path-result">
            {path.map((node, index) => (
              <li key={node.id} className="flex items-center gap-2 text-body">
                <span className="font-mono text-xs tabular-nums text-foreground-soft">
                  {index + 1}
                </span>
                <button
                  type="button"
                  onClick={() => onSelect(node.id)}
                  className="min-w-0 break-words text-left text-foreground-emphasis underline decoration-border-emphasis underline-offset-2 hover:text-foreground-intense focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
                >
                  {node.label}
                </button>
              </li>
            ))}
          </ol>
        ) : pathFrom && selectedId ? (
          <p className="text-body text-foreground-muted">
            {t("这两个节点在图里没有连起来的路径（图只覆盖一页记忆，不连通不代表没有关系）。")}
          </p>
        ) : null}
      </section>
    </div>
  );
}
