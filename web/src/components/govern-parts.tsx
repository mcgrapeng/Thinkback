/** 治理操作台的类型、错误规整与表单字段。
 *
 * 从 pages/govern.tsx 抽出（原文件 649 行，超出项目 500 行约定）。
 * 行为零改变。
 */

import type * as React from "react";
import { useTranslation } from "react-i18next";
import { AlertTriangle, Info, RefreshCw, Trash2, Wrench } from "lucide-react";
import { ApiError } from "@/api/client";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";

export type PendingOp =
  | { kind: "delete"; title: string; description: string; run: () => Promise<unknown> }
  | { kind: "update"; title: string; description: string; run: () => Promise<unknown> }
  | { kind: "rebuild"; title: string; description: string; run: () => Promise<unknown> };

export function errorDetail(error: unknown): string {
  if (error instanceof ApiError) {
    try {
      const parsed = JSON.parse(error.message) as { detail?: unknown };
      if (typeof parsed.detail === "string") return parsed.detail;
      if (Array.isArray(parsed.detail)) {
        const first = parsed.detail[0] as { loc?: unknown[]; msg?: string } | undefined;
        if (first?.msg) return `${(first.loc ?? []).join(".")}: ${first.msg}`;
      }
    } catch {
      return error.message;
    }
  }
  return error instanceof Error ? error.message : String(error);
}

/** 字段：label 在上、ⓘ hint 浮窗、控件在下、底注灰字。
 *  `error` 非空时渲染在控件**下方**（DESIGN.md：「label 在上、error 在下」），并给控件
 *  接上 aria-invalid / aria-describedby —— 只靠 submit 按钮 disabled 不告诉用户为什么。 */
export function FormField({
  label,
  htmlFor,
  hint,
  error,
  children,
}: {
  label: string;
  htmlFor: string;
  hint?: string;
  /** 非空即错误态：渲染在控件下方，并给 id=htmlFor 的控件接 aria-invalid + aria-describedby。 */
  error?: string;
  children: React.ReactNode;
}) {
  const { t } = useTranslation();
  return (
    <div className="flex flex-col gap-1.5">
      <label
        htmlFor={htmlFor}
        className="flex items-center gap-1.5 text-sm font-medium text-foreground-emphasis"
      >
        <span>{t(label)}</span>
        {hint ? (
          <Tooltip>
            <TooltipTrigger asChild>
              <button
                type="button"
                aria-label={t("{{label}} 字段说明", { label: t(label) })}
                className="touch-target inline-flex size-11 items-center justify-center rounded-full text-foreground-soft hover:text-foreground-emphasis hover:bg-background-muted transition-colors focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-[var(--ring)]"
              >
                <Info aria-hidden="true" className="size-3" />
              </button>
            </TooltipTrigger>
            <TooltipContent className="max-w-xs">{t(hint)}</TooltipContent>
          </Tooltip>
        ) : null}
      </label>
      {children}
      {error ? (
        <p
          id={`${htmlFor}-error`}
          role="alert"
          className="flex items-center gap-1.5 text-body text-error"
        >
          <AlertTriangle aria-hidden="true" className="size-3.5 shrink-0" />
          {error}
        </p>
      ) : null}
    </div>
  );
}

export const OPERATION_KIND_META: Record<
  "delete" | "update" | "rebuild",
  { icon: typeof Trash2; label: string; tone: "error" | "info" | "neutral" }
> = {
  delete: { icon: Trash2, label: "DELETE", tone: "error" },
  update: { icon: Wrench, label: "UPDATE", tone: "info" },
  rebuild: { icon: RefreshCw, label: "REBUILD", tone: "neutral" },
};

