"""变异审计的**增量**判据：测试变了，哪些变异体的结论作废。

背景
----

``refresh_mutation_stats.py`` 现在用「整棵测试树的内容指纹」做判据：测试树
变了就 ``rmtree(mutants/)`` 整棵重审。这个口径是**安全**的（任何用例的
任何改动都可能导致某个变异体从「被杀」变成「没人杀」），但代价极大：

- 一次 25 分钟起步的全量重审；
- 而且**大部分改动根本不需要全量** —— mutmut 只跑
  ``pytest_add_cli_args_test_selection`` 里列出的那批测试文件（当前 65 个），
  改 ``tests/script/`` 下的脚本、改一个没被选中的测试文件，对任何变异体的
  生死都毫无影响，却照样触发整棵重审。

这个模块把判据细化成三层，让「只改了一处」不必付全量的钱：

==========  ==========================================  ================
改动对象     影响面                                      动作
==========  ==========================================  ================
辅助层      ``conftest.py`` 等：影响**所有**用例          全量重审
被选中测试   它覆盖的那些函数的变异体                      作废那些结论
其它测试     mutmut 根本不跑它们                          不重审
==========  ==========================================  ================

为什么「被选中测试」那一层可以精确到函数
----------------------------------------

mutmut 的统计里有**覆盖图**：``tests_by_mangled_function_name`` 把「被变异
的函数」映射到「跑这个函数时用到的用例」。于是「某个测试文件变了」可以
反查成「它覆盖的函数集合」，再映射到这些函数的变异体，把它们的结论作废
（``exit_code_by_key[key] = None`` —— mutmut 会把 ``None`` 当成「无结论」
而重跑）。

**方向是保守的**：覆盖图只到函数级，一个函数被 10 个用例覆盖时，改其中
1 个会让这 10 个用例覆盖的**全部**变异体都作废。多作废只是多跑，不会
漏门 —— 这正是我们要的方向（漏门会静默放过，代价远大于多跑）。

已知的保守代价
--------------

- 一个测试文件能覆盖上百个函数（``test_recall_admission_e2e.py`` 覆盖 110
  个），改它仍然要重审几千个变异体。**增量不是万能的**。
- 覆盖图是**函数级**的，做不到「只有这条用例能杀的变异体才作废」。

为什么辅助层必须全量
--------------------

``tests/conftest.py`` 里的 fixture、被选中测试 import 的本地 helper
（``tests.unit.test_memory_service`` 等）被改时，影响面无法从覆盖图静态
判定 —— 覆盖图记的是「函数 ↔ 用例」，记不到「fixture ↔ 用例」。这类改动
一律走全量重审，宁可慢，不可漏门。
"""

from __future__ import annotations

import ast
import json
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

# 覆盖图 / 结论文件都在 mutants/ 下（mutmut 3.8 的布局）。
MUTANTS_DIR = REPO_ROOT / "mutants"
STATS_PATH = MUTANTS_DIR / "mutmut-stats.json"

# 每个被选中测试文件的内容指纹，记录在 mutants/ 下，用来判断「哪个文件变了」。
TEST_FILE_HASHES_PATH = MUTANTS_DIR / "mutmut-test-files.json"

# 辅助层：这些文件被改时影响所有用例 ⇒ 全量重审。
# - conftest.py：pytest 的全局 fixture 注入点。
# - __init__.py：包初始化，改它能改 import 到的符号。
GLOBAL_HELPER_NAMES = ("conftest.py", "__init__.py")


@dataclass(frozen=True)
class TestTreeChange:
    """一次测试树改动拆出来的三类影响。"""

    #: 辅助层变了（conftest / helper / 被选中测试的本地依赖）⇒ 整棵重审。
    helper_changed: bool = False
    #: 被选中测试里内容变了（按测试文件路径）。
    selected_tests_changed: frozenset[str] = field(default_factory=frozenset)
    #: 被选中测试被删了（路径）。
    selected_tests_removed: frozenset[str] = field(default_factory=frozenset)
    #: 被选中测试新增了（路径）。
    selected_tests_added: frozenset[str] = field(default_factory=frozenset)

    @property
    def requires_full_reaudit(self) -> bool:
        """辅助层变了 ⇒ 影响面无法静态判定 ⇒ 整棵重审。"""
        return self.helper_changed

    @property
    def touched_selected_tests(self) -> frozenset[str]:
        """内容变了或被删掉的被选中测试（两者都要作废它们覆盖的变异体）。"""
        return self.selected_tests_changed | self.selected_tests_removed


def selected_test_files(pyproject: Path | None = None) -> list[str]:
    """mutmut 实际会跑的测试文件（``pytest_add_cli_args_test_selection``）。

    只有这些文件参与变异判定 —— 没被选中的测试改了，与变异结论无关。

    这里自己读 ``pyproject.toml`` 而不 import ``refresh_mutation_stats``：
    那个模块 import 本模块，反向 import 会成环。
    """
    path = pyproject or (REPO_ROOT / "pyproject.toml")
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    config = data.get("tool", {}).get("mutmut", {})
    return [str(name) for name in (config.get("pytest_add_cli_args_test_selection") or [])]


def local_imports_of(test_file: Path) -> set[str]:
    """一个测试文件 import 的本地 ``tests.*`` 模块（模块名，非文件路径）。

    用 AST 而不是正则：正则会漏掉多行 import 和条件 import。
    """
    try:
        tree = ast.parse(test_file.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return set()
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.module and node.module.startswith("tests"):
                modules.add(node.module)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("tests"):
                    modules.add(alias.name)
    return modules


def helper_modules_of(selected: list[str], repo_root: Path | None = None) -> set[str]:
    """被选中测试**传递地**依赖的本地 helper 模块（``tests.unit.test_memory_service`` 这种）。

    这些模块不在选择清单里，但它们被 import ⇒ 改了会影响那些测试。
    返回**模块名**集合。

    **传递**：helper 自己也会 import 别的 helper（``helper_a`` import
    ``helper_b``）。只看一层的话，改 ``helper_b`` 不会触发全量重审 ⇒
    依赖它的测试的杀伤力变了，旧结论被留下 ⇒ 漏门。所以这里顺着 import
    链往下走，直到没有新的本地依赖。
    """
    root = repo_root or REPO_ROOT
    modules: set[str] = set()
    queue = list(selected)
    seen_files: set[str] = set()
    while queue:
        rel = queue.pop()
        if rel in seen_files:
            continue
        seen_files.add(rel)
        path = root / rel
        if not path.is_file():
            continue
        for module in local_imports_of(path):
            if module in modules:
                continue
            modules.add(module)
            dependency = module_to_path(module, root)
            if dependency:
                queue.append(dependency)
    return modules


def module_to_path(module: str, repo_root: Path | None = None) -> str | None:
    """``tests.unit.test_memory_service`` → ``tests/unit/test_memory_service.py``。"""
    root = repo_root or REPO_ROOT
    relative = Path(*module.split("."))
    for candidate in (relative.with_suffix(".py"), relative / "__init__.py"):
        if (root / candidate).is_file():
            return str(candidate)
    return None


def compute_test_file_hashes(selected: list[str], repo_root: Path | None = None) -> dict[str, str]:
    """被选中测试文件（以及辅助层）的内容哈希。

    只哈希「参与变异判定的」文件 + 辅助层：

    - 被选中测试：它变了 ⇒ 它覆盖的变异体结论作废。
    - 辅助层（conftest / helper）：变了 ⇒ 全量重审。

    其它测试文件**不哈希** —— mutmut 不跑它们，改了与变异结论无关。
    """
    root = repo_root or REPO_ROOT
    hashes: dict[str, str] = {}
    for rel in selected:
        path = root / rel
        if path.is_file():
            hashes[rel] = _hash_file(path)
    for rel in global_helper_paths(selected, root):
        path = root / rel
        if path.is_file():
            hashes[rel] = _hash_file(path)
    return hashes


def global_helper_paths(selected: list[str], repo_root: Path | None = None) -> list[str]:
    """辅助层文件（相对仓库根的路径）。

    - 所有 ``conftest.py``（pytest 的 fixture 注入点）。
    - 被选中测试 import 的本地 helper 模块。
    """
    root = repo_root or REPO_ROOT
    paths: set[str] = set()
    for conftest in sorted(root.glob("tests/**/conftest.py")):
        paths.add(str(conftest.relative_to(root)))
    for module in helper_modules_of(selected, root):
        rel = module_to_path(module, root)
        if rel:
            paths.add(rel)
    return sorted(paths)


def _hash_file(path: Path) -> str:
    import hashlib

    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_test_file_hashes(path: Path | None = None) -> dict[str, str]:
    """上次记录的测试文件哈希（没有记录 = 空）。"""
    target = path or TEST_FILE_HASHES_PATH
    if not target.is_file():
        return {}
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def save_test_file_hashes(hashes: dict[str, str], path: Path | None = None) -> None:
    """记录本次的测试文件哈希，供下次比对。"""
    target = path or TEST_FILE_HASHES_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(hashes, sort_keys=True, indent=2), encoding="utf-8")


def diff_test_tree(
    old_hashes: dict[str, str],
    new_hashes: dict[str, str],
    helper_paths: set[str],
) -> TestTreeChange:
    """比对新旧哈希，拆出三类影响。

    - 辅助层（``helper_paths`` 里的文件）变了 ⇒ ``helper_changed``。
    - 辅助层文件被**删除**了 ⇒ 也是 ``helper_changed``（依赖没了，影响面同样
      无法静态判定）。
    - 其余文件变了 ⇒ ``selected_tests_changed``；不在新哈希里 ⇒ 被删除 ⇒
      ``selected_tests_removed``；旧哈希里没有 ⇒ 新增 ⇒ ``selected_tests_added``。
    """
    helper_changed = False
    changed: set[str] = set()
    removed: set[str] = set()
    added: set[str] = set()

    for rel, digest in new_hashes.items():
        if rel in helper_paths:
            if old_hashes.get(rel) != digest:
                helper_changed = True
            continue
        if rel not in old_hashes:
            added.add(rel)
        elif old_hashes[rel] != digest:
            changed.add(rel)

    for rel in old_hashes:
        if rel in new_hashes:
            continue
        if rel in helper_paths:
            helper_changed = True
        else:
            removed.add(rel)

    return TestTreeChange(
        helper_changed=helper_changed,
        selected_tests_changed=frozenset(changed),
        selected_tests_removed=frozenset(removed),
        selected_tests_added=frozenset(added),
    )


def functions_covered_by(tests_by_function: Mapping[str, object], test_files: set[str]) -> set[str]:
    """被给定测试文件覆盖的函数集合（覆盖图的反查）。

    覆盖图的每个值是「用到该函数的用例」的 node id（``路径::用例名``）。
    """
    covered: set[str] = set()
    for function, tests in tests_by_function.items():
        if not isinstance(tests, (list, tuple, set)):
            continue
        for test in tests:
            path = str(test).split("::", 1)[0]
            if path in test_files:
                covered.add(function)
                break
    return covered


def function_of_mutant(mutant_name: str) -> str:
    """变异体 key → 它所属的函数 key。

    ``thinkback.domain.audit_chain.x_canonical_payload__mutmut_1``
    → ``thinkback.domain.audit_chain.x_canonical_payload``

    与覆盖图里的 key 同构（覆盖图记的是「被变异的函数」）。
    """
    module, _, rest = mutant_name.rpartition(".")
    function = rest.rsplit("__mutmut_", 1)[0]
    return f"{module}.{function}"


def mutants_of_functions(mutant_names: list[str], functions: set[str]) -> set[str]:
    """属于给定函数集合的变异体。"""
    return {name for name in mutant_names if function_of_mutant(name) in functions}


def load_coverage_map(path: Path | None = None) -> dict[str, object]:
    """mutmut 的覆盖图（``tests_by_mangled_function_name``）。"""
    target = path or STATS_PATH
    if not target.is_file():
        return {}
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    mapping = data.get("tests_by_mangled_function_name")
    return mapping if isinstance(mapping, dict) else {}


def all_mutant_names(mutants_dir: Path | None = None) -> list[str]:
    """``mutants/`` 下所有已知的变异体名。"""
    root = mutants_dir or MUTANTS_DIR
    names: list[str] = []
    if not root.is_dir():
        return names
    for meta_path in sorted(root.rglob("*.meta")):
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        exit_codes = meta.get("exit_code_by_key")
        if isinstance(exit_codes, dict):
            names.extend(str(key) for key in exit_codes)
    return names


def invalidate_mutant_verdicts(
    mutant_names: set[str],
    mutants_dir: Path | None = None,
) -> int:
    """把指定变异体的结论作废（``exit_code_by_key[key] = None``）。

    ``None`` 是 mutmut 自己的「无结论」表示：它会把这样的变异体当成没测过
    而重跑（见 mutmut ``__main__.py`` 里 ``if not mutant_names and result is
    not None: continue`` —— ``result`` 就是 ``exit_code_by_key`` 的值）。

    返回被作废的变异体数量。
    """
    root = mutants_dir or MUTANTS_DIR
    if not mutant_names or not root.is_dir():
        return 0
    count = 0
    for meta_path in sorted(root.rglob("*.meta")):
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        exit_codes = meta.get("exit_code_by_key")
        if not isinstance(exit_codes, dict):
            continue
        dirty = False
        for key in list(exit_codes):
            if key in mutant_names and exit_codes[key] is not None:
                exit_codes[key] = None
                dirty = True
                count += 1
        if dirty:
            meta_path.write_text(json.dumps(meta), encoding="utf-8")
    return count
