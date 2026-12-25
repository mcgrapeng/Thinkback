/** 快捷键列表面板（`?` 键打开）。
 *
 * 为什么有这个东西：引导页第 2 步列了一张快捷键表，其中写着「? 打开快捷键列表」
 * —— 但全站没有任何 `?` 的 keydown 处理。实测按 `?` 什么都不发生。
 * 那张表还出现在「重新打开引导」里，等于反复告诉用户一个不存在的功能。
 *
 * 现在这张表是**唯一真源**：引导页第 2 步直接引用它，`?` 键真的能打开它。
 * 以后加/改快捷键只改这一处。
 *
 * 按键监听在 Layout 里（全局），本组件只负责显示。
 */

import { useTranslation } from "react-i18next";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";

export type Shortcut = {
  /** 按键显示文本（多组用「 / 」分隔）。 */
  keys: string;
  /** 这个快捷键做什么。 */
  desc: string;
  /** 生效范围说明（可选）。 */
  scope?: string;
};

/** 全站快捷键清单。 */
export const SHORTCUTS: Shortcut[] = [
  { keys: "⌘K / Ctrl+K", desc: "命令面板（搜索 + 跳转）" },
  { keys: "?", desc: "打开快捷键列表" },
  { keys: "j / ↓", desc: "列表中下移", scope: "记忆浏览器" },
  { keys: "k / ↑", desc: "列表中上移", scope: "记忆浏览器" },
  { keys: "Home / End", desc: "跳到首行 / 末行", scope: "记忆浏览器" },
  { keys: "Enter", desc: "打开当前行详情", scope: "记忆浏览器" },
  { keys: "x / Space", desc: "选中 / 取消选中当前行", scope: "记忆浏览器" },
  { keys: "a", desc: "全选当前页", scope: "记忆浏览器" },
  { keys: "Esc", desc: "关闭弹层 / 清除选择", scope: "记忆浏览器" },
];

/** 快捷键列表面板。 */
export function ShortcutsDialog({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const { t } = useTranslation();
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-[560px] gap-0 p-0 rounded-3xl border-border shadow-lg">
        <DialogTitle className="sr-only">{t("键盘快捷键")}</DialogTitle>
        <DialogDescription className="sr-only">
          {t("当前页面可用的键盘快捷键列表。")}
        </DialogDescription>
        <div className="border-b border-border-muted px-5 py-4">
          <p className="section-label label-latin">SHORTCUTS</p>
          <h2 className="mt-1 text-lg font-semibold text-foreground-intense">{t("键盘快捷键")}</h2>
        </div>
        <dl className="max-h-[60vh] overflow-y-auto px-5 py-4">
          {SHORTCUTS.map((shortcut) => (
            <div
              key={shortcut.keys}
              className="flex items-baseline gap-3 border-b border-border-muted py-2 last:border-b-0"
            >
              <dt className="min-w-[104px] shrink-0">
                <kbd className="inline-flex min-w-[80px] justify-center rounded-md border border-border bg-background-muted px-2 py-0.5 font-mono text-xs">
                  {shortcut.keys}
                </kbd>
              </dt>
              <dd className="min-w-0 flex-1 text-sm text-foreground-muted">
                {t(shortcut.desc)}
                {shortcut.scope ? (
                  <span className="ml-1 text-xs text-foreground-soft">
                    {t("（{{scope}}）", { scope: t(shortcut.scope) })}
                  </span>
                ) : null}
              </dd>
            </div>
          ))}
        </dl>
      </DialogContent>
    </Dialog>
  );
}
