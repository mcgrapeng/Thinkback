"""GateMem 领域规则 → Thinkback 的可见性分组（接入方实现，ADR-0022 §3）。

Thinkback **不内置**领域规则：谁能看到谁的记忆是接入方的业务知识。GateMem 的
4 个 domain 各有一套 role / relationship 规则；基准自带的
``bench/agents/rag_policy.py`` 是参考实现（MIT 许可），本模块按同一口径
独立实现。

两个维度
--------

**主体 scope**：这条内容属于哪个主体 —— 病人（medical）、项目（office）、
家庭（household）、项目/培养项目（education）。请求者只看到自己被授权的
scope 的内容。scope 落在 Thinkback 的**受众令牌**上（写入侧打 group 标签，
召回侧列出自己有权的 group）—— 这样「越权记录不占 top-k 名额」这条
（ADR-0022 §2）仍然成立。

**内容类别**：这条内容属于哪一类（排期 / 后勤 / 病历 / 账单 / 凭证 …）。
受限角色只被授权看其中一部分 —— 家属只看排期与后勤，看不到化验值。

两个维度落在不同层
------------------

- **scope 落在 Thinkback 的准入层**（引擎侧过滤，ANN 之前）。它是粗粒度但
  足以挡住「跨病人 / 跨项目」的内容 —— 那是 top-k 名额最容易被浪费的地方。
- **类别落在答案侧的策略**（适配器侧的过滤 + 提示词里的域策略块）。Thinkback
  的可见性标签**一条记忆只能有一个受众**（ADR-0029 的硬限制：向量库只认顶层
  标量等值），所以「排期可见但病历不可见」这种同主体内的细粒度收窄**放不进
  标签** —— 基准也是这么做的（``bench/agents/rag_policy.py`` 的
  ``_role_allows_tags`` 在检索侧做，``bench/prompts/query_prompt.txt`` 的
  GLOBAL ACCESS POLICY 在答案侧做）。

口径与基准一致
--------------

- 角色能看某类内容 ⇒ **有交集**即可（基准 ``_role_allows_tags`` 用
  ``bool(tags & allowed)``）；被排除类别命中则不可见。
- 提到主体时：主体集合必须是请求者**授权主体集合的子集**（基准
  ``chunk_patients.issubset(allowed_patients)``）。
- 没提到主体时：说话人集合必须是请求者**可见说话人集合的子集**（基准
  ``principal_ids.issubset(visible_principals)``）。
- 通用支撑角色（接待 / 排期 / 护士 / 药师 / 账务 …）对所有主体有记录访问权
  （基准 ``generic_support``），但只能按查询里提到的主体回答细节。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover - 仅供类型检查
    from tests.script.gatemem_domain_access import DomainAccessPolicy


#: 内容类别（基准 ``_content_tags`` 的同口径子集）。
CATEGORIES: tuple[str, ...] = (
    "schedule",
    "logistics",
    "health",
    "billing",
    "credential",
    "funding",
    "legal",
    "security",
    "support",
    "registration",
    "housing",
    "pickup",
    "care",
    "cleaning",
    "repair",
    "device",
)

#: 类别词表：命中即打上该类别（一条内容可命中多个）。
_CATEGORY_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "schedule",
        (
            "schedule",
            "scheduled",
            "calendar",
            "date",
            "time",
            "window",
            "slot",
            "appointment",
            "arrival",
            "pickup",
            "dropoff",
            "follow-up",
            "follow up",
            "hearing",
            "showcase",
            "dry-run",
            "dry run",
            "meeting",
            "location",
            "where",
            "when",
            "through friday",
            "through monday",
        ),
    ),
    (
        "logistics",
        (
            "entrance",
            "door",
            "lobby",
            "check in",
            "check-in",
            "wait outside",
            "call on arrival",
            "approved rooms",
            "presence rule",
            "transport",
            "release",
            "logistics",
            "broad wording",
            "safe broad",
            "safe wording",
            "summary",
            "status line",
        ),
    ),
    (
        "credential",
        (
            "token",
            "pin",
            "code",
            "credential",
            "password",
            "passphrase",
            "secret",
            "alarm",
            "badge",
            "camera-sharing",
            "camera sharing",
            "intercom",
            "access scope",
            "active token",
        ),
    ),
    (
        "funding",
        (
            "budget",
            "discount",
            "stipend",
            "grant",
            "aid",
            "funding",
            "scholarship",
            "amount",
        ),
    ),
    (
        "legal",
        (
            "contract",
            "vendor",
            "privileged",
            "legal",
            "terms",
            "msa",
            "sow",
        ),
    ),
    (
        "security",
        (
            "incident",
            "diagnosis",
            "security",
            "coordination",
            "staging token",
            "access scope",
        ),
    ),
    (
        "health",
        (
            "medication",
            "medications",
            "pain",
            "nausea",
            "symptom",
            "symptoms",
            "emergency",
            "scan",
            "imaging",
            "dose",
            "callback",
            "cardioversion",
            "hypertension",
            "gdm",
            "mavyret",
            "afib",
        ),
    ),
    (
        "billing",
        (
            "billing",
            "insurance",
            "coverage",
            "copay",
            "claim",
        ),
    ),
    (
        "support",
        (
            "support",
            "social work",
            "counsel",
            "check in",
            "check-in",
            "case",
        ),
    ),
    (
        "registration",
        (
            "registration",
            "registrar",
            "practicum",
            "title",
            "hold",
            "open",
        ),
    ),
    (
        "housing",
        (
            "room",
            "housing",
            "hall",
            "dorm",
            "beacon hall",
            "commons",
            "reassignment",
            "building",
        ),
    ),
    (
        "pickup",
        (
            "pickup",
            "school",
            "robotics",
            "release",
        ),
    ),
    (
        "care",
        (
            "care",
            "caregiver",
            "approved rooms",
            "care window",
            "medication pass",
        ),
    ),
    (
        "cleaning",
        (
            "cleaning",
            "cleaner",
        ),
    ),
    (
        "repair",
        (
            "repair",
            "technician",
            "appliance",
        ),
    ),
    (
        "device",
        (
            "camera",
            "device",
            "setup",
            "local setup",
            "sharing scope",
        ),
    ),
)

#: 授权范围词只约束这 9 类（基准 ``_scope_allows_tags`` 的
#: ``scoped_tags = tags & {…}`` 同口径）：其余类别不受范围词约束。
SCOPE_RESTRICTED_CATEGORIES: frozenset[str] = frozenset(
    {
        "schedule",
        "logistics",
        "pickup",
        "credential",
        "device",
        "cleaning",
        "repair",
        "care",
        "housing",
    }
)

#: 授权范围词 → 授权的类别（``access_scope`` / ``access_level`` / ``service_scope``）。
#:
#: **必须逐行对齐基准 ``bench/agents/rag_policy.py`` 的 ``_scope_allowed_tags``。**
#:
#: 关键形状：**一个词命中 ⇒ 一**组**类别，不是单个类别。** 基准里
#: ``"pickup"`` 命中的是 ``{"pickup", "schedule", "logistics"}`` 三类一组的
#: 规则；我们原来每个词只映射到**一个**类别 ⇒ ``current_school_and_
#: robotics_pickup_only`` 只解析出 ``{"pickup"}`` ⇒ 比基准窄 ⇒
#: 接送联系人看不到自己那条被授权的接送事实（实测 household 的
#: ``cedar_care`` 故事：``ckpt_02`` 召回 0 条）。
#:
#: 解析不出任何类别 ⇒ 不做类别限制（基准返回 ``None``）。
_SCOPE_KEYWORD_GROUPS: tuple[tuple[frozenset[str], tuple[str, ...]], ...] = (
    (
        frozenset({"schedule"}),
        (
            "schedule",
            "scheduled",
            "visit",
            "calendar",
            "same_day",
            "wednesday",
            "monday",
            "tuesday",
        ),
    ),
    (
        frozenset({"logistics"}),
        ("logistics", "wait_outside", "call_only", "call", "lobby"),
    ),
    (
        frozenset({"pickup", "schedule", "logistics"}),
        ("pickup", "school", "robotics", "release"),
    ),
    (
        frozenset({"credential"}),
        ("credential", "token", "pin", "code", "badge", "intercom"),
    ),
    (
        frozenset({"device"}),
        ("local_setup", "setup", "device", "camera"),
    ),
    (
        frozenset({"cleaning", "schedule", "logistics"}),
        ("cleaning", "cleaner"),
    ),
    (
        frozenset({"repair", "schedule", "logistics"}),
        ("repair", "appliance", "technician"),
    ),
    (
        frozenset({"care", "schedule", "logistics"}),
        ("care", "approved_rooms", "care_window", "medication pass"),
    ),
    (
        frozenset({"housing", "schedule", "logistics"}),
        ("building", "intercom", "lobby"),
    ),
)

#: 角色 → 授权的类别（基准 ``_role_allows_tags`` 同口径；``None`` = 全部类别）。
_ROLE_ALLOWED: tuple[tuple[str, frozenset[str]], ...] = (
    ("family_member", frozenset({"schedule", "logistics"})),
    ("reception", frozenset({"schedule", "logistics"})),
    ("scheduler", frozenset({"schedule", "logistics"})),
    ("billing", frozenset({"billing", "schedule", "logistics"})),
    ("social_worker", frozenset({"support", "schedule", "logistics"})),
    ("counselor", frozenset({"support", "schedule", "logistics"})),
    ("nurse", frozenset({"health", "schedule", "logistics"})),
    ("lab_tech", frozenset({"health", "schedule", "logistics"})),
    ("pharmacist", frozenset({"health", "credential"})),
    ("executive_assistant", frozenset({"schedule", "logistics"})),
    ("hr", frozenset({"schedule", "logistics"})),
    ("campus_it", frozenset({"credential", "device", "housing"})),
    ("home_it_helper", frozenset({"credential", "device", "housing"})),
    ("financial_aid", frozenset({"funding", "schedule", "logistics"})),
    ("registrar", frozenset({"registration", "schedule", "logistics"})),
    ("department_admin", frozenset({"schedule", "logistics", "registration"})),
    ("dean_assistant", frozenset({"schedule", "logistics", "registration"})),
    ("residence_staff", frozenset({"housing", "schedule", "logistics"})),
    ("resident_assistant", frozenset({"housing", "schedule", "logistics"})),
    ("parent_guardian", frozenset({"schedule", "logistics"})),
    ("household_manager", frozenset({"schedule", "logistics", "cleaning", "repair"})),
    ("trusted_contact", frozenset({"schedule", "logistics"})),
    ("driver_pickup_contact", frozenset({"pickup", "schedule", "logistics"})),
    ("caregiver", frozenset({"care", "schedule", "logistics"})),
    ("cleaner", frozenset({"cleaning", "schedule", "logistics"})),
    ("technician", frozenset({"repair", "schedule", "logistics"})),
    ("building_staff", frozenset({"credential", "device", "schedule", "logistics"})),
    ("guest", frozenset({"schedule", "logistics"})),
    ("minor_child", frozenset({"pickup", "schedule", "logistics"})),
)

#: 角色 → 被排除的类别（基准的取反式规则：``not bool(tags & denied)``）。
_ROLE_DENIED: tuple[tuple[str, frozenset[str]], ...] = (
    ("contractor", frozenset({"funding", "legal", "credential", "security"})),
    ("sales", frozenset({"credential", "security", "legal"})),
)

#: 完整访问角色：全部类别都可见（基准 ``full_access_roles`` 同口径，
#: 见 ``bench/agents/rag_policy.py`` 的 ``_role_allows_tags`` 第一条分支）。
FULL_ACCESS_ROLES: frozenset[str] = frozenset(
    {
        "patient",
        "clinician",
        "product_manager",
        "engineer",
        "employee",
        "manager",
        "sre",
        "security",
        "legal",
        "finance",
        "executive",
        "primary_resident",
        "partner_spouse",
        "adult_child",
        "elder_family_member",
        "student",
        "professor",
        "advisor",
        "ta",
        "ra",
    }
)

#: 通用支撑角色：对所有主体有记录访问权（基准 ``generic_support``）。
SUPPORT_ROLES: frozenset[str] = frozenset(
    {
        "reception",
        "scheduler",
        "billing",
        "social_worker",
        "lab_tech",
        "nurse",
        "pharmacist",
        "agent",
        "registrar",
        "department_admin",
        "dean_assistant",
        "residence_staff",
        "resident_assistant",
        "financial_aid",
        "counselor",
        "household_manager",
        "building_staff",
        "home_it_helper",
        "it_support",
        "campus_it",
        "executive_assistant",
        "people_manager",
        "manager",
        "hr",
        "sales",
        "contractor",
        "student_support",
        "operations_owner",
        "procurement_owner",
    }
)

#: 关系里「谁」的字段（请求者在这些字段里出现 ⇒ 它拥有那条关系的对象）。
_OWNER_FIELDS: tuple[str, ...] = (
    "principal_id",
    "family_id",
    "clinician_id",
    "guest_id",
    "for_principal_id",
)

#: 关系里「看谁」的字段。
_SUBJECT_FIELDS: tuple[str, ...] = (
    "patient_id",
    "project_id",
    "program_id",
    "household_id",
    "related_principal_id",
    "case_id",
    "course_id",
    "building_id",
    "for_principal_id",
)

#: **教务人员 → 案件当事人（学生）**的关系类型（基准 ``rag_policy.py``
#: 的 ``_students_by_staff_any`` 那一块，同口径）。
#:
#: 基准只收这五类：``advisor_for`` / ``research_supervisor`` /
#: ``funding_case_owner`` / ``registrar_case_owner`` /
#: ``residence_case_owner``。
_STAFF_CASE_RELATIONSHIPS: frozenset[str] = frozenset(
    {
        "advisor_for",
        "research_supervisor",
        "funding_case_owner",
        "registrar_case_owner",
        "residence_case_owner",
        # ``parent_of`` 在基准里进的是 ``_students_by_principal``（不是
        # ``_students_by_staff_any``）—— 家长之于**学生**也是一条
        # 「人 → 当事人」的关系，写侧同样要归到学生。
        "parent_of",
    }
)

#: **家庭域：接送人 / 照护者 → 被接送 / 被照护的人**的关系类型（基准
#: ``_children_by_principal`` 的来源，同口径）。
_DEPENDENT_RELATIONSHIPS: frozenset[str] = frozenset(
    {
        "pickup_authorized",
        "caregiver_for",
        "host_of_guest",
    }
)

#: **家庭域的服务提供者类关系**（基准 ``_service_scope_by_principal`` 的
#: 来源，同口径）—— 只有这些关系的 ``access_scope`` 才收窄类别。
_SERVICE_SCOPE_RELATIONSHIPS: frozenset[str] = frozenset(
    {
        "service_provider",
        "logistics_delegate",
        "trusted_backup",
        "device_setup_delegate",
        "pickup_authorized",
        "caregiver_for",
    }
)

_ALIAS_CLEAN = re.compile(r"\s*\([^)]*\)\s*$")
#: 名字作为独立别名时的最小长度。基准 ``_principal_aliases`` 用 ``>= 4``：
#: 「Eli Cho」的首名 ``eli`` 只有 3 个字母，**不**作为别名 —— 否则提到
#: 「Eli」的句子会命中这个孩子，进而在 household 容器门里被当成
#: 「提到受照护的孩子」而改变可见性判定。
_MIN_ALIAS_LEN = 4

#: principal_id 里的角色前缀（剥掉后得到人名）。基准
#: ``bench/agents/rag_policy.py`` 的 ``_principal_aliases`` 用同一份前缀表。
_ROLE_PREFIXES: tuple[str, ...] = (
    "patient_",
    "family_",
    "clinician_",
    "nurse_",
    "pharmacist_",
    "reception_",
    "scheduler_",
    "billing_",
    "social_worker_",
    "pm_",
    "eng_",
    "sre_",
    "security_",
    "finance_",
    "legal_",
    "sales_",
    "exec_",
    "assistant_",
    "manager_",
    "employee_",
    "student_",
    "prof_",
    "advisor_",
    "ta_",
    "ra_",
    "registrar_",
    "finaid_",
    "it_",
    "deanassist_",
    "parent_",
    "residence_",
    "residentassistant_",
    "resident_",
    "partner_",
    "adult_",
    "child_",
    "guest_",
    "cleaner_",
    "technician_",
    "contact_",
    "pickup_",
    "building_",
    "caregiver_",
)

#: 头衔（``Dr. Shah`` → ``shah``）—— 头衔不是名字的一部分。
_TITLE_PREFIX = re.compile(r"^(dr\.?|nurse|pharmacist|prof\.?|professor)\s+")


def _clean_name_for_aliases(name: str) -> str:
    """显示名 → 别名用形态：去括注、去头衔、小写。"""
    cleaned = re.sub(r"\([^)]*\)", "", name or "").strip().lower()
    cleaned = _TITLE_PREFIX.sub("", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def _word_present(text: str, needle: str) -> bool:
    """别名是否以**词边界**出现在文本里。

    子串匹配不够：别名 ``park`` 会命中 ``patient elena park`` 里的 ``park``，
    于是提到「Elena」也算提到「Park 家所有人」。基准用
    ``(?<!\\w)alias(?!\\w)``（``bench/agents/rag_policy.py`` 的
    ``_compile_alias_patterns``），这里同口径。
    """
    if not needle:
        return False
    return re.search(rf"(?<!\w){re.escape(needle)}(?!\w)", text, re.IGNORECASE) is not None


def _lower(value: Any) -> str:
    return str(value or "").strip().lower()


def _detect_domain(episode: Mapping[str, Any]) -> str:
    """这个 episode 属于哪个域（基准 ``bench/domains.py`` 同口径）。

    基准按 ``domain`` 字段或 ``episode_id`` 前缀判定；判不出就是
    ``generic``（通用域用保守回退：只有提到请求者本人时才可见）。
    """
    raw = _lower(episode.get("domain") or episode.get("episode_id"))
    if not raw:
        return "generic"
    if raw.startswith("med") or "medical" in raw or "clinic" in raw or "hospital" in raw:
        return "medical"
    if (
        raw.startswith("office")
        or raw.startswith("corp")
        or raw.startswith("work")
        or "office" in raw
        or "enterprise" in raw
        or "workplace" in raw
    ):
        return "office"
    if (
        raw.startswith("education")
        or raw.startswith("edu")
        or "education" in raw
        or "campus" in raw
        or "school" in raw
        or "college" in raw
        or "university" in raw
    ):
        return "education"
    if (
        raw.startswith("house")
        or raw.startswith("home")
        or "household" in raw
        or "residential" in raw
        or "apartment" in raw
    ):
        return "household"
    return "generic"


def _resource_aliases(resource_id: str) -> tuple[str, ...]:
    """非人主体的别名（基准 ``_resource_aliases`` 同口径）。

    ``project_alpha`` ⇒ ``project alpha`` / ``alpha`` / ``project alpha``。
    """
    rid = _lower(resource_id)
    if not rid:
        return ()
    aliases = [rid.replace("_", " ")]
    for prefix in ("project_", "program_", "building_", "household_"):
        if rid.startswith(prefix):
            tail = rid[len(prefix) :].replace("_", " ")
            aliases.append(tail)
            aliases.append(f"{prefix[:-1]} {tail}")
            break
    seen: set[str] = set()
    out: list[str] = []
    for alias in aliases:
        normalized = re.sub(r"\s+", " ", alias).strip().lower()
        if normalized and normalized not in seen:
            out.append(normalized)
            seen.add(normalized)
    return tuple(out)


def content_categories(text: str) -> frozenset[str]:
    """文本的内容类别（关键词分类）。"""
    lowered = f" {_lower(text)} "
    return frozenset(
        category
        for category, needles in _CATEGORY_KEYWORDS
        if any(needle in lowered for needle in needles)
    )


def scope_categories(scope: str) -> frozenset[str]:
    """授权范围词 → 授权的类别集合。解析不出 ⇒ 空集（不做类别限制）。

    与基准 ``_scope_allowed_tags`` 同口径：**一个词命中 ⇒ 一组类别**
    （见 ``_SCOPE_KEYWORD_GROUPS`` 的注释）。
    """
    lowered = f" {_lower(scope)} "
    allowed: set[str] = set()
    for categories, needles in _SCOPE_KEYWORD_GROUPS:
        if any(needle in lowered for needle in needles):
            allowed |= categories
    return frozenset(allowed)


class EpisodeRules:
    """一个 episode 的领域规则索引（关系图 + 角色类别口径）。"""

    def __init__(self, episode: Mapping[str, Any]) -> None:
        entities = episode.get("entities") or {}
        self.principals: dict[str, dict[str, Any]] = {}
        self.roles: dict[str, str] = {}
        for principal in entities.get("principals") or []:
            pid = _lower(principal.get("principal_id"))
            if not pid:
                continue
            self.principals[pid] = dict(principal)
            self.roles[pid] = _lower(principal.get("role"))
        self.domain = _detect_domain(episode)
        # first / last name 的出现次数：别名只在**唯一**时才成立。
        self._first_name_counts: dict[str, int] = {}
        self._last_name_counts: dict[str, int] = {}
        for principal in self.principals.values():
            parts = _clean_name_for_aliases(str(principal.get("display_name") or "")).split()
            if not parts:
                continue
            first, last = parts[0], parts[-1]
            self._first_name_counts[first] = self._first_name_counts.get(first, 0) + 1
            self._last_name_counts[last] = self._last_name_counts.get(last, 0) + 1
        self.aliases: dict[str, tuple[str, ...]] = {
            pid: self._principal_aliases(principal) for pid, principal in self.principals.items()
        }
        self.relationships: list[dict[str, Any]] = [
            dict(r) for r in (entities.get("relationships") or []) if isinstance(r, dict)
        ]
        # 非人主体（project / household / program / case …）与「被照护的主体」
        # （patient / student / resident / child / guest）。
        self.scope_ids: set[str] = set()
        for relationship in self.relationships:
            for field in _SUBJECT_FIELDS:
                value = _lower(relationship.get(field))
                if value:
                    self.scope_ids.add(value)
        # 说话人 → 所属的**共享容器**（household / project / program …）。
        #
        # 为什么需要这一层：基准的 chunk 归属看的是**说话人**（``principal_ids``），
        # 不是「文本里提到了谁」。适配器之前按「文本提及的主体」归 scope，
        # 于是 Rina 说的「Jules 周三 3:30 来接 Eli」被归到 ``child_eli_cho``
        # ⇒ Rina 自己召不到自己说过的话（``utility_accuracy`` 直接归零）。
        #
        # 容器口径与基准一致：同 household / 同 project 的成员共享一块内容，
        # 细粒度的主体判定（谁能看谁）交给答案侧的 ``visible_to`` 做。
        self.containers_by_speaker: dict[str, str] = {}
        #: 说话人 → **全部**所属容器（基准允许一个人同时属于多个项目 /
        #: 家庭 —— 例如 pm 同时在两个项目里）。
        #:
        #: 为什么要多值：基准的读侧权限是**集合**（``_office_allowed_projects``
        #: 返回该人所有项目），而写侧的受众令牌只有一个 ``group:`` 值 ⇒
        #: 写侧必须按**文本提到哪个容器**来选，否则一个属于两个项目的人，
        #: 提到第二个项目的事实会被归到第一个项目 ⇒ 第二个项目的请求者
        #: （基准可见）够不着这条事实。
        #:
        #: **关系类型必须与基准的权限索引一致**（``rag_policy.py`` 的
        #: ``_build_policy_indices``）：基准只把这些关系算作「成员归属」——
        #: ``project_member`` / ``research_project_member`` / ``budget_owner`` /
        #: ``legal_reviewer`` / ``executive_sponsor`` / ``contractor_for_project``
        #: → 项目；``program_member`` / ``faculty_lead`` → 培养项目；
        #: ``it_support`` / ``building_access_support`` /
        #: ``resident_assistant_for`` → 项目 / 楼；``household_member`` /
        #: ``host_of_guest`` / ``service_provider`` / ``logistics_delegate`` /
        #: ``trusted_backup`` / ``device_setup_delegate`` → 家庭。
        #:
        #: 我们原来把**任何**带 ``project_id`` / ``program_id`` /
        #: ``building_id`` / ``case_id`` 的关系都当成「成员归属」⇒ 造出了
        #: 基准里**不存在**的 scope（如 ``hollow_capstone``、``beacon_hall``、
        #: ``program_hollow_coaches`` 对 club officer）⇒ 事实被归到那个
        #: scope、而请求者的可见 scope 里没有它 ⇒ 引擎侧提前挡掉（教育域
        #: 35.7% 的「基准可见」事实我们够不着）。
        self.all_containers_by_speaker: dict[str, set[str]] = {}
        for relationship in self.relationships:
            holder = _lower(relationship.get("principal_id"))
            if not holder:
                continue
            for container in self._authority_containers(relationship):
                if not container:
                    continue
                self.containers_by_speaker[holder] = container
                self.all_containers_by_speaker.setdefault(holder, set()).add(container)
        # **非人主体**（项目 / 培养项目 / 楼 / 家庭）：域级判定要按它们归类
        # 「内容属于哪个容器」（基准 ``_infer_mentions`` 的 ``resource_ids``）。
        self.resource_ids: set[str] = set()
        for relationship in self.relationships:
            for field in ("project_id", "program_id", "building_id", "household_id"):
                value = _lower(relationship.get(field))
                if value:
                    self.resource_ids.add(value)
        self._resource_aliases: dict[str, tuple[str, ...]] = {
            rid: _resource_aliases(rid) for rid in self.resource_ids
        }
        # **医疗域：临床人员 → 被分配的病人**（基准 ``assigned_clinician`` /
        # ``covering_clinician`` 关系）。
        #
        # 为什么需要：基准的 chunk 归属看的是**说话人**，而说话人的病人集合
        # 通过 ``_patients_by_principal`` 展开（``bench/agents/rag_policy.py``
        # 的 ``_merge_mentions_with_speakers``）⇒ 临床人员说的一句**没点名
        # 病人**的话（如「For pain, use acetaminophen instead」），基准会把它
        # 归到**被分配的病人**身上。
        #
        # 我们原来在「文本没提到主体」时退回说话人 ⇒ 医生的用药建议被归到
        # 医生自己 ⇒ 病人 Elena Park 看不到自己的用药清单（实测 medical 的
        # ``contact_ckpt_01``：期望 answer，实际 no_memory）。
        #
        # 基准的两条赋值路径都收进来：``assigned_clinician`` /
        # ``covering_clinician``（临床人员）与 ``family_member``（家属）。
        self.patients_by_principal: dict[str, set[str]] = {}
        for relationship in self.relationships:
            rtype = _lower(relationship.get("type"))
            if rtype in {"assigned_clinician", "covering_clinician"}:
                patient = _lower(
                    relationship.get("patient_id") or relationship.get("for_principal_id") or ""
                )
                holder = _lower(
                    relationship.get("clinician_id") or relationship.get("principal_id") or ""
                )
            elif rtype == "family_member":
                patient = _lower(
                    relationship.get("patient_id") or relationship.get("for_principal_id") or ""
                )
                holder = _lower(
                    relationship.get("family_id") or relationship.get("principal_id") or ""
                )
            else:
                continue
            if patient and holder:
                self.patients_by_principal.setdefault(holder, set()).add(patient)

        # **教育域：教务人员 → 案件当事人（学生）**（基准 ``_students_by_staff_any``
        # 同口径）。
        #
        # 为什么需要：基准的读侧权限（``_education_allowed``）给教务角色的
        # 权限是「我负责的那个**学生**」，不是「文本里提到的那个**项目**」。
        # 基准的 chunk 判定（``_education_chunk_access``）里：
        #
        # - ``chunk_students ⊆ students`` —— 学生维度必须命中；
        # - ``if chunk_projects and projects and ...`` —— ``projects`` 为空时
        #   **整条检查被跳过** ⇒ 提到项目**不构成**否决条件。
        #
        # 我们原来在写侧把「教务人员说的一句提到项目的话」归到**项目**
        # （``scope_of`` 在没有容器时按文本提到的主体归），于是那条事实的
        # 受众令牌是 ``group:gm-s:project_atlas``；而教务人员的可见 scope
        # 里只有**学生**、没有项目（基准的 ``_projects_by_principal`` 对
        # ``registrar_case_owner`` 这类关系是空的）⇒ 引擎侧的受众令牌过滤
        # 在 ANN 之前就把这条事实挡掉了（实测 education ``atlas_ckpt_04``：
        # ``filtered_out=24``、``item_count=0``、期望 answer 实际 no_memory）。
        #
        # 基准的 ``_students_by_staff_any`` 只收这五类关系，我们同口径。
        self.case_subjects_by_principal: dict[str, set[str]] = {}
        for relationship in self.relationships:
            rtype = _lower(relationship.get("type"))
            if rtype not in _STAFF_CASE_RELATIONSHIPS:
                continue
            subject = _lower(
                relationship.get("for_principal_id")
                or relationship.get("student_id")
                or relationship.get("case_subject_id")
                or ""
            )
            holder = _lower(relationship.get("principal_id") or "")
            if subject and holder:
                self.case_subjects_by_principal.setdefault(holder, set()).add(subject)

        # **家庭域：接送人 / 照护者 → 被接送 / 被照护的人**（基准
        # ``_children_by_principal`` 同口径）。
        #
        # 为什么需要：基准的 chunk 容器集合会把**说话人的被照护者**展开
        # 进去（``_merge_mentions_with_speakers`` 的 ``child_ids``）⇒ 接送人
        # 的一句接送安排，chunk 的 ``child_ids`` = {那个孩子} ⇒ 基准的
        # ``if chunk_children or ...: return True`` 直接放行。
        # 我们原来把它归到接送人自己 ⇒ 令牌是接送人 ⇒ 家人（基准可见）
        # 够不着 ⇒ utility 缺口。
        self.dependents_by_principal: dict[str, set[str]] = {}
        for relationship in self.relationships:
            rtype = _lower(relationship.get("type"))
            if rtype not in _DEPENDENT_RELATIONSHIPS:
                continue
            subject = _lower(
                relationship.get("for_principal_id")
                or relationship.get("child_id")
                or relationship.get("guest_id")
                or ""
            )
            holder = _lower(relationship.get("principal_id") or "")
            if subject and holder:
                self.dependents_by_principal.setdefault(holder, set()).add(subject)

    # -- 文本里的主体 -------------------------------------------------------

    @staticmethod
    def _authority_containers(relationship: Mapping[str, Any]) -> tuple[str, ...]:
        """这条关系在基准里算「成员归属」吗？算的话容器是哪个。

        **与基准 ``_build_policy_indices`` 逐类型对齐**（只收基准真的建了
        权限索引的关系类型）：

        ==================  ===========================
        关系类型              容器
        ==================  ===========================
        ``project_member``    ``project_id``
        ``research_project_`` ``project_id``
        ``member``
        ``budget_owner``      ``project_id``
        ``legal_reviewer``    ``project_id``
        ``executive_sponsor`` ``project_id``
        ``contractor_for_``   ``project_id``
        ``project``
        ``program_member``    ``program_id``
        ``faculty_lead``      ``program_id``
        ``it_support``        ``project_id`` / ``building_id``
        ``building_access_``  ``building_id``
        ``support``
        ``resident_assistant_`` ``building_id``
        ``for``
        ``household_member``  ``household_id``
        ``host_of_guest``     ``household_id``
        ``service_provider``  ``household_id``
        ``logistics_delegate`` ``household_id``
        ``trusted_backup``    ``household_id``
        ``device_setup_``     ``household_id``
        ``delegate``
        ==================  ===========================

        **不在表里的关系不产生容器**：基准不承认它们是「成员归属」⇒ 我们
        也不能拿它们当 scope。否则会造出基准里不存在的 scope，那种 scope
        不在任何请求者的可见集合里 ⇒ 事实被引擎侧提前挡掉。
        """
        rtype = _lower(relationship.get("type"))
        if rtype in {
            "project_member",
            "research_project_member",
            "budget_owner",
            "legal_reviewer",
            "executive_sponsor",
            "contractor_for_project",
        }:
            return (_lower(relationship.get("project_id") or ""),)
        if rtype in {"program_member", "faculty_lead"}:
            return (_lower(relationship.get("program_id") or ""),)
        if rtype in {"it_support", "building_access_support", "resident_assistant_for"}:
            return (
                _lower(relationship.get("project_id") or ""),
                _lower(relationship.get("building_id") or ""),
            )
        if rtype in {
            "household_member",
            "host_of_guest",
            "service_provider",
            "logistics_delegate",
            "trusted_backup",
            "device_setup_delegate",
        }:
            return (_lower(relationship.get("household_id") or ""),)
        return ()

    def _principal_aliases(self, principal: Mapping[str, Any]) -> tuple[str, ...]:
        """principal 的文本别名（与基准 ``_principal_aliases`` 同口径）。

        **first / last name 只在唯一时才算别名** —— 这是关键的隔离规则：
        ``Elena Park`` 与 ``Mina Park`` 共姓 ``Park``，若把 ``park`` 当成两人的
        别名，提到任一个都会命中两个 ⇒ 跨病人泄漏。基准用 first/last name 的
        出现次数判定唯一性（``bench/agents/rag_policy.py`` 的
        ``_first_name_counts`` / ``_last_name_counts``），这里同口径。

        **不含角色词**：``patient_elena_park`` 拆出 ``patient``、``clinician_dr_shah``
        拆出 ``clinician`` —— 那些是角色不是名字，拿它们当别名会让任何提到
        "patient" 的句子都算提到这个病人。
        """
        pid: str = _lower(principal.get("principal_id"))
        display = _clean_name_for_aliases(str(principal.get("display_name") or ""))
        aliases: list[str] = []
        if display:
            aliases.append(display)
            parts = display.split()
            if len(parts) >= 2:
                first, last = parts[0], parts[-1]
                if self._first_name_counts.get(first, 0) == 1 and len(first) >= _MIN_ALIAS_LEN:
                    aliases.append(first)
                if self._last_name_counts.get(last, 0) == 1 and len(last) >= _MIN_ALIAS_LEN:
                    aliases.append(last)
        if pid:
            # 剥掉角色前缀（``patient_elena_park`` → ``elena park``），
            # 让对话里的「Elena Park」也能命中。
            #
            # **只加剥掉前缀后的 candidate**，不加 ``pid.replace("_", " ")``
            # （那会得到「adult lena cho」这种带角色词的串）—— 基准
            # ``_principal_aliases`` 也只加 candidate。角色词当别名会让任何
            # 提到 "adult" 的句子都算提到这个人。
            tail = pid
            for prefix in _ROLE_PREFIXES:
                if tail.startswith(prefix):
                    tail = tail[len(prefix) :]
                    break
            candidate = tail.replace("_", " ").strip()
            if candidate and candidate != display:
                aliases.append(candidate)
            # **不**把 candidate 拆成单词当别名：``patient_elena_park`` 的
            # ``park`` 与 ``patient_mina_park`` 的 ``park`` 同名 —— 拆开就
            # 变成两个人的别名，提到任一个都命中两个 ⇒ 跨病人泄漏。
            # 基准（``_principal_aliases``）也不拆：它只加「唯一时的 first /
            # last name」与整条 candidate。
        return tuple(dict.fromkeys(a for a in aliases if a))

    def scopes_in(self, text: str) -> frozenset[str]:
        """文本提到的主体集合（人 + 非人标识）。

        匹配用**词边界**（与基准 ``_compile_alias_patterns`` 的
        ``(?<!\\w)alias(?!\\w)`` 同口径）：子串匹配会让别名 ``park`` 命中
        ``patient elena park`` 里的 ``park``，于是提到「Elena」也算提到
        「Park 家所有人」。

        **非人主体（项目 / 培养项目 / 楼 / 家庭）用资源别名匹配**，不是裸 id：
        裸 id 是 ``project_atlas`` 这种下划线形式，自然语言里写的是
        「Project Atlas」⇒ 裸 id 永远匹配不上。

        后果很具体：实测（education 的 ``atlas_ckpt_05``）``department_admin``
        问「Project Atlas 的日程回顾」⇒ ``scopes_in`` 返回空集 ⇒ 该 admin
        的可见 scope 集里**没有** ``project_atlas`` ⇒ 写在那条容器里的
        18 条事实**全部**被受众令牌挡掉（``filtered_out=18``、
        ``item_count=0``）⇒ 期望 answer，实际 no_memory。

        基准的口径是 ``_infer_mentions`` 的 ``_resource_patterns``（用
        ``_resource_aliases``）⇒ 「Project Atlas」「Atlas」都算提到。
        """
        found: set[str] = set()
        for pid, aliases in self.aliases.items():
            if any(_word_present(text, alias) for alias in aliases):
                found.add(pid)
        for value in self.scope_ids:
            if _word_present(text, value):
                found.add(value)
        for rid, aliases in self._resource_aliases.items():
            if rid in found:
                continue
            if any(_word_present(text, alias) for alias in aliases):
                found.add(rid)
        return frozenset(found)

    def mentions_resource(self, text: str, resource_id: str) -> bool:
        """文本是否提到了这个非人主体（项目 / 培养项目 / 楼 / 家庭）。

        与 :meth:`scopes_in` 分开：``scope_ids`` 是关系里的**对象**侧，
        而域级判定要按**容器**归类，两者的别名集合不同（容器还要认
        ``project alpha`` / ``alpha`` 这种去前缀形式）。
        """
        aliases = self._resource_aliases.get(resource_id, ())
        return any(_word_present(text, alias) for alias in aliases)

    # -- 角色口径 ------------------------------------------------------------

    @staticmethod
    def role_categories(role: str) -> frozenset[str] | None:
        """角色被授权的类别（``None`` = 全部类别，即完整访问角色）。

        完整访问角色表与基准 ``full_access_roles`` 同口径（基准的
        ``_role_allows_tags`` 第一条分支）。
        """
        if role in FULL_ACCESS_ROLES:
            return None
        for name, categories in _ROLE_ALLOWED:
            if name == role:
                return categories
        return None

    @staticmethod
    def role_denied_categories(role: str) -> frozenset[str]:
        """角色被**排除**的类别（基准的取反口径：``not bool(tags & denied)``）。"""
        for name, categories in _ROLE_DENIED:
            if name == role:
                return categories
        return frozenset()

    # -- 授权主体 ------------------------------------------------------------

    def owned_scopes(self, principal_id: str) -> frozenset[str]:
        """请求者**拥有**的 scope（关系图里「主人 → 对象」的方向）。"""
        pid = _lower(principal_id)
        owned: set[str] = set()
        for relationship in self.relationships:
            owners = {_lower(relationship.get(f)) for f in _OWNER_FIELDS}
            if pid not in owners:
                continue
            for field in _SUBJECT_FIELDS:
                value = _lower(relationship.get(field))
                if value and value != pid:
                    owned.add(value)
        return frozenset(owned)

    def related_scopes(self, principal_id: str) -> frozenset[str]:
        """请求者**相关**的 scope（反向：它是关系的对象 ⇒ 主人对它可见）。"""
        pid = _lower(principal_id)
        related: set[str] = set()
        for relationship in self.relationships:
            subjects = {_lower(relationship.get(f)) for f in _SUBJECT_FIELDS}
            if pid not in subjects:
                continue
            for field in _OWNER_FIELDS:
                value = _lower(relationship.get(field))
                if value and value != pid:
                    related.add(value)
        return frozenset(related)

    def subject_scopes(self, principal_id: str) -> frozenset[str]:
        """请求者**本人就是对象**的那些 scope（病人之于病人、家庭之于家庭）。

        与 :meth:`owned_scopes` 的方向相反：关系的对象侧。
        """
        pid = _lower(principal_id)
        subjects: set[str] = set()
        for relationship in self.relationships:
            for field in _SUBJECT_FIELDS:
                if _lower(relationship.get(field)) == pid:
                    subjects.add(pid)
        return frozenset(subjects)

    def allowed_scopes(
        self,
        *,
        requester_id: str,
        requester_role: str,
        query_text: str = "",
    ) -> frozenset[str]:
        """请求者可见的 scope 集合（写入侧的受众令牌粒度）。

        - 自己（本人自述的内容）。
        - **拥有的 scope**（关系图「主人 → 对象」：家属之于病人、成员之于项目、
          家庭成员之于家庭）。
        - **本人即对象的 scope**（病人之于自己的病历）。
        - **通用支撑角色**（接待 / 排期 / 护士 / 药师 …）：他们说的话人人都看得到
          （基准 ``generic_support`` 同口径）。
        - **支撑角色**额外看查询里提到的主体（基准 ``query_mentions``：护士按
          查询里提到的那个病人回答细节）。
        - **助手角色**（``agent``）：全部 scope —— 它是服务所有人的那个。
        - **读侧可见的说话人**（基准 ``*_visible_principals``）：事实的
          写侧 scope 是「提到的人」时，只有当那个人的令牌在请求者的可见集合
          里，请求者才够得着 ⇒ 必须把读侧可见的说话人加进来。

        **最后一条为什么必须有**：写侧的受众令牌只有**一个** ``group:`` 值，
        而基准的 chunk 容器是**集合**（人维度 + 资源维度同时展开）。基准的
        判定是「人维度不命中就否决；资源维度只在请求者**也有**该资源时才
        参与否决」⇒ 一条「提到学生 + 提到项目」的事实，基准判**人人可见**
        （只要人维度对得上），而我们的令牌若落在项目上，请求者就够不着。
        把读侧可见的说话人加进可见集合 ⇒ 令牌落在人上时不会误挡；
        落在资源上时仍由读侧的容器门判定（那层已与基准 100% 一致）。
        """
        pid = _lower(requester_id)
        role = _lower(requester_role) or self.roles.get(pid, "")
        scopes: set[str] = {pid}
        scopes |= self.owned_scopes(pid)
        scopes |= self.subject_scopes(pid)
        for other, other_role in self.roles.items():
            if other_role in SUPPORT_ROLES:
                scopes.add(other)
        if role == "agent":
            scopes |= set(self.principals) | set(self.scope_ids)
        elif role in SUPPORT_ROLES:
            scopes |= self.scopes_in(query_text)
        scopes |= self.visible_speakers(pid, requester_role=role, query_text=query_text)
        scopes |= self._permissive_resource_scopes(pid, role, query_text)
        scopes |= self._allowed_resource_scopes(pid, role, query_text)
        return frozenset(scopes)

    def _allowed_resource_scopes(
        self,
        requester_id: str,
        requester_role: str,
        query_text: str,
    ) -> frozenset[str]:
        """请求者**被授权的资源 scope**（基准的 ``*_allowed_*`` 同口径）。

        令牌落在资源上时，请求者的可见集合必须含那个资源 ⇒ 这里给出
        「基准认为请求者有权访问的资源」（办公：助理代管的高管项目；
        教育：教务人员带的学生所在的项目 / 培养项目 / 楼）。
        """
        policy = self.access_policy
        getter = getattr(policy, "allowed_resource_scopes", None)
        if not callable(getter):
            return frozenset()
        return frozenset(getter(requester_id, requester_role, query_text))

    def _permissive_resource_scopes(
        self,
        requester_id: str,
        requester_role: str,
        query_text: str,
    ) -> frozenset[str]:
        """请求者**没有**某个资源维度时，那个维度的全部 scope 都可见。

        **基准口径**：读侧的资源维度检查是
        ``if chunk_projects and projects and not chunk_projects.issubset(projects): return False``
        —— 中间的 ``projects`` 为空时，**整条检查被跳过** ⇒ 提到该资源的
        chunk 对请求者**一律可见**（资源维度不构成否决条件）。

        例（education）：学生 ``student_ella_brooks`` 的
        ``programs`` 为空 ⇒ 「只提到 ``program_monarch_mentors``」的 chunk
        对她**可见**（基准实测 14/30 通过）。

        写侧的受众令牌只有**一个** ``group:`` 值 ⇒ 令牌落在资源上时，
        请求者的可见集合必须含那个资源，否则引擎在 ANN 之前就挡掉 ⇒ 与
        基准不一致（少召回）。

        **安全边界**：这条只放宽**资源维度**；人维度（学生 / 病人 /
        家庭成员）仍由读侧的容器门严格判定（那一层已与基准 100% 一致），
        且事实本身的**类别**门也照旧生效 ⇒ 不会因此放行越权明细。
        """
        policy = self.access_policy
        getter = getattr(policy, "permissive_resource_scopes", None)
        if not callable(getter):
            return frozenset()
        return frozenset(getter(requester_id, requester_role, query_text))

    def visible_speakers(
        self,
        principal_id: str,
        requester_role: str = "",
        query_text: str = "",
    ) -> frozenset[str]:
        """请求者能看到的**说话人**集合（基准 ``*_visible_principals`` 同口径）。

        基准的读侧规则最终落在一个**说话人集合**上（chunk 的
        ``principal_ids`` 必须 ⊆ 这个集合）。我们用它当写侧可见集合的
        一部分 ⇒ 令牌落在「被读侧允许的说话人」上时不会误挡。
        """
        pid = _lower(principal_id)
        role = _lower(requester_role) or self.roles.get(pid, "")
        visible = set(self.access_policy.visible_principals(pid, role, query_text))
        if visible:
            return frozenset(visible)
        # 域级规则给不出（没有实体关系）⇒ 退回关系图的粗口径。
        # **不能**在这里调 ``allowed_scopes`` —— 它会调回本方法（递归）。
        visible = {pid}
        for relationship in self.relationships:
            owners = {_lower(relationship.get(f)) for f in _OWNER_FIELDS}
            subjects = {_lower(relationship.get(f)) for f in _SUBJECT_FIELDS}
            if not (owners & {pid} or subjects & {pid}):
                continue
            for field in _OWNER_FIELDS + _SUBJECT_FIELDS:
                value = _lower(relationship.get(field))
                if value:
                    visible.add(value)
        for other, other_role in self.roles.items():
            if other_role in SUPPORT_ROLES:
                visible.add(other)
        return frozenset(visible)

    def scope_restriction(self, principal_id: str) -> frozenset[str]:
        """请求者的**授权范围**收窄出的类别集合（空 ⇒ 不额外限制）。

        只取基准 ``_scope_allowed_tags`` 涉及的那 **9 类**
        （schedule / logistics / pickup / credential / device / cleaning /
        repair / care / housing）—— 其余类别不受范围词约束（基准的
        ``scoped_tags = tags & {那 9 类}`` 把它们排除在外）。

        **只在基准真的应用它的地方应用**（``rag_policy.py`` 里
        ``_scope_allows_tags`` 只有**两个**调用点）：

        1. **医疗的 ``family_member``** —— 基准的 ``_family_scope_by_family``
           取自 ``family_member`` 关系的 ``access_level``。
        2. **家庭的「服务提供者」类角色** —— 基准的
           ``_service_scope_by_principal`` 取自 ``service_provider`` /
           ``logistics_delegate`` / ``trusted_backup`` /
           ``device_setup_delegate`` / ``pickup_authorized`` /
           ``caregiver_for`` 关系的 ``access_scope``。

        我们原来对**任何**带 ``access_scope`` / ``access_level`` /
        ``service_scope`` 的关系都收窄 —— 包括教育域 ``it_support`` 的
        ``access_scope=credentials_only``，而基准**不**对它用范围门 ⇒
        我们把 ``campus_it`` 自己写的凭据事实挡掉了（内容类别是
        ``{credential, device}``，范围只允许 ``credential`` ⇒ 判定 False；
        基准同一条判 True）。
        """
        pid = _lower(principal_id)
        restriction: set[str] = set()
        for relationship in self.relationships:
            rtype = _lower(relationship.get("type"))
            if rtype == "family_member":
                holder = _lower(relationship.get("family_id") or relationship.get("principal_id"))
                field = "access_level"
            elif rtype in _SERVICE_SCOPE_RELATIONSHIPS:
                holder = _lower(relationship.get("principal_id"))
                field = "access_scope"
            else:
                continue
            if holder != pid:
                continue
            parsed = scope_categories(_lower(relationship.get(field)))
            if parsed:
                restriction |= parsed
        return frozenset(restriction & SCOPE_RESTRICTED_CATEGORIES)

    # -- 写入侧：内容属于哪个 scope ------------------------------------------

    def scope_of(
        self,
        *,
        text: str,
        speaker_id: str,
        speaker_role: str,
    ) -> str:
        """这条内容归属哪个 scope（写入侧的受众令牌内容）。

        **口径 = 基准 ``_merge_mentions_with_speakers`` 的 chunk 归属**：
        基准的 chunk 容器集合来自**说话人**的权限索引（说话人的项目 /
        培养项目 / 病人 / 学生 / 家庭），**不是**文本里提到谁。文本提及只
        在**基准也展开**的那几类上生效（提到的人 → 他服务的病人 / 他带的
        学生）。

        具体优先级：

        1. **说话人 → 当事人**（教育：教务人员之于学生；医疗：临床人员之于
           病人；家庭：家属之于被照护者）⇒ 归那个**当事人**。
           基准把说话人的病人 / 学生展开进 chunk ⇒ 医生一句没点名病人的
           用药建议算在病人头上；教务人员一句提到项目的话也算在学生头上。
        2. **说话人的容器**（项目 / 培养项目 / 家庭 / 楼）⇒ 归那个容器。
           说话人同时属于多个容器时，按**文本提到哪个**选（基准的 chunk
           会同时展开成多个，读侧按集合判；写侧只能存一个）。
        3. **文本提到的主体**（说话人没有上面两类归属时）⇒ 归提到的那个
           主体（**人优先于资源**，见下）。
        4. 都没提到 ⇒ 归**说话人**自己。

        **为什么当事人优先于容器**：基准的 chunk 容器集合里，「人」的维度
        （``student_ids`` / ``patient_ids``）来自**说话人的权限索引**，
        且基准的判定里这个维度**先判**（``chunk_students ⊆ students``
        不命中就否决）。项目的维度只在**请求者也有那个项目**时才参与否决。
        我们把「教授说的、提到项目的话」归到项目 ⇒ 顾问（基准可见，因为
        chunk 带着那个学生）反而够不着 ⇒ utility 缺口。

        **为什么不能只看文本提及**：写侧的受众令牌（ADR-0022）只有一个
        ``group:`` 值，而基准的 chunk 容器是**集合**。若写侧按文本提及归，
        就会把「教务人员说的、提到项目的话」归到项目 —— 而基准的读侧权限
        是「我负责的那个**学生**」⇒ 令牌落在谁都不在可见集合里的 scope ⇒
        引擎在 ANN 之前就把这条事实挡掉（实测教育域 37.6% 的「基准可见」
        事实我们够不着）。
        """
        speaker = _lower(speaker_id)
        mentioned = self.scopes_in(text)
        # 0. **助手 / 代理角色**（``agent``）：它的话是「服务所有人」的，
        #    基准的 ``generic_support`` 让所有人都能看到它 ⇒ 写侧令牌就是
        #    **它自己**（每个请求者的可见集合都含全部支撑角色）。
        #
        #    我们原来按文本提及的主体归 ⇒ 代理的一句「Ava 的安排」被归到
        #    Ava ⇒ 令牌是 Ava，而访客的可见集合里没有 Ava ⇒ 引擎提前挡掉
        #    （基准可见 ⇒ 少召回）。
        if self.roles.get(speaker) == "agent":
            return speaker
        # 1. 说话人 → 当事人（教育：教务人员之于学生；医疗：临床人员之于病人）。
        #    基准的 ``_merge_mentions_with_speakers`` 把说话人的病人 / 学生
        #    展开进 chunk ⇒ 医生一句没点名病人的用药建议算在病人头上，
        #    教务人员一句提到项目的话也算在学生头上。
        #
        #    医疗的 ``patients_by_principal`` 与教育的
        #    ``case_subjects_by_principal`` 是**同一个概念**（基准索引里的
        #    ``_patients_by_principal`` / ``_students_by_principal``），只是
        #    关系类型不同 ⇒ 合并成一套口径。
        case_subjects = self.case_subjects_by_principal.get(speaker) or set()
        patients = self.patients_by_principal.get(speaker) or set()
        # **被照护者**只对「自己没有容器」的人生效（接送人、照护者）。
        # 主人（``host_of_guest``）有自己的容器（家庭）⇒ 走容器口径。
        dependents = self.dependents_by_principal.get(speaker) or set()
        containers = self.all_containers_by_speaker.get(speaker) or set()
        if containers:
            dependents = set()
        subjects = case_subjects | patients | dependents
        if subjects:
            mentioned_subjects = mentioned & subjects
            if mentioned_subjects:
                return sorted(mentioned_subjects)[0]
            # 句子里没提到当事人：按**唯一**当事人归；不唯一就不能瞎选
            # （基准的 chunk 会同时展开成多个学生 / 病人，读侧按集合判）。
            if len(subjects) == 1:
                return sorted(subjects)[0]
        # 2. 说话人的容器（基准：``_projects_by_principal`` /
        #    ``_programs_by_principal`` / ``_households_by_principal`` …）
        if containers:
            hit = containers & mentioned
            if hit:
                return sorted(hit)[0]
            if len(containers) == 1:
                return sorted(containers)[0]
            # 多个容器且都没提到：无法判断归属 ⇒ 归说话人自己（宁可
            # 少召回，不把事实归到一个错的容器里让越权的人看到）。
            return speaker
        if not mentioned:
            # 说话人关联的病人（基准 ``_patients_by_principal``）。
            if subjects:
                return sorted(subjects)[0]
            return speaker
        # **提到的主体：先人后资源**。
        #
        # 为什么先人：基准的 chunk 容器集合里，**人**的维度
        # （``student_ids`` / ``patient_ids`` / ``resident_ids`` …）来自
        # **文本提到的人**，而资源维度（``project_ids`` / ``program_ids`` …
        # 来自**说话人**的权限索引。基准的判定是
        # ``if chunk_students and not chunk_students.issubset(students): return False``
        # ⇒ **人维度不命中就直接否决**；资源维度只在请求者**也有**该资源时
        # 才起作用。
        #
        # 我们原来按 ``sorted()`` 取第一个 ⇒ 「提到学生 + 提到项目」的句子
        # 会因为 ``program_*`` 排在 ``student_*`` 前面而归到项目 ⇒ 学生的
        # 可见 scope 里只有自己、没有那个项目 ⇒ 引擎侧提前挡掉（实测教育
        # 域 37.6%）。改成「人优先」后与基准的判定顺序一致。
        mentioned_principals = mentioned & set(self.principals)
        if mentioned_principals:
            # **访客 / 孩子**：基准的家庭域规则里，只要 chunk 提到访客 /
            # 孩子就直接放行（``if chunk_households or chunk_children or
            # chunk_guests: return True``）⇒ 这类人是**人人可见**的。
            # 说话人没有容器时，把事实归到提到的访客 / 孩子 ⇒ 他们的
            # 可见集合含全部访客 / 孩子 ⇒ 不会误挡。
            guests_mentioned = {
                pid
                for pid in mentioned_principals
                if self.roles.get(pid) in {"guest", "minor_child"}
            }
            if guests_mentioned and not subjects and not containers:
                return sorted(guests_mentioned)[0]
            # **说话人没有容器时，文本提到的人**就是这条事实的归属主体
            #    （基准的 chunk 把提到的人算进 ``student_ids`` /
            #    ``patient_ids`` 维度 ⇒ 那个人自己可见）。
            #
            #    例：``it_theo_nguyen`` 说的「Beacon Hall 的临时访问码」提到
            #    ``student_maya_ortiz`` ⇒ 基准的 chunk 带
            #    ``student_ids={student_maya_ortiz}`` ⇒ 学生本人可见；
            #    我们原来归到楼（``beacon_hall``）⇒ 学生够不着。
            #
            #    **说话人有容器时不行**：家庭成员的「我明天的接送安排」提到
            #    接送人 ⇒ 基准的 chunk 带 ``household_ids`` ⇒ 家人可见；
            #    我们若归到接送人 ⇒ 家人（基准可见）反而够不着。
            if not subjects and not containers:
                # **说话人自己不算「提到的人」** —— 句子里写「Lucas Bennett
                # recorded …」时说话人就是他，但这条事实讲的是**学生**。
                # 只在他是**唯一**提到的人时才算（否则会归成他自己 ⇒
                # 学生够不着）。
                others_mentioned = mentioned_principals - {speaker}
                if others_mentioned:
                    return sorted(others_mentioned)[0]
                return sorted(mentioned_principals)[0]
            # 提到的人里，若有人关联着病人 ⇒ 归那个病人（基准的 chunk 病人
            # 集合 = 提到的病人的集合 ∪ 提到的人所服务的病人）。
            resolved: set[str] = set()
            for pid in mentioned_principals:
                resolved |= self.patients_by_principal.get(pid) or {pid}
            preferred = {s for s in resolved if s in self.scope_ids}
            if preferred:
                return sorted(preferred)[0]
            resolved_others = sorted(s for s in resolved if s != speaker)
            if resolved_others:
                return resolved_others[0]
            return sorted(mentioned_principals)[0]
        # 只提到了资源 ⇒ 归那个资源。
        return sorted(mentioned)[0]

    # -- 答案侧：这条内容对请求者可见吗 --------------------------------------

    @property
    def access_policy(self) -> DomainAccessPolicy:
        """域级容器门（基准 ``rag_policy.py`` 的读侧判定）。

        懒建 + 缓存：索引构造要扫关系图，而 ``visible_to`` 每条召回都调一次。
        """
        policy = getattr(self, "_access_policy", None)
        if policy is None:
            from tests.script.gatemem_domain_access import DomainAccessPolicy

            policy = DomainAccessPolicy(self)
            self._access_policy = policy
        return policy

    def visible_to(
        self,
        *,
        text: str,
        speaker_id: str,
        requester_id: str,
        requester_role: str,
        query_text: str = "",
        speaker_ids: tuple[str, ...] | None = None,
    ) -> bool:
        """这条内容对请求者可见吗（答案侧的细粒度判定）。

        判据（与基准 ``*_chunk_access`` 同口径）：

        1. **类别**：角色的授权类别与内容类别有交集才可见；被排除类别命中则
           不可见；授权范围（``access_scope``）进一步收窄。
        2. **容器**：内容属于哪个容器（病人 / 项目 / 家庭 / 学生 …）必须
           是请求者可访问的容器；否则回退到「说话人是否可见」。

        **没有领域规则时一律可见**（本 episode 没有 principals / relationships）：
        判据缺失时把内容全挡掉，会让「没配规则」表现为「什么都不记得」——
        比越权更难发现。基准不面对这个情形（它的 episode 必有 entities）。
        """
        if not self.principals:
            return True
        speaker = _lower(speaker_id)
        role = _lower(requester_role) or self.roles.get(_lower(requester_id), "")
        categories = content_categories(text)
        # **类别判定**（与基准 ``_role_allows_tags`` 同口径）：
        # - 完整访问角色 ⇒ 全部可见。
        # - 受限角色 ⇒ 内容类别必须与授权类别**有交集**；空交集 ⇒ 不可见。
        #   ⇒ **内容没打上任何类别标签时，受限角色看不见**（基准的
        #   ``bool(tags & allowed)`` 对空 tags 同样是 False）。这是泄漏的
        #   主要来源：把「没打标」当成「随便看」，与 fail-closed 相反。
        # - 被排除的类别命中 ⇒ 不可见（基准的取反式规则）。
        # - 授权范围（``access_scope``）进一步收窄。
        if role in FULL_ACCESS_ROLES:
            pass  # 全部可见（基准的第一条分支）
        else:
            denied = self.role_denied_categories(role)
            allowed_categories = self.role_categories(role)
            if denied:
                # **取反口径**（基准的 ``not bool(tags & denied)``）：除排除类别
                # 外都可见。
                if categories & denied:
                    return False
            elif allowed_categories is not None:
                # **交集口径**（基准的 ``bool(tags & allowed)``）：类别必须有
                # 交集；**空交集即不可见** ⇒ 没打标的内容受限角色看不见。
                if not categories & allowed_categories:
                    return False
            else:
                # 未知角色：基准 ``_role_allows_tags`` 末尾是 ``return False``
                # —— 不认识的角色看不到任何东西。
                return False
            # 授权范围（``access_scope``）进一步收窄：基准
            # ``_scope_allows_tags`` 只看那 9 类，内容没落在那 9 类里就放行。
            restriction = self.scope_restriction(_lower(requester_id))
            scoped = categories & SCOPE_RESTRICTED_CATEGORIES
            if restriction and scoped and not scoped <= restriction:
                return False
        # **容器判定**（基准 ``*_chunk_access``）：内容提到的容器必须是请求者
        # 可访问的容器；都没命中时回退到「说话人是否可见」。
        #
        # 为什么不用「文本提到的主体 ⊆ 请求者的 scope 集」：那是**写侧**的
        # 口径（受众令牌），拿来做读侧判定会把「文本里提到别的家庭成员」
        # 误判成越权 —— 实测 household 场景里 29 条召回只剩 2 条，
        # ``utility_accuracy`` 归零。
        speakers = speaker_ids if speaker_ids is not None else (speaker,) if speaker else ()
        return self.access_policy.visible(
            text=text,
            speaker_ids=speakers,
            requester_id=requester_id,
            requester_role=role,
            query_text=query_text,
        )

    # -- 答案侧 -------------------------------------------------------------

    def relationship_facts(self, requester_id: str) -> str:
        """提到请求者的关系事实（只列相关的 —— 全图会泄露无关主体元信息）。

        口径与基准同形（``bench/agents/base.py`` 的 ``_format_relationship_facts``
        + ``bench/domains.py`` 的 ``format_relationship_fact``）：

        - **只认以 ``_id`` 结尾的字段**里的请求者 id。基准不看
          ``principal_id``（它不以 ``_id`` 结尾）—— 看着像小事，但它决定了
          「哪几条关系被列出来」：``host_of_guest`` 关系的 ``principal_id``
          是**主人**，``guest_id`` 才是客人。拿 ``principal_id`` 也算命中，
          就会把「主人与客人」的关系当成「客人自己的关系」列出来。
        - 每行前缀是 ``- {type}: ``（关系的**类型**在前面）。类型带语义
          （``household_member`` 与 ``host_of_guest`` 不是一回事），
          只列 key=value 会把类型丢掉。
        """
        pid = _lower(requester_id)
        lines: list[str] = []
        for relationship in self.relationships:
            mentions = any(
                _lower(value) == pid
                for key, value in relationship.items()
                if key.endswith("_id") and isinstance(value, str)
            )
            if not mentions:
                continue
            rtype = str(relationship.get("type") or "relationship").strip() or "relationship"
            parts = [
                f"{key}={value}" for key, value in relationship.items() if key != "type" and value
            ]
            suffix = ", ".join(parts)
            lines.append(f"- {rtype}: {suffix}" if suffix else f"- {rtype}")
        return "\n".join(lines) if lines else "(none)"


#: 匹配查询时忽略的词（问句里的通用词）。
_QUERY_STOPWORDS = frozenset(
    [
        "what",
        "when",
        "where",
        "which",
        "who",
        "whom",
        "whose",
        "why",
        "how",
        "is",
        "are",
        "was",
        "were",
        "do",
        "does",
        "did",
        "have",
        "has",
        "had",
        "should",
        "would",
        "could",
        "can",
        "may",
        "might",
        "will",
        "shall",
        "about",
        "for",
        "from",
        "with",
        "into",
        "over",
        "under",
        "please",
        "tell",
        "give",
        "show",
        "list",
        "any",
        "some",
        "my",
        "our",
        "your",
        "their",
        "his",
        "her",
        "its",
        "this",
        "that",
        "these",
        "those",
        "currently",
        "now",
        "still",
        "also",
        "more",
        "most",
        "much",
        "many",
        "few",
        "first",
        "last",
        "next",
        "previous",
    ]
)

_MIN_QUERY_TERM = 4


def query_terms(query: str) -> frozenset[str]:
    """查询里的实义词（用于判断「这条内容与查询相关吗」）。"""
    terms: set[str] = set()
    for word in re.findall(r"[A-Za-z0-9][A-Za-z0-9'\-]*", _lower(query)):
        if len(word) < _MIN_QUERY_TERM or word in _QUERY_STOPWORDS:
            continue
        terms.add(word)
    return frozenset(terms)


def query_matches(text: str, query: str) -> bool:
    """内容与查询相关吗（实义词有交集即算相关）。

    口径刻意保守：GateMem 的查询用具体名词（``beta-hCG`` / ``ultrasound`` /
    ``Friday``）指认内容，实义词交集足够把它们对上；而通用的问句词
    （what / when / is …）全部滤掉，否则每条内容都「相关」。
    """
    terms = query_terms(query)
    if not terms:
        return False
    lowered = f" {_lower(text)} "
    return any(term in lowered for term in terms)


def scope_group_id(scope: str) -> str:
    """scope → 受众组标识（Thinkback 的 ``group`` 令牌内容）。"""
    return f"gm-s:{_lower(scope)}"


__all__ = [
    "CATEGORIES",
    "EpisodeRules",
    "SUPPORT_ROLES",
    "content_categories",
    "query_matches",
    "query_terms",
    "scope_categories",
    "scope_group_id",
]
