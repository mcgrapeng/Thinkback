/** 统一页头：大标题 + 描述 + 右侧操作槽（Editorial Premium 规格 text-4xl/600）。
 *
 * 标题是纯中文，与侧栏导航同名。旧实现 6 页写「MEMORY BROWSER · 记忆浏览器」式
 * 拉丁大写前缀、只有总览是纯中文 —— 36px 下拉丁字母视觉重量明显大于汉字，标题读
 * 起来「英文在喊、中文在跟」，而侧栏里并没有这些英文前缀（同一条导航两种命名）。
 *
 * 也不对 h1 施加 tracking-tighter：负字距只对拉丁字母生效，汉字会被挤在一起
 * （实测 -1.8px）。若将来真有纯拉丁标题，负字距只加在那个标题上。
 */

import { TextAnimate } from "@appica/ui-react/text-animate";
import { useTranslation } from "react-i18next";
import { cn } from "@/lib/utils";
import { motionTokens } from "@/lib/motion-tokens";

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
  // 入参是中文原文（与侧栏 label 同名），翻译在组件内做 —— 调用点不必包 t()，
  // 源码扫描型契约测试（semantics-consistency）也照旧能比对两侧同名。
  const { t } = useTranslation();
  return (
    <div className={cn("pb-6", className)}>
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="min-w-0 space-y-2">
        {/* 标题按字符逐个升起（appica TextAnimate）：h1 里保留 sr-only 完整标题，
            视觉层 aria-hidden —— 读屏与复制粘贴拿到的仍是一整句。时长读
            --duration-editorial，reduced-motion 下直接落终态。 */}
        <h1 className="text-3xl font-semibold text-foreground-intense sm:text-4xl">
          <TextAnimate
            effect="rise"
            by="char"
            duration={motionTokens().editorial}
            stagger={0.45}
          >
            {t(title)}
          </TextAnimate>
        </h1>
        {description ? (
          <p className="max-w-2xl text-base text-foreground-muted leading-relaxed">
            {t(description)}
          </p>
        ) : null}
        </div>
        {actions ? (
          // flex-wrap：200% 根字号下（390px 视口）右侧操作组排不开，
          // 整页横向溢出（实测 /overview 606px、/audit 637px、/integration 596px，
          // 而基准 16px 下 390px 视口是干净的）。
          <div className="flex flex-wrap items-center gap-2">{actions}</div>
        ) : null}
      </div>
      {/* 页头下沿的流动细线（常驻环境动效，DESIGN.md §6）：装饰层，
          读屏/键盘不可见（纯呈现，无信息）。 */}
      <div aria-hidden="true" className="editorial-flow-rule mt-5" />
    </div>
  );
}
