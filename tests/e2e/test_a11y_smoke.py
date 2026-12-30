"""a11y 冒烟：axe-core 扫描全部页面，严重/致命违规为零。

axe v4.10.3（tests/e2e/vendor/axe.min.js）注入页面本地执行，无网络。
口径只卡 serious/critical（moderate/minor 列 backlog），对应 WCAG 2.1 AA。

两处口径变更（都对应实测出来的缺陷）：

1. **覆盖全部 7 页**：旧实现只扫 `/`、`/memories`、`/integration`，
   `/tasks`、`/govern`、`/audit`、`/config` 从未进过 a11y 门禁
   —— `/config` 的 `label-title-only`（复制按钮只有 title 当可访问名称）
   就是扩面后才发现的。

2. **不再注入禁动画样式**：旧实现在扫描前 `add_style_tag` 把 animation/transition
   全禁掉，理由是「入场动画中途的瞬时透明度会拉低计算对比度」。但这恰好绕开了
   reduced-motion 下 `animation-delay` 造成的空白屏缺陷（正常模式与 reduce 模式
   都有 ~1.9s 内容不可见）。现在改用 `reduced_motion="reduce"` context —— 那才是
   真实用户场景，且 D1 修好后 reduce 下不再有不可见窗口，axe 也不会被瞬时透明度干扰。

   代价：入场动画期间的元素 axe 仍会算到 0% 透明度吗？不会 —— reduce 下
   animation-delay 已归零，元素直接落到终态。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page

AXE_PATH = Path(__file__).resolve().parent / "vendor" / "axe.min.js"

# 治理台全部 7 个路由
ALL_PAGES = ("/", "/memories", "/graph", "/tasks", "/govern", "/audit", "/config", "/integration")

_THEMES = ("light", "dark")


def _scan(page: Page, frontend_url: str, theme: str) -> dict[str, list[str]]:
    """跑一遍 axe，返回 {path: [serious/critical 违规 id]}。"""
    # 预置主题与「已看过引导」，避免首访弹层遮住页面
    page.goto(frontend_url + "/")
    page.evaluate(
        "([theme]) => {"
        "localStorage.setItem('thinkback-onboarding-done', '1');"
        "localStorage.setItem('thinkback-admin-theme', theme);"
        "}",
        [theme],
    )

    offenders: dict[str, list[str]] = {}
    for path in ALL_PAGES:
        page.goto(frontend_url + path)
        page.wait_for_timeout(600)
        page.add_script_tag(path=str(AXE_PATH))
        results = page.evaluate("async () => (await axe.run(document)).violations")
        serious = [
            violation["id"]
            for violation in results
            if violation.get("impact") in ("serious", "critical")
        ]
        if serious:
            offenders[path] = serious
    return offenders


@pytest.mark.parametrize("theme", _THEMES)
def test_a11y_no_serious_violations(browser: Browser, frontend_url: str, theme: str) -> None:
    """全部 7 页 × 亮/暗两套主题，serious/critical 必须为零。

    暗色纳入扫描的理由：`.row-hover-warm` 曾硬编码浅色 `#fdf8ed`，暗色下白字压浅米底
    对比度 1.39:1 —— 只扫亮色永远发现不了。
    """
    context = browser.new_context(reduced_motion="reduce", locale="zh-CN")
    page = context.new_page()
    try:
        offenders = _scan(page, frontend_url, theme)
    finally:
        context.close()

    assert offenders == {}, f"[{theme}] serious/critical a11y violations: {offenders}"
