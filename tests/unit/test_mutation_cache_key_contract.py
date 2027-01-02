"""变异审计缓存的 key 契约：PR 必须恢复到 base 分支的**精确**状态。

这些断言盯的是 ``.github/workflows/ci.yml`` 里 mutants 缓存的 key 与
restore-keys —— 人会改，改坏了不会立刻有人发现，直到 PR 上的变异审计
悄悄退化成「每轮从零跑 5659 个变异体」才被看见（而那在 4 核 runner 上
要 12～50 分钟，最坏撞 timeout）。

**为什么 key 要按分支名 + 分支上的 SHA 来设计**
------------------------------------------------

``github.sha`` 在 ``pull_request`` 事件下是 **merge commit 的 SHA**（官方
文档：「GITHUB_SHA for this event is the last merge commit of the pull
request merge branch」）—— 它既不属于 base 也不属于 head。于是
``key: ...-${{ github.sha }}`` 在 PR 上**必然 miss 精确匹配**，只能退到
restore-keys 的前缀匹配去捞「最近创建的那条」，捞到的可能是 sibling
分支（dev）的状态而不是 base（master）的。

PR 要的基线是「base 分支在那个提交上的审计状态」，所以 key 里要带上
**base 分支名**（``github.base_ref``）与 **base 分支的提交 SHA**
（``github.event.pull_request.base.sha``）。这样 PR 与 base 分支落在同一条
缓存命名空间里：PR 恢复 base 的精确状态，base 后续 push 也用同一前缀。

安全性质（GitHub 侧的，不是我们能改的）：PR 触发的 run 写出的缓存归属
``refs/pull/N/merge`` 命名空间，base 分支与别的 PR 都读不到它 —— 所以
**PR 不会污染 base 的缓存**（官方文档：「the cache will have a limited
scope and can only be restored by re-runs of the pull request」）。
"""

from __future__ import annotations

from pathlib import Path

import yaml

CI_WORKFLOW = Path(".github/workflows/ci.yml")


def _mutation_job() -> dict:
    workflow = yaml.safe_load(CI_WORKFLOW.read_text(encoding="utf-8"))
    return workflow["jobs"]["mutation-and-eval"]


def _cache_steps() -> tuple[dict, dict]:
    """（restore 步骤, save 步骤）的 ``with`` 块。"""
    steps = _mutation_job()["steps"]
    restore = next(s for s in steps if s.get("name", "").startswith("Restore mutants"))
    save = next(s for s in steps if s.get("name", "").startswith("Save mutants"))
    return restore["with"], save["with"]


def test_the_mutants_cache_key_is_not_the_pull_request_merge_sha() -> None:
    """key 里不能只有 ``github.sha`` —— PR 上它是 merge commit 的 SHA。

    base 分支永远没有 merge commit SHA 对应的缓存条目 ⇒ 精确匹配必然
    miss ⇒ PR 退化成靠前缀匹配捞「最近的那条」，可能捞到 sibling 分支的
    状态。
    """
    restore, save = _cache_steps()

    for name, block in (("restore", restore), ("save", save)):
        key = str(block["key"])
        assert "github.sha" not in key or "base.sha" in key, (
            f"{name} 的 mutants 缓存 key 只用 github.sha：PR 上它是 merge commit "
            f"的 SHA，base 分支永远没有对应的缓存条目 ⇒ 精确匹配必然 miss。"
        )


def test_the_mutants_cache_key_names_the_branch_and_its_sha() -> None:
    """key 必须同时带上「分支名」和「该分支上的 SHA」。

    分支名让 PR 与它的 base 落在同一条命名空间里（PR 恢复 base 的精确
    状态）；SHA 让同一分支的不同提交各有一份状态可复用。
    """
    restore, _ = _cache_steps()
    key = str(restore["key"])

    assert "github.base_ref" in key, (
        "key 里没有 base 分支名：PR 与 base 分支落在不同命名空间，PR 恢复不到 base 的精确状态。"
    )
    assert "base.sha" in key, (
        "key 里没有 base 分支的提交 SHA：只有分支名的话，同一分支的所有提交"
        "共用一份状态 —— 上一轮的状态会被这一轮直接继承，而不是各自一份。"
    )


def test_the_restore_and_save_keys_are_identical() -> None:
    """存的和取的必须是同一个 key —— 不一致等于没缓存。

    这是最容易被改坏的一处：两处 key 长得像但差一个表达式，缓存就静默
    失效（PR 上尤其致命：存的 key 带 merge SHA，base 永远读不到）。
    """
    restore, save = _cache_steps()
    assert str(restore["key"]) == str(save["key"]), (
        "restore 与 save 的 mutants 缓存 key 不一致 ⇒ 存进去的取不出来。"
    )


def test_the_restore_keys_stay_within_the_same_branch() -> None:
    """restore-keys 只能以「本分支」为前缀。

    宽前缀（``mutants-${{ runner.os }}-``）会跨分支捞到 sibling 分支的
    状态 —— PR 的基线必须是它 base 分支的状态，不是邻居的。
    """
    restore, _ = _cache_steps()
    restore_keys = str(restore["restore-keys"]).strip()
    key = str(restore["key"])

    branch_prefix = key.split("${{", 1)[0]
    assert restore_keys.startswith(branch_prefix), (
        f"restore-keys（{restore_keys}）没有以分支前缀（{branch_prefix}）开头："
        f"宽前缀会跨分支捞到 sibling 分支的审计状态。"
    )
    # 分支名那段必须出现在 restore-keys 里 —— 否则前缀只到 os 那一层，
    # 跨分支捞取照样成立。
    assert "github.base_ref" in restore_keys or "github.ref_name" in restore_keys, (
        "restore-keys 里没有分支名表达式 ⇒ 前缀匹配会跨分支捞取。"
    )


def test_the_mutants_cache_is_saved_unconditionally() -> None:
    """缓存必须在**门禁红的时候也存**。

    用 ``if: success()`` 时门禁红就不存 ⇒ 第一轮永远产不出缓存 ⇒ 每轮
    都从零跑 5659 个变异体（CI runner 上跑不完）—— 缓存等于没有。
    """
    steps = _mutation_job()["steps"]
    save = next(s for s in steps if s.get("name", "").startswith("Save mutants"))

    assert save.get("if") == "always()", (
        "Save mutants 不是无条件执行：门禁红时就不存缓存 ⇒ 缓存永远产不出来。"
    )


def test_the_pr_path_can_reach_the_base_branch_cache() -> None:
    """PR 必须能恢复 base 分支的缓存（GitHub 侧的作用域允许这件事）。

    官方规则：PR 触发的 run 可以恢复 base 分支（以及 default 分支）的
    缓存，但读不到 sibling / child 分支的。我们靠的是 base 这条。
    """
    restore, _ = _cache_steps()
    key = str(restore["key"])
    restore_keys = str(restore["restore-keys"])

    # PR 事件的上下文：base_ref（base 分支名）+ base.sha（base 的提交）。
    assert "github.base_ref" in key, "key 没有用 PR 的 base 分支上下文"
    assert "github.event.pull_request.base.sha" in key, (
        "key 没有用 PR 的 base 提交 SHA：PR 只能恢复到 base 在那个提交上的状态。"
    )
    assert "github.base_ref" in restore_keys, (
        "restore-keys 没有按 base 分支收敛：PR 会跨分支捞到 sibling 的状态。"
    )
