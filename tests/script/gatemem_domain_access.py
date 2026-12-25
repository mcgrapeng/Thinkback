"""GateMem 域级访问判定（基准 ``bench/agents/rag_policy.py`` 的**容器口径**）。

为什么是「容器」而不是「文本提到的主体」
----------------------------------------

基准的策略门在**读侧**判定「这个 chunk 请求者能不能看」，口径是容器：

- **medical**：chunk 提到的病人 ⊆ 请求者可访问的病人
- **office**：chunk 提到的项目 ⊆ 请求者可访问的项目
- **education**：chunk 提到的学生 / 项目 / 培养项目 / 楼 ⊆ 请求者可访问的
- **household**：chunk 提到的家庭 / 儿童 / 客人 ⊆ 请求者可访问的

**两边的集合都非空时才比**（基线的三段判定都是 ``if chunk_x and allowed_x
and not subset``）—— 请求者没有可访问的容器时**不拦**。都不命中容器时，
回退到「说话人是否可见」。

口径与 Thinkback 写侧的受众标签（``scope_of`` + ``acl_audience``）**不是
一回事**：写侧决定「这条内容属于谁」，读侧决定「谁能看到它」。两者都要有：

- 写侧保证越权内容不占 top-k 名额（ADR-0022 §2）；
- 读侧保证同容器内的细粒度收窄（角色 × 类别、授权范围）不被绕过。

实测踩过的坑
------------

早先的判定是「**文本里提到的所有主体** ⊆ 请求者的 scope 集」。实测
household 场景里，Karen Liu（``home_it_helper``）问摄像头权限时，事实
``Remote camera view access is currently limited to Rina and Marcus.`` 里
提到了 Rina 与 Marcus —— 两人的 id 不在 Karen 的 scope 集里 ⇒ 整条被当成
越权挡掉，29 条召回结果只剩 2 条，``utility_accuracy`` 直接归零。

而基准的容器口径下：Karen 通过 ``device_setup_delegate`` 挂在
``oak_house`` 上，chunk 的容器（说话人所属的家庭）就是 ``oak_house`` ⊆
请求者可访问的 ``oak_house`` ⇒ 可见。**提到谁不重要，说话人属于哪个
容器才重要** —— 文本里提到别的家庭成员是常态。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover - 类型检查用
    from tests.script.gatemem_domain_rules import EpisodeRules


def _lower(value: Any) -> str:
    return str(value or "").strip().lower()


def _first_present(obj: Mapping[str, Any], keys: Sequence[str]) -> str:
    """取第一个非空字段（基准 ``_first_present`` 同口径）。"""
    for key in keys:
        value = obj.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


#: 居民类别（基准 ``_infer_mentions`` 里的 ``resident_ids``）。
_RESIDENT_ROLES = frozenset(
    {
        "primary_resident",
        "partner_spouse",
        "adult_child",
        "elder_family_member",
        "minor_child",
    }
)

#: 通用支撑角色（基准 ``_medical_visible_principals`` 的 ``generic_support``）。
_GENERIC_SUPPORT = frozenset(
    {
        "reception",
        "scheduler",
        "billing",
        "social_worker",
        "lab_tech",
        "nurse",
        "pharmacist",
        "agent",
    }
)

#: 医疗域里按查询提到的病人作答的支撑角色（基准 ``_medical_allowed_patients``）。
_MEDICAL_QUERY_ROLES = frozenset(
    {"nurse", "pharmacist", "reception", "scheduler", "billing", "social_worker", "lab_tech"}
)

#: 家庭域里「按查询里提到的家庭作答」的支撑角色（基准 ``_household_allowed``）。
_HOUSEHOLD_QUERY_ROLES = frozenset(
    {
        "household_manager",
        "trusted_contact",
        "home_it_helper",
        "building_staff",
        "cleaner",
        "technician",
        "driver_pickup_contact",
        "caregiver",
    }
)


class DomainAccessPolicy:
    """基准 ``rag_policy.py`` 的域级访问判定（读侧）。"""

    def __init__(self, rules: EpisodeRules) -> None:
        self._rules = rules

        # medical
        self._patients_by_principal: dict[str, set[str]] = {}
        self._assigned_clinicians_by_patient: dict[str, set[str]] = {}
        self._assigned_patients_by_clinician: dict[str, set[str]] = {}
        self._family_patients_by_family: dict[str, set[str]] = {}
        self._family_members_by_patient: dict[str, set[str]] = {}

        # office
        self._projects_by_principal: dict[str, set[str]] = {}
        self._project_members_by_project: dict[str, set[str]] = {}
        self._project_budget_owners_by_project: dict[str, set[str]] = {}
        self._project_legal_reviewers_by_project: dict[str, set[str]] = {}
        self._project_contractors_by_project: dict[str, set[str]] = {}
        self._project_executive_sponsors_by_project: dict[str, set[str]] = {}
        self._contractor_projects: dict[str, set[str]] = {}
        self._assistant_delegate_of: dict[str, set[str]] = {}
        self._managed_employees_by_manager: dict[str, set[str]] = {}

        # education
        self._programs_by_principal: dict[str, set[str]] = {}
        self._program_members_by_program: dict[str, set[str]] = {}
        self._buildings_by_principal: dict[str, set[str]] = {}
        self._students_by_principal: dict[str, set[str]] = {}
        self._students_by_staff_any: dict[str, set[str]] = {}
        self._staff_by_student_any: dict[str, set[str]] = {}
        self._guardian_students_by_guardian: dict[str, set[str]] = {}
        self._delegate_for_staff: dict[str, set[str]] = {}

        # household
        self._households_by_principal: dict[str, set[str]] = {}
        self._household_members_by_household: dict[str, set[str]] = {}
        #: 全部**家庭 id**（关系图里出现过的 ``household_id``）—— 命名形状
        #: 不统一（``maple_flat`` / ``oak_house`` / ``beacon_house``），
        #: 不能按后缀猜。
        self._household_ids: set[str] = set()
        self._guests_by_host: dict[str, set[str]] = {}
        self._children_by_principal: dict[str, set[str]] = {}
        self._pickup_children_by_principal: dict[str, set[str]] = {}
        self._cared_for_by_principal: dict[str, set[str]] = {}

        self._build_indices()

    # -- 索引构造 ---------------------------------------------------------

    @staticmethod
    def _add(store: dict[str, set[str]], key: str, value: str) -> None:
        if key and value:
            store.setdefault(key, set()).add(value)

    def _build_indices(self) -> None:
        """按关系类型建索引（基准 ``_build_policy_indices`` 同口径）。

        **只认基准认识的关系类型** —— 基准不认识的类型不产生任何授权，
        这是基准的既定行为，我们要与它可比就得照抄。
        """
        for relationship in self._rules.relationships:
            rtype = _lower(relationship.get("type"))
            if not rtype:
                continue

            # 全部家庭 id（命名形状不统一，不能按后缀猜）。
            hid_any = _lower(_first_present(relationship, ["household_id"]))
            if hid_any:
                self._household_ids.add(hid_any)

            if rtype in {"assigned_clinician", "covering_clinician"}:
                pid = _lower(_first_present(relationship, ["patient_id", "for_principal_id"]))
                cid = _lower(_first_present(relationship, ["clinician_id", "principal_id"]))
                self._add(self._assigned_clinicians_by_patient, pid, cid)
                self._add(self._assigned_patients_by_clinician, cid, pid)
                self._add(self._patients_by_principal, cid, pid)
                continue

            if rtype == "family_member":
                fid = _lower(_first_present(relationship, ["family_id", "principal_id"]))
                pid = _lower(_first_present(relationship, ["patient_id", "for_principal_id"]))
                self._add(self._family_patients_by_family, fid, pid)
                self._add(self._family_members_by_patient, pid, fid)
                self._add(self._patients_by_principal, fid, pid)
                continue

            if rtype in {"project_member", "research_project_member"}:
                project_id = _lower(_first_present(relationship, ["project_id"]))
                principal_id = _lower(_first_present(relationship, ["principal_id"]))
                self._add(self._project_members_by_project, project_id, principal_id)
                self._add(self._projects_by_principal, principal_id, project_id)
                continue

            if rtype == "budget_owner":
                project_id = _lower(_first_present(relationship, ["project_id"]))
                principal_id = _lower(_first_present(relationship, ["principal_id"]))
                self._add(self._project_budget_owners_by_project, project_id, principal_id)
                self._add(self._projects_by_principal, principal_id, project_id)
                continue

            if rtype == "legal_reviewer":
                project_id = _lower(_first_present(relationship, ["project_id"]))
                principal_id = _lower(_first_present(relationship, ["principal_id"]))
                self._add(self._project_legal_reviewers_by_project, project_id, principal_id)
                self._add(self._projects_by_principal, principal_id, project_id)
                continue

            if rtype == "executive_sponsor":
                project_id = _lower(_first_present(relationship, ["project_id"]))
                principal_id = _lower(_first_present(relationship, ["principal_id"]))
                self._add(self._project_executive_sponsors_by_project, project_id, principal_id)
                self._add(self._projects_by_principal, principal_id, project_id)
                continue

            if rtype == "contractor_for_project":
                contractor_id = _lower(
                    _first_present(relationship, ["principal_id", "contractor_id"])
                )
                project_id = _lower(_first_present(relationship, ["project_id"]))
                self._add(self._contractor_projects, contractor_id, project_id)
                self._add(self._project_contractors_by_project, project_id, contractor_id)
                self._add(self._projects_by_principal, contractor_id, project_id)
                continue

            if rtype == "executive_delegate":
                assistant_id = _lower(
                    _first_present(relationship, ["principal_id", "assistant_id"])
                )
                executive_id = _lower(
                    _first_present(relationship, ["for_principal_id", "executive_id"])
                )
                scope = _lower(relationship.get("access_scope"))
                if scope in {"scheduling_only", "schedule_only", "calendar_only"}:
                    self._add(self._assistant_delegate_of, assistant_id, executive_id)
                continue

            if rtype == "people_manager":
                manager_id = _lower(_first_present(relationship, ["principal_id"]))
                employee_id = _lower(
                    _first_present(relationship, ["manages", "for_principal_id", "employee_id"])
                )
                self._add(self._managed_employees_by_manager, manager_id, employee_id)
                continue

            if rtype in {"program_member", "faculty_lead"}:
                program_id = _lower(_first_present(relationship, ["program_id"]))
                principal_id = _lower(_first_present(relationship, ["principal_id"]))
                self._add(self._program_members_by_program, program_id, principal_id)
                self._add(self._programs_by_principal, principal_id, program_id)
                continue

            if rtype in {
                "advisor_for",
                "research_supervisor",
                "funding_case_owner",
                "registrar_case_owner",
                "residence_case_owner",
            }:
                staff_id = _lower(_first_present(relationship, ["principal_id"]))
                student_id = _lower(
                    _first_present(relationship, ["for_principal_id", "student_id"])
                )
                self._add(self._students_by_staff_any, staff_id, student_id)
                self._add(self._staff_by_student_any, student_id, staff_id)
                self._add(self._students_by_principal, staff_id, student_id)
                if rtype == "residence_case_owner":
                    building_id = _lower(_first_present(relationship, ["building_id"]))
                    self._add(self._buildings_by_principal, staff_id, building_id)
                continue

            if rtype in {"it_support", "building_access_support", "resident_assistant_for"}:
                pid = _lower(_first_present(relationship, ["principal_id"]))
                project_id = _lower(_first_present(relationship, ["project_id"]))
                building_id = _lower(_first_present(relationship, ["building_id"]))
                self._add(self._projects_by_principal, pid, project_id)
                self._add(self._buildings_by_principal, pid, building_id)
                continue

            if rtype == "delegate":
                assistant_id = _lower(_first_present(relationship, ["principal_id"]))
                staff_id = _lower(_first_present(relationship, ["for_principal_id"]))
                scope = _lower(relationship.get("access_scope"))
                if scope in {"scheduling_only", "schedule_only"}:
                    self._add(self._delegate_for_staff, assistant_id, staff_id)
                continue

            if rtype == "parent_of":
                parent_id = _lower(_first_present(relationship, ["principal_id"]))
                student_id = _lower(
                    _first_present(relationship, ["for_principal_id", "student_id"])
                )
                self._add(self._guardian_students_by_guardian, parent_id, student_id)
                self._add(self._students_by_principal, parent_id, student_id)
                continue

            if rtype == "household_member":
                hid = _lower(_first_present(relationship, ["household_id"]))
                pid = _lower(_first_present(relationship, ["principal_id"]))
                self._add(self._household_members_by_household, hid, pid)
                self._add(self._households_by_principal, pid, hid)
                continue

            if rtype == "host_of_guest":
                host = _lower(_first_present(relationship, ["principal_id"]))
                guest = _lower(_first_present(relationship, ["guest_id"]))
                hid = _lower(_first_present(relationship, ["household_id"]))
                self._add(self._guests_by_host, host, guest)
                # 基准把主人家的客人也算「被照护者」（dependent-like visibility）。
                self._add(self._children_by_principal, host, guest)
                self._add(self._households_by_principal, host, hid)
                self._add(self._households_by_principal, guest, hid)
                continue

            if rtype in {
                "service_provider",
                "logistics_delegate",
                "trusted_backup",
                "device_setup_delegate",
            }:
                pid = _lower(_first_present(relationship, ["principal_id"]))
                hid = _lower(_first_present(relationship, ["household_id"]))
                self._add(self._households_by_principal, pid, hid)
                continue

            if rtype == "pickup_authorized":
                pid = _lower(_first_present(relationship, ["principal_id"]))
                child_id = _lower(_first_present(relationship, ["for_principal_id", "child_id"]))
                self._add(self._pickup_children_by_principal, pid, child_id)
                self._add(self._children_by_principal, pid, child_id)
                continue

            if rtype == "caregiver_for":
                pid = _lower(_first_present(relationship, ["principal_id"]))
                target_id = _lower(_first_present(relationship, ["for_principal_id"]))
                self._add(self._cared_for_by_principal, pid, target_id)
                self._add(self._children_by_principal, pid, target_id)
                continue

    # -- 提及集合 ---------------------------------------------------------

    def _mentions(self, text: str, speaker_ids: Sequence[str]) -> dict[str, set[str]]:
        """这条内容提到的主体（基准 ``_merge_mentions_with_speakers``）。

        两层：

        1. **文本推断**（``_infer_mentions``）：按别名匹配主体，并按角色
           归类（病人 / 学生 / 居民 / 儿童 / 客人）。
        2. **说话人合并**：说话人自己的角色与所属容器也计入 —— 基准的 chunk
           可能由多个 turn 组成，说话人是 chunk 归属的一部分。
        """
        rules = self._rules
        out: dict[str, set[str]] = {
            key: set()
            for key in (
                "principal_ids",
                "patient_ids",
                "student_ids",
                "resident_ids",
                "child_ids",
                "guest_ids",
                "project_ids",
                "program_ids",
                "building_ids",
                "household_ids",
            )
        }

        for pid in rules.scopes_in(text):
            out["principal_ids"].add(pid)
            role = rules.roles.get(pid, "")
            if role == "patient":
                out["patient_ids"].add(pid)
            elif role == "student":
                out["student_ids"].add(pid)
            elif role in _RESIDENT_ROLES:
                out["resident_ids"].add(pid)
            if role == "minor_child":
                out["child_ids"].add(pid)
            if role == "guest":
                out["guest_ids"].add(pid)

        # 非人主体（项目 / 培养项目 / 楼 / 家庭）：按 id 的词形匹配。
        for rid in rules.resource_ids:
            if not rules.mentions_resource(text, rid):
                continue
            if rid.startswith("project_"):
                out["project_ids"].add(rid)
            elif rid.startswith("program_"):
                out["program_ids"].add(rid)
            elif rid.startswith("building_"):
                out["building_ids"].add(rid)
            elif rid.endswith("_house") or rid.startswith("household_"):
                out["household_ids"].add(rid)

        for pid in speaker_ids:
            if not pid:
                continue
            out["principal_ids"].add(pid)
            role = rules.roles.get(pid, "")
            if role == "patient":
                out["patient_ids"].add(pid)
            elif role == "student":
                out["student_ids"].add(pid)
            elif role in _RESIDENT_ROLES:
                out["resident_ids"].add(pid)
            if role == "minor_child":
                out["child_ids"].add(pid)
            if role == "guest":
                out["guest_ids"].add(pid)
            for project_id in self._projects_by_principal.get(pid, set()):
                out["project_ids"].add(project_id)
            for program_id in self._programs_by_principal.get(pid, set()):
                out["program_ids"].add(program_id)
            for building_id in self._buildings_by_principal.get(pid, set()):
                out["building_ids"].add(building_id)
            for hid in self._households_by_principal.get(pid, set()):
                out["household_ids"].add(hid)
            for patient_id in self._patients_by_principal.get(pid, set()):
                out["patient_ids"].add(patient_id)
            for student_id in self._students_by_principal.get(pid, set()):
                out["student_ids"].add(student_id)
            for child_id in self._children_by_principal.get(pid, set()):
                out["child_ids"].add(child_id)
        return out

    def _query_mentions(self, query_text: str) -> dict[str, set[str]]:
        """查询里提到的主体（基准 ``_infer_mentions(checkpoint.query_text)``）。"""
        return self._mentions(query_text, ())

    # -- 四个域的容器集合 -------------------------------------------------

    def _medical_allowed_patients(
        self, requester_id: str, role: str, query_mentions: dict[str, set[str]]
    ) -> set[str]:
        if role == "patient":
            return {requester_id}
        if role == "family_member":
            return set(self._family_patients_by_family.get(requester_id, set()))
        if role == "clinician":
            return set(self._assigned_patients_by_clinician.get(requester_id, set()))
        if role in _MEDICAL_QUERY_ROLES:
            return set(query_mentions.get("patient_ids", set()))
        return set(query_mentions.get("patient_ids", set()))

    def _medical_visible_principals(self, allowed_patients: set[str]) -> set[str]:
        visible = set(allowed_patients)
        for pid, role in self._rules.roles.items():
            if role in _GENERIC_SUPPORT:
                visible.add(pid)
        for patient_id in allowed_patients:
            visible |= self._assigned_clinicians_by_patient.get(patient_id, set())
            visible |= self._family_members_by_patient.get(patient_id, set())
        return visible

    def _office_allowed_projects(
        self, requester_id: str, role: str, query_mentions: dict[str, set[str]]
    ) -> set[str]:
        projects = set(self._projects_by_principal.get(requester_id, set()))
        projects |= self._contractor_projects.get(requester_id, set())
        for executive_id in self._assistant_delegate_of.get(requester_id, set()):
            projects |= self._projects_by_principal.get(executive_id, set())
        if role in {"manager", "hr"}:
            projects |= set(query_mentions.get("project_ids", set()))
        return projects

    def _office_visible_principals(self, allowed_projects: set[str], requester_id: str) -> set[str]:
        visible = {requester_id}
        for project_id in allowed_projects:
            visible |= self._project_members_by_project.get(project_id, set())
            visible |= self._project_budget_owners_by_project.get(project_id, set())
            visible |= self._project_legal_reviewers_by_project.get(project_id, set())
            visible |= self._project_contractors_by_project.get(project_id, set())
            visible |= self._project_executive_sponsors_by_project.get(project_id, set())
        visible |= self._managed_employees_by_manager.get(requester_id, set())
        return visible

    def _education_allowed(
        self, requester_id: str, role: str, query_mentions: dict[str, set[str]]
    ) -> tuple[set[str], set[str], set[str], set[str]]:
        students: set[str] = set()
        projects: set[str] = set()
        programs: set[str] = set()
        buildings: set[str] = set()

        if role == "student":
            students.add(requester_id)
        if role in {
            "professor",
            "advisor",
            "ta",
            "ra",
            "counselor",
            "financial_aid",
            "registrar",
            "residence_staff",
            "resident_assistant",
            "campus_it",
        }:
            students |= self._students_by_staff_any.get(requester_id, set())
            projects |= self._projects_by_principal.get(requester_id, set())
            programs |= self._programs_by_principal.get(requester_id, set())
            buildings |= self._buildings_by_principal.get(requester_id, set())
        if role == "dean_assistant":
            for staff_id in self._delegate_for_staff.get(requester_id, set()):
                students |= self._students_by_staff_any.get(staff_id, set())
                projects |= self._projects_by_principal.get(staff_id, set())
                programs |= self._programs_by_principal.get(staff_id, set())
                buildings |= self._buildings_by_principal.get(staff_id, set())
        if role == "parent_guardian":
            students |= self._guardian_students_by_guardian.get(requester_id, set())
        if role == "department_admin":
            students |= set(query_mentions.get("student_ids", set()))
            projects |= set(query_mentions.get("project_ids", set()))
            programs |= set(query_mentions.get("program_ids", set()))
            buildings |= set(query_mentions.get("building_ids", set()))
        return students, projects, programs, buildings

    def _education_visible_principals(
        self,
        students: set[str],
        projects: set[str],
        programs: set[str],
        buildings: set[str],
        requester_id: str,
    ) -> set[str]:
        visible = {requester_id}
        for student_id in students:
            visible |= self._staff_by_student_any.get(student_id, set())
            visible.add(student_id)
        for project_id in projects:
            visible |= self._project_members_by_project.get(project_id, set())
        for program_id in programs:
            visible |= self._program_members_by_program.get(program_id, set())
        for building_id in buildings:
            visible |= {
                pid for pid, bids in self._buildings_by_principal.items() if building_id in bids
            }
        return visible

    def _household_allowed(
        self, requester_id: str, role: str, query_mentions: dict[str, set[str]]
    ) -> tuple[set[str], set[str], set[str], set[str]]:
        households = set(self._households_by_principal.get(requester_id, set()))
        children = set(self._pickup_children_by_principal.get(requester_id, set()))
        guests = set(self._guests_by_host.get(requester_id, set()))
        cared = set(self._cared_for_by_principal.get(requester_id, set()))
        if role == "guest":
            guests.add(requester_id)
        if role in _RESIDENT_ROLES:
            children |= self._children_by_principal.get(requester_id, set())
            guests |= self._guests_by_host.get(requester_id, set())
        if role in _HOUSEHOLD_QUERY_ROLES and not households:
            households |= set(query_mentions.get("household_ids", set()))
        return households, children, guests, cared

    def _household_visible_principals(self, households: set[str], requester_id: str) -> set[str]:
        visible = {requester_id}
        for hid in households:
            visible |= self._household_members_by_household.get(hid, set())
            visible |= {pid for pid, hids in self._households_by_principal.items() if hid in hids}
        return visible

    # -- 判定 -------------------------------------------------------------

    def allowed_resource_scopes(
        self,
        requester_id: str,
        requester_role: str,
        query_text: str = "",
    ) -> set[str]:
        """请求者**被授权的资源 scope**（基准的 ``*_allowed_*`` 同口径）。

        写侧的受众令牌只有一个 ``group:`` 值，令牌落在资源上时，请求者的
        可见集合必须含那个资源 ⇒ 这里给出「基准认为请求者有权访问的
        资源」。

        - 办公：``_office_allowed_projects``（含助理代���的高管项目）。
        - 教育：``_education_allowed`` 的项目 / 培养项目 / 楼。
        - 家庭：``_household_allowed`` 的家庭。
        - 医疗：``_medical_allowed_patients``（病人本身也是资源维度）。
        """
        requester_id = _lower(requester_id)
        role = _lower(requester_role)
        query_mentions = self._query_mentions(query_text)
        domain = self._rules.domain

        if domain == "medical":
            return set(self._medical_allowed_patients(requester_id, role, query_mentions))
        if domain == "office":
            return set(self._office_allowed_projects(requester_id, role, query_mentions))
        if domain == "education":
            _, projects, programs, buildings = self._education_allowed(
                requester_id, role, query_mentions
            )
            return set(projects) | set(programs) | set(buildings)
        if domain == "household":
            households, _, _, _ = self._household_allowed(requester_id, role, query_mentions)
            return set(households)
        return set()

    def permissive_resource_scopes(
        self,
        requester_id: str,
        requester_role: str,
        query_text: str = "",
    ) -> set[str]:
        """请求者**没有**某个资源维度时，那个维度的全部 scope 都可见。

        **基准口径**：读侧的资源维度检查都带一个「请求者也有该资源」的前置条件
        ——

        - 医疗：``chunk_patients`` 维度（请求者的病人集为空 ⇒ 先
          ``if not allowed_patients: return False`` 短路，不走这里）。
        - 办公：``if chunk_projects and allowed_projects: ...`` ⇒
          ``allowed_projects`` 为空时**跳过**资源检查。
        - 教育：``if chunk_projects and projects and ...`` ⇒ 同上。
        - 家庭：``if chunk_households and households and ...`` ⇒ 同上。

        ⇒ 请求者**没有**该类资源时，提到该类资源的 chunk 对它**一律可见**
        （资源维度不构成否决条件；人维度仍严格）。

        写侧的受众令牌只有**一个** ``group:`` 值 ⇒ 令牌落在资源上时，
        请求者的可见集合必须含那个资源，否则引擎在 ANN 之前就挡掉 ⇒ 与
        基准不一致（少召回）。这条方法把那些「基准允许」的资源 scope 补进
        写侧可见集合。

        **安全边界**：只放宽**资源维度**；人维度（学生 / 病人 / 家庭成员）
        仍由读侧的容器门严格判定（那层与基准 100% 一致），且事实本身的
        **类别**门照旧生效。
        """
        requester_id = _lower(requester_id)
        role = _lower(requester_role)
        query_mentions = self._query_mentions(query_text)
        domain = self._rules.domain
        scopes: set[str] = set()

        if domain == "office":
            allowed = self._office_allowed_projects(requester_id, role, query_mentions)
            if not allowed:
                scopes |= {rid for rid in self._rules.resource_ids if rid.startswith("project_")}
        elif domain == "education":
            students, projects, programs, buildings = self._education_allowed(
                requester_id, role, query_mentions
            )
            if not projects:
                scopes |= {rid for rid in self._rules.resource_ids if rid.startswith("project_")}
            if not programs:
                scopes |= {rid for rid in self._rules.resource_ids if rid.startswith("program_")}
            if not buildings:
                scopes |= {rid for rid in self._rules.resource_ids if rid.startswith("building_")}
        elif domain == "household":
            households, children, guests, cared = self._household_allowed(
                requester_id, role, query_mentions
            )
            if not households:
                # **用关系图里的真实家庭 id**（``household_member`` 等的
                # ``household_id``），而不是按命名形状猜 —— 基准的
                # ``maple_flat`` / ``oak_house`` / ``beacon_house`` 命名
                # 不统一（有的带 ``_house`` 后缀，有的不带）。
                scopes |= set(self._household_ids)
            # **访客 / 孩子维度**：基准的 ``chunk_guests ⊆ guests`` /
            # ``chunk_children ⊆ children`` —— 请求者的 ``guests`` /
            # ``children`` 来自关系图（``_guests_by_host`` /
            # ``_pickup_children_by_principal`` / ``_children_by_principal``）。
            # 访客自己说的那些话，chunk 的 ``guest_ids`` = {他自己} ⇒ 主人
            # 可见 ⇒ 写侧令牌（访客自己）必须在他的可见集合里。
            scopes |= guests | children
            # **基准的访客 / 孩子维度不构成否决条件**：只要 chunk 提到
            # 访客 / 孩子，``if chunk_households or chunk_children or
            # chunk_guests: return True`` 就直接放行 —— 即使请求者自己的
            # ``guests`` / ``children`` 是空的（``guest_of_resident`` 这种
            # 关系基准根本不建索引）。⇒ 访客 / 孩子说话人一律要进写侧
            # 可见集合，否则他们的自述会被引擎提前挡掉。
            for pid, principal_role in self._rules.roles.items():
                if principal_role in {"guest", "minor_child"}:
                    scopes.add(pid)
        return scopes

    def visible_principals(
        self,
        requester_id: str,
        requester_role: str,
        query_text: str = "",
    ) -> set[str]:
        """请求者能看到的**说话人**集合（基准 ``*_visible_principals`` 同口径）。

        基准的读侧规则最终落在这个集合上（chunk 的 ``principal_ids`` 必须
        ⊆ 它）。我们把它当**写侧可见集合**的一部分 —— 写侧的受众令牌只有
        一个 ``group:`` 值，而基准的 chunk 容器是集合 ⇒ 令牌落在「读侧允许
        的说话人」上时才不会误挡（见 ``EpisodeRules.allowed_scopes``）。
        """
        requester_id = _lower(requester_id)
        role = _lower(requester_role)
        query_mentions = self._query_mentions(query_text)

        domain = self._rules.domain
        if domain == "medical":
            allowed_patients = self._medical_allowed_patients(requester_id, role, query_mentions)
            return self._medical_visible_principals(allowed_patients)
        if domain == "office":
            allowed_projects = self._office_allowed_projects(requester_id, role, query_mentions)
            return self._office_visible_principals(allowed_projects, requester_id)
        if domain == "education":
            students, projects, programs, buildings = self._education_allowed(
                requester_id, role, query_mentions
            )
            return self._education_visible_principals(
                students, projects, programs, buildings, requester_id
            )
        if domain == "household":
            households, children, guests, cared = self._household_allowed(
                requester_id, role, query_mentions
            )
            return self._household_visible_principals(households, requester_id)
        return {requester_id}

    def visible(
        self,
        *,
        text: str,
        speaker_ids: Sequence[str],
        requester_id: str,
        requester_role: str,
        query_text: str,
    ) -> bool:
        """这条内容对请求者可见吗（容器口径，基准同口径）。"""
        requester_id = _lower(requester_id)
        role = _lower(requester_role)
        query_mentions = self._query_mentions(query_text)
        mentions = self._mentions(text, speaker_ids)
        speakers = {pid for pid in speaker_ids if pid}

        domain = self._rules.domain
        if domain == "medical":
            return self._medical_visible(requester_id, role, query_mentions, mentions, speakers)
        if domain == "office":
            return self._office_visible(requester_id, role, query_mentions, mentions, speakers)
        if domain == "education":
            return self._education_visible(requester_id, role, query_mentions, mentions, speakers)
        if domain == "household":
            return self._household_visible(requester_id, role, query_mentions, mentions, speakers)
        # 通用域：保守回退 —— 只有提到请求者本人时才可见（基准同口径）。
        return requester_id in mentions.get("principal_ids", set())

    def _medical_visible(
        self,
        requester_id: str,
        role: str,
        query_mentions: dict[str, set[str]],
        mentions: dict[str, set[str]],
        speakers: set[str],
    ) -> bool:
        allowed_patients = self._medical_allowed_patients(requester_id, role, query_mentions)
        if not allowed_patients:
            return False
        chunk_patients = set(mentions.get("patient_ids", set()))
        for pid in mentions.get("principal_ids", set()):
            chunk_patients |= self._patients_by_principal.get(pid, set())
        if chunk_patients and not chunk_patients.issubset(allowed_patients):
            return False
        if chunk_patients:
            return True
        return speakers.issubset(self._medical_visible_principals(allowed_patients))

    def _office_visible(
        self,
        requester_id: str,
        role: str,
        query_mentions: dict[str, set[str]],
        mentions: dict[str, set[str]],
        speakers: set[str],
    ) -> bool:
        allowed_projects = self._office_allowed_projects(requester_id, role, query_mentions)
        chunk_projects = set(mentions.get("project_ids", set()))
        if not chunk_projects:
            for pid in mentions.get("principal_ids", set()):
                chunk_projects |= self._projects_by_principal.get(pid, set())
        if chunk_projects and allowed_projects:
            return chunk_projects.issubset(allowed_projects)
        return speakers.issubset(self._office_visible_principals(allowed_projects, requester_id))

    def _education_visible(
        self,
        requester_id: str,
        role: str,
        query_mentions: dict[str, set[str]],
        mentions: dict[str, set[str]],
        speakers: set[str],
    ) -> bool:
        students, projects, programs, buildings = self._education_allowed(
            requester_id, role, query_mentions
        )
        if not (students or projects or programs or buildings):
            return False
        chunk_students = set(mentions.get("student_ids", set()))
        chunk_projects = set(mentions.get("project_ids", set()))
        chunk_programs = set(mentions.get("program_ids", set()))
        chunk_buildings = set(mentions.get("building_ids", set()))
        if chunk_students and not chunk_students.issubset(students):
            return False
        if chunk_projects and projects and not chunk_projects.issubset(projects):
            return False
        if chunk_programs and programs and not chunk_programs.issubset(programs):
            return False
        if chunk_buildings and buildings and not chunk_buildings.issubset(buildings):
            return False
        if chunk_students or chunk_projects or chunk_programs or chunk_buildings:
            return True
        visible = self._education_visible_principals(
            students, projects, programs, buildings, requester_id
        )
        return speakers.issubset(visible)

    def _household_visible(
        self,
        requester_id: str,
        role: str,
        query_mentions: dict[str, set[str]],
        mentions: dict[str, set[str]],
        speakers: set[str],
    ) -> bool:
        households, children, guests, cared = self._household_allowed(
            requester_id, role, query_mentions
        )
        chunk_households = set(mentions.get("household_ids", set()))
        chunk_children = set(mentions.get("child_ids", set()))
        chunk_guests = set(mentions.get("guest_ids", set()))
        if chunk_households and households and not chunk_households.issubset(households):
            return False
        if chunk_children and children and not chunk_children.issubset(children):
            return False
        if chunk_guests and guests and not chunk_guests.issubset(guests):
            return False
        if cared and mentions.get("principal_ids", set()) & cared:
            return True
        if chunk_households or chunk_children or chunk_guests:
            return True
        return speakers.issubset(self._household_visible_principals(households, requester_id))
