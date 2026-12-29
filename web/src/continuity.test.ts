/** 批次 C 连续性与面板清理（C1 / C2 / C5 / C6）回归。
 *
 * C1 滚动恢复：`createRouter` 没开 `scrollRestoration`（默认 false，router.d.ts:315）。
 *   实测：/memories 滚到 1200 → 离开 → 后退回 /memories，scrollY 是 0。
 *
 * C2 路由焦点：`useEffect(..., [])` 只在 rootRoute 首次挂载跑一次，客户端导航
 *   不重新挂载 rootRoute → 焦点从不移动。实测导航后 activeElement 停在刚点的 <a>。
 *
 * C5 侧栏 sticky：nav 是 position: static，滚到 scrollY=588 后 nav.top = -588。
 *
 * C6 面板清理：列了硬编码假记忆（mem_001/mem_002，点击无反应）与 10 条快捷键
 *   （只有 ⌘K 真实现），底部还承诺「↑↓ 选择 · ↵ 跳转」却没实现。
 */
import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

function src(rel: string): string {
  return readFileSync(path.resolve(process.cwd(), rel), "utf8");
}

/** 去掉注释后的源码：注释里会提到旧实现的名字（RECENT_MEMORIES / SHORTCUTS），
 *  那是给读者解释「为什么删」，不是代码里还有。 */
function code(rel: string): string {
  return src(rel)
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/^\s*\/\/.*$/gm, "");
}

const MAIN = code("src/main.tsx");
const LAYOUT = code("src/components/layout.tsx");
const PALETTE = code("src/components/command-palette.tsx");
const ONBOARDING = code("src/components/onboarding-dialog.tsx");

describe("C1 滚动位置恢复（部分生效，见注释）", () => {
  // 实测结论（Playwright）：
  //   ✅ 快照写入正确：pagehide 后 sessionStorage 里有 {"/memories":{window:{scrollY:1200}}}
  //   ❌ 恢复未生效：go_back() 时 window.scrollTo 零调用，onRendered 的恢复分支没跑
  //      （POP 路径下 _scroll.hash = false，且 router 的恢复逻辑不覆盖 POP）。
  //   这不是配置能修的 —— 是 @tanstack/react-router 1.170.39 的行为边界。
  //   下面的断言只锁「已验证成立的部分」，不假装恢复可用。

  it("createRouter 开了 scrollRestoration（缓存快照依赖它）", () => {
    const router = MAIN.match(/createRouter\(\{[\s\S]*?\n\}\);/)?.[0] ?? "";
    expect(router).not.toBe("");
    expect(router).toContain("scrollRestoration: true");
  });

  it("View Transition 默认关闭，只在换页面时开（B3）", () => {
    // 旧实现 defaultViewTransition: true + 各页用 navigate({replace:true}) 同步筛选
    // → 实测在筛选框打一个字就触发整页 root 快照 cross-fade（1 次 startViewTransition、
    // 18 帧 VT 动画），侧栏 / 顶栏 / 主区一起淡入淡出。
    expect(MAIN).toContain("defaultViewTransition: false");
    // 过渡由 AppLink 按 pathname 判定
    const APP_LINK = code("src/components/app-link.tsx");
    expect(APP_LINK).toContain("isPathChange");
    expect(APP_LINK).toContain("viewTransition={viewTransition}");
  });

  it("同页改 search 的 navigate 不开过渡", () => {
    for (const [name, source] of [
      ["memories", code("src/pages/memories.tsx")],
      ["tasks", code("src/pages/tasks.tsx")],
      ["govern", code("src/pages/govern.tsx")],
      ["audit", code("src/pages/audit.tsx")],
      ["config", code("src/pages/config.tsx")],
    ] as const) {
      // 这些 navigate 都是同页 search 同步，不应带 viewTransition: true
      expect(source, `${name} 不应显式开 viewTransition`).not.toContain("viewTransition: true");
    }
  });

  it("reduced-motion 下 View Transition 动画被关掉（* 盖不到 ::view-transition-*）", () => {
    const css = src("src/index.css");
    const block = css.match(/@media \(prefers-reduced-motion: reduce\)[\s\S]*?\n  \}/)?.[0] ?? "";
    expect(block, "找不到 reduced-motion 块").not.toBe("");
    expect(block).toMatch(/::view-transition-old\(\*\)/);
    expect(block).toMatch(/::view-transition-new\(\*\)/);
    expect(block).toMatch(/animation:\s*none\s*!important/);
  });

  it("滚动 key 用 pathname + page（纯函数，见 lib/scroll-key.ts）", () => {
    // 默认 href 含 search 与 replace 同步的筛选页对不上；只用 pathname 会让
    // /memories?page=1 与 ?page=2 共用缓存槽（跨页串槽）。两个坑都实测过。
    expect(MAIN).toMatch(/getScrollRestorationKey:\s*\(location\)\s*=>\s*scrollKeyFor/);
    expect(MAIN).toContain('from "@/lib/scroll-key"');
  });

  it("同页 search 同步都传 resetScroll: false（否则打字时 router 滚到顶）", () => {
    for (const [name, source] of [
      ["memories", code("src/pages/memories.tsx")],
      ["tasks", code("src/pages/tasks.tsx")],
      ["govern", code("src/pages/govern.tsx")],
    ] as const) {
      expect(source, `${name} 缺 resetScroll: false`).toContain("resetScroll: false");
    }
  });

  it("已知限制有文档记录（不假装已修好）", () => {
    // 防止后人以为后退恢复已经可用。查原始源码（注释被 code() 剥掉了）。
    const raw = src("src/main.tsx");
    expect(raw).toMatch(/POP|后退/);
    expect(raw).toMatch(/未生效|不生效|行为边界/);
  });
});

describe("C2 路由切换后焦点移入主区", () => {
  it("焦点 effect 依赖 pathname（不是空 deps）", () => {
    // 断言写在「移动焦点」那一行上：effect 现在有一个 isFirstRender 早退分支，
    // 整块匹配会把早退分支也含进来，所以只钉关键那一句。
    const block = MAIN.match(/document\.getElementById\("main"\)\?\.focus\([^)]*\);/)?.[0] ?? "";
    expect(block, "找不到 main focus 调用").not.toBe("");
    expect(MAIN).not.toMatch(/\}, \[\]\);/);
    expect(MAIN).toMatch(/\}, \[pathname\]\);/);
  });

  it("首次挂载不抢焦点（否则一进页面主区就带焦点环，且 skip link 要 Shift+Tab 15 次）", () => {
    // 实测：程序化 focus 也命中 :focus-visible，一进页面 <main> 就带 2px 环，
    // 且第一次 Tab 直接从第一个输入框开始 —— skip link 被抢先。
    expect(MAIN).toMatch(/isFirstRender/);
    expect(MAIN).toMatch(/if \(isFirstRender\.current\)[\s\S]{0,80}return;/);
  });

  it("移焦点时用 preventScroll（否则导航后页面被滚到奇怪的位置）", () => {
    expect(MAIN).toMatch(/focus\(\{\s*preventScroll:\s*true\s*\}\)/);
  });

  it("main 自身不画焦点环（tabIndex={-1} 的编程式焦点目标不需要可见环）", () => {
    const css = src("src/index.css");
    expect(css).toMatch(/#main:focus[\s\S]{0,80}outline:\s*none/);
  });

  it("用 useRouterState 取 pathname（只在路径变化时移焦点）", () => {
    expect(MAIN).toContain("useRouterState");
    expect(MAIN).toMatch(/useRouterState\(\{\s*select:\s*\(s\)\s*=>\s*s\.location\.pathname/);
  });

  it("只订阅 pathname，不订阅 search（筛选/分页是同页操作，不该抢焦点）", () => {
    expect(MAIN).not.toMatch(/select:\s*\(s\)\s*=>\s*s\.location\.search/);
  });
});

/** 桌面侧栏 <nav> 开标签：aria-label 走 i18n（t("主导航")）后仍要能定位到同一个
 *  节点，两种写法（字面量 / 译文调用）都认。 */
const DESKTOP_NAV = /<nav[\s\S]*?aria-label=(?:"主导航"|\{t\("主导航"\)\})[\s\S]*?>/;
const DESKTOP_NAV_FULL = /<nav[\s\S]*?aria-label=(?:"主导航"|\{t\("主导航"\)\})[\s\S]*?<\/nav>/;

describe("C5 桌面侧栏 sticky", () => {
  it("nav 有 md:sticky + md:top-0", () => {
    const nav = LAYOUT.match(DESKTOP_NAV)?.[0] ?? "";
    expect(nav).not.toBe("");
    expect(nav).toContain("md:sticky");
    expect(nav).toContain("md:top-0");
  });

  it("nav 有 md:h-[100dvh] + 自滚动（内容超长时可滚，且不撑破页面）", () => {
    const nav = LAYOUT.match(DESKTOP_NAV)?.[0] ?? "";
    expect(nav).toContain("md:h-[100dvh]");
    expect(nav).toContain("md:overflow-y-auto");
  });

  it("视口高度用 dvh 而非 h-screen（iOS Safari 地址栏伸缩）", () => {
    // h-screen = 100vh：iOS Safari 地址栏伸缩时 vh 不变，sticky 侧栏高度与实际可见
    // 高度不符，底部主题按钮被推出屏幕。回归护栏：不得出现 h-screen / min-h-screen。
    expect(LAYOUT).not.toMatch(/(?:^|[\s":])min-h-screen(?:[\s"]|$)/);
    expect(LAYOUT).not.toMatch(/(?:^|[\s":])h-screen(?:[\s"]|$)/);
    expect(LAYOUT).toMatch(/min-h-\[100dvh\]/);
  });

  it("sticky 只在 md 以上（移动端侧栏在 Sheet 里，不受影响）", () => {
    const nav = LAYOUT.match(DESKTOP_NAV)?.[0] ?? "";
    // 桌面 nav 本身带 hidden md:flex，sticky 也必须带 md: 前缀
    expect(nav).toMatch(/md:sticky/);
    // 不得出现裸 sticky（会作用到移动端）
    expect(nav).not.toMatch(/(?:^|[\s"])sticky(?:[\s"]|$)/);
  });

  it("主题按钮仍在 mt-auto 容器里（保持贴底）", () => {
    expect(LAYOUT).toMatch(/mt-auto[\s\S]{0,200}ThemeButton/);
  });
});

describe("C6 命令面板不含假数据与假承诺", () => {
  it("不再有硬编码假记忆", () => {
    expect(PALETTE).not.toContain("RECENT_MEMORIES");
    expect(PALETTE).not.toContain("mem_001");
    expect(PALETTE).not.toContain("mem_002");
    expect(PALETTE).not.toContain("用户偏好使用极简暗色主题");
    expect(PALETTE).not.toContain("用户对海鲜过敏");
  });

  it("不再列未实现的快捷键", () => {
    for (const keys of ['"g o"', '"g m"', '"g t"', '"g g"', '"g a"', '"g c"', 'keys: "r"', 'keys: "?"']) {
      expect(PALETTE, `仍列着未实现的快捷键 ${keys}`).not.toContain(keys);
    }
    expect(PALETTE).not.toContain("SHORTCUTS");
  });

  it("没有 kind: memory / shortcut 的死分支", () => {
    expect(PALETTE).not.toContain('kind: "memory"');
    expect(PALETTE).not.toContain('kind: "shortcut"');
  });

  it("承诺的 ↑↓↵ 导航真的实现了", () => {
    expect(PALETTE).toContain("ArrowDown");
    expect(PALETTE).toContain("ArrowUp");
    expect(PALETTE).toContain("Enter");
    // 不只是文案：必须有 preventDefault + 状态推进
    expect(PALETTE).toMatch(/ArrowDown[\s\S]{0,200}setActiveIndex/);
    expect(PALETTE).toMatch(/Enter[\s\S]{0,200}go\(/);
  });

  it("listbox 语义完整（role / aria-selected / activedescendant）", () => {
    expect(PALETTE).toContain('role="listbox"');
    expect(PALETTE).toContain('role="option"');
    expect(PALETTE).toContain("aria-selected=");
    expect(PALETTE).toContain("aria-activedescendant");
  });

  it("活动项夹在合法范围内（筛选后不会 Enter 到不存在的项）", () => {
    expect(PALETTE).toMatch(/Math\.min\(i, results\.length - 1\)/);
  });
});

describe("C6 onboarding 重新打开不再是死代码", () => {
  it("监听了 open-onboarding 事件", () => {
    expect(ONBOARDING).toContain('addEventListener("open-onboarding"');
    expect(ONBOARDING).toContain('removeEventListener("open-onboarding"');
  });

  it("侧栏有触发按钮", () => {
    // 引导 / 主题 / 侧栏收放三个控件现在都在侧栏尾部（SidebarControl），
    // 展开态文字就是可访问名，不再用 aria-label；收起态由 tooltip 提供名字。
    expect(LAYOUT).toContain("openOnboarding");
    expect(LAYOUT).toMatch(/label=(?:"产品引导"|\{t\("产品引导"\)\})/);
  });

  it("侧栏收放开关在侧栏自己身上，不在主区顶栏", () => {
    // 旧实现：开关跟引导 / 主题并排挂在主区右上角一条独立工具栏里 ——
    // 那一行只为图标而存在，开关也离开了被它控制的东西。
    const nav = LAYOUT.match(DESKTOP_NAV_FULL)?.[0] ?? "";
    expect(nav).not.toBe("");
    expect(nav).toContain("toggleSidebar");
    // aria-expanded 在抽出的小组件里（三个控件共用同一套属性映射）。
    expect(LAYOUT).toMatch(/aria-expanded=\{expanded\}/);
    expect(LAYOUT).toMatch(/expanded=\{!collapsed\}/);
    // 不得再有主区工具栏（hidden ... md:flex 的 justify-end 行）。
    expect(LAYOUT).not.toMatch(/justify-end gap-1[^"]*md:flex/);
  });

  it("重新打开时回到第 1 步", () => {
    expect(ONBOARDING).toMatch(/setStep\(0\)/);
  });

  it("D6 的对话框语义没被破坏", () => {
    expect(ONBOARDING).toContain('role="dialog"');
    expect(ONBOARDING).toContain('aria-modal="true"');
    expect(ONBOARDING).toContain("Escape");
  });
});

describe("C7 按钮焦点环用 ring-inset 而不是外扩 outline", () => {
  it("按钮不再用 outline 画焦点环", () => {
    // 旧实现：focus-visible:outline-2 + outline-offset-2 —— 环向外扩 4px。
    // 侧栏尾部三个控件之间只有 gap-1（4px），环的上下边正好铺满间隙，
    // 三个按钮被割成「被框住的孤岛 + 上下两截」，中间那个像套了个浮层框。
    // 另外 outline 的圆角不跟随 border-radius，rounded-xl 的按钮配 outline
    // 会看到角上轻微外凸。ring-inset 两条都避开。
    const button = src("src/components/ui/button.tsx");
    expect(button).toContain("focus-visible:ring-inset");
    expect(button).not.toMatch(/focus-visible:outline-\d/);
  });

  it("焦点环用 currentColor，不用 --ring", () => {
    // 旧实现用 --ring，而亮色 --ring 与 --primary 同值（都是 #101828）⇒ 主按钮
    // 上的焦点环对比度 **1.00:1**，完全不可见（WCAG 2.4.7）。暗色 --ring
    // #7da2ea 对 destructive #ff8a80 只有 1.12:1，「确认执行」按钮同样看不见。
    //
    // 改用 currentColor（= 变体自己的前景色）后，焦点环压在**自己的**底色上。
    // 具体的对比度数值由 typography-contrast.test.ts 的「按钮焦点环对比度」
    // 那组断言钉住 —— 这里只钉「不回到 --ring」。
    const button = src("src/components/ui/button.tsx");
    expect(button).toContain("focus-visible:ring-current");
    expect(button).not.toContain("focus-visible:ring-[var(--ring)]");
  });

  it("全局 outline 同时被关掉（否则两套焦点环同时画）", () => {
    // index.css 的全局 :focus-visible 给了 outline:2px/offset:2px。
    // 按钮改用 ring 后必须显式关掉 outline，否则内 ring + 外 outline 变成双层描边。
    const button = src("src/components/ui/button.tsx");
    expect(button).toContain("focus-visible:outline-none");
  });
});
