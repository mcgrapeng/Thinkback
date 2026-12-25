/** 路由级错误界面。
 *
 * 为什么需要：`ErrorBoundary` 包在 `RouterProvider` 外面，而 TanStack Router 的
 * `CatchBoundary` 在路由内部 —— 页面组件抛错时**路由边界先接住**，所以外壳
 * （侧栏 / 顶栏 / skip link）连同错误一起消失，实测 root 只剩 2 个节点，且默认
 * 文案是英文的 "Something went wrong!"、没有重试按钮、没有任何可点的链接。
 *
 * `defaultErrorComponent` 接在 router 上，错误界面自带重试与「回到总览」，
 * 且渲染在 Layout 里 —— 侧栏仍可用，用户不必刷新整页。
 */
import { AlertTriangle, RefreshCw } from "lucide-react";
import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";

export function RouteError({ error, reset }: { error: Error; reset: () => void }) {
  const { t } = useTranslation();
  return (
    <div
      role="alert"
      className="mx-auto max-w-xl rounded-2xl border border-error-strong/30 bg-error-soft/20 p-6"
    >
      <div className="flex items-start gap-3">
        <AlertTriangle aria-hidden="true" className="mt-0.5 size-5 shrink-0 text-error" />
        <div className="min-w-0 space-y-3">
          <h2 className="text-base font-semibold text-foreground-intense">{t("页面出现错误")}</h2>
          <p className="text-sm text-foreground-muted leading-relaxed">
            {t("这个页面的数据格式与预期不符，或渲染过程中抛错。导航仍然可用，可以先重试。")}
          </p>
          <p className="break-words font-mono text-xs text-error">
            {(error?.message || t("未知错误")).slice(0, 300)}
          </p>
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" size="sm" onClick={reset}>
              <RefreshCw aria-hidden="true" /> {t("重试")}
            </Button>
            <Button asChild variant="ghost" size="sm">
              <a href="/">{t("回到总览")}</a>
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
}
