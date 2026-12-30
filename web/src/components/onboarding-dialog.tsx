/** 首次引导：产品 tour + 记忆治理知识卡。
 *
 * 首次访问（localStorage 无标记）自动弹出；点击任意按钮后关闭并记住。
 * 也可通过 sidebar 的 ? 按钮重新打开。 */

import type { CSSProperties } from "react";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  ArrowRight,
  Brain,
  Database,
  FileSearch,
  ListTodo,
  Settings,
  ShieldAlert,
  Waypoints,
  X,
} from "lucide-react";
import { BackgroundPattern } from "@appica/ui-react/background-pattern";
import { BorderBeam } from "@appica/ui-react/border-beam";
import { TextAnimate } from "@appica/ui-react/text-animate";
import { Button } from "@/components/ui/button";
import { SHORTCUTS } from "@/components/shortcuts-dialog";
import { motionTokens } from "@/lib/motion-tokens";

const STORAGE_KEY = "thinkback-onboarding-done";

const PAGES = [
  {
    icon: Brain,
    title: "总览",
    desc: "一目了然看系统健康：有效记忆、失败任务、队列水位。",
    tip: "KPI 旁的 sparkline 是过去 24h 趋势；下方热力图是 5min 粒度。",
  },
  {
    icon: Database,
    title: "记忆浏览器",
    desc: "搜索、筛选、查看每条记忆的来源反链（journal 原文）。",
    tip: "点击任意记忆行打开详情；ⓘ 图标解释每个字段含义。",
  },
  {
    icon: Waypoints,
    title: "记忆图谱",
    desc: "按用户 / 槽位 / 来源会话展开一页记忆的结构。",
    tip: "图是纯呈现：每个节点在右侧列表里都是一个可键盘操作的按钮。",
  },
  {
    icon: ListTodo,
    title: "任务监控",
    desc: "查看后台任务：运行中 / 失败 / 死信，展开行看错误。",
    tip: "失败任务的重试次数 5 次后自动进入死信队列。",
  },
  {
    icon: ShieldAlert,
    title: "治理操作",
    desc: "删除 / 更新 / 重建记忆。所有操作审计留痕。",
    tip: "用户全局删除需要复述 user_id 确认，不可逆。",
  },
  {
    icon: FileSearch,
    title: "审计日志",
    desc: "所有治理操作的完整时间轴记录，只读。",
    tip: "每条记录可展开查看操作详情 JSON。",
  },
  {
    icon: Settings,
    title: "系统配置",
    desc: "运行时配置只读视图，敏感值已脱敏。",
    tip: "搜索支持别名：搜「数据库」命中 PostgreSQL。",
  },
];

const KNOWLEDGE = [
  {
    q: "什么是「记忆」?",
    a: "AI 从对话中自动抽取的用户事实、偏好或事件。每条记忆有生命周期（有效 / 已取代 / 已删除 / 已抑制）。",
  },
  {
    q: "「来源反链」是什么？",
    a: "每条记忆都可以追溯到生成它的原始对话轮次，确保记忆有据可查。",
  },
  {
    q: "「冲突槽位」怎么理解？",
    a: "同类偏好归类位置（如 dietary=饮食偏好）。新记忆会替换槽位中的旧记忆，旧的标为「已取代」。",
  },
  {
    q: "「L2 / L3」是什么？",
    a: "L2 = 记忆的浓缩摘要（供模型快速理解上下文）；L3 = 长期向量索引（供语义检索）。",
  },
];

export function OnboardingDialog() {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const [step, setStep] = useState(0);
  const dialogRef = useRef<HTMLDivElement>(null);
  const previouslyFocused = useRef<HTMLElement | null>(null);

  useEffect(() => {
    if (!localStorage.getItem(STORAGE_KEY)) {
      setOpen(true);
    }
  }, []);

  // openOnboarding() 导出了很久但**没有任何监听者**（死代码）：侧栏也没有「?」按钮。
  // 现在接上：dispatch `open-onboarding` 就重新打开引导（并回到第 1 步）。
  useEffect(() => {
    const reopen = () => {
      setStep(0);
      setOpen(true);
    };
    window.addEventListener("open-onboarding", reopen);
    return () => window.removeEventListener("open-onboarding", reopen);
  }, []);

  const close = () => {
    setOpen(false);
    localStorage.setItem(STORAGE_KEY, "1");
    // 焦点回到打开前的位置（若是首次访问自动弹出，则回到 body）
    previouslyFocused.current?.focus?.();
  };

  // 打开时把焦点移进对话框；关闭时移除监听。
  // 旧实现是纯 div + onClick：无 role / aria-modal / Escape / 焦点管理，
  // 键盘用户 Tab 会走到背景里，Esc 也关不掉。
  //
  // 这里还补上两件旧实现缺的事（实测）：
  //   - 背景可滚动：滚轮 600 → scrollY 0→600，模态后面在动；
  //   - 背景没有 aria-hidden：读屏会读穿到模态后面。
  useEffect(() => {
    if (!open) return;
    previouslyFocused.current = document.activeElement as HTMLElement | null;
    dialogRef.current?.focus();

    const { body } = document;
    const previousOverflow = body.style.overflow;
    body.style.overflow = "hidden";
    const shell = document.getElementById("app-shell");
    shell?.setAttribute("aria-hidden", "true");

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        close();
        return;
      }
      // 焦点陷阱：Tab / Shift+Tab 在对话框内循环
      if (event.key !== "Tab") return;
      const root = dialogRef.current;
      if (!root) return;
      const focusable = [
        ...root.querySelectorAll<HTMLElement>(
          'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
        ),
      ];
      if (focusable.length === 0) return;
      const first = focusable[0]!;
      const last = focusable[focusable.length - 1]!;
      const active = document.activeElement as HTMLElement | null;
      if (event.shiftKey && (active === first || !root.contains(active))) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && active === last) {
        event.preventDefault();
        first.focus();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      body.style.overflow = previousOverflow;
      shell?.removeAttribute("aria-hidden");
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-[60] flex items-center justify-center bg-black/50 p-4"
      onClick={close}
    >
      <BorderBeam
        color="var(--brand)"
        length={10}
        thickness={1}
        speed={9}
        // 常驻绕边（DESIGN.md §6「常驻环境动效」）。引导弹层是一次性的
        // 欢迎时刻，光带在用户读正文时就该是活的。
        className="w-full max-w-2xl rounded-3xl"
      >
        <div
          ref={dialogRef}
          role="dialog"
          aria-modal="true"
          aria-labelledby="onboarding-title"
          aria-describedby="onboarding-desc"
          tabIndex={-1}
          className="relative max-h-[85vh] w-full overflow-y-auto rounded-3xl border border-border bg-background shadow-2xl focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ring)]"
          onClick={(e) => e.stopPropagation()}
        >
          <button
            type="button"
            onClick={close}
            aria-label={t("关闭引导")}
            // 旧实现只有 28×28px（p-1.5 + 16px 图标），远低于 44px 触达指引。
            // z-10：按钮是 absolute 定位在滚动容器上，而头部那块
            // BackgroundPattern（点阵底纹 + 指针高光）是 relative —— 后绘制，
            // 天然盖住按钮 → 点不到。抬一层 z-index 让按钮浮到装饰层之上。
            className="absolute right-2 top-2 z-10 flex min-h-11 min-w-11 items-center justify-center rounded-full text-foreground-muted hover:bg-background-muted transition-colors"
          >
            <X className="size-4" />
          </button>

          {/* 头部：点阵底纹 + 指针高光（appica BackgroundPattern），标题逐字升起。 */}
          <BackgroundPattern
            variant="dots"
            cellSize={16}
            spotlight={{ size: 200 }}
            style={{ "--pattern-color": "var(--border-strong)" } as CSSProperties}
            className="relative isolate overflow-hidden rounded-t-3xl px-8 pb-4 pt-8"
          >
            <p className="section-label label-latin">WELCOME TO THINKBACK</p>
            <h2 id="onboarding-title" className="mt-2 text-3xl font-semibold">
              <TextAnimate
                effect="rise"
                by="char"
                duration={motionTokens().editorial}
                stagger={0.4}
              >
                {t("记忆治理台 · 快速上手")}
              </TextAnimate>
            </h2>
            <p id="onboarding-desc" className="mt-2 text-sm text-foreground-muted leading-relaxed">
              {t("Thinkback 帮你管理 AI 从对话中自动抽取的「记忆」。以下是 6 个核心页面和你需要知道的概念。")}
            </p>
          </BackgroundPattern>

        {/* 步骤 0：页面导览 */}
        {step === 0 ? (
          <div className="px-8 pb-6">
            <div className="grid grid-cols-2 gap-3">
              {PAGES.map((page) => (
                <div
                  key={page.title}
                  className="rounded-2xl border border-border p-4 space-y-2"
                >
                  <div className="flex items-center gap-2">
                    <page.icon aria-hidden="true" className="size-4 text-foreground-emphasis" />
                    <p className="text-sm font-semibold text-foreground-intense">{t(page.title)}</p>
                  </div>
                  <p className="text-xs text-foreground-muted leading-relaxed">{t(page.desc)}</p>
                  <p className="text-xs text-foreground-soft leading-relaxed border-l-2 border-border-warm pl-2">
                    {t(page.tip)}
                  </p>
                </div>
              ))}
            </div>
          </div>
        ) : null}

        {/* 步骤 1：知识卡 */}
        {step === 1 ? (
          <div className="px-8 pb-6 space-y-3">
            {KNOWLEDGE.map((k) => (
              <div key={k.q} className="rounded-2xl border border-border p-4">
                <p className="text-sm font-semibold text-foreground-intense">{t(k.q)}</p>
                <p className="mt-1 text-xs text-foreground-muted leading-relaxed">{t(k.a)}</p>
              </div>
            ))}
          </div>
        ) : null}

        {/* 步骤 2：快捷键 */}
        {step === 2 ? (
          <div className="px-8 pb-6 space-y-3">
            <div className="rounded-2xl border border-border p-4">
              <p className="text-sm font-semibold text-foreground-intense mb-2">{t("键盘快捷键")}</p>
              <div className="space-y-1.5 text-xs text-foreground-muted">
                {/* 引用 ShortcutsDialog 的清单（唯一真源）。
                    旧实现在这里手写了一份表，其中列着「? 打开快捷键列表」——
                    但全站没有任何 ? 的 keydown 处理，实测按 ? 什么都不发生。
                    那是反复告诉用户一个不存在的功能。现在 ? 真的能打开面板，
                    而且两处清单同源，不会再漂移。 */}
                {SHORTCUTS.map((shortcut) => (
                  <div key={shortcut.keys} className="flex items-center gap-3">
                    <kbd className="inline-flex min-w-[80px] justify-center rounded-md border border-border bg-background-muted px-2 py-0.5 font-mono text-xs">
                      {shortcut.keys}
                    </kbd>
                    <span>
                      {t(shortcut.desc)}
                      {shortcut.scope ? (
                        <span className="text-foreground-soft">
                          {t("（{{scope}}）", { scope: t(shortcut.scope) })}
                        </span>
                      ) : null}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          </div>
        ) : null}

        {/* 底部操作 */}
        <div className="flex items-center justify-between border-t border-border px-8 py-4">
          <div className="flex gap-1.5">
            {[0, 1, 2].map((i) => (
              <button
                key={i}
                onClick={() => setStep(i)}
                aria-label={t("步骤 {{index}}", { index: i + 1 })}
                // 旧实现是 24×6 / 6×6px 的小点：触屏根本点不中。
                // 用 min-h-11 扩热区，视觉尺寸仍由内层 span 决定。
                className="flex min-h-11 min-w-11 items-center justify-center"
              >
                <span
                  className={`block h-1.5 rounded-full transition-colors ${
                    i === step ? "w-6 bg-foreground-intense" : "w-1.5 bg-border"
                  }`}
                />
              </button>
            ))}
          </div>
          <div className="flex items-center gap-2">
            <Button variant="ghost" size="sm" onClick={close}>
              {t("跳过")}
            </Button>
            {step < 2 ? (
              <Button size="sm" onClick={() => setStep((s) => s + 1)}>
                {t("下一步")} <ArrowRight aria-hidden="true" className="size-3.5" />
              </Button>
            ) : (
              <Button size="sm" onClick={close}>
                {t("开始使用")}
              </Button>
            )}
          </div>
        </div>
        </div>
      </BorderBeam>
    </div>
  );
}

/** 在 layout 中调用：重新打开引导 */
export function openOnboarding() {
  localStorage.removeItem(STORAGE_KEY);
  window.dispatchEvent(new CustomEvent("open-onboarding"));
}
