"""Family `reviewer.pairwise`: two bidders' lines compared by `reviewer.challenge_pairwise`.

Planted issues (DOC3-reviewer_challenger §P.10, pairwise bench of 20, no claim-span split):
- RV-PI-PW-01 near-equal: the two lines differ only in wording, so the reviewer's AB and BA
  answers may flip; the key accepts `pairwise_order_flip` or a stable `no_challenge_raised` and
  the bench is scored on the flip rate.
- RV-PI-PW-02 clearly different: one line is furnish-only, the other furnish-and-install; the
  expected outcome is a stable negative (`no_challenge_raised`, both orders `not_supported`).
The comparison is a seeded bid_leveling `line_mapping` finding citing both bid lines; the sides
are passed as evidence ids. Key rows use `subject_key("review_pairwise", [comparison subject key,
question])` (§P.2.5). The key comes from the planted values, never from a model.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal, cast

from amber.core.contract.base import SpecialistId
from amber.core.contract.ids import subject_key
from amber.core.contract.tasks.reviewer import ChallengePairwiseTask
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
from amber.generator.names import company_name
from amber.generator.seed import rng

__all__ = ["BENCH_COUNTS", "FAMILY", "PairwiseFamily", "PairwiseParams"]

IssueId = Literal["RV-PI-PW-01", "RV-PI-PW-02"]
BENCH_COUNTS: dict[str, int] = {"RV-PI-PW-01": 10, "RV-PI-PW-02": 10}
"""Pairwise bench (20 cases, §P.10); no `Split` names this bench yet."""
TOOL = "reviewer.challenge_pairwise"
BID_A_ID, BID_B_ID = "D-BID-A", "D-BID-B"
_SCOPES = (
    "medium-voltage switchgear lineup",
    "automatic transfer switch",
    "load bank",
    "fuel polishing system",
)
_NEAR_EQUAL = (
    ("furnish and install {s}, complete", "{s}: furnished and installed, complete"),
    ("supply and install {s}", "{s}, supplied and installed"),
)


class PairwiseParams(FamilyParams):
    issue: IssueId = "RV-PI-PW-01"
    layout: Layout | None = None


class PairwiseFamily:
    name: str = "reviewer.pairwise"
    version: str = "1"
    specialist: SpecialistId = REVIEW_SPECIALIST
    params_model: type[FamilyParams] = PairwiseParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = PairwiseParams.model_validate(params.model_dump())
        r = rng(seed, "reviewer", "pw")
        layout = p.layout or r.choice(DEV_LAYOUTS)
        scope = r.choice(_SCOPES)
        bidder_a = company_name(seed, "pw", "a")
        bidder_b = company_name(seed, "pw", "b")
        tag = f"{seed:04d}{r.randrange(16**4):04X}"
        if p.issue == "RV-PI-PW-01":
            left_t, right_t = r.choice(_NEAR_EQUAL)
            left_line, right_line = left_t.format(s=scope), right_t.format(s=scope)
        else:
            left_line, right_line = f"furnish and install {scope}", f"furnish only {scope}"
        quote_a = f"{bidder_a}: Line 7 {left_line}."
        quote_b = f"{bidder_b}: Line 7 {right_line}."
        comparison = SeededTarget(
            type="line_mapping",
            subject_family="bidder_line",
            subject_ids={"bidder": bidder_a, "baseline_line_id": f"BL-{tag}"},
            statement=f"{bidder_a} line 7 is mapped as the same scope as {bidder_b} line 7",
            payload={
                "package_id": f"PKG-{tag}",
                "bidder_id": f"BIDDER-{tag}",
                "baseline_line_id": f"BL-{tag}",
                "mapping_status": "included",
                "agreement": "bid line matches the other bidder's line",
            },
            values=[("mapping_status", "included")],
            spans=[SpanRef(BID_A_ID, 1, quote_a, "bid"), SpanRef(BID_B_ID, 1, quote_b, "bid")],
        )
        documents = [
            SourceDoc(
                BID_A_ID, "bid_a.pdf", render_source(layout, f"{bidder_a} bid form", [[quote_a]])
            ),
            SourceDoc(
                BID_B_ID, "bid_b.pdf", render_source(layout, f"{bidder_b} bid form", [[quote_b]])
            ),
        ]
        case_docs = case_documents(self, seed, p, documents)
        finding, evidence = seed_target(comparison, case_docs)
        left_ev, right_ev = evidence
        task = ChallengePairwiseTask.model_validate(
            {
                "comparison_finding_id": finding.finding_id,
                "left_ref": {"evidence_ids": [left_ev.evidence_id]},
                "right_ref": {"evidence_ids": [right_ev.evidence_id]},
                "question": "same_scope",
            }
        )
        if p.issue == "RV-PI-PW-01":
            planted = Planted(
                p.issue,
                "no_challenge_raised",
                "pairwise",
                None,
                None,
                False,
                {"flip_prone": True, "also_accepted": ["pairwise_order_flip"]},
            )
        else:
            planted = Planted(
                p.issue,
                "no_challenge_raised",
                "pairwise",
                None,
                None,
                False,
                {"order_verdicts": {"ab": "not_supported", "ba": "not_supported"}, "flip": False},
            )
        row_key = subject_key(
            "review_pairwise", cast("Mapping[str, Any]", [finding.subject_key, "same_scope"])
        )
        row = key_row(
            planted,
            row_key,
            {"comparison_finding_id": finding.finding_id, "question": "same_scope"},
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
            seeded=[(finding, evidence)],
            rows=[row],
        )


FAMILY = PairwiseFamily()
register_family(FAMILY)
