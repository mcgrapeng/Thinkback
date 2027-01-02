"""变异审计的**增量**判据：测试变了，哪些变异体的结论作废。

这些用例守的是「不该重审的不重审、该作废的一定作废」。

**方向很重要**：作废得少 = 漏门（静默放过变异体，比慢危险得多）；
作废得多 = 多跑（只是慢）。所以每条判据都往「多作废」的方向偏。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.eval import mutation_incremental as inc

# ---------------------------------------------------------------------------
# 判据：三类改动分别怎么处理
# ---------------------------------------------------------------------------


def test_an_unchanged_selected_test_invalidates_nothing() -> None:
    """没变 ⇒ 什么都不作废。"""
    change = inc.diff_test_tree(
        old_hashes={"tests/unit/test_a.py": "h1"},
        new_hashes={"tests/unit/test_a.py": "h1"},
        helper_paths=set(),
    )
    assert change.helper_changed is False
    assert change.touched_selected_tests == frozenset()
    assert change.requires_full_reaudit is False


def test_an_edited_selected_test_is_touched() -> None:
    """被选中的测试内容变了 ⇒ 它的结论要重新算。"""
    change = inc.diff_test_tree(
        old_hashes={"tests/unit/test_a.py": "h1"},
        new_hashes={"tests/unit/test_a.py": "h2"},
        helper_paths=set(),
    )
    assert change.touched_selected_tests == frozenset({"tests/unit/test_a.py"})
    assert change.requires_full_reaudit is False


def test_a_removed_selected_test_is_touched() -> None:
    """被选中的测试被删了 ⇒ 它杀的变异体可能变没人杀 ⇒ 要重算。

    这是最危险的一类：删掉一条用例，它原本是某个变异体的唯一杀手，
    那个变异体就从「被杀」悄悄变成「存活」，门禁却还拿着旧结论。
    """
    change = inc.diff_test_tree(
        old_hashes={"tests/unit/test_a.py": "h1"},
        new_hashes={},
        helper_paths=set(),
    )
    assert change.selected_tests_removed == frozenset({"tests/unit/test_a.py"})
    assert change.touched_selected_tests == frozenset({"tests/unit/test_a.py"})


def test_a_new_selected_test_is_not_touched() -> None:
    """新增被选中的测试 ⇒ 不作废已有结论。

    新用例可能杀掉旧的存活体 —— 但存活体本来就每次强制重跑（见
    ``refresh_mutation_stats.collect_mutants_by_outcome``），所以这里
    不需要额外作废。
    """
    change = inc.diff_test_tree(
        old_hashes={},
        new_hashes={"tests/unit/test_new.py": "h1"},
        helper_paths=set(),
    )
    assert change.selected_tests_added == frozenset({"tests/unit/test_new.py"})
    assert change.touched_selected_tests == frozenset()
    assert change.requires_full_reaudit is False


def test_an_edited_helper_forces_a_full_reaudit() -> None:
    """辅助层变了 ⇒ 影响面无法静态判定 ⇒ 整棵重审。"""
    change = inc.diff_test_tree(
        old_hashes={"tests/conftest.py": "h1"},
        new_hashes={"tests/conftest.py": "h2"},
        helper_paths={"tests/conftest.py"},
    )
    assert change.helper_changed is True
    assert change.requires_full_reaudit is True


def test_a_removed_helper_forces_a_full_reaudit() -> None:
    """辅助层被删了 ⇒ 依赖没了，影响面同样无法判定 ⇒ 整棵重审。"""
    change = inc.diff_test_tree(
        old_hashes={"tests/unit/test_memory_service.py": "h1"},
        new_hashes={},
        helper_paths={"tests/unit/test_memory_service.py"},
    )
    assert change.helper_changed is True
    assert change.requires_full_reaudit is True


def test_an_unselected_test_file_change_is_invisible() -> None:
    """没被选中的测试文件不在哈希表里 ⇒ 它的改动不触发任何重审。

    mutmut 只跑 ``pytest_add_cli_args_test_selection`` 里列出的文件；
    改一个它根本不跑的文件，对任何变异体的生死都无影响。
    """
    change = inc.diff_test_tree(
        old_hashes={"tests/unit/test_a.py": "h1"},
        new_hashes={"tests/unit/test_a.py": "h1"},
        helper_paths=set(),
    )
    assert change.requires_full_reaudit is False
    assert change.touched_selected_tests == frozenset()


# ---------------------------------------------------------------------------
# 覆盖图反查：测试文件 → 函数 → 变异体
# ---------------------------------------------------------------------------


def test_the_coverage_map_is_reversed_from_test_files_to_functions() -> None:
    """覆盖图记的是「函数 → 用例」，要反查成「测试文件 → 函数」。"""
    coverage = {
        "pkg.mod.x_alpha": ["tests/unit/test_a.py::test_one", "tests/unit/test_b.py::test_two"],
        "pkg.mod.x_beta": ["tests/unit/test_b.py::test_three"],
        "pkg.mod.x_gamma": ["tests/unit/test_c.py::test_four"],
    }
    covered = inc.functions_covered_by(coverage, {"tests/unit/test_a.py"})
    assert covered == {"pkg.mod.x_alpha"}


def test_a_mutant_is_mapped_back_to_its_function() -> None:
    """变异体 key → 函数 key，与覆盖图同构。"""
    assert inc.function_of_mutant("pkg.mod.x_alpha__mutmut_3") == "pkg.mod.x_alpha"


def test_the_mutants_of_a_function_set_are_selected() -> None:
    """只作废属于受影响函数的变异体。"""
    names = [
        "pkg.mod.x_alpha__mutmut_1",
        "pkg.mod.x_alpha__mutmut_2",
        "pkg.mod.x_beta__mutmut_1",
    ]
    selected = inc.mutants_of_functions(names, {"pkg.mod.x_alpha"})
    assert selected == {"pkg.mod.x_alpha__mutmut_1", "pkg.mod.x_alpha__mutmut_2"}


def test_a_mangled_class_method_key_is_still_mapped_to_its_function() -> None:
    """类方法的名字里带 ``ǁ`` 分隔符 —— 归一不能把它切坏。"""
    name = "pkg.mod.xǁThingǁ__init____mutmut_1"
    assert inc.function_of_mutant(name) == "pkg.mod.xǁThingǁ__init__"


# ---------------------------------------------------------------------------
# 作废：结论置 None ⇒ mutmut 重跑
# ---------------------------------------------------------------------------


def _mutants_tree(tmp_path: Path) -> Path:
    root = tmp_path / "mutants" / "src" / "pkg"
    root.mkdir(parents=True)
    return tmp_path / "mutants"


def test_a_verdict_is_invalidated_by_setting_it_to_none(tmp_path: Path) -> None:
    """作废 = ``exit_code_by_key[key] = None``。

    ``None`` 是 mutmut 自己的「无结论」表示：它把这样的变异体当成没测过
    而重跑（mutmut ``__main__.py``：``if not mutant_names and result is not
    None: continue`` —— ``result`` 就是这里的值）。
    """
    mutants = _mutants_tree(tmp_path)
    meta = mutants / "src" / "pkg" / "mod.py.meta"
    meta.write_text(
        json.dumps({"exit_code_by_key": {"pkg.mod.x_f__mutmut_1": 1}}),
        encoding="utf-8",
    )
    count = inc.invalidate_mutant_verdicts({"pkg.mod.x_f__mutmut_1"}, mutants)
    assert count == 1
    stored = json.loads(meta.read_text(encoding="utf-8"))["exit_code_by_key"]
    assert stored["pkg.mod.x_f__mutmut_1"] is None


def test_a_mutant_outside_the_set_keeps_its_verdict(tmp_path: Path) -> None:
    """不在作废集合里的变异体，结论原样保留。"""
    mutants = _mutants_tree(tmp_path)
    meta = mutants / "src" / "pkg" / "mod.py.meta"
    meta.write_text(
        json.dumps(
            {
                "exit_code_by_key": {
                    "pkg.mod.x_f__mutmut_1": 1,
                    "pkg.mod.x_g__mutmut_1": 1,
                }
            }
        ),
        encoding="utf-8",
    )
    inc.invalidate_mutant_verdicts({"pkg.mod.x_f__mutmut_1"}, mutants)
    stored = json.loads(meta.read_text(encoding="utf-8"))["exit_code_by_key"]
    assert stored["pkg.mod.x_g__mutmut_1"] == 1


def test_already_invalidated_verdicts_are_not_counted_again(tmp_path: Path) -> None:
    """已经是 None 的不重复计数（幂等）。"""
    mutants = _mutants_tree(tmp_path)
    meta = mutants / "src" / "pkg" / "mod.py.meta"
    meta.write_text(
        json.dumps({"exit_code_by_key": {"pkg.mod.x_f__mutmut_1": None}}),
        encoding="utf-8",
    )
    assert inc.invalidate_mutant_verdicts({"pkg.mod.x_f__mutmut_1"}, mutants) == 0


def test_all_mutant_names_are_collected_from_the_meta_files(tmp_path: Path) -> None:
    """变异体名从 ``mutants/`` 的 meta 里收集（mutmut 的结论存储位置）。"""
    mutants = _mutants_tree(tmp_path)
    (mutants / "src" / "pkg" / "a.py.meta").write_text(
        json.dumps({"exit_code_by_key": {"pkg.mod.x_a__mutmut_1": 1}}), encoding="utf-8"
    )
    (mutants / "src" / "pkg" / "b.py.meta").write_text(
        json.dumps({"exit_code_by_key": {"pkg.mod.x_b__mutmut_1": 1}}), encoding="utf-8"
    )
    names = inc.all_mutant_names(mutants)
    assert names == ["pkg.mod.x_a__mutmut_1", "pkg.mod.x_b__mutmut_1"]


def test_an_invalidated_verdict_counts_as_not_evaluated(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """**作废后还没重审**的变异体不算「本次评估」。

    这是 fail-closed 的关键：作废把结论置成 ``None``，mutmut 还没跑到它 ⇒
    它的生死未知。门禁的 ``evaluated_population`` 只数 ``exit_code is not
    None`` 的那些，于是这个变异体**不计入分母** —— 而「文件生成的变异体
    少于实际」会被门禁当成「这个文件这一轮根本没被审」而报红。
    """
    from tests.eval import check_mutation_survivors as gate

    mutants = _mutants_tree(tmp_path)
    meta = mutants / "src" / "pkg" / "mod.py.meta"
    meta.write_text(
        json.dumps(
            {
                "exit_code_by_key": {
                    "pkg.mod.x_f__mutmut_1": 1,
                    "pkg.mod.x_g__mutmut_1": None,
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(gate, "MUTANTS_DIR", mutants)
    total, per_file = gate.evaluated_population()
    assert total == 1, "已作废的变异体不该被算成「本次评估过」"
    assert per_file["src/pkg/mod.py"] == 1


# ---------------------------------------------------------------------------
# 哈希：只跟踪参与变异判定的文件 + 辅助层
# ---------------------------------------------------------------------------


def _repo(tmp_path: Path) -> Path:
    (tmp_path / "tests" / "unit").mkdir(parents=True)
    (tmp_path / "tests" / "script").mkdir(parents=True)
    return tmp_path


def test_only_selected_tests_and_helpers_are_hashed(tmp_path: Path) -> None:
    """未被选中的测试文件不哈希 —— mutmut 不跑它们。"""
    repo = _repo(tmp_path)
    (repo / "tests" / "unit" / "test_a.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "tests" / "unit" / "test_unselected.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "tests" / "script" / "run_eval.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "tests" / "conftest.py").write_text("x = 1\n", encoding="utf-8")

    hashes = inc.compute_test_file_hashes(["tests/unit/test_a.py"], repo)
    assert "tests/unit/test_a.py" in hashes
    assert "tests/conftest.py" in hashes
    assert "tests/unit/test_unselected.py" not in hashes
    assert "tests/script/run_eval.py" not in hashes


def test_a_local_helper_import_is_detected(tmp_path: Path) -> None:
    """被选中测试 import 的本地模块算辅助层（改了会影响那些测试）。"""
    repo = _repo(tmp_path)
    (repo / "tests" / "unit" / "test_a.py").write_text(
        "from tests.unit.test_memory_service import make_append\n", encoding="utf-8"
    )
    (repo / "tests" / "unit" / "test_memory_service.py").write_text("x = 1\n", encoding="utf-8")
    modules = inc.helper_modules_of(["tests/unit/test_a.py"], repo)
    assert "tests.unit.test_memory_service" in modules


def test_a_helper_module_maps_back_to_its_path(tmp_path: Path) -> None:
    """模块名 → 文件路径。"""
    repo = _repo(tmp_path)
    (repo / "tests" / "unit" / "test_memory_service.py").write_text("x = 1\n", encoding="utf-8")
    assert (
        inc.module_to_path("tests.unit.test_memory_service", repo)
        == "tests/unit/test_memory_service.py"
    )


def test_the_helper_paths_include_conftest_and_local_imports(tmp_path: Path) -> None:
    """辅助层 = conftest + 被选中测试的本地依赖。"""
    repo = _repo(tmp_path)
    (repo / "tests" / "conftest.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "tests" / "unit" / "test_a.py").write_text(
        "from tests.unit.test_memory_service import make_append\n", encoding="utf-8"
    )
    (repo / "tests" / "unit" / "test_memory_service.py").write_text("x = 1\n", encoding="utf-8")
    paths = inc.global_helper_paths(["tests/unit/test_a.py"], repo)
    assert "tests/conftest.py" in paths
    assert "tests/unit/test_memory_service.py" in paths


def test_a_transitive_helper_dependency_is_also_a_helper(tmp_path: Path) -> None:
    """helper 自己 import 的 helper 也是辅助层（传递）。

    ``helper_a`` import ``helper_b`` 时，改 ``helper_b`` 同样会改变依赖它的
    测试的杀伤力。只看一层的话，``helper_b`` 变了却不触发全量重审 ⇒
    旧结论被留下 ⇒ 漏门。
    """
    repo = _repo(tmp_path)
    (repo / "tests" / "unit" / "test_a.py").write_text(
        "from tests.unit.helper_a import f\n", encoding="utf-8"
    )
    (repo / "tests" / "unit" / "helper_a.py").write_text(
        "from tests.unit.helper_b import g\ndef f():\n    return g()\n", encoding="utf-8"
    )
    (repo / "tests" / "unit" / "helper_b.py").write_text("def g():\n    return 1\n")
    paths = inc.global_helper_paths(["tests/unit/test_a.py"], repo)
    assert "tests/unit/helper_a.py" in paths
    assert "tests/unit/helper_b.py" in paths, "传递依赖的 helper 必须是辅助层"


def test_the_hash_file_round_trips(tmp_path: Path) -> None:
    """哈希表能存能读（跨进程：审计脚本与门禁脚本都要读它）。"""
    target = tmp_path / "mutants" / "mutmut-test-files.json"
    inc.save_test_file_hashes({"tests/unit/test_a.py": "h1"}, target)
    assert inc.load_test_file_hashes(target) == {"tests/unit/test_a.py": "h1"}


def test_a_missing_hash_file_reads_as_empty(tmp_path: Path) -> None:
    """没有记录 = 第一次跑 = 空表（所有被选中的测试都算「新增」）。"""
    assert inc.load_test_file_hashes(tmp_path / "nope.json") == {}


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("import tests.unit.helper\n", {"tests.unit.helper"}),
        ("from tests.unit import helper\n", {"tests.unit"}),
        ("from other.package import thing\n", set()),
        ("x = 1\n", set()),
    ],
)
def test_local_imports_are_parsed_with_ast(tmp_path: Path, body: str, expected: set[str]) -> None:
    """用 AST 解析 import（正则会漏掉多行 import）。"""
    path = tmp_path / "test_x.py"
    path.write_text(body, encoding="utf-8")
    assert inc.local_imports_of(path) == expected
