/**
 * README 截图批处理（2026-12-12）。
 *
 * 重产原因：截图是 12-11 01:36 生成的，早于品牌色收敛（logo 青→蓝→紫 → 单色
 * #3B6FD4）、最小字号提档（10/11px → 12px）、多列网格字号容量修正、integration
 * 卡片清单化。README 里引用的 10 张图全部过期。
 *
 * 用法：先起 mock dev server，再跑本脚本。
 *   cd web && VITE_USE_MOCK=1 FRONTEND_PORT=7001 npx vite
 *   node take-readme-screenshots.mjs
 *
 * 前置：npm i -D puppeteer-core（该依赖不在 web/package.json 里 —— 截图是文档产物，
 * 不是构建依赖，不值得为它把依赖树带进前端包）。
 *
 * 尺寸对齐旧资产：桌面 1440x900 @2x（2880x1800），移动 414x896 @2x（828x1792）。
 * 文件名与 README 引用一一对应，改名要同步 README.md / README.zh-CN.md。
 */
import puppeteer from "puppeteer-core";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const BASE = process.env.SCREENSHOT_BASE ?? "http://localhost:7001";
const WEB_DIR = path.dirname(fileURLToPath(import.meta.url));
const OUT = path.resolve(WEB_DIR, "..", "assets", "screenshots");

const DESKTOP = { width: 1440, height: 900 };
const MOBILE = { width: 414, height: 896 };
const DSF = 2;

/** onboarding 弹窗会盖住整页：预置 localStorage 标记抑制它。 */
const ONBOARDING_KEY = "thinkback-onboarding-done";

/** 侧栏收放（layout.tsx 的 SIDEBAR_KEY）。应用默认收起，但 README 首屏要露出
 *  品牌行（标记 + 字标）—— 收起态那一行整个不渲染，等于 README 里看不到 logo。
 *  显式写死，输出就不受应用默认值影响。 */
const SIDEBAR_KEY = "thinkback-sidebar-collapsed";

const wait = (ms) => new Promise((r) => setTimeout(r, ms));

/**
 * 每张图的准备动作。`theme` 走 localStorage（layout.tsx 的 useDarkMode 读
 * thinkback-admin-theme），`act` 在数据加载后执行（开抽屉 / 展开行 / 切 tab）。
 */
const SHOTS = [
  { name: "01-overview.png", path: "/", theme: "dark" },
  { name: "01-overview-light.png", path: "/", theme: "light" },
  {
    name: "02-memories-list.png",
    path: "/memories",
    theme: "dark",
  },
  {
    name: "02-memories-detail.png",
    path: "/memories",
    theme: "dark",
    // 行主 button 已无 aria-label（F9 改用 aria-describedby），用结构定位：
    // li 里第一个 button 是 checkbox，第二个是行主体。
    // 打开后切到「来源反链」tab —— README 的 alt 描述的是那个 tab（来源对话 +
    // 高亮），默认的「概要」tab 只有字段表。
    act: async (page) => {
      const clicked = await page.evaluate(() => {
        const li = document.querySelector("ul li");
        const btns = li?.querySelectorAll("button");
        if (!btns || btns.length < 2) return false;
        btns[1].click();
        return true;
      });
      if (!clicked) throw new Error("找不到记忆行主 button");
      await wait(900);
      // Radix Tabs 监听 pointer 事件，el.click() 无效（实测切不过去）——
      // 必须用 puppeteer 的真实鼠标点击。
      const tab = await page.evaluateHandle(() =>
        [...document.querySelectorAll('[role="tab"]')].find(
          (t) => t.textContent?.trim() === "来源反链",
        ),
      );
      const el = tab.asElement();
      if (!el) throw new Error("找不到「来源反链」tab");
      await el.click();
    },
  },
  {
    name: "03-tasks-expanded.png",
    path: "/tasks",
    theme: "dark",
    // 展开第 4 条（failed），与旧图一致：展开后能看到 LAST ERROR。
    act: async (page) => {
      const clicked = await page.evaluate(() => {
        const btns = [...document.querySelectorAll('button[aria-label^="展开 "]')];
        const target = btns[3] ?? btns[0];
        if (!target) return false;
        target.click();
        return true;
      });
      if (!clicked) throw new Error("找不到任务展开按钮");
    },
  },
  // 表单初值来自 URL 深链（validateSearch 解析 user_id / memory_id）。
  // 不带参数就是空表单（旧脚本只传 tab，拍出来是空输入框）。
  {
    name: "04-govern-delete.png",
    path: "/govern?tab=delete&user_id=u_8421&memory_id=mem_001",
    theme: "dark",
  },
  {
    name: "04-govern-update.png",
    path: "/govern?tab=update&user_id=u_8421&memory_id=mem_001",
    theme: "dark",
    // content 不走 URL（初始空），手动填入并聚焦，对齐旧图的焦点环。
    act: async (page) => {
      const el = await page.$("#upd-content");
      if (!el) throw new Error("找不到 #upd-content");
      await el.click();
      await page.keyboard.type("用户偏好使用深色主题的代码编辑器。");
    },
  },
  { name: "05-audit.png", path: "/audit", theme: "dark" },
  { name: "06-config.png", path: "/config", theme: "dark" },
  { name: "08-mobile.png", path: "/", theme: "dark", viewport: MOBILE },
];

const browser = await puppeteer.launch({
  executablePath: CHROME,
  headless: "new",
  args: [
    "--no-sandbox",
    "--disable-gpu",
    "--disable-dev-shm-usage",
    "--hide-scrollbars",
    "--font-render-hinting=none",
  ],
});

const results = [];
for (const shot of SHOTS) {
  const page = await browser.newPage();
  const vp = shot.viewport ?? DESKTOP;
  await page.setViewport({ width: vp.width, height: vp.height, deviceScaleFactor: DSF });

  try {
    // 先访问同源页面写入 localStorage，再 reload 生效（about:blank 无法写）。
    await page.goto(BASE, { waitUntil: "domcontentloaded", timeout: 20000 });
    await page.evaluate(
      (key, theme, sidebarKey, expanded) => {
        localStorage.setItem(key, "1");
        localStorage.setItem("thinkback-admin-theme", theme);
        // 移动端顶栏没有侧栏，只有桌面截图需要展开。
        if (expanded) localStorage.setItem(sidebarKey, "0");
      },
      ONBOARDING_KEY,
      shot.theme,
      SIDEBAR_KEY,
      vp === DESKTOP,
    );

    await page.goto(`${BASE}${shot.path}`, { waitUntil: "domcontentloaded", timeout: 20000 });
    // 等 query 落地 + 入场动画（editorial 640ms + 最大 delay 650ms）
    await wait(2500);

    if (shot.act) {
      await shot.act(page);
      // 抽屉 / 展开面板入场 280ms
      await wait(900);
    }

    // 抑制入场动画的残留位移：截图前等一帧让样式稳定
    await page.evaluate(() => new Promise((r) => requestAnimationFrame(() => r())));

    const file = `${OUT}/${shot.name}`;
    await page.screenshot({ path: file, type: "png" });
    const size = fs.statSync(file).size;
    results.push({ name: shot.name, ok: true, size });
    console.log(`  ✓ ${shot.name} (${(size / 1024).toFixed(1)} KB)`);
  } catch (err) {
    results.push({ name: shot.name, ok: false, error: String(err) });
    console.log(`  ✗ ${shot.name}: ${err}`);
  } finally {
    await page.close();
  }
}

await browser.close();

const failed = results.filter((r) => !r.ok);
console.log(`\n=== ${results.length - failed.length}/${results.length} 张成功 ===`);
if (failed.length > 0) {
  failed.forEach((r) => console.log(`  ✗ ${r.name}: ${r.error}`));
  process.exit(1);
}
