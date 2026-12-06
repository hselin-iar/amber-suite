"""Ordered RulePack adapter for schedule delivery risk (DOC3 §P.3.6)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

from amber.core.agent import CoreOutcome, GateEffect
from amber.core.contract.base import FindingId
from amber.core.contract.envelope import Assumption, CheckRun, ErrorItem, OpenItem
from amber.core.contract.finding import Finding
from amber.core.contract.registries import ErrorCode
from amber.core.contract.tasks.schedule_risk import RiskClass
from amber.core.specialist import RulePack, RunContext
from amber.specialists.schedule_risk.ids import (
    DCMA_IDS,
    PC_IDS,
    SR_1,
    SR_2,
    SR_3,
    SR_4,
    SR_5,
    SR_6,
    SR_7,
    SR_8,
    SR_9,
    SR_10,
    SR_11,
    SR_12,
    SR_13,
    SR_14,
    SR_15,
    SR_16,
    SR_17,
    SR_18,
    SR_19,
    SR_20,
)
from amber.specialists.schedule_risk.models import RuleOutcome
from amber.specialists.schedule_risk.open_items import open_item_from_rule
from amber.specialists.schedule_risk.rules.output_lint import check_sr_8, check_sr_19
from amber.specialists.schedule_risk.session import ScheduleSession
from amber.specialists.schedule_risk.status import decide_envelope_status

__all__ = ["RULE_ORDER", "ScheduleRiskRulePack", "build_rule_pack"]

RULE_ORDER: tuple[str, ...] = (
    SR_9,
    SR_1,
    SR_18,
    SR_12,
    SR_11,
    *DCMA_IDS,
    *PC_IDS,
    SR_4,
    SR_2,
    SR_5,
    SR_13,
    SR_6,
    SR_3,
    SR_17,
    SR_14,
    SR_7,
    SR_8,
    SR_16,
    SR_10,
    SR_15,
    SR_20,
    SR_19,
)
_ORDER_RANK: dict[str, int] = {rid: idx for idx, rid in enumerate(RULE_ORDER)}


class ScheduleRiskRulePack:
    """Applies SR-8/SR-19 linters, materialises checks/open items/gates, and sets status."""

    def __init__(self, cfg: Mapping[str, Any]) -> None:
        self._cfg = dict(cfg)

    @property
    def version(self) -> str:
        return str(self._cfg.get("version") or "sr-1.0.0")

    def apply(self, outcome: CoreOutcome, ctx: RunContext) -> CoreOutcome:
        session = outcome.data if isinstance(outcome.data, ScheduleSession) else None
        rulepack = session.cfg if session is not None else self._cfg

        finish_effect_items = {
            str(f.payload.get("item_id"))
            for f in outcome.findings
            if f.type == "finish_effect" and f.payload.get("computation_id")
        }
        linted_findings: list[Finding] = []
        downgraded_items: set[str] = set()
        lint_outcomes: list[RuleOutcome] = []

        for f in outcome.findings:
            item_id = str(f.payload.get("item_id") or "")
            sr8 = check_sr_8(
                f.statement,
                has_finish_effect=(item_id in finish_effect_items),
                location=f.finding_id,
            )
            lint_outcomes.append(sr8.rule_outcome)
            if sr8.downgrade_to_cannot_determine and item_id:
                downgraded_items.add(item_id)
            sr19 = check_sr_19(sr8.cleaned_text, rulepack, location=f.finding_id)
            lint_outcomes.append(sr19.rule_outcome)
            linted_findings.append(f.model_copy(update={"statement": sr19.cleaned_text}))

        if downgraded_items:
            updated: list[Finding] = []
            for f in linted_findings:
                if (
                    f.type == "delivery_risk_class"
                    and str(f.payload.get("item_id") or "") in downgraded_items
                ):
                    payload = dict(f.payload)
                    payload["risk_class"] = RiskClass.cannot_determine.value
                    payload["rule_ids"] = list(dict.fromkeys([*payload.get("rule_ids", ()), SR_8]))
                    updated.append(f.model_copy(update={"payload": payload}))
                else:
                    updated.append(f)
            linted_findings = updated
        outcome.findings = linted_findings

        all_outcomes: list[RuleOutcome] = list(session.rule_outcomes if session else ())
        all_outcomes.extend(lint_outcomes)
        all_outcomes.sort(key=lambda r: _ORDER_RANK.get(r.rule_id, len(RULE_ORDER)))

        seen_checks = {(c.check_id, c.location, c.result, c.message) for c in outcome.checks_run}
        seen_open_ids = {o.open_item_id for o in outcome.open_items}

        findings_by_item: dict[str, list[FindingId]] = {}
        for f in outcome.findings:
            iid = f.payload.get("item_id")
            if isinstance(iid, str):
                findings_by_item.setdefault(iid, []).append(f.finding_id)

        for ro in all_outcomes:
            for chk in ro.checks:
                key = (chk.check_id, chk.location, chk.result, chk.message)
                if key not in seen_checks:
                    seen_checks.add(key)
                    outcome.checks_run.append(
                        CheckRun(
                            check_id=chk.check_id,
                            result=chk.result,
                            location=chk.location,
                            message=chk.message,
                        )
                    )
            for oi_raw in ro.open_items:
                iid = oi_raw.get("item_id")
                fids = findings_by_item.get(str(iid), []) if iid else []
                oi: OpenItem = open_item_from_rule(oi_raw, finding_ids=fids)
                if oi.open_item_id not in seen_open_ids:
                    seen_open_ids.add(oi.open_item_id)
                    outcome.open_items.append(oi)
            for assump in ro.assumptions:
                stmt = str(
                    assump.get("statement")
                    or (
                        f"SR-14 R&R probability {assump.get('probability')} "
                        f"({assump.get('basis')}) for {assump.get('item_id')}"
                    )
                )
                imp = str(
                    assump.get("impact")
                    or f"extra_cycle_calendar_days={assump.get('extra_cycle_calendar_days')}"
                )
                fids_a: list[FindingId] = [
                    cast(FindingId, x) for x in (assump.get("finding_ids") or ())
                ]
                if not fids_a and assump.get("item_id"):
                    fids_a = findings_by_item.get(str(assump["item_id"]), [])
                outcome.assumptions.append(
                    Assumption(
                        statement=stmt,
                        impact=imp,
                        editable_by_human=bool(assump.get("editable_by_human", False)),
                        finding_ids=fids_a,
                    )
                )
            if ro.status_floor == "blocked":
                outcome.gates.append(
                    GateEffect(
                        rule_id=ro.rule_id,
                        effect="blocked",
                        error=ErrorItem(
                            code=ErrorCode.POLICY_BLOCKED,
                            message="Request includes consequential/forensic terms (SR-9)",
                            retryable=False,
                        ),
                    )
                )
            elif ro.status_floor == "needs_human":
                outcome.gates.append(GateEffect(rule_id=ro.rule_id, effect="needs_human"))

        classes = [
            RiskClass(str(f.payload["risk_class"]))
            for f in outcome.findings
            if f.type in ("delivery_risk_class", "scenario_result") and "risk_class" in f.payload
        ]
        health = (
            session.health_result.health_status if (session and session.health_result) else None
        )
        st = decide_envelope_status(
            tool=ctx.tool,
            errors=outcome.errors,
            open_items=outcome.open_items,
            findings=outcome.findings,
            verifier_dropped=outcome.verifier_dropped,
            gate_effects=[g.effect for g in outcome.gates],
            budget_exhausted=outcome.budget_exhausted,
            health_status=health,
            requested_classes=classes,
        )
        outcome.status = "partial" if st == "error" else st
        return outcome


def build_rule_pack(cfg: Mapping[str, Any]) -> RulePack:
    """Build the specialist RulePack for schedule delivery risk."""
    return ScheduleRiskRulePack(cfg)
