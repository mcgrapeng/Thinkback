/** 记忆并排对比视图。
 *
 * 从 pages/memories.tsx 抽出（该文件超出项目 500 行约定）。
 * 行为零改变。
 *
 * 两条记忆由调用方按「当前页顺序」解析传入：选择集存的是稳定 memory_id
 * 而非行下标，所以翻页后不会比对到另外两条记忆。
 */

import type { AdminMemoryItem } from "@/api/client";
import { Sheet, SheetContent } from "@/components/ui/sheet";
import { cn, formatTime } from "@/lib/utils";

export function MemoryCompareSheet({
  items,
  onClose,
}: {
  items: [AdminMemoryItem, AdminMemoryItem] | null;
  onClose: () => void;
}) {
  return (
    <Sheet open={items !== null} onOpenChange={(open) => (open ? null : onClose())}>
      <SheetContent className="w-[720px] sm:max-w-[720px] overflow-y-auto">
        {items ? (
          <div className="space-y-6">
            <div>
              <p className="section-label mb-1">COMPARISON · 记忆对比</p>
              <h2 className="text-2xl font-semibold tracking-tight">并排比较</h2>
            </div>
            <div className="grid grid-cols-2 gap-4">
              {[items[0], items[1]].map((item, idx) => {
                const other = idx === 0 ? items[1] : items[0];
                return (
                  <div key={idx} className="rounded-2xl border border-border p-4 space-y-3">
                    <p className="section-label text-[0.625rem]">
                      {idx === 0 ? "LEFT" : "RIGHT"} · {item.memory_id.slice(-6)}
                    </p>
                    <p className="text-sm leading-relaxed text-foreground-intense">
                      {item.memory_text}
                    </p>
                    <dl className="space-y-1.5 text-xs">
                      {[
                        ["用户", item.user_id, other.user_id],
                        ["范围", item.memory_scope_id, other.memory_scope_id],
                        ["状态", item.memory_status, other.memory_status],
                        ["分类", item.data_classification, other.data_classification],
                        ["召回", `${item.recall_count}×`, `${other.recall_count}×`],
                        ["生效", formatTime(item.valid_at), formatTime(other.valid_at)],
                        ["冲突槽", item.conflict_slot ?? "—", other.conflict_slot ?? "—"],
                      ].map(([k, v, otherV]) => {
                        const isDiff = v !== otherV;
                        return (
                          <div key={String(k)} className="flex justify-between gap-2 overflow-hidden">
                            <dt className="shrink-0 text-foreground-muted">{k}</dt>
                            <dd
                              className={cn(
                                "min-w-0 truncate text-right font-mono",
                                isDiff ? "text-error" : "text-foreground-emphasis",
                              )}
                            >
                              {v}
                            </dd>
                          </div>
                        );
                      })}
                    </dl>
                  </div>
                );
              })}
            </div>
            {/* 差异高亮 */}
            <div className="rounded-xl bg-background-muted p-4 text-xs">
              <p className="font-medium text-foreground-emphasis mb-2">差异摘要</p>
              <div className="space-y-1">
                <p className={cn(items[0].memory_text !== items[1].memory_text ? "text-error" : "text-success")}>
                  {items[0].memory_text !== items[1].memory_text ? "✗ 文本内容不同" : "✓ 文本内容一致"}
                </p>
                {items[0].memory_status !== items[1].memory_status ? (
                  <p className="text-error">✗ 状态不同:{items[0].memory_status} vs {items[1].memory_status}</p>
                ) : (
                  <p className="text-success">✓ 状态一致</p>
                )}
                {items[0].data_classification !== items[1].data_classification ? (
                  <p className="text-error">✗ 分类不同:{items[0].data_classification} vs {items[1].data_classification}</p>
                ) : (
                  <p className="text-success">✓ 分类一致</p>
                )}
                {items[0].user_id !== items[1].user_id ? (
                  <p className="text-error">✗ 用户不同:{items[0].user_id} vs {items[1].user_id}</p>
                ) : (
                  <p className="text-success">✓ 用户一致</p>
                )}
              </div>
            </div>
          </div>
        ) : null}
      </SheetContent>
    </Sheet>
  );
}
