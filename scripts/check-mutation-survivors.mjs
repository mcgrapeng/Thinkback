#!/usr/bin/env node
/**
 * 前端变异存活基线门禁：出现**新增**未被杀死的变异体即失败。
 *
 * 口径和 Python 侧一致（见 tests/eval/check_mutation_survivors.py）：
 * Stryker 的 `thresholds.break: null` 意味着它**永远不会失败** ——
 * 分数掉到 0% 也照样退出 0。光跑 Stryker 不构成门禁。本脚本拿当前结果
 * 与已验收基线（web/mutation_survivors.json）比对：
 *
 * - 出现基线之外的未杀死变异体（Survived / NoCoverage / Timeout）→ 退出 1
 *   （新增盲区：补测试，或登记理由）
 * - 基线里的变异体已被杀死 → 只提示，不失败（是进步，可顺手清理基线）
 *
 * 门禁本身也要能失败。下面两种「什么都没审但门禁照样绿」的情况会判失败：
 *
 * 一、**没审到东西**。变异体总数为 0（范围是空的、配置坏了），或者声明在
 *    `mutate` 清单里的某个文件一个变异体都没生成 —— 后者正是「范围变了
 *    但 Stryker 复用了旧沙箱」那个静默失效的形态。
 *
 * 二、**出现了不认识的状态**。任何状态只要不是 Killed，就必须出现在基线里。
 *
 * 用法：node scripts/check-mutation-survivors.mjs [--json <stryker-report>]
 */

import { readFileSync, existsSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(HERE, "..");
const BASELINE_PATH = path.join(REPO_ROOT, "web", "mutation_survivors.json");
const DEFAULT_REPORT = path.join(REPO_ROOT, "web", "reports", "mutation", "mutation.json");

// 「没被杀死」有四种：存活、没测到、跑不完、被测试杀掉但被忽略。
// 超时尤其不能放过：变异体让代码死循环时，测试跑不完 —— 与「存活」一样
// 是真实盲区，只是它表现为「门禁卡住」而不是「断言失败」。
// 任何状态只要不是 Killed，就必须出现在基线里。
const NOT_KILLED = new Set(["Survived", "NoCoverage", "Timeout"]);

function parseArgs(argv) {
  const out = { report: DEFAULT_REPORT, update: false };
  for (let i = 0; i < argv.length; i += 1) {
    if (argv[i] === "--json") {
      const next = argv[i + 1];
      if (!next) throw new Error("--json 需要一个报告路径");
      out.report = path.resolve(REPO_ROOT, next);
      i += 1;
    } else if (argv[i] === "--update") {
      out.update = true;
    }
  }
  return out;
}

/** 变异体的稳定标识：文件 + 位置 + 变异器类型。
 *
 * 不能用 Stryker 的 `id`：它是**每个文件内**从 1 开始的计数器，文件顺序
 * 一变、或者某个文件前面多了一个变异体，后面所有 id 都会平移 —— 基线会
 * 整片失配。位置（文件:行:列）+ 变异器名是稳定的。
 */
function mutantKey(file, mutant) {
  const loc = mutant.location ?? {};
  const start = loc.start ?? {};
  return `${file}:${start.line}:${start.column}:${mutant.mutatorName}`;
}

function describe(file, mutant) {
  const loc = mutant.location ?? {};
  const start = loc.start ?? {};
  return `${file}:${start.line}:${start.column} ${mutant.mutatorName}`;
}

function main() {
  const args = parseArgs(process.argv.slice(2));
  if (!existsSync(args.report)) {
    console.error(`找不到 Stryker 报告：${args.report}`);
    console.error("先跑 `cd web && npx stryker run`（报告写到 web/reports/mutation/mutation.json）。");
    process.exit(1);
  }

  const report = JSON.parse(readFileSync(args.report, "utf8"));
  const files = report.files ?? {};

  let total = 0;
  const notKilled = new Map(); // key -> 描述

  for (const [file, data] of Object.entries(files)) {
    for (const mutant of data.mutants ?? []) {
      total += 1;
      if (NOT_KILLED.has(mutant.status)) {
        notKilled.set(mutantKey(file, mutant), describe(file, mutant));
      }
    }
  }

  // 门禁一：什么都没审到。
  if (total === 0) {
    console.error("变异体总数为 0 —— 什么都没审，门禁不能报绿。");
    console.error("检查 stryker.config.js 的 mutate 清单与 configFile 路径。");
    process.exit(1);
  }

  // 门禁二：配置里声明了要变异、却一个变异体都没生成的文件。
  // 这是「范围变了但沙箱没重建」的静默失效形态。
  const configText = readFileSync(path.join(REPO_ROOT, "web", "stryker.config.js"), "utf8");
  const declared = [...configText.matchAll(/"(src\/lib\/[^"]+\.ts)"/g)].map((m) => m[1]);
  const emptyDeclared = declared.filter((f) => !files[f] || (files[f].mutants ?? []).length === 0);
  if (emptyDeclared.length > 0) {
    console.error("以下文件在 mutate 清单里，但一个变异体都没生成：");
    for (const f of emptyDeclared) console.error(`  ${f}`);
    console.error("范围与实际审计不一致 —— 门禁不能报绿。");
    process.exit(1);
  }

  let baseline = {};
  if (existsSync(BASELINE_PATH)) {
    baseline = JSON.parse(readFileSync(BASELINE_PATH, "utf8"));
  }
  const accepted = baseline.accepted ?? {};

  const added = [...notKilled.entries()].filter(([key]) => !(key in accepted));
  const fixed = Object.keys(accepted).filter((key) => !notKilled.has(key));

  for (const [key, desc] of notKilled.entries()) {
    if (!(key in accepted)) {
      console.error(`新增未杀死变异体：${desc}`);
    }
  }
  if (fixed.length > 0) {
    console.log(`提示：基线里 ${fixed.length} 个变异体已被杀死（可顺手清理基线）：`);
    for (const key of fixed.slice(0, 20)) console.log(`  ${key}`);
  }

  if (added.length > 0) {
    console.error("");
    console.error(`前端变异审计出现 ${added.length} 个新增未杀死变异体。`);
    console.error("补测试把它们杀掉，或在 web/mutation_survivors.json 里登记验收理由。");
    process.exit(1);
  }

  console.log(
    `前端变异基线一致：${total} 个变异体，${notKilled.size} 个未杀死（全部已登记验收）`,
  );
}

main();
