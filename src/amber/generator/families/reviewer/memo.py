"""Family `reviewer.memo`: a memo line about a vendor screen, checked as `memo_line`.

Planted issues (DOC3-reviewer_challenger §P.10, memo bench of 10, no claim-span split):
- RV-PI-MM-01: the memo line calls the vendor "qualified" while the cited prequal
  `vendor_screen_summary` says `screen_result=flagged` -> `memo_status_mismatch` (R-CC-2).
- RV-PI-MM-02: the memo line states the screen result as the finding does -> `no_challenge_raised`.
The status word is data inside the memo (the planted error), never an output of Amber. Key rows
use `subject_key("review_memo", [memo_line_id])` (§P.2.5). The key comes from the planted
values, never from a model.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal, cast

from amber.core.contract.base import SpecialistId
from amber.core.contract.ids import subject_key
from amber.core.contract.tasks.reviewer import ReviewFindingsTask
from amber.generator.case import Case, FamilyParams
from amber.generator.families import register_family
from amber.generator.families.reviewer._common import (
    REVIEW_SPECIALIST,
    REVIEW_TOOL,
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

__all__ = ["BENCH_COUNTS", "FAMILY", "MemoFamily", "MemoParams"]

IssueId = Literal["RV-PI-MM-01", "RV-PI-MM-02"]
BENCH_COUNTS: dict[str, int] = {"RV-PI-MM-01": 5, "RV-PI-MM-02": 5}
"""Memo bench (10 cases, §P.10); no `Split` names this bench yet."""
SCREEN_DOC_ID = "D-SCREEN"
_MISMATCH_WORD = "qualified"
"""The planted status word of RV-PI-MM-01 (§P.10), carried as memo data only."""


class MemoParams(FamilyParams):
    issue: IssueId = "RV-PI-MM-01"
    layout: Layout | None = None


class MemoFamily:
    name: str = "reviewer.memo"
    version: str = "1"
    specialist: SpecialistId = REVIEW_SPECIALIST
    params_model: type[FamilyParams] = MemoParams

    def generate(self, seed: int, params: FamilyParams) -> Case:
        p = MemoParams.model_validate(params.model_dump())
        r = rng(seed, "reviewer", "mm")
        layout = p.layout or r.choice(DEV_LAYOUTS)
        vendor = company_name(seed, "mm", "vendor")
        tag = f"{seed:04d}{r.randrange(16**4):04X}"
        flagged = r.randrange(1, 4)
        met = r.randrange(5, 12)
        quote = f"Screen result for {vendor}: flagged ({flagged} criteria flagged, {met} met)."
        summary = SeededTarget(
            type="vendor_screen_summary",
            subject_family="vendor_screen",
            subject_ids={"company_id": f"CO-{tag}", "criteria_set_id": f"CS-{tag}"},
            statement=f"{vendor}: screen result flagged ({flagged} flagged, {met} met)",
            payload={
                "criteria_set_id": f"CS-{tag}",
                "company_id": f"CO-{tag}",
                "screen_result": "flagged",
                "counts": {"met": met, "flagged": flagged},
                "valid_until": None,
                "criteria_set_hash": "sha256:" + f"{seed:064x}"[-64:],
            },
            values=[("screen_result", "flagged")],
            spans=[SpanRef(SCREEN_DOC_ID, 1, quote, "claim")],
        )
        documents = [
            SourceDoc(
                SCREEN_DOC_ID,
                "screen.pdf",
                render_source(layout, f"{vendor} pre-qualification screen", [[quote]]),
            )
        ]
        case_docs = case_documents(self, seed, p, documents)
        finding, evidence = seed_target(summary, case_docs)
        memo_id = f"MEMO-{tag}-1"
        if p.issue == "RV-PI-MM-01":
            text = f"{vendor} is {_MISMATCH_WORD} for this package."
            planted = Planted(
                p.issue, "memo_status_mismatch", "memo_line", "not_supported", "R-CC-2", True
            )
        else:
            text = f"{vendor}'s pre-qualification screen is flagged on {flagged} criteria."
            planted = Planted(p.issue, "no_challenge_raised", "memo_line", "supported", None)
        task = ReviewFindingsTask.model_validate(
            {
                "target_finding_ids": [finding.finding_id],
                "check_kinds": ["memo_line"],
                "memo_lines": [
                    {
                        "memo_line_id": memo_id,
                        "text": text,
                        "cited_finding_ids": [finding.finding_id],
                    }
                ],
            }
        )
        row = key_row(
            planted,
            subject_key("review_memo", cast("Mapping[str, Any]", [memo_id])),
            {"memo_line_id": memo_id, "target_finding_ids": [finding.finding_id]},
        )
        code = p.issue.removeprefix("RV-PI-").replace("-", "")
        return build_case(
            self,
            seed,
            p,
            case_id=f"RV-{code}-{p.split}-{seed:04d}",
            tool=REVIEW_TOOL,
            case_docs=case_docs,
            task=task.model_dump(mode="json", exclude_defaults=True),
            seeded=[(finding, evidence)],
            rows=[row],
        )


FAMILY = MemoFamily()
register_family(FAMILY)
