/** 统一页头:大标题 + 描述 + 右侧操作槽(Editorial Premium 规格 text-4xl/600)。
 *
 * 不再对 h1 施加 tracking-tighter：标题是中英混排（「MEMORY BROWSER · 记忆浏览器」），
 * 实测 -1.8px 负字距只对拉丁字母生效，汉字被挤在一起。负字距留给纯拉丁标题。
 */

import { cn } from "@/lib/utils";

export function PageHeader({
  title,
  description,
  actions,
  className,
}: {
  title: string;
  description?: string;
  actions?: React.ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("flex flex-wrap items-end justify-between gap-4 pb-6", className)}>
      <div className="min-w-0 space-y-2">
        <h1 className="text-3xl font-semibold text-foreground-intense sm:text-4xl">
          {title}
        </h1>
        {description ? (
          <p className="max-w-2xl text-base text-foreground-muted leading-relaxed">
            {description}
          </p>
        ) : null}
      </div>
      {actions ? <div className="flex items-center gap-2">{actions}</div> : null}
    </div>
  );
}
