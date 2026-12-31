/** 视觉确定性的**静态**审计（U1 的静态那半）。
 *
 * 渲染层那一半（`tests/behaviour/visual-determinism.spec.ts`）证明「同一份
 * 代码两次渲染逐字节相同」。这一半证明的是**为什么会这样**：
 *
 * - 哪些页面**用着会动的 GPU 画布**（shader / canvas 动画）—— 它们必须
 *   进确定性门禁的抽样集合，否则「新增 GPU 动效」这件事没有闸门。
 * - 哪些组件**按墙钟时间渲染**（`Date.now()` 驱动的文本）—— 它们是
 *   像素抖动的头号来源，必须被登记。
 *
 * 为什么不把这两件事都交给渲染层那一半：那一半只能告诉你「抖了」，不
 * 能告诉你「谁在抖」。这一半把答案写死在源码里，**在动效写出来之前**
 * 就能看见它会带来抖动。
 *
 * **静态审计能抓住什么**：新增一个用 `<canvas>` 或 shader 的页面，却忘了
 * 把它加进抽样集合 ⇒ 这条断言变红。
 *
 * **静态审计抓不住什么**：真正的像素级抖动（字体栅格化、GPU 调度）。那要
 * 靠渲染层那一半。
 */
import { readFileSync, readdirSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

const ROOT = process.cwd();
const SRC = path.join(ROOT, "src");
const PAGES = path.join(SRC, "pages");

/**
 * **按墙钟时间渲染**的组件登记册。
 *
 * 这些组件的像素**随秒变化** —— 倒计时每秒少一秒，「上次同步」每秒多
 * 一秒。它们是视觉回归漂移的头号来源：基线比对有
 * `maxDiffPixelRatio` 阈值，抖动在阈值内是**绿的**，所以这类漂移会
 * 潜伏很久，直到某天新加一个 GPU 动效把它顶出阈值。
 *
 * 登记册的作用不是「禁止用 `Date.now()`」，而是「**知道它在哪**」——
 * 将来某一页抖动排查时，第一眼就该想到它们，而不是从头二分。
 *
 * 新增条目时要写清楚**为什么它不影响确定性**：确定性门禁把时钟暂停了，
 * 所以这些组件在门禁里渲染的是同一个「现在」。
 */
const CLOCK_USER_REGISTRY: Record<string, string> = {
	"src/components/memory-detail.tsx": "过期判定用 Date.now()，但只在挂载时算一次，不随秒变化",
	"src/components/overview-hero.tsx": "把 dataUpdatedAt 传给 RefreshCountdown（见下）",
	"src/components/refresh-countdown.tsx": "倒计时本体 —— 每秒变一次，是漂动的直接来源",
	"src/components/stale-indicator.tsx": "「上次同步 N 前」—— 每秒变一次，是漂动的直接来源",
	"src/pages/govern.tsx": "operation_id 生成用 Date.now()+随机后缀 —— 只在点按钮时跑，不在渲染路径",
	"src/pages/overview.tsx": "把 dataUpdatedAt 传给 RefreshCountdown（见下）",
};

/**
 * **用 canvas / WebGL** 的文件。
 *
 * canvas 走自己的渲染路径：CSS 的 `animation-duration: 0` **冻不住它**
 * （它有自己的 rAF）。所以任何用 canvas 的页面都必须进确定性门禁的抽样
 * 集合，否则「新增 GPU 动效」这件事没有闸门。
 *
 * 确定性门禁之所以能驯服它们，靠的是两件事：
 * 1. `reducedMotion: "reduce"` ⇒ shader 的 speed=0 ⇒ 只画第 0 帧；
 * 2. 静止的时钟 ⇒ 第 0 帧本身也是确定的。
 */
const CANVAS_USER_REGISTRY: Record<string, string> = {
	"src/components/aurora-backdrop.tsx": "总览 hero 的极光底（WebGL MeshGradient）",
	"src/components/memory-graph-canvas.tsx": "记忆图谱的 Canvas 2D 力导向布局",
};

/** 确定性门禁的抽样页面（与渲染层 spec 里的同一份清单）。 */
const DETERMINISM_SPEC = path.join(
	ROOT,
	"tests/behaviour/visual-determinism.spec.ts",
);

/** 递归列出目录下的源文件（.ts / .tsx，跳过测试）。 */
function sourceFiles(dir: string): string[] {
	const out: string[] = [];
	for (const entry of readdirSync(dir, { withFileTypes: true })) {
		const full = path.join(dir, entry.name);
		if (entry.isDirectory()) {
			out.push(...sourceFiles(full));
		} else if (/\.tsx?$/.test(entry.name) && !/\.test\.tsx?$/.test(entry.name)) {
			out.push(full);
		}
	}
	return out;
}

/** 剥掉注释 —— 注释里会复述旧写法（那不是代码里还有）。 */
function code(file: string): string {
	return readFileSync(file, "utf8")
		.replace(/\/\*[\s\S]*?\*\//g, "")
		.replace(/^\s*\/\/.*$/gm, "");
}

const ALL_SOURCE = sourceFiles(SRC);

/**
 * 按墙钟时间渲染的组件（`.tsx` 且含 `Date.now()`）。
 *
 * 只扫 `src/` —— 测试目录里的辅助库不算：它们不参与页面渲染。
 */
const CLOCK_USERS = ALL_SOURCE.filter((file) => {
	const text = code(file);
	return /\.tsx$/.test(file) && /Date\.now\(\)/.test(text);
});

/** 用了 WebGL / canvas 的文件。 */
const CANVAS_USERS = ALL_SOURCE.filter((file) => {
	const text = code(file);
	return (
		/<canvas\b/.test(text) ||
		/getContext\(["'](?:webgl2?|2d)["']/.test(text) ||
		/@paper-design\/shaders/.test(text)
	);
});

/**
 * 从**路由表**（``components/layout.tsx`` 的 ``NAV_ITEMS``）读出页面名到
 * 路由的映射。
 *
 * 为什么不按文件名推路由：``overview.tsx`` 对应的是 ``/``（首页），不是
 * ``/overview``。按文件名推会得到一个不存在的路由，于是这条断言会一直
 * 「通过」（它在查一个没人写的字符串）。
 *
 * 路由表的 ``to`` 与页面文件名对不上时（``/`` ↔ ``overview``），
 * 从**侧栏 label** 反查更稳 —— 但 label 是中文、也可能改。
 * 所以这里用「路由去掉开头的斜杠 = 页面名」这个约定，首页特判。
 */
function routeFor(pageName: string): string | undefined {
	if (pageName === "overview") return "/";
	const layout = readFileSync(path.join(SRC, "components/layout.tsx"), "utf8");
	const routes = [...layout.matchAll(/to:\s*"(\/[^"]*)"/g)].map((m) => m[1] as string);
	return routes.find((route) => route === `/${pageName}`);
}

describe("视觉确定性的静态审计", () => {
	it("确定性门禁的 spec 存在且抽样了全部页面", () => {
		const spec = readFileSync(DETERMINISM_SPEC, "utf8");
		const pageFiles = readdirSync(PAGES).filter(
			(name) => name.endsWith(".tsx") && !name.includes(".test."),
		);
		for (const name of pageFiles) {
			// 路由不是文件名：``overview.tsx`` 对应的是 ``/``（首页），
			// 不是 ``/overview``。路由表在 ``components/layout.tsx`` 的
			// NAV_ITEMS 里 —— 这里从那里读，避免两处各写一份。
			const route = routeFor(name.replace(/\.tsx$/, ""));
			expect(route, `页面 ${name} 没有对应的路由`).toBeTruthy();
			expect(
				spec.includes(`"${route}"`),
				`页面 ${name}（路由 ${route}）没进确定性门禁的抽样集合` +
					`（tests/behaviour/visual-determinism.spec.ts 的 SAMPLED_PAGES）`,
			).toBe(true);
		}
	});

	it("用了 canvas / shader 的页面都在确定性门禁的抽样集合里", () => {
		const spec = readFileSync(DETERMINISM_SPEC, "utf8");
		for (const file of CANVAS_USERS) {
			const relative = path.relative(ROOT, file);
			// 只有**页面**需要进抽样集合；组件被页面引用，页面进了就够了。
			if (!relative.startsWith("src/pages/")) continue;
			const route = `/${path.basename(file).replace(/\.tsx$/, "")}`;
			expect(
				spec.includes(`"${route}"`),
				`${relative} 用了 canvas/shader，却没进确定性门禁的抽样集合 —— ` +
					`新增 GPU 动效的页面必须进，否则「渲染两次是否一致」没人管。`,
			).toBe(true);
		}
	});

	it("确定性门禁同时压 animation-delay —— 只压 duration 不够", () => {
		const spec = readFileSync(DETERMINISM_SPEC, "utf8");
		expect(
			spec.includes("animation-delay: 0s"),
			"确定性门禁的 FREEZE_CSS 必须同时压 animation-delay：" +
				"入场级联用 fill-mode: both，延迟期间元素套 0% 关键帧（opacity: 0），" +
				"只压 duration 的话截图落在延迟前还是延迟后是两幅画。",
		).toBe(true);
	});

	it("确定性门禁在导航之前就装钟并暂停", () => {
		const spec = readFileSync(DETERMINISM_SPEC, "utf8");
		// 只看**代码**（剥掉注释）—— 文件头的说明里也会出现 `page.goto`
		// 这几个字，按原文找位置会拿到注释里的位置。
		const codeOnly = spec
			.replace(/\/\*[\s\S]*?\*\//g, "")
			.replace(/^\s*\/\/.*$/gm, "");
		const install = codeOnly.indexOf("clock.install");
		const pause = codeOnly.indexOf("clock.pauseAt");
		const goto = codeOnly.indexOf("page.goto");
		expect(install).toBeGreaterThan(-1);
		expect(pause).toBeGreaterThan(-1);
		expect(goto).toBeGreaterThan(-1);
		expect(
			install < goto && pause < goto,
			"装钟与暂停必须在 page.goto 之前 —— pauseAt 不能回拨，导航后再暂停时" +
				"页面首屏已经在走动的时钟下渲染了，首拍必然与后续不同。",
		).toBe(true);
	});

	it("按墙钟时间渲染的组件都在登记册里", () => {
		// 登记册是「知道它在哪」，不是「禁止用 Date.now()」。
		for (const file of CLOCK_USERS) {
			const relative = path.relative(ROOT, file);
			expect(
				CLOCK_USER_REGISTRY[relative],
				`${relative} 用 Date.now() 渲染（像素可能随秒变化），却没登记到 ` +
					`src/visual-determinism.test.ts 的 CLOCK_USER_REGISTRY 里。` +
					`新增条目时请写清楚它为什么不影响确定性。`,
			).toBeTruthy();
		}
	});

	it("登记册里没有已经不存在或不再用时钟的文件", () => {
		for (const relative of Object.keys(CLOCK_USER_REGISTRY)) {
			expect(
				CLOCK_USERS.includes(path.join(ROOT, relative)),
				`CLOCK_USER_REGISTRY 里的 ${relative} 已经不用 Date.now() 了 —— ` +
					`删掉这条登记，别让它变成永远绿的空条目。`,
			).toBe(true);
		}
	});

	it("用 canvas / shader 的文件都在登记册里", () => {
		for (const file of CANVAS_USERS) {
			const relative = path.relative(ROOT, file);
			expect(
				CANVAS_USER_REGISTRY[relative],
				`${relative} 用了 canvas / WebGL，却没登记到 ` +
					`src/visual-determinism.test.ts 的 CANVAS_USER_REGISTRY 里。`,
			).toBeTruthy();
		}
	});

	it("登记册里没有已经不存在或不再用 canvas 的文件", () => {
		for (const relative of Object.keys(CANVAS_USER_REGISTRY)) {
			expect(
				CANVAS_USERS.includes(path.join(ROOT, relative)),
				`CANVAS_USER_REGISTRY 里的 ${relative} 已经不用 canvas 了 —— 删掉这条登记。`,
			).toBe(true);
		}
	});
});
