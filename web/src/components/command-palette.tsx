/** 全局 ⌘K 命令面板：页面快速跳转。
 *
 * 自管理 open state：监听 ⌘K / Ctrl+K 切换、监听 `open-command-palette` CustomEvent。
 *
 * 2026-12 清理（审计 C6）：旧实现列了**硬编码假数据**与**未实现的快捷键** ——
 *   - `RECENT_MEMORIES` 写死 `mem_001 用户偏好使用极简暗色主题` 等；点这类 item
 *     只 `setOpen(false)`，什么都不做（实测点了没反应）—— 演示残留进了生产构建。
 *   - `SHORTCUTS` 列了 10 条快捷键，其中只有 ⌘K 真实现了（grep 确认 web/src 里
 *     没有任何 g / r / ? 的 keydown 处理）。
 *   - 底部那行「↑↓ 选择 · ↵ 跳转」也是假承诺（ArrowDown / Enter 实测无效）。
 *
 * 现在：只列真实可用的页面跳转；↑↓↵ 导航**真的实现**了（listbox + 活动项）。
 * 承诺了却没实现的东西，一条都不留。
 */

import { useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate } from "@tanstack/react-router";
import { motion } from "motion/react";
import { Command, Database, ListTodo, Search, Settings, ShieldAlert, ScrollText, Cable, Waypoints } from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";
import { useReturnFocus } from "@/lib/use-return-focus";
import { motionTokens } from "@/lib/motion-tokens";

type PageItem = { to: string; label: string; icon: typeof Database };

const PAGES: PageItem[] = [
  { to: "/", label: "总览 Overview", icon: Command },
  { to: "/memories", label: "记忆浏览器 Memory Browser", icon: Database },
  { to: "/graph", label: "记忆图谱 Memory Graph", icon: Waypoints },
  { to: "/tasks", label: "任务监控 Tasks", icon: ListTodo },
  { to: "/govern", label: "治理操作 Govern", icon: ShieldAlert },
  { to: "/audit", label: "审计日志 Audit", icon: ScrollText },
  { to: "/config", label: "系统配置 Config", icon: Settings },
  // 旧实现漏了 /integration：实测在面板里搜「接入」得到「没有匹配的页面」，
  // 而这一页在键盘流里就没有入口。
  { to: "/integration", label: "接入协议 Integration", icon: Cable },
];

/** 面板内真正可用的键盘操作（用于底部提示，不是承诺清单）。 */
const KEY_HINTS = "↑↓ 选择 · ↵ 跳转 · esc 关闭";

export function CommandPalette() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);
  const listRef = useRef<HTMLUListElement>(null);
  const needle = query.trim().toLowerCase();
  // 关闭后把焦点还给触发它的元素：面板是受控 state 打开的（不是 DialogTrigger），
  // Radix 的 triggerRef 为空，旧实现关闭后焦点掉到 body（实测）。
  const returnFocus = useReturnFocus();

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        returnFocus.remember();
        setOpen((v) => !v);
      }
    };
    const onCustom = () => {
      returnFocus.remember();
      setOpen((v) => !v);
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("open-command-palette", onCustom);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("open-command-palette", onCustom);
    };
  }, [returnFocus]);

  // 关闭时把焦点还给触发元素。放在这里而不是 onOpenChange 里：onOpenChange
  // 在「打开」时也会被调（open=true），那时不该 restore。
  const wasOpenRef = useRef(false);
  useEffect(() => {
    if (open) {
      wasOpenRef.current = true;
      return;
    }
    if (!wasOpenRef.current) return;
    wasOpenRef.current = false;
    returnFocus.restore();
  }, [open, returnFocus]);

  useEffect(() => {
    if (!open) {
      setQuery("");
      setActiveIndex(0);
    }
  }, [open]);

  // 搜索同时匹配中文原文与译文：英文界面下用户不会去敲汉字，中文界面下也不会
  // 去敲英文 —— 两边都得能搜到。
  const results = useMemo(
    () =>
      PAGES.filter(
        (p) =>
          !needle ||
          p.label.toLowerCase().includes(needle) ||
          t(p.label).toLowerCase().includes(needle),
      ),
    [needle, t],
  );

  // 筛选结果变少时把活动项夹回合法范围（否则 Enter 会指向不存在的项）
  useEffect(() => {
    setActiveIndex((i) => (results.length === 0 ? 0 : Math.min(i, results.length - 1)));
  }, [results.length]);

  const go = (item: PageItem | undefined) => {
    if (!item) return;
    setOpen(false);
    // 面板只跳页面（pathname 一定变），所以显式开过渡。
    void navigate({ to: item.to, viewTransition: true });
  };

  /** 面板内的 ↑↓↵ 导航。旧实现只有一句提示文案，没有实现。 */
  const onInputKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (results.length === 0) return;
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setActiveIndex((i) => (i + 1) % results.length);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActiveIndex((i) => (i - 1 + results.length) % results.length);
    } else if (e.key === "Enter") {
      e.preventDefault();
      go(results[activeIndex]);
    }
  };

  return (
    // Dialog 而不是 AlertDialog：命令面板是可取消的导航器，不是「必须回应的阻塞确认」。
    // 旧实现用 AlertDialog → role="alertdialog"、点背景关不掉（实测 backdrop click 后
    // 仍开着），且没有 aria-describedby。
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogContent
        // 旧实现用 `top-[20%] translate-y-0` 抵掉 AlertDialogContent 的居中位移；
        // 现在弹层的 keyframes（.dialog-pop）自带 -translate-x/y-1/2 居中，
        // 不能再叠一层，否则位置会跳。改成上移一点即可。
        className="max-w-[560px] gap-0 p-0 rounded-3xl border-border shadow-lg"
        aria-describedby="command-palette-hint"
      >
        <DialogTitle className="sr-only">{t("命令面板")}</DialogTitle>
        <DialogDescription id="command-palette-hint" className="sr-only">
          {t("输入页面名筛选，方向键选择，回车跳转，Esc 关闭。")}
        </DialogDescription>
        <div className="flex items-center gap-3 border-b border-border-muted px-5 py-4">
          <Search aria-hidden="true" className="size-5 text-foreground-muted" />
          <input
            autoFocus
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={onInputKeyDown}
            placeholder={t("跳转到页面...")}
            className="flex-1 bg-transparent text-base outline-none placeholder:text-foreground-soft"
            aria-label={t("命令面板搜索")}
            role="combobox"
            aria-expanded="true"
            aria-controls="command-palette-list"
            aria-activedescendant={
              results[activeIndex] ? `command-palette-item-${activeIndex}` : undefined
            }
          />
          <kbd className="hidden md:inline-flex items-center gap-1 rounded-md border border-border bg-background px-2 py-0.5 text-xs text-foreground-muted">
            esc
          </kbd>
        </div>
        <ul
          id="command-palette-list"
          ref={listRef}
          role="listbox"
          aria-label={t("可跳转的页面")}
          className="max-h-80 overflow-y-auto p-2"
        >
          {results.length === 0 ? (
            <li className="px-4 py-8 text-center text-sm text-foreground-muted">{t("没有匹配的页面")}</li>
          ) : (
            results.map((item, i) => (
              <li key={item.to} role="none">
                <button
                  type="button"
                  id={`command-palette-item-${i}`}
                  role="option"
                  aria-selected={i === activeIndex}
                  // 选中态必须看得见：旧实现只设 aria-selected，CSS 里对 aria-selected
                  // 零命中 —— 实测按 ArrowDown 后三项底色全是 rgba(0,0,0,0)，键盘用户
                  // 看不到自己在哪一项（读屏能收到，视觉收不到）。
                  //
                  // 不再加 hover:bg-*：onMouseEnter 已同步 activeIndex，悬停与选中
                  // 是同一个状态。两个来源会同时点亮两项（鼠标停一项、键盘移到另一项）。
                  className="relative flex w-full items-center gap-3 rounded-xl px-4 py-3 text-left text-sm aria-selected:bg-background-muted aria-selected:text-foreground-intense focus-visible:outline-none"
                  onMouseEnter={() => setActiveIndex(i)}
                  onClick={() => go(item)}
                >
                  {i === activeIndex ? (
                    // 选中指示条：↑↓ 移动时在选项之间滑动（共享 layoutId）。
                    // 过渡走 CSS 令牌，不用弹簧（DESIGN.md §6「不用弹簧物理」）。
                    <motion.span
                      layoutId="command-palette-active"
                      aria-hidden="true"
                      className="absolute left-1 top-[calc(50%-0.625rem)] h-5 w-[3px] rounded-full bg-primary"
                      transition={{ duration: motionTokens().base, ease: motionTokens().easeOut }}
                    />
                  ) : null}
                  <item.icon aria-hidden="true" className="size-4 text-foreground-muted" />
                  <span className="flex-1 truncate text-sm text-foreground-emphasis">
                    {t(item.label)}
                  </span>
                </button>
              </li>
            ))
          )}
        </ul>
        <div className="border-t border-border-muted px-5 py-2.5 flex items-center justify-between text-xs text-foreground-muted">
          <span>QUICK NAVIGATION</span>
          <span>{t(KEY_HINTS)}</span>
        </div>
      </DialogContent>
    </Dialog>
  );
}
