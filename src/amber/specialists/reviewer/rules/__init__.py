"""Reviewer rule pack (DOC3-RC §P.3.4). The rule modules are pure; `ReviewerRulePack.apply` runs
after the verifier: it keeps the reviewer a leaf (no handoff request is ever released) and sets
the envelope status from the released findings (`status.decide_envelope_status`).

Not here: RC-17/RC-18 (`abstain.py`) and RC-19/RC-20 (`second_signal.py`) run in `post_core`;
RC-18 makes the run `needs_human` (§P.3.9). RC-4 strike, RC-5 pause, RC-6, RC-15 and RC-21 are
coordinator-side.
"""

from __future__ import annotations

from amber.core.agent import CoreOutcome
from amber.core.contract.envelope import CheckRun
from amber.core.specialist import RunContext
from amber.specialists.reviewer.ids import RC_18, RULE_PACK_VERSION
from amber.specialists.reviewer.models import RunState
from amber.specialists.reviewer.status import decide_envelope_status

__all__ = ["RULEPACK", "RULE_ORDER", "ReviewerRulePack"]

RULE_ORDER: tuple[str, ...] = (
    "RC-9",
    "RC-16",
    "RC-1",
    "RC-14",
    "RC-12",
    "RC-4",
    "RC-13",
    "RC-2",
    "RC-3",
    "RC-10",
    "RC-11",
    "RC-17",
    "RC-18",
    "RC-19",
    "RC-20",
    "RC-5",
    "RC-8",
)
"""Execution order of the reviewer-side rules (pre_core gates first, §P.3.4/§P.3.5)."""


class ReviewerRulePack:
    @property
    def version(self) -> str:
        return RULE_PACK_VERSION

    def apply(self, outcome: CoreOutcome, ctx: RunContext) -> CoreOutcome:
        del ctx
        if outcome.handoff_requests:
            outcome.checks_run.append(
                CheckRun(
                    check_id="LEAF",
                    result="fail",
                    location="run",
                    message=(
                        f"dropped {len(outcome.handoff_requests)} handoff request(s): "
                        "the reviewer is a leaf"
                    ),
                )
            )
            outcome.handoff_requests = []
        fired = outcome.data.fired if isinstance(outcome.data, RunState) else set[str]()
        needs_human = any(i.blocking for i in outcome.open_items) or RC_18 in fired
        outcome.status = decide_envelope_status(
            outcome.findings,
            gate_blocked=any(g.effect == "blocked" for g in outcome.gates),
            budget_cut=outcome.budget_exhausted,
            needs_human_rule=needs_human,
        )
        return outcome


RULEPACK = ReviewerRulePack()
