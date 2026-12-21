/**
 * 前端变异审计配置。
 *
 * 口径和 Python 侧一致（见 pyproject.toml 的 [tool.mutmut]）：**纯函数 +
 * 有判定分支**。这类模块的变异体才代表真实缺陷；组件、样式、胶水代码的
 * 变异体是「文案变了」「颜色变了」的噪音，稀释门禁信噪比。
 *
 * 为什么需要这一层：vitest 的断言大多是 `expect(SOURCE).toMatch(...)` ——
 * 断言源码里有没有某个字符串。这类测试把 bug 固化：把 `if (x === 0)`
 * 改成 `if (x === 1)`，源码文本断言照样绿。
 *
 * 规模：前端全量变异会产生上千个噪音变异体。这里只覆盖 src/lib/ 下的
 * 纯逻辑模块（取/查/算/判定），跟 Python 侧 service.py 不进变异范围是
 * 同一个取舍。
 */
export default {
  testRunner: "vitest",
  // 专用 vitest 配置：排除两个读仓库根目录的契约测试（沙箱里没有那些文件）。
  // 见 vitest.mutation.config.ts 的注释。
  vitest: {
    configFile: "vitest.mutation.config.ts",
  },
  // 只变异**纯函数模块**。口径和 Python 侧一致（pyproject.toml 的
  // [tool.mutmut]）：纯函数 + 有判定分支。这类模块的变异体才代表真实缺陷；
  // React hook、组件、胶水代码的变异体是「文案变了」「颜色变了」的噪音。
  //
  // 排除掉的是 React hook（use-*）、DOM 副作用模块（clipboard、
  // document-title、use-modal-scroll-lock…）和体量最大的
  // use-list-keyboard-nav.ts（364 行，变异体上千，跑一轮要几十分钟）。
  //
  // 剩下的都是「给输入、拿输出」的纯逻辑：算、取、判、格式化。
  mutate: [
    "src/lib/click-intent.ts",
    "src/lib/delta-tone.ts",
    "src/lib/highlight.ts",
    "src/lib/navigation.ts",
    "src/lib/operation-key.ts",
    "src/lib/pop-scroll-restore.ts",
    "src/lib/scroll-anchor.ts",
    "src/lib/scroll-key.ts",
    "src/lib/search-params.ts",
    "src/lib/selection.ts",
    "src/lib/utils.ts",
  ],
  // mutate 是显式清单，所以不需要再排除测试文件（Stryker 也没有
  // ignoreMutations 这个键 —— 那是 mutmut 的）。
  reporters: ["clear-text", "html", "json"],
  // 变异审计很慢：每个变异体都要重跑一次相关测试。
  timeoutMS: 10000,
  timeoutFactor: 3,
  // 覆盖率太低说明测得不够，变异结果不可信 —— 直接报错而不是给一堆
  // 「没人杀」的变异体。
  coverageAnalysis: "perTest",
  thresholds: {
    high: 80,
    low: 60,
    break: null,
  },
};
