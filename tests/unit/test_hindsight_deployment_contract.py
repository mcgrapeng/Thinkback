"""Hindsight 接入的部署基线契约（ADR-0017）。

为什么基线必须是**测试**而不是文档：Hindsight 的配置项全部用
``os.getenv`` 读，**变量名写错不报错**——上游只认它自己的名字，
其余的静默丢弃。写错名字的后果不是「配置没生效」这么轻：

- ``HINDSIGHT_API_API_PORT``（上游根本不存在这个变量）→ 服务照默认起在
  8888，而默认监听 ``0.0.0.0`` → **暴露面问题**；
- ``HINDSIGHT_API_TENANT_API_KEY`` 写成别的名字 → 以为配了鉴权，实际不校验
  → 比不配更危险（误以为有隔离）；
- ``EXCLUDE_SCOPES`` 少写两个 scope → 原文照旧落库 → 擦除承诺失效。

这三条都是「看起来生效了，实际没有」。所以这里把基线钉成断言。

上游源码是**可选依赖**：CI 与干净环境里没有 Hindsight 源码，此时
「变量名对照上游」那几条跳过（并说明原因），其余纯仓库内的断言照常跑。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIGMAP = REPO_ROOT / "k8s" / "configmap.yaml"
SECRET_EXAMPLE = REPO_ROOT / "k8s" / "secret.example.yaml"
NETWORKPOLICY = REPO_ROOT / "k8s" / "networkpolicy.yaml"
ADR_0017 = REPO_ROOT / "docs" / "adr" / "0017-hindsight-deployment-baseline.md"

#: 上游 Hindsight 源码的候选位置。找到就用（核对变量名），找不到就跳过。
_UPSTREAM_CANDIDATES = (
    Path("/private/tmp/research/hindsight/hindsight-api-slim"),
    REPO_ROOT / "vendor" / "hindsight",
)


def _upstream_config() -> Path | None:
    """找到上游的 ``config.py``，找不到返回 None。"""
    for base in _UPSTREAM_CANDIDATES:
        candidate = base / "hindsight_api" / "config.py"
        if candidate.is_file():
            return candidate
    return None


def _configmap_data() -> dict[str, str]:
    """解析 ConfigMap ``data:`` 段。"""
    text = CONFIGMAP.read_text(encoding="utf-8")
    out: dict[str, str] = {}
    in_data = False
    for line in text.splitlines():
        if line.startswith("data:"):
            in_data = True
            continue
        if in_data:
            match = re.match(r"\s{2}([A-Z][A-Z0-9_]+):\s*(.*)$", line)
            if match:
                value = match.group(2).strip().strip('"')
                out[match.group(1)] = value
            elif line and not line.startswith(" "):
                break
    return out


def _secret_data() -> dict[str, str]:
    """解析 Secret ``stringData:`` 段。"""
    text = SECRET_EXAMPLE.read_text(encoding="utf-8")
    out: dict[str, str] = {}
    in_data = False
    for line in text.splitlines():
        if line.startswith("stringData:"):
            in_data = True
            continue
        if in_data:
            match = re.match(r"\s{2}([A-Z][A-Z0-9_]+):\s*(.*)$", line)
            if match:
                out[match.group(1)] = match.group(2).strip().strip('"')
            elif line and not line.startswith(" "):
                break
    return out


#: ADR-0017 认定**含原文**的 scope。写全名，不靠前缀通配。
#:
#: ``decision_recall_rerank`` / ``decision_recall_dedup`` /
#: ``decision_consolidation_triage`` 没有公共前缀，写 ``decision*`` 一个都
#: 匹配不到 —— 这是上游 ``_scope_matches`` 的语义（``*`` 只在前缀末尾生效）。
RAW_SCOPES = frozenset(
    {
        "retain_extract_facts",
        "reflect",
        "reflect_structured",
        "reflect_tool_call",
        "memory_think",
        "final_rewrite",
        "consolidation_dedup",
        "decision_recall_rerank",
        "decision_recall_dedup",
        "decision_consolidation_triage",
        "mental_model_delta_ops",
        "mental_model_retraction_ops",
    }
)

#: 不含原文的 scope —— **不得**排除，排除了就白白丢掉可观测性。
CLEAN_SCOPES = frozenset({"verification"})


def _excluded_scopes() -> list[str]:
    """解析配置里的 scope 排除清单（``*`` 后缀按前缀展开）。"""
    raw = _configmap_data().get("HINDSIGHT_API_LLM_TRACE_EXCLUDE_SCOPES", "")
    out: list[str] = []
    for item in raw.split(","):
        item = item.strip()
        if item:
            out.append(item)
    return out


# ── 原文不留引擎侧 ──────────────────────────────────────────────────


def test_llm_trace_is_disabled_or_every_raw_scope_is_excluded() -> None:
    """要么整个 trace 关掉，要么每个含原文的 scope 都被排除。

    这是 ADR-0017 第一条的**唯一**可判定形式：两个开关是「或」的关系，
    但「只关了 trace」必须真的关掉，不能是别的意思。
    """
    data = _configmap_data()
    trace_enabled = data.get("HINDSIGHT_API_LLM_TRACE_ENABLED", "false").lower()
    excluded = set(_excluded_scopes())

    # ``reflect*`` 这类前缀通配展开成具体 scope。
    covered: set[str] = set()
    for scope in excluded:
        if scope.endswith("*"):
            covered.update(s for s in RAW_SCOPES if s.startswith(scope[:-1]))
        else:
            covered.add(scope)

    missing = sorted(RAW_SCOPES - covered)
    if trace_enabled == "false":
        # trace 全关：scope 清单可以不全，但基线仍要求它写全（便于将来
        # 改回 EXCLUDE_SCOPES 模式时不漏）。
        assert missing == [], f"这些含原文的 scope 没在排除清单里：{missing}"
    else:
        assert missing == [], (
            f"trace 没关且这些含原文的 scope 没排除：{missing}。原文会落进 llm_requests 表。"
        )


def test_the_excluded_scope_list_uses_prefix_wildcards_only_where_valid() -> None:
    """通配只允许 ``前缀*`` 形式。

    上游 ``_scope_matches`` 的实现是 ``scope.startswith(p[:-1])``：
    ``*`` 只在**末尾**才当通配。写 ``decision*`` 看起来像「排除所有
    decision」，实际一个都匹配不到（真实名字没有公共前缀）。
    """
    for scope in _excluded_scopes():
        if "*" in scope:
            assert scope.endswith("*"), f"scope {scope!r} 里的 * 不在末尾 —— 上游只支持前缀通配"
            assert scope.count("*") == 1, f"scope {scope!r} 有多个 *"


def test_clean_scopes_are_not_excluded() -> None:
    """``verification`` 不含原文，排除它等于白白丢掉可观测性。"""
    excluded = set(_excluded_scopes())
    assert not (excluded & CLEAN_SCOPES), (
        f"这些 scope 不含原文，不该排除：{sorted(excluded & CLEAN_SCOPES)}"
    )


# ── 抽取失败必须显性 ────────────────────────────────────────────────


def test_extraction_failures_are_surfaced() -> None:
    """上游默认 ``FAIL_ON_EXTRACTION_ERRORS=False`` = 抽取失败静默当成功。"""
    value = _configmap_data().get("HINDSIGHT_API_FAIL_ON_EXTRACTION_ERRORS", "")
    assert value.lower() == "true", (
        "HINDSIGHT_API_FAIL_ON_EXTRACTION_ERRORS 必须为 true —— "
        "上游默认 false，chunk 级抽取失败会被静默吞掉"
    )


# ── 审计日志不得永久留存原文 ────────────────────────────────────────


def test_audit_log_is_disabled() -> None:
    """``audit_log`` 默认关；打开它就要连带上面的保留期上界。"""
    enabled = _configmap_data().get("HINDSIGHT_API_AUDIT_LOG_ENABLED", "false").lower()
    if enabled == "true":
        pytest.fail(
            "audit_log 写入 retain 原文（request JSONB），"
            "Thinkback 侧已有审计账本，引擎侧不必重复留原文"
        )


def test_audit_log_retention_is_bounded() -> None:
    """``audit_log`` 的保留期不得是上游默认的 ``-1``（永久）。"""
    raw = _configmap_data().get("HINDSIGHT_API_AUDIT_LOG_RETENTION_DAYS", "1")
    assert raw.strip() != "-1", (
        "audit_log 保留期不能是 -1（上游默认 = 永久保留），原文会无限期留在引擎侧"
    )
    assert int(raw) > 0, "audit_log 保留期必须是正的天数"


def test_llm_trace_retention_is_bounded() -> None:
    """``llm_requests`` 保留期同样不得永久。"""
    raw = _configmap_data().get("HINDSIGHT_API_LLM_TRACE_RETENTION_DAYS", "1")
    assert raw.strip() != "-1", "llm_trace 保留期不能是 -1（永久）"
    assert int(raw) > 0, "llm_trace 保留期必须是正的天数"


# ── 鉴权与网络暴露 ─────────────────────────────────────────────────


def test_tenant_extension_is_configured() -> None:
    """不配 TenantExtension 就是上游默认的「无鉴权」。"""
    value = _configmap_data().get("HINDSIGHT_API_TENANT_EXTENSION", "")
    assert value, (
        "HINDSIGHT_API_TENANT_EXTENSION 必须配 —— 上游默认 DefaultTenantExtension 不做任何认证"
    )
    assert ":" in value, f"扩展配置 {value!r} 应为「模块路径:类名」，上游按这个格式导入"


def test_tenant_api_key_is_declared_in_the_secret_template() -> None:
    """鉴权用的 key 要在 Secret 模板里声明（值留空）。"""
    assert "HINDSIGHT_API_TENANT_API_KEY" in _secret_data(), (
        "Secret 模板里没有 HINDSIGHT_API_TENANT_API_KEY —— 配了扩展但没有 key"
    )


def test_the_secret_template_carries_no_real_credential() -> None:
    """Secret 模板里只能有假值。"""
    data = _secret_data()
    for name, value in data.items():
        if name == "POSTGRES_PASSWORD":
            assert value in ("postgres", ""), f"{name} 在模板里有真实值"
        else:
            assert value == "", f"{name} 在模板里有真实值 {value!r}"


def test_hindsight_is_not_bound_to_all_interfaces() -> None:
    """上游默认 ``0.0.0.0`` = 全网卡。不配就暴露。"""
    host = _configmap_data().get("HINDSIGHT_API_HOST", "")
    assert host, "HINDSIGHT_API_HOST 必须配 —— 上游默认 0.0.0.0（全网卡）"
    assert host != "0.0.0.0", "HINDSIGHT_API_HOST 不能是 0.0.0.0"


def test_the_network_policy_covers_the_hindsight_port() -> None:
    """NetworkPolicy 必须覆盖 Hindsight 的端口。"""
    port = _configmap_data().get("HINDSIGHT_API_PORT", "")
    assert port, "HINDSIGHT_API_PORT 必须配（NetworkPolicy 要引用同一个值）"
    text = NETWORKPOLICY.read_text(encoding="utf-8")
    assert f"port: {port}" in text, f"NetworkPolicy 里没有放行 Hindsight 的端口 {port}"


# ── 变量名对照上游（可选依赖）──────────────────────────────────────


def _upstream_env_names(config: Path) -> set[str]:
    """上游真的认识的环境变量名。

    两条来源：

    1. ``config.py`` 里的 ``ENV_* = "HINDSIGHT_API_XXX"`` —— 常规配置项。
    2. **扩展前缀** —— ``load_extension(prefix, ...)`` 会收集所有
       ``HINDSIGHT_API_{prefix}_*`` 的环境变量当扩展配置（``loader.py:110``
       拼出 ``{env_prefix}_{prefix}_EXTENSION``，再按前缀收 config）。
       所以 ``HINDSIGHT_API_TENANT_EXTENSION`` / ``_TENANT_API_KEY`` 这类
       **不在 config.py 里**，但完全合法 —— 它们由扩展加载器读。
    """
    text = config.read_text(encoding="utf-8")
    names = set(re.findall(r'^ENV_[A-Z0-9_]+\s*=\s*"([A-Z0-9_]+)"', text, re.MULTILINE))

    # 扩展前缀：从 ``load_extension("XXX", ...)`` 的调用点取。
    package = config.parent.parent  # hindsight_api/
    for source in package.rglob("*.py"):
        if "/tests/" in str(source):
            continue
        try:
            source_text = source.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for prefix in re.findall(r'load_extension\(\s*"([A-Z0-9_]+)"', source_text):
            # 该前缀下的任意变量名都合法（扩展按前缀收 config）。
            names.add(f"HINDSIGHT_API_{prefix}_EXTENSION")
            names.add(f"HINDSIGHT_API_{prefix}_API_KEY")
    return names


def _pinned_env_names() -> set[str]:
    """仓库内固化的上游变量名清单（不依赖临时目录）。

    为什么要固化：这条契约是「配置名写错但静默失效」的唯一防线，而上游
    源码只存在于开发机的临时目录 —— 那个目录会被系统清理。一旦清理，
    整条核对就静默 skip 了（CI 里也一样），防线形同虚设。

    清单本身有出处（``docs/research/upstream/hindsight-v1.3.2-env-vars.txt``
    的头部注明了生成方式与上游 tag），且**上游源码在场时会再核对一次**
    （见 ``test_the_pinned_env_list_matches_the_upstream_source``）。
    """
    pinned = REPO_ROOT / "docs/research/upstream/hindsight-v1.3.2-env-vars.txt"
    if not pinned.is_file():
        return set()
    names: set[str] = set()
    for line in pinned.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            names.add(stripped)
    return names


def test_every_hindsight_variable_name_exists_upstream() -> None:
    """ConfigMap/Secret 里的每个 Hindsight 变量名，上游必须真的认识。

    这是「静默失效」的唯一防线：上游用 ``os.getenv`` 读变量，名字不对
    不报错，只是不生效。

    用**仓库内固化的清单**核对（永远可跑），而不是只在开发机有上游源码
    时才核对 —— 否则临时目录一被清理，这条防线就静默消失了。
    """
    known = _pinned_env_names()
    assert known, (
        "固化的上游变量名清单缺失或为空："
        f"{REPO_ROOT / 'docs/research/upstream/hindsight-v1.3.2-env-vars.txt'}"
    )
    declared = {
        name for name in (*_configmap_data(), *_secret_data()) if name.startswith("HINDSIGHT_")
    }
    unknown = sorted(declared - known)
    assert unknown == [], (
        f"这些 Hindsight 变量名上游不认（写了静默失效）：{unknown}。"
        f"固化清单里有 {len(known)} 个上游变量名"
    )


def test_the_pinned_env_list_matches_the_upstream_source() -> None:
    """固化清单要与上游源码一致（上游源码在场时）。

    固化清单会随上游版本变旧 —— 上游加了新变量、删了旧变量时，清单要跟着
    更新。这条测试在有上游源码时把两者对照，漂了就报出来。

    没有上游源码时跳过（CI 场景）—— 那种情况下靠人工在升级上游版本时更新。
    """
    config = _upstream_config()
    if config is None:
        pytest.skip(f"没有上游源码（找过：{_UPSTREAM_CANDIDATES}），跳过清单漂移核对")

    upstream = _upstream_env_names(config)
    pinned = _pinned_env_names()
    # 清单可以比上游少（上游新增了变量而我们还没用），但**不能有上游
    # 已不存在的变量** —— 那会让一个已删除的配置名通过核对。
    stale = sorted(pinned - upstream)
    assert stale == [], (
        f"固化清单里有上游 v1.3.2 已不存在的变量名：{stale}。"
        f"上游当前有 {len(upstream)} 个变量，清单有 {len(pinned)} 个 —— 更新清单"
    )


def test_the_adr_lists_the_same_scopes_as_the_configmap() -> None:
    """ADR-0017 与 ConfigMap 的 scope 清单必须一致。

    两处各写一份的话，迟早会漂移 —— 而漂移的那一份是「以为配了」的那份。
    """
    text = ADR_0017.read_text(encoding="utf-8")
    excluded = set(_excluded_scopes())
    for scope in excluded:
        if scope.endswith("*"):
            continue
        assert scope in text, f"ADR-0017 里没提 scope {scope}"
    for scope in RAW_SCOPES:
        assert scope in text, f"ADR-0017 里没提含原文的 scope {scope}"
