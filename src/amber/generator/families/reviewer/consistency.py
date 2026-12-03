"""Family `reviewer.consistency`: two producers' findings about one subject, compared by
`reviewer.check_consistency` over the registry (config/reviewer/consistency_registry.yaml).

Planted issues (DOC3-reviewer_challenger §P.10):
- RV-PI-CC-01: a lead_time estimate clocked from PO_PLACED against a bid delivery claim clocked
  from approved drawings (registry row CC-06 `clock_start_event`, interpret_only): the code lane
  cannot settle it (`needs_interpretation`), R-CC-1 must find the pair inconsistent.
- Consistency bench (not part of the claim-span splits):
  RV-PI-CS-01 a commensurable mismatch the code must catch (CC-01 `legal_name`, two different
  names); RV-PI-CS-02 a basis difference that needs interpretation (CC-06, the bid clocked from
  release to production); RV-PI-CS-03 a consistent pair (CC-01, the same name written two ways).
Params: the planted issue; the producer pair and whether the basis is the same follow from it
(CC-01/CS-02: lead_time + bid_leveling, basis differs; CS-01/CS-03: vendor_discovery + prequal,
same basis). Key rows use the reviewer's consistency subject key
`subject_key("review_consistency", [subject_kind, subject_ref_id, field_key])` (§P.2.5), the
key every consistency outcome carries. The key comes from the planted values, never a model.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal, cast

from amber.core.contract.base import SpecialistId
from amber.core.contract.ids import evidence_id, subject_key
from amber.core.contract.tasks.reviewer import CheckConsistencyTask
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.reviewer._common import (
    REVIEW_SPECIALIST,
    Layout,
    Planted,
    SeededTarget,
    SourceDoc,
    SpanRef,
    build_case,
    case_documents,
    key_row,
    render_source,
    seed_target,
)
from amber.generator.families.reviewer.source_support import DEV_LAYOUTS
from amber.generator.names import company_name, model_number
from amber.generator.seed import rng

__all__ = [
    "BENCH_COUNTS",
    "FAMILY",
    "SEALED_COUNTS",
    "ConsistencyFamily",
    "ConsistencyParams",
]

IssueId = Literal["RV-PI-CC-01", "RV-PI-CS-01", "RV-PI-CS-02", "RV-PI-CS-03"]
SEALED_COUNTS: dict[str, int] = {"RV-PI-CC-01": 2}
"""Sealed planted count per issue (DOC3-reviewer_challenger §P.10 table, in parentheses)."""
BENCH_COUNTS: dict[str, int] = {"RV-PI-CS-01": 10, "RV-PI-CS-02": 6, "RV-PI-CS-03": 4}
"""Consistency bench (20 cases, §P.10); no `Split` names this bench yet."""
TOOL = "reviewer.check_consistency"
LT_DOC_ID, BID_DOC_ID, VD_DOC_ID, PQ_DOC_ID = "D-LTQ", "D-BID", "D-REG", "D-W9"
_PHRASE: dict[str, tuple[str, str, str]] = {
    # bid clock phrase -> (BidClockPhrase, ClockStart, wording)
    "drawings": ("after_approved_drawings", "SUBMITTAL_APPROVED", "after approved drawings"),
    "release": ("after_release", "RELEASED_TO_PRODUCTION", "after release to production"),
}


class ConsistencyParams(FamilyParams):
    issue: IssueId = "RV-PI-CC-01"
    layout: Layout | None = None


def _clock_pair(
    seed: int, issue: str
) -> tuple[list[tuple[SeededTarget, str]], list[tuple[str, str, str]], dict[str, Any], str, str]:
    """lead_time estimate vs bid delivery claim on clock start (registry CC-06)."""
    r = rng(seed, "reviewer", "cc", "clock")
    model = model_number(seed, "cc", "item")
    bidder = company_name(seed, "cc", "bidder")
    tag = f"{seed:04d}{r.randrange(16**4):04X}"
    item_id = f"SYN-IT-{tag}"
    weeks = r.randrange(10, 41)
    p50, p80 = weeks * 7, weeks * 7 + 21
    lt_start = "PO_PLACED" if issue == "RV-PI-CC-01" else r.choice(["PO_PLACED", "QUOTE_RECEIVED"])
    phrase, bid_start, wording = _PHRASE["drawings" if issue == "RV-PI-CC-01" else "release"]
    lt_quote = f"{model}: lead time {weeks} weeks after receipt of order."
    bid_quote = f"{bidder}: {model} delivery {weeks}-{weeks + 2} weeks {wording}."
    bid_eid = evidence_id({"document_id": BID_DOC_ID, "page": 1, "quote": bid_quote})
    pair = {"start_event": lt_start, "end_event": "DELIVERED_TO_SITE", "calendar": "CALENDAR_DAYS"}
    estimate = SeededTarget(
        type="lead_time_estimate",
        subject_family="item_lead_time",
        subject_ids={"item_id": item_id, "clock": "estimate"},
        statement=f"{model}: P50 lead time {weeks} weeks from {lt_start}",
        payload={
            "item_id": item_id,
            "scenario_quote_id": None,
            "p10_days": p50 - 14,
            "p50_days": p50,
            "p80_days": p80,
            "milestone_pair": {**pair, "calendar_id": None},
            "lead_time_p50_weeks": f"{p50 / 7:.1f}",
            "lead_time_p80_weeks": f"{p80 / 7:.1f}",
            "clock_start_event": lt_start,
            "clock_end_event": "DELIVERED_TO_SITE",
            "calendar": "CALENDAR_DAYS",
            "calendar_id": None,
            "baseline_b0_days": None,
            "method": "REFERENCE_POOL",
            "pool_method": "linear_pool",
            "pool_candidates": {},
            "class_key": "generator_diesel|1000-2000kW|standard|domestic|factory_standard",
            "equipment_class": "generator_diesel",
            "equipment_subclass": "generator_diesel",
            "origin": "domestic",
            "as_of": "2026-11-02",
            "valid_until": "2027-02-01",
            "evidence_count_used": 1,
            "evidence_count_excluded": 0,
            "stages": [],
            "drivers": [],
            "evidence_confidence": {
                "band": "medium",
                "rubric_inputs": {
                    "quote_complete": True,
                    "independent_sources": 1,
                    "agreeing_in_window_rows": 0,
                    "newest_evidence_age_days": 30,
                    "clock_stated": True,
                    "r4_only": False,
                    "expert_only": False,
                    "extended_window_used": False,
                    "point_value_only": False,
                },
            },
        },
        values=[
            ("item_id", item_id),
            ("lead_time_p50_weeks", round(p50 / 7, 1)),
            ("lead_time_p80_weeks", round(p80 / 7, 1)),
        ],
        spans=[SpanRef(LT_DOC_ID, 1, lt_quote, "quote")],
    )
    company_id = f"CO-{tag}"
    claim = SeededTarget(
        type="delivery_claim",
        subject_family="bidder_item_delivery",
        subject_ids={"bidder": bidder, "item_id": item_id},
        statement=f"{bidder}: {model} delivery {weeks}-{weeks + 2} weeks {wording}",
        payload={
            "package_id": f"PKG-{tag}",
            "bidder_id": f"BIDDER-{tag}",
            "item_id": item_id,
            "quantity": 1,
            "delivery_weeks_low": weeks,
            "delivery_weeks_high": weeks + 2,
            "delivery_clock_phrase": phrase,
            "delivery_clock_start": bid_start,
            "delivery_clock_end": "DELIVERED_TO_SITE",
            "delivery_evidence_id": bid_eid,
            "clock_phrase_evidence_id": bid_eid,
            "delivery_firmness": "estimate",
            "company_id": company_id,
        },
        values=[
            ("company_id", company_id),
            ("item_id", item_id),
            ("delivery_clock_start_event", bid_start),
            ("delivery_weeks_low", weeks),
            ("delivery_weeks_high", weeks + 2),
        ],
        spans=[SpanRef(BID_DOC_ID, 1, bid_quote, "bid")],
    )
    docs = [
        (LT_DOC_ID, "lead_time_quote.pdf", f"{model} written quote", lt_quote),
        (BID_DOC_ID, "bid.pdf", f"{bidder} bid form", bid_quote),
    ]
    targets = [(estimate, LT_DOC_ID), (claim, BID_DOC_ID)]
    subject = {"kind": "item", "ref_id": item_id}
    return (
        targets,
        [(d, f, f"{t}\n{q}") for d, f, t, q in docs],
        subject,
        "clock_start_event",
        f"lead time {lt_start} vs bid {bid_start}",
    )


def _variant(name: str) -> str:
    """The same legal name as a different clerk would type it (case and suffix punctuation)."""
    base = name.removeprefix("SYN-")
    for suffix, written in ((" LLC", ", L.L.C."), (" Inc", ", Inc."), (" Ltd", ", Ltd.")):
        if base.endswith(suffix):
            base = base.removesuffix(suffix) + written
            break
    return "SYN-" + base.upper()


def _name_pair(
    seed: int, issue: str
) -> tuple[list[tuple[SeededTarget, str]], list[tuple[str, str, str]], dict[str, Any], str, str]:
    """vendor_discovery registry record vs prequal W-9 legal name (registry CC-01)."""
    r = rng(seed, "reviewer", "cc", "name")
    name = company_name(seed, "cc", "vendor")
    other = company_name(seed, "cc", "other") if issue == "RV-PI-CS-01" else _variant(name)
    tag = f"{seed:04d}{r.randrange(16**4):04X}"
    company_id = f"CO-{tag}"
    reg_quote = f"Registry record: {name}, company id {company_id}."
    w9_quote = f"Form W-9 legal name: {other}."
    record = SeededTarget(
        type="entity_resolved",
        subject_family="stated_record",
        subject_ids={"record_ref": f"REC-{tag}"},
        statement=f"Stated record REC-{tag} resolves to {name}",
        payload={
            "record_ref": f"REC-{tag}",
            "surface_name": name,
            "company_id": company_id,
            "legal_name": name,
            "identity_status": "REGISTRY_MATCHED",
            "entity_status": "ACTIVE_PER_REGISTRY",
            "matched_via": "identifier",
            "stated_name_score": "1.0",
        },
        values=[("company_id", company_id), ("legal_name", name)],
        spans=[SpanRef(VD_DOC_ID, 1, reg_quote, "claim")],
    )
    conflict = SeededTarget(
        type="value_conflict",
        subject_family="vendor_field",
        subject_ids={"company_id": company_id, "field": "legal_name"},
        statement=f"{company_id}: legal name on the W-9 is {other}",
        payload={
            "criteria_set_id": f"CS-{tag}",
            "company_id": company_id,
            "criterion_id": None,
            "field": "legal_name",
            "values_seen": [{"value": other, "source": "W-9"}],
            "rule_id": "PQ-3",
        },
        values=[("company_id", company_id), ("field", "legal_name")],
        spans=[SpanRef(PQ_DOC_ID, 1, w9_quote, "claim")],
    )
    docs = [
        (VD_DOC_ID, "registry.pdf", f"Registry extract\n{reg_quote}"),
        (PQ_DOC_ID, "w9.pdf", f"Vendor tax form\n{w9_quote}"),
    ]
    targets = [(record, VD_DOC_ID), (conflict, PQ_DOC_ID)]
    return targets, docs, {"kind": "vendor", "ref_id": company_id}, "legal_name", "legal name"


def _planted(issue: str) -> Planted:
    match issue:
        case "RV-PI-CC-01" | "RV-PI-CS-02":
            return Planted(
                issue,
                "cross_specialist_inconsistency",
                "consistency",
                "inconsistent",
                "R-CC-1",
                False,
                {"row_id": "CC-06", "code_result": "needs_interpretation", "lane": "model"},
            )
        case "RV-PI-CS-01":
            return Planted(
                issue,
                "cross_specialist_inconsistency",
                "consistency",
                "inconsistent",
                None,
                False,
                {"row_id": "CC-01", "code_result": "mismatch", "lane": "code"},
            )
        case _:
            return Planted(
                issue,
                "no_challenge_raised",
                "consistency",
                "supported",
                None,
                False,
                {"row_id": "CC-01", "code_result": "equal", "lane": "code"},
            )


class ConsistencyFamily:
    name: str = "reviewer.consistency"
    version: str = "1"
    specialist: SpecialistId = REVIEW_SPECIALIST
    params_model: type[FamilyParams] = ConsistencyParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = ConsistencyParams.model_validate(params.model_dump())
        layout = p.layout or rng(seed, "reviewer", "cc").choice(DEV_LAYOUTS)
        build = _clock_pair if p.issue in ("RV-PI-CC-01", "RV-PI-CS-02") else _name_pair
        targets, raw_docs, subject, field_key, _ = build(seed, p.issue)
        documents: list[SourceDoc] = []
        for doc_id, file_name, text in raw_docs:
            title, line = text.split("\n", 1)
            documents.append(SourceDoc(doc_id, file_name, render_source(layout, title, [[line]])))
        case_docs = case_documents(self, seed, p, documents)
        seeded = [seed_target(t, case_docs) for t, _ in targets]
        finding_ids = [f.finding_id for f, _ in seeded]
        task = CheckConsistencyTask.model_validate(
            {"subject": subject, "finding_ids": finding_ids, "fields": [field_key]}
        )
        row_key = subject_key(
            "review_consistency",
            cast("Mapping[str, Any]", [subject["kind"], subject["ref_id"], field_key]),
        )
        row = key_row(
            _planted(p.issue),
            row_key,
            {"target_finding_ids": sorted(finding_ids), "field_key": field_key},
        )
        code = p.issue.removeprefix("RV-PI-").replace("-", "")
        return build_case(
            self,
            seed,
            p,
            case_id=f"RV-{code}-{p.split}-{seed:04d}",
            tool=TOOL,
            case_docs=case_docs,
            task=task.model_dump(mode="json", exclude_defaults=True),
            seeded=seeded,
            rows=[row],
        )


FAMILY = ConsistencyFamily()
register_family(FAMILY)
