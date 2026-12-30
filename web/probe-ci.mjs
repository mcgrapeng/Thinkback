import { spawn } from "node:child_process";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { chromium } from "@playwright/test";

const PORT = Number(process.env.PROBE_PORT ?? 7331);
const BASE = process.env.PROBE_URL ?? `http://localhost:${PORT}`;
const ROUTES = ["/config", "/memories", "/tasks"];
const OUTDIR = process.env.PROBE_OUTDIR ?? "/tmp";
const TAG = process.env.PROBE_TAG ?? "mac";
// 跑哪些旗标组合：逗号分隔，默认全跑
const WANT = (process.env.PROBE_VARIANTS ?? "default,noLcd,noLcdNoSubpix,all").split(",");
// 是否改用系统字体（对照组，证明不自托管时跨平台必不一致）
const SYSTEM_FONT = process.env.PROBE_SYSTEM_FONT === "1";

const VARIANTS = {
	default: [],
	noLcd: ["--disable-lcd-text"],
	noLcdNoSubpix: ["--disable-lcd-text", "--disable-font-subpixel-positioning"],
	all: [
		"--disable-lcd-text",
		"--disable-font-subpixel-positioning",
		"--font-render-hinting=none",
		"--force-color-profile=srgb",
		"--disable-gpu",
		"--disable-partial-raster",
		"--disable-skia-runtime-opts",
	],
};

async function waitForServer(url, timeoutMs = 90_000) {
	const t0 = Date.now();
	while (Date.now() - t0 < timeoutMs) {
		try {
			const r = await fetch(url);
			if (r.ok) return;
		} catch {
			// 还没起来
		}
		await new Promise((r) => setTimeout(r, 500));
	}
	throw new Error(`server ${url} 未在 ${timeoutMs}ms 内就绪`);
}

const server = spawn("npx", ["vite", "--port", String(PORT), "--strictPort"], {
	env: { ...process.env, VITE_USE_MOCK: "1", FRONTEND_PORT: String(PORT) },
	stdio: "ignore",
});

const cleanup = () => {
	try {
		server.kill("SIGTERM");
	} catch {
		// ignore
	}
};
process.on("exit", cleanup);

try {
	await waitForServer(BASE);
	const results = {};
	for (const vname of WANT) {
		const browser = await chromium.launch({ args: VARIANTS[vname] ?? [] });
		const ctx = await browser.newContext({
			viewport: { width: 1440, height: 900 },
			deviceScaleFactor: 1,
			locale: "zh-CN",
			reducedMotion: "reduce",
		});
		const page = await ctx.newPage();
		await page.addInitScript(() => localStorage.setItem("thinkback-onboarding-done", "1"));
		if (SYSTEM_FONT) {
			// 对照组：强制走系统字体（把 --font-sans 里的 Noto Sans SC 排除掉）
			await page.addInitScript(() => {
				window.__forceSystemFont = true;
			});
		}
		results[vname] = {};
		for (const route of ROUTES) {
			await page.goto(BASE + route, { waitUntil: "networkidle" });
			if (SYSTEM_FONT) {
				await page.addStyleTag({
					content:
						'*:not(code):not(pre) { font-family: -apple-system, "PingFang SC", "Microsoft YaHei", "Noto Sans CJK SC", sans-serif !important; }',
				});
			}
			await page.evaluate(() => document.fonts.ready);
			await page.waitForTimeout(500);
			const info = await page.evaluate(() => ({
				width: document.documentElement.scrollWidth,
				height: document.documentElement.scrollHeight,
				notoLoaded: [...document.fonts].filter((f) => f.family.includes("Noto") && f.status === "loaded").length,
			}));
			const slug = route.replace("/", "") || "root";
			const suffix = SYSTEM_FONT ? `sys-${slug}` : slug;
			const file = `${OUTDIR}/${TAG}-${vname}-${suffix}.png`;
			await page.screenshot({ path: file, fullPage: true });
			const sha = createHash("sha256").update(readFileSync(file)).digest("hex").slice(0, 16);
			results[vname][suffix] = { ...info, sha, file };
		}
		await browser.close();
	}
	console.log(JSON.stringify({ platform: process.platform, tag: TAG, systemFont: SYSTEM_FONT, results }, null, 2));
} finally {
	cleanup();
}
