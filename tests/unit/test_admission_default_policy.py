"""准入层与可信身份源的绑定（ADR-0033 §1）。

钉的是一条**安全不变量**：

    准入层开着 ⇒ 必须有可信身份源。

为什么这条不变量值得单独钉：没有它，可以配出
``MEMORY_ADMISSION_ENABLED=true`` + 无可信头的状态 —— 那个状态下
请求者身份由调用方自报，准入层**制造虚假的安全感**（运维看到「准入已
开启」以为隔离生效），实际任何调用方都能自报成别人的 requester_id
读到别人的 private 记忆。

**比准入关着更糟**：关着至少是「诚实地没有隔离」。

所以约束必须落在**启动期**（配置校验），不是运行期降级 —— 降级意味着
服务起来了但隔离没生效，而没人会去看那条 warning。
"""

from __future__ import annotations

import pytest

from thinkback.infra.config import Settings


def _settings(**overrides: object) -> Settings:
    return Settings(_env_file=None, **overrides)  # type: ignore[arg-type]


# ── 默认：存量部署行为不变 ───────────────────────────────────────────


def test_the_admission_layer_is_off_by_default() -> None:
    """环境变量未显式给出时为 ``None``（交给持久策略决定），构造期不强求可信头。

    B2（规格 §3）：新库首次迁移把持久策略写 ``True``、存量升级写 ``False``。
    显式设 ``False`` 时准入关闭、同样不要求可信头。
    """
    settings = _settings()

    assert settings.memory_admission_enabled is None
    assert _settings(memory_admission_enabled=False).memory_admission_enabled is False
    assert settings.trusted_requester_header == ""
    assert settings.trusted_groups_header == ""


def test_the_default_configuration_is_valid() -> None:
    """默认配置（未显式指定）必须能构造出来 —— 有效值与可信头约束在装配时判定。"""
    assert _settings() is not None


# ── 开准入 ⇒ 必须有可信身份源 ───────────────────────────────────────


def test_enabling_admission_without_a_trusted_requester_source_fails() -> None:
    """开准入但没有可信 requester 头 ⇒ 启动失败。

    没有它，requester 只能来自请求体 —— 调用方自报。
    """
    with pytest.raises(ValueError, match="TRUSTED_REQUESTER_HEADER"):
        _settings(memory_admission_enabled=True)


def test_enabling_admission_without_a_trusted_groups_source_fails() -> None:
    """组头同样必须有 —— 组是判定的另一半。

    只配 requester 头时，先触发的是「成对」那条校验（它在声明顺序上
    更早）—— 报错指向最具体的问题，符合预期。
    """
    with pytest.raises(ValueError, match="must be set together"):
        _settings(
            memory_admission_enabled=True,
            trusted_requester_header="X-Requester-Id",
        )


def test_the_error_message_says_why_and_how_to_fix_it() -> None:
    """报错要说明**后果**与**两条出路**，不能只说「配置非法」。

    运维看到「requires a trusted identity source」才知道要去看 ADR；
    看到「any caller can claim another requester's identity」才知道
    这不是形式主义。
    """
    with pytest.raises(ValueError) as exc_info:
        _settings(memory_admission_enabled=True)

    message = str(exc_info.value)
    assert "MEMORY_ADMISSION_ENABLED=true" in message
    assert "request body" in message
    assert "MEMORY_ADMISSION_ENABLED=false" in message


def test_enabling_admission_with_both_trusted_sources_is_valid() -> None:
    """两个头齐备 ⇒ 配置合法。"""
    settings = _settings(
        memory_admission_enabled=True,
        trusted_requester_header="X-Requester-Id",
        trusted_groups_header="X-Group-Ids",
    )

    assert settings.memory_admission_enabled is True


def test_the_trusted_user_header_is_not_required_for_admission() -> None:
    """``TRUSTED_USER_HEADER`` 绑的是**归属者**，准入判定用的是 requester。

    归属者与请求者不能强行相等（家庭医生可以请求患者的记忆，
    ADR-0030 §背景）。所以准入不要求 user 头 —— 要求了会挡住
    「代理请求」这个合法形态。
    """
    settings = _settings(
        memory_admission_enabled=True,
        trusted_requester_header="X-Requester-Id",
        trusted_groups_header="X-Group-Ids",
    )

    assert settings.trusted_user_header == ""


# ── 与既有的「成对配置」校验的关系 ──────────────────────────────────


def test_a_half_configured_pair_still_fails_for_its_own_reason() -> None:
    """只配一半 ⇒ 仍然失败，但报的错是「成对」那条（先触发的校验）。

    两条约束都成立，成对那条先触发 —— 报错要指向最具体的问题。
    """
    with pytest.raises(ValueError, match="must be set together"):
        _settings(
            memory_admission_enabled=True,
            trusted_requester_header="X-Requester-Id",
            trusted_groups_header="",
        )


def test_admission_off_does_not_require_the_trusted_pair() -> None:
    """准入关着时，可信头可以只配一半吗？不行 —— 成对校验是独立的。

    但准入关着 + 两个头都不配是合法的（存量部署的默认形态）。
    """
    assert _settings(memory_admission_enabled=False) is not None


def test_a_whitespace_only_trusted_header_is_rejected() -> None:
    """空白不是「配了」—— 否则约束能被空格绕过。"""
    with pytest.raises(ValueError, match="whitespace"):
        _settings(
            memory_admission_enabled=True,
            trusted_requester_header="   ",
            trusted_groups_header="X-Group-Ids",
        )
