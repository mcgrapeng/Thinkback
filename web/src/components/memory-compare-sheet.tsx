/** 记忆并排对比视图。
 *
 * 从 pages/memories.tsx 抽出（该文件超出项目 500 行约定）。
 * 行为零改变。
 *
 * 两条记忆由调用方按「当前页顺序」解析传入：选择集存的是稳定 memory_id
 * 而非行下标，所以翻页后不会比对到另外两条记忆。
 */

import { useEffect, useRef } from "react";
import { useTranslation } from "react-i18next";
import { CircleAlert, CircleCheck } from "lucide-react";

import type { AdminMemoryItem } from "@/api/client";
import { Sheet, SheetContent } from "@/components/ui/sheet";
import { useReturnFocus } from "@/lib/use-return-focus";
import { cn, formatTime } from "@/lib/utils";

export function MemoryCompareSheet({
  items,
  onClose,
}: {
  items: [AdminMemoryItem, AdminMemoryItem] | null;
  onClose: () => void;
}) {
  // 关闭后把焦点还给触发按钮：面板是受控 state 打开的，Radix triggerRef 为空，
  // 旧实现关闭后焦点掉到 body（实测）。记忆详情抽屉已有同样的回焦逻辑，
  // 两处行为必须一致。
  const { t } = useTranslation();
  const returnFocus = useReturnFocus();
  const wasOpenRef = useRef(false);

  useEffect(() => {
    if (items !== null) {
      // 打开的瞬间记住焦点：此时 activeElement 仍是触发对比的那个按钮。
      // （父组件把 items 从 null 改成数组，这个 effect 在同一轮 commit 后跑，
      // 焦点还没被 Radix 抢走。）
      if (!wasOpenRef.current) returnFocus.remember();
      wasOpenRef.current = true;
      return;
    }
    if (!wasOpenRef.current) return;
    wasOpenRef.current = false;
    returnFocus.restore();
  }, [items, returnFocus]);

  return (
    <Sheet
      open={items !== null}
      onOpenChange={(open) => {
        if (open) return;
        onClose();
      }}
    >
      <SheetContent className="w-[720px] sm:max-w-[720px] overflow-y-auto">
        {items ? (
          <div className="space-y-6">
            <div>
              <p className="section-label mb-1">{t("COMPARISON · 记忆对比")}</p>
              <h2 className="text-2xl font-semibold">{t("并排比较")}</h2>
            </div>
            <div className="grid grid-cols-2 gap-4">
              {[items[0], items[1]].map((item, idx) => {
                const other = idx === 0 ? items[1] : items[0];
                return (
                  <div key={idx} className="rounded-2xl border border-border p-4 space-y-3">
                    <p className="section-label">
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
                            <dt className="shrink-0 text-foreground-muted">{t(String(k))}</dt>
                            <dd
                              className={cn(
                                "min-w-0 truncate text-right font-mono",
                                // 差异用中性强调色，不用错误红：对比不是报错场景。
                                isDiff ? "text-foreground-intense" : "text-foreground-emphasis",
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
              <p className="font-medium text-foreground-emphasis mb-2">{t("差异摘要")}</p>
              <div className="space-y-1">
                {/* 「不同」不是「错误」。旧实现把每一项差异都染成 text-error，
                    而这个面板的用途是**对比两条记忆**（人工核验哪条对），
                    不是报错 —— 状态不同、分类不同都是正常情况。
                    红色会让「有差异」被读成「出错了」。
                    现在差异用中性强调色 + lucide 图标，一致用弱化的成功色。 */}
                {([
                  ["文本内容", items[0].memory_text, items[1].memory_text],
                  ["状态", items[0].memory_status, items[1].memory_status],
                  ["分类", items[0].data_classification, items[1].data_classification],
                  ["用户", items[0].user_id, items[1].user_id],
                ] as const).map(([label, left, right]) => {
                  const isDiff = left !== right;
                  return (
                    <p
                      key={label}
                      className={cn(
                        "flex items-start gap-1.5",
                        isDiff ? "text-foreground-intense" : "text-foreground-muted",
                      )}
                    >
                      {isDiff ? (
                        <CircleAlert aria-hidden="true" className="mt-0.5 size-3.5 shrink-0 text-warning" />
                      ) : (
                        <CircleCheck aria-hidden="true" className="mt-0.5 size-3.5 shrink-0 text-success" />
                      )}
                      <span>
                        {t(label)}
                        {isDiff ? t("不同") : t("一致")}
                        {isDiff ? `：${left} vs ${right}` : ""}
                      </span>
                    </p>
                  );
                })}
              </div>
            </div>
          </div>
        ) : null}
      </SheetContent>
    </Sheet>
  );
}
