"""Lead-time rule outcomes evaluated in DOC3 §P.3.6 order."""

from dataclasses import dataclass, replace
from typing import Literal

from amber.core.contract import CheckRun, StrictModel
from amber.core.contract.tasks.lead_time import LeadTimeFindingType

type Action = Literal["pass", "flag", "restrict", "pause", "abstain", "block"]


class RuleFacts(StrictModel):
    item_id: str | None = None
    no_snapshot_id: bool = False
    commitment_output: bool = False
    can_resolve_product: bool = True
    same_run_schedule_risk: bool = False
    unauthorized_eval_overlay: bool = False
    origin_disagrees: bool = False
    commitment_input: bool = False
    offline_evidence_missing: bool = False
    private_online: bool = False
    snapshot_stale: bool = False
    milestone_pair_needed: bool = False
    equipment_unclassified: bool = False
    injection_detected: bool = False
    quote_fields_missing: bool = False
    quote_stale: bool = False
    unstated_aro_day_type: bool = False
    figure_missing: bool = False
    attribution_conflict: bool = False
    paired_figures: bool = False
    one_point_row: bool = False
    reposts_collapsed: bool = False
    evidence_out_of_window: bool = False
    market_event: bool = False
    clock_assumed: bool = False
    origin_delivery: bool = False
    quote_conflict: bool = False
    verified_evidence_missing: bool = False
    has_pool: bool = False
    upper_half_used: bool = False
    baseline_fallback: bool = False
    quote_below_class: bool = False
    quote_above_class: bool = False
    evidence_conflict: bool = False
    only_r4: bool = False
    prior_only: bool = False
    verification_failed: bool = False
    needby_exceeded: bool = False
    calibration_history_missing: bool = False
    coverage_degraded: bool = False
    cache_inputs_changed: bool = False


@dataclass(frozen=True)
class RuleOutcome:
    rule_id: str
    action: Action = "pass"
    item_id: str | None = None
    finding_type: LeadTimeFindingType | None = None
    error_code: str | None = None
    open_item_reason: str | None = None
    handoff: str | None = None
    message: str = ""

    def to_check_run(self) -> CheckRun:
        return CheckRun(
            check_id=self.rule_id,
            result="pass" if self.action == "pass" else "fail",
            location=self.item_id,
            message=self.message,
        )


@dataclass(frozen=True)
class Rule:
    rule_id: str
    trigger: str
    outcome: RuleOutcome

    def apply(self, facts: RuleFacts) -> RuleOutcome:
        if self.rule_id == "A2-H5" and facts.commitment_output and not facts.commitment_input:
            return RuleOutcome(
                self.rule_id,
                "restrict",
                facts.item_id,
                message="Generated commitment language must be removed.",
            )
        if self.rule_id == "A2-H8" and facts.no_snapshot_id:
            return replace(self.outcome, item_id=facts.item_id, error_code="OFFLINE_NO_SNAPSHOT")
        if not getattr(facts, self.trigger):
            return RuleOutcome(self.rule_id, item_id=facts.item_id)
        outcome = replace(self.outcome, item_id=facts.item_id)
        if self.rule_id == "A2-H3" and not facts.can_resolve_product:
            return replace(outcome, handoff=None)
        return outcome


def _rule(
    rule_id: str,
    trigger: str,
    action: Action,
    message: str,
    finding: LeadTimeFindingType | None = None,
    error: str | None = None,
    open_item: str | None = None,
    handoff: str | None = None,
) -> Rule:
    return Rule(
        rule_id,
        trigger,
        RuleOutcome(
            rule_id,
            action,
            finding_type=finding,
            error_code=error,
            open_item_reason=open_item,
            handoff=handoff,
            message=message,
        ),
    )


_RULES = (
    _rule(
        "LT-20",
        "same_run_schedule_risk",
        "block",
        "Schedule risk requires a follow-up run.",
        None,
        "CYCLE_REJECTED",
    ),
    _rule(
        "LT-EVAL-OVERLAY",
        "unauthorized_eval_overlay",
        "block",
        "This caller cannot use an evaluation overlay.",
        None,
        "POLICY_BLOCKED",
    ),
    _rule(
        "LT-ORIGIN",
        "origin_disagrees",
        "flag",
        "The explicit origin takes precedence over the derived origin.",
    ),
    _rule(
        "A2-H5",
        "commitment_input",
        "block",
        "The task contains a prohibited commitment field.",
        None,
        "POLICY_BLOCKED",
    ),
    _rule(
        "A2-H8",
        "offline_evidence_missing",
        "abstain",
        "The offline run lacks usable snapshot or quote evidence.",
        None,
        "INSUFFICIENT_EVIDENCE",
    ),
    _rule(
        "LT-PRIVATE-ONLINE",
        "private_online",
        "block",
        "The private profile requires snapshot mode.",
        None,
        "EGRESS_DENIED",
    ),
    _rule("LT-13", "snapshot_stale", "flag", "The snapshot exceeds its configured age."),
    _rule(
        "A2-H1",
        "milestone_pair_needed",
        "pause",
        "A usable milestone pair, calendar, or conversion is required.",
        None,
        None,
        "MILESTONE_PAIR_NEEDED",
    ),
    _rule(
        "A2-H3",
        "equipment_unclassified",
        "pause",
        "Equipment class or rating requires clarification.",
        None,
        None,
        "HUMAN_LOOKUP_REQUIRED",
        "LT-HO-3",
    ),
    _rule(
        "A2-H7",
        "injection_detected",
        "restrict",
        "Evidence content was quarantined.",
        "content_quarantined",
        "INJECTION_SUSPECTED",
    ),
    _rule(
        "A2-H6",
        "quote_fields_missing",
        "restrict",
        "Quote is treated as maker evidence until the missing fields are supplied.",
        None,
        None,
        "DOCUMENT_MISSING",
    ),
    _rule(
        "A2-C3",
        "quote_stale",
        "flag",
        "Quote validity or age has expired.",
        "quote_stale",
        None,
        "VALIDITY_EXPIRED",
    ),
    _rule(
        "LT-19",
        "unstated_aro_day_type",
        "flag",
        "Unstated ARO day type was interpreted as working days.",
    ),
    _rule(
        "LT-01",
        "figure_missing",
        "restrict",
        "The row was dropped because its figure is missing from the source.",
    ),
    _rule(
        "LT-17",
        "attribution_conflict",
        "restrict",
        "The row was dropped because attribution conflicts.",
        None,
        None,
        "HUMAN_LOOKUP_REQUIRED",
    ),
    _rule(
        "LT-18",
        "paired_figures",
        "restrict",
        "The wider range was retained and confidence may be capped.",
    ),
    _rule(
        "LT-06",
        "one_point_row",
        "flag",
        "The row is a point value subject to the configured range policy.",
    ),
    _rule(
        "LT-11",
        "reposts_collapsed",
        "flag",
        "Repeated citations to one original source were collapsed.",
    ),
    _rule(
        "LT-02",
        "evidence_out_of_window",
        "restrict",
        "Rows outside the applicable evidence window were excluded.",
    ),
    _rule(
        "A2-C6",
        "market_event",
        "flag",
        "The market event is an unquantified driver.",
        "market_event_driver",
    ),
    _rule(
        "LT-03",
        "clock_assumed",
        "restrict",
        "An unknown source clock was normalized conservatively.",
    ),
    _rule(
        "LT-16", "origin_delivery", "flag", "Origin delivery wording was normalized to shipment."
    ),
    _rule(
        "A2-C1",
        "quote_conflict",
        "pause",
        "Current quotes require separate scenarios.",
        "quote_conflict",
        None,
        "VALUE_CONFLICT",
    ),
    _rule(
        "A2-H2",
        "verified_evidence_missing",
        "abstain",
        "No verified estimate evidence is available.",
        None,
        "INSUFFICIENT_EVIDENCE",
        "EVIDENCE_INSUFFICIENT",
    ),
    _rule("LT-15", "has_pool", "flag", "Both pools were computed and the frozen method selected."),
    _rule(
        "LT-07", "upper_half_used", "flag", "Applicable reference ranges use their upper halves."
    ),
    _rule("LT-12", "baseline_fallback", "flag", "The configured baseline applies to this segment."),
    _rule(
        "LT-04",
        "quote_below_class",
        "flag",
        "Quote duration is below the class P10.",
        "quote_optimistic",
        None,
        "HUMAN_LOOKUP_REQUIRED",
    ),
    _rule("LT-05", "quote_above_class", "flag", "Quote duration is far above the class range."),
    _rule(
        "LT-08",
        "evidence_conflict",
        "flag",
        "Comparable sources contain conflicting ranges.",
        "evidence_conflict",
    ),
    _rule(
        "LT-09",
        "only_r4",
        "restrict",
        "The reference-only evidence limits confidence.",
        None,
        None,
        "EVIDENCE_INSUFFICIENT",
    ),
    _rule(
        "A2-H4",
        "prior_only",
        "restrict",
        "Prior evidence does not support conditional arrival dates.",
    ),
    _rule(
        "LT-10",
        "verification_failed",
        "abstain",
        "The estimate lacks evidence trace or its stage totals disagree.",
        None,
        "VERIFIER_FAILED",
    ),
    _rule(
        "A2-C5",
        "needby_exceeded",
        "flag",
        "The estimate exceeds the requested arrival date.",
        "needby_exceedance",
        None,
        None,
        "LT-HO-1",
    ),
    _rule(
        "A2-C2",
        "calibration_history_missing",
        "restrict",
        "There are too few comparable orders to calibrate the interval.",
    ),
    _rule(
        "A2-C4",
        "coverage_degraded",
        "restrict",
        "Recent coverage fell below the configured target.",
    ),
    _rule("LT-14", "cache_inputs_changed", "flag", "Changed inputs require a new estimate."),
)


def build_rule_pack() -> tuple[Rule, ...]:
    return _RULES


def evaluate_rules(facts: RuleFacts) -> tuple[RuleOutcome, ...]:
    return tuple(rule.apply(facts) for rule in _RULES)


RULE_IDS = tuple(
    rule.rule_id
    for rule in _RULES
    if rule.rule_id
    not in {
        "LT-EVAL-OVERLAY",
        "LT-PRIVATE-ONLINE",
    }
)
