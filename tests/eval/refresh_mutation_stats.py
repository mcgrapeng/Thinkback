"""变异审计前置：清掉过期的「函数↔测试」映射，重跑「无测试」与「存活」判定。

mutmut 把「哪个测试覆盖哪个函数」的映射缓存在 ``mutants/mutmut-stats.json``。
缓存的有效性由配置指纹与被监视文件决定，**不含测试文件内容** —— 改了测试，
映射还是旧的，于是新增的覆盖看不见，变异体会被误判成「无测试」。

同理，已经记成「无测试」的判定本身就是「映射没覆盖到」的产物，不可信：
每次审计都要把它们重跑一遍，重跑后仍是「无测试」才是真盲区。

**存活判定有同样的毛病，而且更隐蔽**：mutmut 不会重跑已经跑过的变异体
（源码没变就直接沿用上次结论）。于是「昨天写的测试今天才杀掉某个存活变异体」
这件事永远看不见 —— 变异预算花在哪、补的测试有没有真的补上，门禁都答不出来。
所以存活的那批也要每次重跑：新测试杀掉的存活体会从 ``mutmut results`` 里消失，
基线里对应条目随之作废（``check_mutation_survivors.py`` 只提示、不判失败）。

**变异范围变了要整棵重生成**：``only_mutate`` 新增一个文件后，mutmut 不一定
会为它生成变异体。``mutants/`` 里已经有一份该文件的**普通副本**（它此前在
范围外，被当作「忽略文件」拷进去的），而 mutmut 判断「这份文件已有变异体」
的依据是**副本的 mtime 比源文件新** —— 满足就直接复用那个空的变异体集合，
一个变异体都不生成。于是：新文件进范围 → 变异体数为 0 → 门禁照样绿，
**实际什么都没审计**。这个洞静默的：mutmut 不报错，``mutmut results``
也不显示异常，只是审计范围比声明的。

所以这里对「决定存在哪些变异体」的配置字段取指纹：指纹变了就**精确清掉**
会遮蔽变异生成的残留物（见 ``clear_stale_scope_artifacts``），让新范围真的
被变异。

**测试树变了要整棵重审**：mutmut 对**已经有结论**的变异体不重跑（源码没变
就直接沿用上次结论），而它的配置指纹只哈希「测试选择列表」，不哈希文件
内容。于是删掉一条用例后，如果那条用例本来是某个变异体的唯一杀手，
那个变异体会从「被杀」悄悄变成「没人杀」，门禁照样绿 —— 结论是旧测试
套件算出来的。

现在这一层做的是**增量**（见 ``tests/eval/mutation_incremental.py``）：

- 改**被选中的**测试 ⇒ 只作废它覆盖的那些函数的变异体结论（分钟级）。
- 改**辅助层**（conftest / 被选中测试 import 的本地 helper）⇒ 影响面无法
  静态判定 ⇒ 整棵重审（25 分钟级）。
- 改**没被选中的**测试（mutmut 根本不跑的那些）⇒ 对变异结论无影响 ⇒ 不重审。

整棵测试树的内容指纹仍然留着，但它的角色从「主判据」降级成**兜底**：
查不出受影响的被选中测试时（增量判据漏了某种依赖），宁可多跑一次整棵，
也不放过旧结论。门禁那边也有一道同样的兜底（``check_mutation_survivors.py``
先查整棵指纹），两道都 fail-closed。

用法（``make mutation-audit`` 的第一步）::

    uv run --group dev python tests/eval/refresh_mutation_stats.py
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

# 这个脚本既可能被当脚本跑（sys.path[0] 是脚本所在目录，仓库根不在里面），
# 也可能被 pytest 导入 —— 所以先把仓库根放进路径，再 import 同伴模块。
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests.eval import mutation_incremental as incremental  # noqa: E402

MUTANTS_DIR = REPO_ROOT / "mutants"
STATS_PATH = MUTANTS_DIR / "mutmut-stats.json"
SCOPE_FINGERPRINT_PATH = MUTANTS_DIR / "mutmut-scope.sha256"
SUITE_FINGERPRINT_PATH = MUTANTS_DIR / "mutmut-suite.sha256"
# 只有这几个字段决定「存在哪些变异体」；它们变了才需要整棵重生成。
SCOPE_FIELDS = ("source_paths", "paths_to_mutate", "only_mutate", "do_not_mutate")
# mutmut 用退出码 33 表示「没有测试覆盖到」（见 mutmut/__main__.py）。
NO_TESTS_EXIT_CODE = 33
# 退出码 0 = 变异体没被杀死（测试在变异后仍然通过）。
SURVIVED_EXIT_CODE = 0
# 负退出码 = 测试进程撞上 mutmut 的墙钟预算被杀（timeout）。超时和存活
# 一样是「上一次跑出来的结论」，不是终审：杀手测试落地后若不重跑，旧的
# timeout 判定会永远遮蔽它 —— 实测 drain 预算类的 6 条变异体在守护线程
# 式杀手用例（挂死会让用例失败而不是挂起）落地后仍显示 timeout，基线
# 只能按 timeout 登记。所以超时那批每次也要重跑：真挂死的会再次撞墙钟，
# 结论不变；已被新用例钉死的会翻成 killed。


def selected_test_files(pyproject: Path | None = None) -> list[str]:
    """mutmut 实际会跑的测试文件（``pytest_add_cli_args_test_selection``）。

    只有这些文件参与变异判定 —— 没被选中的测试改了，与变异结论无关。
    """

    path = pyproject or (REPO_ROOT / "pyproject.toml")
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    config = data.get("tool", {}).get("mutmut", {})
    return [str(name) for name in (config.get("pytest_add_cli_args_test_selection") or [])]


def compute_suite_fingerprint(tests_root: Path | None = None) -> str:
    """**参与变异判定的**测试文件的内容指纹。

    范围 = mutmut 实际会跑的测试文件（``pytest_add_cli_args_test_selection``）
    + 它们的**传递**辅助层（``conftest.py``、被它们 import 的本地 helper）。

    为什么不是整个测试树：mutmut 只跑选中的那些文件（它把选择列表当作
    pytest 的位置参数传进去，见 mutmut ``runners/harness.py``）。``tests/``
    下 266 个 ``.py`` 里只有 65 个参与判定 —— 其余 201 个（``tests/script/``
    的评测脚本、没被选中的测试）改了，对任何变异体的生死都毫无影响，却要
    赔上一次 25 分钟的全量重审。

    **但这个范围必须完整**，否则会留一个静默的洞：一条用例的杀伤力不只
    取决于它自己，还取决于它 import 的辅助模块和 ``conftest.py`` 里的
    fixture。所以辅助层要**传递地**算进去（``helper_a`` import
    ``helper_b`` 时，``helper_b`` 同样在范围内）。

    mutmut 自己的配置指纹（``Config.config_fingerprint``）只哈希「测试选择
    列表」，不哈希文件内容：列表变了它能发现，**内容变了它发现不了**。
    而它对已经有结论的变异体**不重跑**（源码没变就直接沿用上次结论）。

    两者叠加的后果：删掉一条用例 —— 正是「同一模块只留一份测试文件」这种
    去重会做的事 —— 如果那条用例本来是某个变异体的唯一杀手，
    那个变异体会从「被杀」悄悄变成「没人杀」，而门禁照样绿：
    结论是旧测试套件算出来的，不是现在这套算出来的。

    ``src/`` 那边不用管 —— 源码变了 mutmut 自己会按 mtime 重跑。

    **哈希的是相对路径**：指纹要回答的是「参与判定的测试变了吗」，
    不是「它在哪个目录」。用绝对路径的话，同一份测试树在仓库里和在
    ``/tmp`` 的隔离副本里算出两个指纹 —— 而审计**本来就该**在隔离副本里跑
    （共享 worktree 里的 ``mutants/`` 树会被别的 agent 的审计写坏），
    于是「把审计结果搬回仓库」这一步必然对不上指纹 → 门禁逼你再全量重审一次
    —— 一次纯粹因为路径不同而白跑的重审。
    """

    root = tests_root or (REPO_ROOT / "tests")
    digest = hashlib.sha256()
    for rel in sorted(_verdict_relevant_test_files(root)):
        path = root.parent / rel if tests_root else REPO_ROOT / rel
        if not path.is_file():
            continue
        digest.update(rel.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
    return digest.hexdigest()


def _verdict_relevant_test_files(tests_root: Path) -> list[str]:
    """参与变异判定的测试文件（相对仓库根的路径）。

    = 被 mutmut 选中的测试 + 它们的传递辅助层。
    """
    repo_root = tests_root.parent
    selected = selected_test_files()
    files = set(selected)
    for rel in incremental.global_helper_paths(selected, repo_root):
        files.add(rel)
    return sorted(files)


def suite_changed(fingerprint: str) -> bool:
    """测试树的内容指纹与上次记录的不一致（没有记录也算变了）。"""

    if not SUITE_FINGERPRINT_PATH.is_file():
        return True
    return SUITE_FINGERPRINT_PATH.read_text(encoding="utf-8").strip() != fingerprint


def compute_scope_fingerprint(pyproject: Path | None = None) -> str:
    """「决定存在哪些变异体」的配置的指纹。

    只取 ``SCOPE_FIELDS``：测试选择列表变了不影响变异体集合，
    只需要重收映射（映射缓存本来就会被丢弃）。
    """

    path = pyproject or (REPO_ROOT / "pyproject.toml")
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    config = data.get("tool", {}).get("mutmut", {})
    scope = {field: config.get(field) for field in SCOPE_FIELDS}
    return hashlib.sha256(
        json.dumps(scope, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def scope_changed(fingerprint: str) -> bool:
    """指纹与上次记录的不一致（没有记录也算变了）。"""

    if not SCOPE_FINGERPRINT_PATH.is_file():
        return True
    return SCOPE_FINGERPRINT_PATH.read_text(encoding="utf-8").strip() != fingerprint


def scope_patterns(pyproject: Path | None = None) -> list[str]:
    """当前声明的变异范围（``only_mutate``）。

    空列表 = 整个 ``source_paths`` 都在范围内（mutmut 的口径）。
    """

    path = pyproject or (REPO_ROOT / "pyproject.toml")
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    config = data.get("tool", {}).get("mutmut", {})
    return [str(pattern) for pattern in (config.get("only_mutate") or [])]


def scope_ignore_patterns(pyproject: Path | None = None) -> list[str]:
    """当前声明的排除范围（``do_not_mutate``）。

    mutmut 的 ``should_mutate`` 是「在 only_mutate 里」**且**「不在
    do_not_mutate 里」。只认前者的话，一个同时被两个列表命中的文件会被
    清理脚本当成在范围内留着，而 mutmut 根本不变异它 —— 两边口径不一致，
    清理脚本就会做出与 mutmut 相反的判断。
    """

    path = pyproject or (REPO_ROOT / "pyproject.toml")
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    config = data.get("tool", {}).get("mutmut", {})
    return [str(pattern) for pattern in (config.get("do_not_mutate") or [])]


def in_scope(
    source_path: str, patterns: list[str], ignore_patterns: list[str] | None = None
) -> bool:
    """与 mutmut ``Config.should_mutate`` 同口径的判定。

    mutmut 的口径（``mutmut/configuration.py``）：

    - ``_should_include_for_mutation``：``only_mutate`` 为空则全都算；
      否则路径命中某个 glob 才算（非 ``.py`` 文件在这一步算「包含」）。
    - ``_should_ignore_for_mutation``：路径命中 ``do_not_mutate`` 的某个
      glob 则忽略（非 ``.py`` 文件在这一步算「忽略」）。
    - ``should_mutate`` = 包含 **且** 不忽略。

    合起来：非 ``.py`` 文件永远不算；``.py`` 文件要在 ``only_mutate`` 里
    （或该列表为空）且不在 ``do_not_mutate`` 里。

    口径不一致会让清理脚本删错文件 —— 把 mutmut 还要变异的文件当残留删掉，
    或者把 mutmut 不变异的文件留在审计范围里。
    """

    ignore_patterns = ignore_patterns or []
    if not source_path.endswith(".py"):
        return False
    if patterns and not any(fnmatch.fnmatch(source_path, pattern) for pattern in patterns):
        return False
    return not any(fnmatch.fnmatch(source_path, pattern) for pattern in ignore_patterns)


def clear_stale_scope_artifacts(
    patterns: list[str], ignore_patterns: list[str] | None = None
) -> list[str]:
    """删掉会**遮蔽**变异生成的残留，让新范围真正被变异。

    两种残留都会让门禁静默失效：

    1. **进范围但没有 ``.meta`` 的文件**：``mutants/`` 里留着它此前在范围外
       时拷进去的普通副本，而 mutmut 判断「这份文件已有变异体」的依据是
       **副本 mtime 比源文件新** —— 满足就直接复用那个**空集合**，
       新增文件一个变异体都不生成，门禁照样绿。
    2. **出范围但还留着 ``.meta`` 的文件**：变异体仍在 ``mutmut results``
       里被计数，审计范围比声明的大（旧结论被当成现状）。

    只删这三个文件（源副本 + ``.meta`` + ``.spans``），不动其余内容 ——
    ``mutants/`` 是可再生的构建产物，精确清理比整棵删掉安全。
    """

    removed: list[str] = []
    # 进范围但没有 .meta → 删掉遮蔽生成的那份普通副本
    for source_path in _iter_source_files():
        if not in_scope(source_path, patterns, ignore_patterns):
            continue
        meta_path = MUTANTS_DIR / f"{source_path}.meta"
        if meta_path.exists():
            continue
        stale_copy = MUTANTS_DIR / source_path
        if not stale_copy.exists():
            continue
        stale_copy.unlink()
        removed.append(source_path)
    # 出范围但还有 .meta → 删掉过期的变异体记录
    for meta_path in sorted(MUTANTS_DIR.rglob("*.meta")):
        source_path = str(meta_path.relative_to(MUTANTS_DIR))[: -len(".meta")]
        if in_scope(source_path, patterns, ignore_patterns):
            continue
        meta_path.unlink()
        spans_path = meta_path.with_suffix(".spans")
        if spans_path.exists():
            spans_path.unlink()
        removed.append(source_path)
    return sorted(set(removed))


def _iter_source_files() -> list[str]:
    """``source_paths`` 下的源文件（相对仓库根，如 ``src/a/b.py``）。"""

    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    config = data.get("tool", {}).get("mutmut", {})
    roots = [str(root) for root in (config.get("source_paths") or [])]
    found: list[str] = []
    for root in roots:
        base = REPO_ROOT / root
        if not base.is_dir():
            continue
        found.extend(
            str(path.relative_to(REPO_ROOT)) for path in base.rglob("*.py") if path.is_file()
        )
    return sorted(found)


def collect_mutants_by_outcome() -> tuple[list[str], list[str], list[str]]:
    """扫描 mutants 下的 meta，返回（无测试的、存活的、超时的）变异体名。"""

    no_tests: list[str] = []
    survived: list[str] = []
    timed_out: list[str] = []
    for meta_path in sorted(MUTANTS_DIR.rglob("*.meta")):
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        exit_codes = meta.get("exit_code_by_key")
        if not isinstance(exit_codes, dict):
            continue
        for name, code in exit_codes.items():
            if code == NO_TESTS_EXIT_CODE:
                no_tests.append(name)
            elif code == SURVIVED_EXIT_CODE:
                survived.append(name)
            elif isinstance(code, int) and code < 0:
                timed_out.append(name)
    return sorted(no_tests), sorted(survived), sorted(timed_out)


def main() -> int:
    scope_fingerprint = compute_scope_fingerprint()
    suite_fingerprint = compute_suite_fingerprint()

    selected = selected_test_files()
    old_file_hashes = incremental.load_test_file_hashes()
    new_file_hashes = incremental.compute_test_file_hashes(selected)
    helper_paths = set(incremental.global_helper_paths(selected))
    change = incremental.diff_test_tree(old_file_hashes, new_file_hashes, helper_paths)
    # 覆盖图要在「范围变了清空它」**之前**取：清空后就是空的，事后没法回答
    # 「哪些变异体受这次测试改动影响」。
    coverage = incremental.load_coverage_map()

    if change.requires_full_reaudit:
        # 辅助层变了（conftest / 被选中测试 import 的本地 helper）：
        # 影响面无法从覆盖图静态判定 ⇒ 整棵重审。
        # mutants/ 是可再生的构建产物，删掉比逐个作废可靠。
        shutil.rmtree(MUTANTS_DIR, ignore_errors=True)
        MUTANTS_DIR.mkdir(parents=True, exist_ok=True)
        SCOPE_FINGERPRINT_PATH.write_text(scope_fingerprint + "\n", encoding="utf-8")
        SUITE_FINGERPRINT_PATH.write_text(suite_fingerprint + "\n", encoding="utf-8")
        incremental.save_test_file_hashes(new_file_hashes)
        print("辅助层变了（conftest / 本地 helper）→ 清空 mutants/，本次 mutmut run 全量重审")
        return 0

    if scope_changed(scope_fingerprint):
        # 范围变了：mutants/ 里可能有「范围外的旧副本」，其 mtime 比源文件新，
        # mutmut 会当成「这份文件已有变异体」直接复用那个**空集合** ——
        # 新增文件一个变异体都不生成，门禁照样绿。精确清掉这些遮蔽物，
        # 让新范围真正被变异（mutmut/ 是可再生的构建产物）。
        removed = clear_stale_scope_artifacts(scope_patterns(), scope_ignore_patterns())
        if removed:
            print(f"mutation scope changed → cleared {len(removed)} stale artifact(s):")
            for item in removed:
                print(f"  - {item}")
        else:
            print("mutation scope changed → no stale artifacts to clear")
        MUTANTS_DIR.mkdir(parents=True, exist_ok=True)
        SCOPE_FINGERPRINT_PATH.write_text(scope_fingerprint + "\n", encoding="utf-8")
        # 范围变了还要**重算 mutmut 的覆盖图**（哪个用例覆盖哪个函数）。
        # mutmut 3.8 的覆盖图只随**用例**增量更新（``collect_or_load_stats``
        # 见到新用例才补跑），**不随范围更新** —— 范围变大而用例没变时，
        # 新进范围的文件在覆盖图里一个函数都没有，于是它们的变异体全部被判成
        # 「no tests」（第十轮实测：三个模块 1513 条全是「no tests」，而那些模块
        # 的实际覆盖率是 94% / 98%）。门禁是 fail-closed 的：这些「无测试」都要
        # 逐条登记，否则门禁直接红 —— 于是审计范围一扩大就凭空多出上千条
        # 假盲区。
        #
        # 怎么让它重算：mutmut 只在「收集到新用例」时补跑统计，而「哪些用例已经
        # 收集过」记在 ``duration_by_test`` 里。清空它（连同覆盖图），mutmut 就把
        # 全部用例当成新用例，重跑一遍统计，覆盖图随之重建。
        # **不动 ``config_fingerprint``** —— 那是 mutmut 判断「用例选择变了没」的
        # 依据；用例没变，已有结论就仍然有效，不该作废（用例也变了的话走上面那条
        # wipe 路径，这里轮不到）。
        #
        # **先取覆盖图再清**：清空后覆盖图是空的，事后没法回答「哪些变异体受
        # 这次范围变化影响」。范围变了意味着「哪些模块被变异」变了 ——
        # 移出范围的模块的变异体不再需要结论（mutmut 会自己重新生成变异体
        # 集合），进范围的模块本来就没有旧结论。所以**已有结论对范围变化是
        # 不敏感的**：范围变化只影响「变异体集合」，不影响「某个变异体能不能
        # 被杀死」。⇒ 不需要作废任何结论，让 mutmut 按新范围重新生成即可。
        if STATS_PATH.exists():
            stats = json.loads(STATS_PATH.read_text(encoding="utf-8"))
            stats["duration_by_test"] = {}
            stats["tests_by_mangled_function_name"] = {}
            STATS_PATH.write_text(json.dumps(stats), encoding="utf-8")
            print("mutation scope changed → cleared mutmut's coverage map so it rebuilds it")
        incremental.save_test_file_hashes(new_file_hashes)
        print("mutation scope changed → 范围变了（变异体集合变了），沿用已有结论")

    if change.touched_selected_tests:
        # 被选中的测试变了 ⇒ 它覆盖的那些函数的变异体结论作废。
        # 覆盖图只到**函数**级，所以这是保守作废：多作废只是多跑，不会漏门。
        functions = incremental.functions_covered_by(coverage, set(change.touched_selected_tests))
        all_names = incremental.all_mutant_names()
        invalidated = incremental.mutants_of_functions(all_names, functions)
        count = incremental.invalidate_mutant_verdicts(invalidated)
        print(
            f"被选中的测试变了（{len(change.touched_selected_tests)} 个文件）"
            f" → 作废 {count} 个变异体结论，只重审受影响的变异体"
        )
        incremental.save_test_file_hashes(new_file_hashes)
        SUITE_FINGERPRINT_PATH.write_text(suite_fingerprint + "\n", encoding="utf-8")
    elif suite_changed(suite_fingerprint):
        # 整棵测试树的指纹变了，但**被选中的测试都没变** ⇒ 变的必然是 mutmut
        # 根本不跑的文件（tests/script/ 下的脚本、没被选中的测试）。那些文件
        # 对变异体的生死无影响 —— 但这是**推断**而不是证明，所以留一道兜底：
        # 查不出受影响的被选中测试，说明增量判据漏了某种依赖（新的间接
        # import、新的 fixture 层……）。这时宁可多跑：整棵重审。
        shutil.rmtree(MUTANTS_DIR, ignore_errors=True)
        MUTANTS_DIR.mkdir(parents=True, exist_ok=True)
        SCOPE_FINGERPRINT_PATH.write_text(scope_fingerprint + "\n", encoding="utf-8")
        SUITE_FINGERPRINT_PATH.write_text(suite_fingerprint + "\n", encoding="utf-8")
        incremental.save_test_file_hashes(new_file_hashes)
        print("测试树变了但查不出受影响的被选中测试 → 清空 mutants/，全量重审")
        return 0
    else:
        # 被选中的测试没变，整棵指纹也没变 ⇒ 沿用已有结论。
        incremental.save_test_file_hashes(new_file_hashes)
        print("被选中的测试没变 → 沿用已有结论")

    # **不要删 mutmut-stats.json**：mutmut 自己的配置指纹（test_selection /
    # test_execution 两组）就存在里面，删了它 mutmut 就看不到「测试选择列表
    # 变了」，也就不会作废已有结论 —— 那些结论是旧测试套件算出来的。
    # 映射过期的问题由上面的测试树指纹兜底（变了就整棵重审）。
    if STATS_PATH.exists():
        print("keeping mutants/mutmut-stats.json (mutmut 的配置指纹在里面)")

    no_test_names, survived_names, timed_out_names = collect_mutants_by_outcome()
    if not no_test_names and not survived_names and not timed_out_names:
        print("no mutants marked 'no tests', 'survived' or 'timed out'")
        return 0

    # 显式点名重跑：mutmut 只对「被点名的变异体」强制重跑，
    # 源码没变时它会直接沿用上次的结论。新加的测试对存活的变异体有没有杀伤力，
    # 只有重跑才知道。超时同理（见 collect_mutants_by_outcome 的说明）。
    names = [*no_test_names, *survived_names, *timed_out_names]
    print(
        f"re-running {len(no_test_names)} mutant(s) marked 'no tests', "
        f"{len(survived_names)} marked 'survived' "
        f"and {len(timed_out_names)} marked 'timed out'"
    )
    return subprocess.call(
        [sys.executable, "-m", "mutmut", "run", "--max-children", "8", *names],
        cwd=REPO_ROOT,
    )


if __name__ == "__main__":
    sys.exit(main())
