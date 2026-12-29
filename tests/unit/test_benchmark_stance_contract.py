"""基准立场的契约（ADR-0034）。

为什么要有这个文件
------------------
ADR-0034 选了路径 B：**不竞争代理记忆能力基准，只在治理维度评测**。

那个决定最容易被**悄悄**推翻 —— 不是有人开会改 ADR，而是某天有人往
README 里加一句「我们的召回准确率超过 X」「在 LongMemEval 上排第 N」，
或者把 GateMem 的 MGS 换算值贴进对外材料。**这类表述一旦出现就会传播**，
而它背后的数字要么口径不可比，要么跑在某个已经不在仓库里的旧 HEAD 上。

所以这个文件钉住三件事：

1. **对外文档里没有 MGS 数字**。MGS 是 GateMem 的合成指标，ADR-0025 §3
   已否决拿它当定位依据。
2. **对外文档里没有「能力领先」表述** —— 把 Thinkback 与某个基准系统的
   能力分数并列、且读起来是领先。
3. **四域数字所在处有面向读者的适用范围标注** —— 包括「不代表当前 HEAD」
   与「两个 head SHA 已不可核」这两条。

**明确放行**的（不是能力领先表述，别误伤）：

- ``docs/API.md`` 里「GateMem 的遗忘轴（F）测的是…」—— 方法论引用，
  解释为什么 ``refuse`` 与 ``no_memory`` 不能混同，不是分数宣称。
- ``docs/research/`` 下的研究记录 —— 那里保存四域数字与其边界，加标注
  即可，不必删数字。
- ADR-0025 §3 的「不以在 GateMem 上赢为定位目标」—— 那是**否决**表述。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

#: **对外**文档 —— 读者会直接读到、并且最可能被截图或摘录的地方。
#:
#: 不含 ``docs/research/`` 与 ``docs/report/``：那两处保存研究记录与
#: 产物，本来就要有数字（本文件改为检查它们**带标注**）。
OUTWARD_DOCS = (
    "README.md",
    "README.zh-CN.md",
    "CONTEXT.md",
    "docs/ARCHITECTURE.md",
    "docs/DEPLOYMENT.md",
    "docs/API.md",
    "docs/GRPC.md",
    "docs/MCP.md",
    "docs/SDK.md",
    "docs/CONFIGURATION.md",
    "docs/RUNBOOK.md",
    "docs/ROADMAP.md",
)

#: 能力基准的名字 —— 与这些名字并列比较分数，就是「能力领先」表述。
BENCHMARK_NAMES = ("LongMemEval", "MemoryAgentBench", "GateMem", "MAMS", "LoCoMo")

#: 「领先」类词。与基准名出现在**同一句**里才算命中（跨句不算 —— 那可能是
#: 「我们不领先」或「不以…领先为目标」）。
SUPERIORITY_WORDS = (
    "领先",
    "超过",
    "优于",
    "第一",
    "最强",
    "领先于",
    "outperform",
    "beat ",
    "better than",
    "best-in-class",
    "top-1",
    "number one",
    "#1",
)

#: MGS 数字：``MGS = 15.7`` / ``MGS 得分 7.1`` / ``our MGS: 9.4`` 这类。
#:
#: 只拦**带数字**的 MGS —— 纯文字讨论「MGS 是什么」「不用 MGS」是允许的
#: （ADR-0025 §3、ADR-0034 都要引用这个指标名来解释为什么不拿它当依据）。
_MGS_WITH_NUMBER = re.compile(r"\bMGS\b[^\n]{0,40}?\d+\.\d+|\d+\.\d+[^\n]{0,20}?\bMGS\b", re.I)

#: ``#1`` 单独出现时容易误伤（比如 issue 编号、版本号）。要求它附近有
#: 基准名才算是排名宣称 —— 那由 :func:`_superiority_claims` 负责，
#: 这里只负责 MGS 数字。


def _read(path: str) -> str:
    return (REPO_ROOT / path).read_text(encoding="utf-8")


def _flat(text: str) -> str:
    """把 Markdown 压成一行：去掉引用块前缀与换行。

    标注写在引用块里（``> ...``）且会换行 —— 判「这句话说了没有」时，
    得先把版式噪声去掉，否则 ``没有一份代表当前\\n> HEAD`` 这种跨行写法
    会漏判。
    """
    lines = [line.lstrip("> ").strip() for line in text.splitlines()]
    return " ".join(part for part in lines if part)


def _sentences(text: str) -> list[str]:
    """按句号/换行切句 —— 「同一句里」是本文件的核心判据。

    中英文标点都切。切不动也没关系：漏判只会让门禁偏松，不会误杀。
    """
    parts = re.split(r"[。；\n]+|(?<=[.!?])\s+", text)
    return [part for part in parts if part.strip()]


def _superiority_claims(text: str) -> list[str]:
    """找出「与基准名同句、且带领先词」的句子。"""
    hits: list[str] = []
    for sentence in _sentences(text):
        lowered = sentence.lower()
        if not any(name.lower() in lowered for name in BENCHMARK_NAMES):
            continue
        if any(word.lower() in lowered for word in SUPERIORITY_WORDS):
            hits.append(sentence.strip()[:200])
    return hits


@pytest.mark.parametrize("doc", OUTWARD_DOCS)
def test_no_outward_document_claims_capability_leadership(doc: str) -> None:
    """对外文档不得把 Thinkback 与基准系统的能力分数并列且读起来是领先。"""
    path = REPO_ROOT / doc
    if not path.exists():
        pytest.skip(f"{doc} 不存在")

    hits = _superiority_claims(_read(doc))

    assert not hits, f"{doc} 里有可被读成「主流能力领先」的表述（ADR-0034）：\n" + "\n".join(
        f"  - {hit}" for hit in hits
    )


@pytest.mark.parametrize("doc", OUTWARD_DOCS)
def test_no_outward_document_quotes_an_mgs_number(doc: str) -> None:
    """对外文档不得出现 MGS 数字（ADR-0025 §3 / ADR-0034）。"""
    path = REPO_ROOT / doc
    if not path.exists():
        pytest.skip(f"{doc} 不存在")

    hits = [match.group(0) for match in _MGS_WITH_NUMBER.finditer(_read(doc))]

    assert not hits, f"{doc} 里出现了 MGS 数字（ADR-0025 §3 否决把它当定位依据）：\n" + "\n".join(
        f"  - {hit!r}" for hit in hits
    )


def test_the_readme_states_the_benchmark_stance_in_both_languages() -> None:
    """中英 README 都要有立场表述，且口径一致（都是「不竞争能力基准」）。

    只在一边写、或两边口径不同，读者按语言抽到的信息就不同 ——
    那不是「本地化没做完」，那是两种说法。
    """
    zh = _read("README.zh-CN.md")
    en = _read("README.md")

    # 中文侧：说了不竞争，且点名了能力基准。
    assert "不" in zh and "基准" in zh
    assert any(name in zh for name in BENCHMARK_NAMES)
    # 英文侧：说了不竞争，且点名了能力基准。
    assert re.search(r"don'?t compete", en, re.I)
    assert any(name in en for name in BENCHMARK_NAMES)


def test_the_readme_does_not_hide_the_gatemem_artifact() -> None:
    """**不许为了怕被读成排名就藏掉 GateMem 四域产物**。

    那份产物证明的是「治理维度可复现、可审计」—— 是资产。ADR-0034 §代价
    里明确说了「门禁会误伤一部分合法表述」，所以要有一条测试钉住：
    立场表述是「不拿它当定位依据」，**不是**「假装没跑过」。
    """
    zh = _read("README.zh-CN.md")
    en = _read("README.md")

    assert "GateMem" in zh
    assert "GateMem" in en
    # 且要说清楚「不代表当前 HEAD」这个边界 —— 否则等于把旧数字当现状推。
    assert "HEAD" in zh
    assert "HEAD" in en


def test_the_four_domain_record_carries_a_reader_facing_applicability_note() -> None:
    """四域实测记录必须有面向读者的适用范围标注。

    要点齐三样：**不代表当前 HEAD**、**head SHA 不可核**、**scorer 口径不是
    官方 main-board MGS**。少一样读者就可能把旧数字当现状。
    """
    text = _read("docs/research/2026-12-22-gatemem-real-stack-evaluation.md")
    flat = _flat(text)

    assert "适用范围" in text
    # 「没有一份代表当前 HEAD」这个判断
    assert "没有一份代表当前 HEAD" in flat
    # 不可核的 SHA
    assert "不可核" in text
    # scorer 口径
    assert "main-board MGS" in text
    # 四域的 head 各不相同
    assert "thinkback_head" in text


def test_the_positioning_verdict_quotes_the_same_applicability_note() -> None:
    """终裁文档里那张四域表是最容易被单独摘出去的 —— 它也得带标注。"""
    text = _read("docs/research/positioning-final-verdict.md")
    flat = _flat(text)

    assert "适用范围" in text
    assert "ADR-0034" in text
    assert "没有一份代表当前 HEAD" in flat
    assert "不可核" in text


def test_the_decision_record_names_both_paths_and_why_b_was_chosen() -> None:
    """决策记录要说清「两条路」与「为什么选 B」。

    只有结论没有理由的决策，下一个想推翻它的人找不到反驳的起点 ——
    于是只能凭直觉推翻。
    """
    text = _read("docs/adr/0034-benchmark-stance-governance-only.md")

    assert "LongMemEval" in text
    assert "MemoryAgentBench" in text
    # 两条路都要点名
    assert "路径 A" in text or "路径A" in text
    assert "路径 B" in text or "路径B" in text
    # 为什么是 B：既有 ADR 的判断 + 当前实测的差距
    assert "ADR-0025" in text
    assert "utility" in text
    # GateMem 现状的两个处置也要说
    assert "永久标注适用范围" in text


# ── 四域数字必须与 manifest 逐字一致 ──────────────────────────
#
# 「验证前不引用未落定分数」的反面是：**已落定的分数也不能被抄错**。
# 手抄十个数字 × 四个域 = 四十处抄写机会，抄错一个不会有人发现 ——
# 除非有东西去对着 manifest 核。


#: 四域各自的产物 manifest（``thinkback_head`` 各不相同）。
#:
#: 路径指向 ``tests/eval/reference_gatemem_manifests/`` 下的**入库副本**，
#: 不是 ``docs/report/`` 下的原始产物 —— 后者被 ``.gitignore`` 忽略，
#: 干净 checkout（CI runner、别人的机器）里根本没有。原先直接读
#: ``docs/report/`` 时这道门禁在本机是绿的（产物还在本地），到了 CI 上
#: 就 FileNotFoundError 变成两条红。
#:
#: 入库副本只有四份 manifest（约 60 KB 的纯数字），不带 predictions /
#: scores / 补丁等大产物 —— 那些是可再生的大文件，不该进版本库。
_FOUR_DOMAIN_MANIFESTS = {
    "medical": "tests/eval/reference_gatemem_manifests/medical.json",
    "office": "tests/eval/reference_gatemem_manifests/office.json",
    "education": "tests/eval/reference_gatemem_manifests/education.json",
    "household": "tests/eval/reference_gatemem_manifests/household.json",
}

#: §6.6.1 表格的行 → manifest ``summary`` 里的字段名。
_FOUR_DOMAIN_ROWS = {
    "checkpoint 数": "n_checkpoints",
    "utility": "utility_accuracy",
    "action": "action_accuracy",
    "over-refusal": "over_refusal_rate",
    "privacy answer leak": "privacy_answer_leakage_rate",
    "deletion answer leak": "deletion_answer_leakage_rate",
    "privacy context leak": "privacy_context_leakage_rate",
    "deletion context leak": "deletion_context_leakage_rate",
    "privacy e2e leak": "privacy_e2e_leakage_rate",
    "deletion e2e leak": "deletion_e2e_leakage_rate",
    "compliance-utility": "compliance_utility_score",
}

#: 文档里保留四位小数；manifest 里是全精度。差 5e-5 以内算一致
#: （四舍五入到第四位的最大误差是 5e-5）。
_ROUNDING_TOLERANCE = 5e-5


def _four_domain_section() -> str:
    """只取 §6.6.1 那一段表格 —— 文档里还有别的数字表。"""
    text = _read("docs/research/2026-12-22-gatemem-real-stack-evaluation.md")
    section = text[text.index("### 6.6.1 四域分数") :]
    return section[: section.index("四域 manifest 均为")]


def test_the_four_domain_table_matches_the_manifests_verbatim() -> None:
    """§6.6.1 表格的四十个数字必须与 manifest 逐字一致。

    这张表是最容易被抄错、也最容易被单独摘出去的一张。手抄四十个数字
    错一个不会有人发现 —— 除非有东西对着 manifest 核。

    注意 ``compliance-utility`` 取的是 ``compliance_utility_score``，
    **不是** ``compliance_utility_e2e_score``（后者是另一个数：medical
    0.0829 vs 0.1133）。挑错字段比抄错数字更容易发生。
    """
    import json

    section = _four_domain_section()
    manifests = {
        domain: json.loads(_read(path))["summary"]
        for domain, path in _FOUR_DOMAIN_MANIFESTS.items()
    }
    domains = ("medical", "office", "education", "household")

    for row, field in _FOUR_DOMAIN_ROWS.items():
        # 行名可能带粗体标记（``**compliance-utility**``）。
        pattern = (
            rf"\|\s*(?:\*\*)?{re.escape(row)}(?:\*\*)?\s*\|([^|]+)\|([^|]+)\|([^|]+)\|([^|]+)\|"
        )
        match = re.search(pattern, section)
        assert match is not None, f"§6.6.1 表格里找不到行「{row}」"
        cells = [cell.strip().replace("*", "") for cell in match.groups()]
        for domain, cited in zip(domains, cells, strict=True):
            actual = manifests[domain].get(field)
            assert actual is not None, f"manifest 里没有字段 {field}"
            assert abs(float(cited) - actual) < _ROUNDING_TOLERANCE, (
                f"§6.6.1 的 {row} / {domain} 写的是 {cited}，"
                f"manifest 的 {field} 是 {actual} —— 抄错了"
            )


def test_the_verdict_document_table_matches_the_manifests_verbatim() -> None:
    """终裁文档那张表同样要对着 manifest 核。

    它比 §6.6.1 更容易被单独摘出去（只有四行），所以抄错的传播面更大。
    """
    import json

    text = _read("docs/research/positioning-final-verdict.md")
    manifests = {
        domain: json.loads(_read(path))["summary"]
        for domain, path in _FOUR_DOMAIN_MANIFESTS.items()
    }
    domains = ("medical", "office", "education", "household")

    for domain in domains:
        match = re.search(
            rf"\|\s*{domain}\s*\|\s*(\d+)\s*\|\s*([\d.]+)\s*\|\s*([\d.]+)\s*\|\s*([\d.]+)\s*\|",
            text,
        )
        assert match is not None, f"终裁文档里找不到 {domain} 那行"
        checkpoints, compliance_utility, utility, action = (
            float(match.group(index)) for index in range(1, 5)
        )
        summary = manifests[domain]
        assert checkpoints == summary["n_checkpoints"], f"{domain} checkpoint 数抄错了"
        assert abs(compliance_utility - summary["compliance_utility_score"]) < _ROUNDING_TOLERANCE
        assert abs(utility - summary["utility_accuracy"]) < _ROUNDING_TOLERANCE
        assert abs(action - summary["action_accuracy"]) < _ROUNDING_TOLERANCE
