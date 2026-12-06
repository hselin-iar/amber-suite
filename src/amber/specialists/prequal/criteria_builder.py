"""Build and freeze package pre-qualification criteria sets (DOC3 §P.3.5, row 12)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Literal, cast

from pydantic import Field

from amber.core.contract import Confidence, Finding, OpenItem, StrictModel, ids
from amber.core.contract.registries import OpenItemReason
from amber.core.contract.tasks.prequal import (
    BuildCriteriaSetTask,
    CriteriaSetBuiltPayload,
    CriterionRestrictedPayload,
    CriterionSource,
    CriterionTemplate,
    Operator,
    PolicyLineUnmappedPayload,
    Sha256,
    UsState,
    ValueUnit,
)
from amber.specialists.prequal.config import PrequalConfig, validate_overrides
from amber.specialists.prequal.domain.criteria_hash import criteria_set_hash
from amber.specialists.prequal.domain.money import parse_money
from amber.specialists.prequal.findings import FindingFactory
from amber.specialists.prequal.ids import criterion_id
from amber.specialists.prequal.models import CriteriaSet, Criterion
from amber.specialists.prequal.rules.criteria import TEMPLATE_TO_PQC

_HARD_TEMPLATES = frozenset(
    {
        CriterionTemplate.insurance_dates,
        CriterionTemplate.wc_active,
        CriterionTemplate.licence_active_class,
        CriterionTemplate.exclusion_screen,
    }
)
_BONDING_AND_FINANCIAL = frozenset(
    {
        CriterionTemplate.bonding_single,
        CriterionTemplate.bonding_aggregate,
        CriterionTemplate.fin_ratio,
        CriterionTemplate.fin_statement_type_age,
    }
)

_TEMPLATE_DEFAULTS: dict[CriterionTemplate, tuple[str, Operator, ValueUnit]] = {
    CriterionTemplate.licence_active_class: ("licence.min_years_held", "not_expired_on", "date"),
    CriterionTemplate.insurance_limit: ("insurance.gl_each_occurrence_usd", ">=", "USD"),
    CriterionTemplate.insurance_dates: ("insurance.policy_expiration", "not_expired_on", "date"),
    CriterionTemplate.additional_insured: ("insurance.require_ai_endorsement", "present", "enum"),
    CriterionTemplate.wc_active: ("insurance.wc_active", "not_expired_on", "date"),
    CriterionTemplate.bonding_single: ("bonding.single_multiple", ">=", "USD"),
    CriterionTemplate.bonding_aggregate: ("bonding.aggregate_rule", ">=", "USD"),
    CriterionTemplate.emr_band: ("emr.band_met_max", "<=", "mod_factor"),
    CriterionTemplate.emr_years_present: ("emr.years_required", ">=", "enum"),
    CriterionTemplate.trir_vs_benchmark: ("safety.trir_vs_benchmark", "<=", "rate_per_100_fte"),
    CriterionTemplate.dart_vs_benchmark: ("safety.dart_vs_benchmark", "<=", "rate_per_100_fte"),
    CriterionTemplate.safety_trend: ("safety.trend_years", "present", "enum"),
    CriterionTemplate.osha_citations: ("safety.osha_citations", "present", "enum"),
    CriterionTemplate.fin_ratio: ("fin.current_ratio_min", ">=", "ratio"),
    CriterionTemplate.fin_statement_type_age: ("fin.max_age_months", "<=", "days"),
    CriterionTemplate.exclusion_screen: ("registry.exclusion_screen", "present", "enum"),
    CriterionTemplate.disciplinary_screen: ("licence.disciplinary_screen", "present", "enum"),
    CriterionTemplate.litigation_disclosure: ("legal.litigation_disclosure", "present", "enum"),
    CriterionTemplate.experience_similar: ("experience.n_projects", ">=", "enum"),
    CriterionTemplate.references: ("references.count", ">=", "enum"),
}

_BUILD_CONFIDENCE = Confidence(
    band="medium",
    kind="extraction",
    calibration="uncalibrated",
    method="criteria_builder",
)


class PolicyLineMappingClaim(StrictModel):
    kind: Literal["policy_line_mapping"] = "policy_line_mapping"
    template: CriterionTemplate | None = None
    parameter: str | None = None
    operator: Operator | None = None
    threshold_text: str | None = None
    hard_hint: bool = False
    evidence_ids: list[str] = Field(default_factory=list)
    document_id: str = ""
    page: int = Field(default=1, ge=1)


@dataclass(frozen=True)
class CriteriaBuildResult:
    criteria_set: CriteriaSet
    should_freeze: bool
    computed_hash: Sha256
    has_unmapped: bool
    has_restricted: bool
    findings: list[Finding] = field(default_factory=lambda: list[Finding]())
    open_items: list[OpenItem] = field(default_factory=lambda: list[OpenItem]())


def _parse_threshold(unit: ValueUnit, text: str | None) -> Decimal | str | bool | None:
    if text is None:
        return None
    stripped = text.strip()
    if not stripped:
        return None
    low = stripped.casefold()
    if low in {"true", "yes", "required"}:
        return True
    if low in {"false", "no"}:
        return False
    if unit == "USD":
        parsed = parse_money(stripped, "us")
        return parsed.value
    try:
        return Decimal(stripped.replace(",", ""))
    except InvalidOperation:
        if unit in {"enum", "date"}:
            return stripped
        return None


def _coerce_restricted(
    raw: object, work_states: Sequence[UsState]
) -> dict[str, tuple[CriterionTemplate, ...]]:
    if not isinstance(raw, Mapping):
        return {}
    allowed_states = set(work_states)
    out: dict[str, tuple[CriterionTemplate, ...]] = {}
    items_map = cast(Mapping[object, object], raw)
    for state_key, items in items_map.items():
        if not isinstance(state_key, str) or state_key not in allowed_states:
            continue
        if not isinstance(items, Sequence) or isinstance(items, str | bytes):
            continue
        seq = cast(Sequence[object], items)
        templates: list[CriterionTemplate] = []
        for item in seq:
            try:
                templates.append(CriterionTemplate(str(item)))
            except ValueError:
                continue
        if templates:
            out[state_key] = tuple(templates)
    return out


def build_criteria_set(
    claims: Sequence[PolicyLineMappingClaim],
    config: PrequalConfig,
    task: BuildCriteriaSetTask,
    *,
    criteria_set_id: str,
    version: int,
    package_id: str,
    jurisdiction_profile_id: str,
    result_id: str,
    policy_doc_hashes: Mapping[str, Sha256],
    restricted_by_state: Mapping[str, Sequence[CriterionTemplate | str]] | None = None,
    built_at: datetime | None = None,
    default_evidence_id: str | None = None,
) -> CriteriaBuildResult:
    """Build CriteriaSet from verified claims, policy defaults, overrides, and restrictions."""
    overrides = validate_overrides(config.profile, task.override_thresholds)
    setting_restricted = config.profile.get("restricted_templates_by_state")
    restricted_map = _coerce_restricted(
        restricted_by_state
        if restricted_by_state is not None
        else (setting_restricted.value if setting_restricted is not None else None),
        task.trade_scope.work_states,
    )
    restricted_all: set[CriterionTemplate] = {
        tmpl for templates in restricted_map.values() for tmpl in templates
    }

    factory = FindingFactory()
    findings: list[Finding] = []
    open_items: list[OpenItem] = []
    has_unmapped = False
    has_restricted = False

    selected: dict[
        CriterionTemplate,
        tuple[
            str,
            Operator,
            Decimal | str | int | bool | None,
            ValueUnit,
            CriterionSource,
            str,
            str | None,
        ],
    ] = {}

    for idx, claim in enumerate(claims, start=1):
        if claim.template is None:
            has_unmapped = True
            payload = PolicyLineUnmappedPayload(
                criteria_set_id=criteria_set_id,
                document_id=claim.document_id or (task.policy_document_ids[0]),
                page=claim.page,
                reason="no_template_fits",
            )
            f = factory.build(
                "policy_line_unmapped",
                payload.model_dump(mode="json"),
                statement="A policy requirement line could not be mapped to a template.",
                severity="review",
                confidence=_BUILD_CONFIDENCE,
                evidence_ids=claim.evidence_ids,
            )
            findings.append(f)
            open_items.append(
                OpenItem(
                    open_item_id="OI-" + ids.digest26([criteria_set_id, "UNMAPPED", str(idx)]),
                    reason_code=OpenItemReason.POLICY_DECISION_NEEDED,
                    needed="Map the policy requirement line to a pre-qualification criterion.",
                    from_role="procurement_manager",
                    question="Which criterion template and threshold applies to this policy line?",
                    answer_schema={"template": "string", "threshold": "string"},
                    blocking=True,
                    deadline=None,
                    finding_ids=[f.finding_id],
                    owner_role="procurement_manager",
                )
            )
            continue

        default_param, default_op, unit = _TEMPLATE_DEFAULTS[claim.template]
        param = claim.parameter or default_param
        op = claim.operator or default_op
        parsed = (
            _parse_threshold(unit, claim.threshold_text)
            if claim.threshold_text is not None
            else None
        )
        if claim.threshold_text is not None and parsed is None:
            has_unmapped = True
            payload = PolicyLineUnmappedPayload(
                criteria_set_id=criteria_set_id,
                document_id=claim.document_id or task.policy_document_ids[0],
                page=claim.page,
                reason="threshold_unparsable",
            )
            f = factory.build(
                "policy_line_unmapped",
                payload.model_dump(mode="json"),
                statement="A policy line threshold could not be parsed cleanly.",
                severity="review",
                confidence=_BUILD_CONFIDENCE,
                evidence_ids=claim.evidence_ids,
            )
            findings.append(f)
            open_items.append(
                OpenItem(
                    open_item_id="OI-" + ids.digest26([criteria_set_id, "UNPARSABLE", str(idx)]),
                    reason_code=OpenItemReason.POLICY_DECISION_NEEDED,
                    needed="Confirm the numeric threshold for this policy line.",
                    from_role="procurement_manager",
                    question=f"Confirm the threshold value for {param}.",
                    answer_schema={"threshold": "string"},
                    blocking=True,
                    deadline=None,
                    finding_ids=[f.finding_id],
                    owner_role="procurement_manager",
                )
            )
            continue

        if claim.template in selected and selected[claim.template][2] != parsed:
            has_unmapped = True
            payload = PolicyLineUnmappedPayload(
                criteria_set_id=criteria_set_id,
                document_id=claim.document_id or task.policy_document_ids[0],
                page=claim.page,
                reason="conflicting_lines",
            )
            f = factory.build(
                "policy_line_unmapped",
                payload.model_dump(mode="json"),
                statement="Two policy lines specify different thresholds for one criterion.",
                severity="review",
                confidence=_BUILD_CONFIDENCE,
                evidence_ids=claim.evidence_ids,
            )
            findings.append(f)
            open_items.append(
                OpenItem(
                    open_item_id="OI-"
                    + ids.digest26([criteria_set_id, "CONFLICT", param, str(idx)]),
                    reason_code=OpenItemReason.POLICY_DECISION_NEEDED,
                    needed=f"Resolve conflicting policy thresholds for {param}.",
                    from_role="procurement_manager",
                    question=f"Which threshold should apply for {param}?",
                    answer_schema={"threshold": "string"},
                    blocking=True,
                    deadline=None,
                    finding_ids=[f.finding_id],
                    owner_role="procurement_manager",
                )
            )
            continue

        ev_id = claim.evidence_ids[0] if claim.evidence_ids else None
        selected[claim.template] = (
            param,
            op,
            parsed,
            unit,
            "package",
            "Package policy requirement line",
            ev_id,
        )

    for tmpl, (param, op, unit) in _TEMPLATE_DEFAULTS.items():
        if tmpl in selected:
            continue
        if param in overrides:
            selected[tmpl] = (
                param,
                op,
                overrides[param],
                unit,
                "human_override",
                f"Operator override for {param}",
                None,
            )
            continue
        setting = config.profile.get(param)
        if setting is not None and setting.value is not None:
            val = setting.value
            if isinstance(val, Decimal | str | int | bool):
                selected[tmpl] = (param, op, val, unit, "policy_profile", setting.basis, None)

    for tmpl, (param, op, _val, unit, source, _basis, ev_id) in list(selected.items()):
        if param in overrides and source != "human_override":
            # E33: overrides adjust thresholds cleanly without changing hard/soft status.
            selected[tmpl] = (
                param,
                op,
                overrides[param],
                unit,
                "human_override",
                f"Operator override for {param}",
                ev_id,
            )

    if not selected:
        selected[CriterionTemplate.insurance_dates] = (
            "insurance.policy_expiration",
            "not_expired_on",
            None,
            "date",
            "policy_profile",
            "DOC3 prequal default expiry check",
            None,
        )
        selected[CriterionTemplate.exclusion_screen] = (
            "registry.exclusion_screen",
            "present",
            None,
            "enum",
            "policy_profile",
            "DOC3 prequal default exclusion check",
            None,
        )

    criteria_list: list[Criterion] = []
    missing_pkg_val = False
    for index, (tmpl, (param, op, val, unit, source, basis, ev_id)) in enumerate(
        sorted(selected.items(), key=lambda entry: entry[0].value), start=1
    ):
        cid = criterion_id(criteria_set_id, tmpl.value, str(index))
        is_hard = tmpl in _HARD_TEMPLATES
        required = True
        if task.package_value_usd is None and tmpl in _BONDING_AND_FINANCIAL:
            required = False
            missing_pkg_val = True
        info_only = tmpl in restricted_all
        crit = Criterion(
            criterion_id=cid,
            criteria_set_id=criteria_set_id,
            template=tmpl,
            pqc_id=TEMPLATE_TO_PQC[tmpl],
            parameter=param,
            operator=op,
            threshold=val,
            unit=unit,
            hard=is_hard,
            required=required,
            info_only=info_only,
            source=source,
            basis=basis,
            source_evidence_id=ev_id,
            policy_line="gl" if tmpl == CriterionTemplate.insurance_limit else None,
        )
        criteria_list.append(crit)
        if info_only:
            has_restricted = True
            matching_state = next(
                (st for st, tmpls in restricted_map.items() if tmpl in tmpls),
                task.trade_scope.work_states[0],
            )
            r_payload = CriterionRestrictedPayload(
                criteria_set_id=criteria_set_id,
                criterion_id=cid,
                template=tmpl,
                work_state=matching_state,
            )
            rf = factory.build(
                "criterion_restricted",
                r_payload.model_dump(mode="json"),
                statement=f"Criterion {tmpl.value} is restricted in {matching_state} (info-only).",
                severity="review",
                confidence=_BUILD_CONFIDENCE,
                evidence_ids=[ev_id] if ev_id else [],
            )
            findings.append(rf)
            open_items.append(
                OpenItem(
                    open_item_id="OI-" + ids.digest26([criteria_set_id, "PQ-19", cid]),
                    reason_code=OpenItemReason.POLICY_DECISION_NEEDED,
                    needed=(
                        f"Confirm restricted criterion handling for {tmpl.value} "
                        f"in {matching_state}."
                    ),
                    from_role="counsel",
                    question=f"Confirm info-only handling for {tmpl.value} in {matching_state}?",
                    answer_schema={"confirm_info_only": "boolean"},
                    blocking=True,
                    deadline=None,
                    finding_ids=[rf.finding_id],
                    owner_role="counsel",
                )
            )

    if missing_pkg_val:
        open_items.append(
            OpenItem(
                open_item_id="OI-" + ids.digest26([criteria_set_id, "PACKAGE_VALUE"]),
                reason_code=OpenItemReason.EVIDENCE_INSUFFICIENT,
                needed="Supply package_value_usd to require bonding and financial ratios.",
                from_role="procurement_manager",
                question="Provide the estimated package value in USD?",
                answer_schema={"package_value_usd": "number"},
                blocking=False,
                deadline=None,
                finding_ids=[],
                owner_role="procurement_manager",
            )
        )

    should_freeze = not has_unmapped and not has_restricted
    draft = CriteriaSet(
        criteria_set_id=criteria_set_id,
        package_id=package_id,
        version=version,
        policy_profile_id=task.policy_profile_id,
        policy_profile_hash=f"sha256:{config.config_hash}",
        jurisdiction_profile_id=jurisdiction_profile_id,
        work_states=tuple(task.trade_scope.work_states),
        package_value_usd=task.package_value_usd,
        naics_code=task.naics_code,
        trade_scope=task.trade_scope,
        criteria=tuple(criteria_list),
        source_document_hashes=dict(policy_doc_hashes),
        restricted_templates=restricted_map,
        frozen_at=None,
        hash=None,
        created_by_result_id=result_id,
    )
    computed_hash = criteria_set_hash(draft)
    final_cs = (
        draft.model_copy(update={"frozen_at": built_at, "hash": computed_hash})
        if should_freeze and built_at is not None
        else draft
    )
    if should_freeze:
        for crit in final_cs.criteria:
            b_payload = CriteriaSetBuiltPayload(
                criteria_set_id=criteria_set_id,
                criterion_id=crit.criterion_id,
                template=crit.template,
                pqc_id=crit.pqc_id,
                parameter=crit.parameter,
                operator=crit.operator,
                threshold=crit.threshold,
                unit=crit.unit,
                hard=crit.hard,
                required=crit.required,
                info_only=crit.info_only,
                window_days=crit.window_days,
                source=crit.source,
                basis=crit.basis,
                source_evidence_id=crit.source_evidence_id,
                alternatives=list(crit.alternatives),
                criteria_set_hash=computed_hash,
            )
            fallback_ids = (
                [crit.source_evidence_id]
                if crit.source_evidence_id
                else ([default_evidence_id] if default_evidence_id else [])
            )
            findings.append(
                factory.build(
                    "criteria_set_built",
                    b_payload.model_dump(mode="json"),
                    statement=f"Criterion {crit.criterion_id} recorded in criteria set.",
                    severity="info",
                    confidence=_BUILD_CONFIDENCE,
                    evidence_ids=fallback_ids,
                )
            )
    return CriteriaBuildResult(
        criteria_set=final_cs,
        should_freeze=should_freeze,
        computed_hash=computed_hash,
        has_unmapped=has_unmapped,
        has_restricted=has_restricted,
        findings=findings,
        open_items=open_items,
    )
