"""Recorded replays of the reviewer's model lane (DOC3-RC §P.13 rows 9-10; fixtures/llm/reviewer/).

Run: `uv run python -m tests.integration.reviewer.rv_replays`. Each scenario runs the reviewer
through the real shell, AgentLoop or pipeline, gateway, adapter and SDK against the scripted fake
OpenAI-compatible server; `RecordingTransport` keeps the wire exchanges and tests replay them.
All documents, findings and quotes are synthetic.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from amber.core.contract.envelope import Envelope
from amber.core.contract.ids import evidence_id
from amber.core.llm import LLMGateway, RecordingTransport
from amber.specialists.reviewer import ids
from tests.fakes.checker import FakeChecker
from tests.integration.reviewer.rv_harness import SCOPE_A, SCOPE_B, producer_finding
from tests.integration.reviewer.rv_model_harness import (
    DOC_QUOTE,
    DOC_SPEC,
    FIXTURES,
    CheckerRouter,
    EvidenceFindings,
    ModelRun,
    doc_evidence,
    gateway_over,
    run_model_tool,
)
from tests.unit.llm.fake_openai import FakeOpenAIServer, Reply

T1 = "F-SYNLT0000000000000000000101"
T2 = "F-SYNCP0000000000000000000102"
LEAD_QUOTE = "Lead time 14 weeks ARO"
RATING_QUOTE = "Switchgear shall be rated 480 V"
OFFER_QUOTE = "Offered: switchgear rated 480 V, 3 phase."
EV_LEAD = doc_evidence(DOC_QUOTE, 2, LEAD_QUOTE)
EV_RATING = doc_evidence(DOC_SPEC, 2, RATING_QUOTE)
EV_OFFER = doc_evidence(DOC_QUOTE, 2, OFFER_QUOTE)


def own(document_id: str, page: int, quote: str) -> str:
    """The reviewer's own evidence id for a quote (`PagedDocs.cite` with side=reviewer)."""
    return evidence_id([document_id, page, quote, "reviewer"])


OWN_LEAD = own(DOC_QUOTE, 2, LEAD_QUOTE)
OWN_RATING = own(DOC_SPEC, 2, RATING_QUOTE)
OWN_OFFER = own(DOC_QUOTE, 2, OFFER_QUOTE)

SS_TRUE = {
    "R-SS-1": "TRUE",
    "R-SS-2": "TRUE",
    "R-SS-3": "TRUE",
    "R-SS-4": "TRUE",
    "R-ANY-0": "TRUE",
}
SS_MISMATCH = SS_TRUE | {"R-SS-1": "FALSE"}


def _call(cid: str, name: str, args: dict[str, Any]) -> Reply:
    return Reply(tool_calls=((cid, name, json.dumps(args)),), finish_reason="tool_calls")


def _flat(answers: dict[str, str], evidence: list[str], rationale: str) -> Reply:
    body: dict[str, Any] = {"a_" + k.replace("-", "_"): v for k, v in answers.items()}
    return Reply(content=json.dumps(body | {"evidence_ids": evidence, "rationale": rationale}))


def _agentic(
    target: str, answers: dict[str, str], *, doc: str, page: int, quote: str
) -> list[Reply]:
    return [
        _call("tc1", ids.T_GET_FINDING, {"finding_id": target}),
        _call("tc2", ids.T_QUOTE_SPAN, {"document_id": doc, "page_no": page, "quote": quote}),
        _call(
            "tc3",
            ids.T_SUBMIT_VERDICT,
            {
                "target_finding_id": target,
                "check_kind": "source_support",
                "answers": answers,
                "evidence_ids": [own(doc, page, quote)],
                "rationale": "The quoted line states the lead time for the item.",
            },
        ),
        Reply(content="Submitted."),
    ]


# --- findings ---------------------------------------------------------------------------------


def lead_time_target() -> EvidenceFindings:
    store = EvidenceFindings()
    store.add_cited(
        producer_finding(
            T1, "lead_time.lead_time_estimate", payload={"item_id": "SYN-IT-GEN"}, kind="judgment"
        ).model_copy(update={"statement": "Lead time for the switchgear is 14 weeks ARO."}),
        [EV_LEAD],
        SCOPE_B,
    )
    return store


def lead_time_with_values() -> EvidenceFindings:
    """T1 with the typed values the checker's atomize template renders."""
    store = EvidenceFindings()
    store.add_cited(
        producer_finding(
            T1,
            "lead_time.lead_time_estimate",
            payload={"item_id": "SYN-IT-GEN"},
            values={"lead_time_p50_weeks": 14},
            kind="judgment",
        ).model_copy(update={"statement": "Median lead time for the switchgear is 14 weeks."}),
        [EV_LEAD],
        SCOPE_B,
    )
    return store


def two_targets() -> EvidenceFindings:
    store = lead_time_target()
    store.add_cited(
        producer_finding(T2, "compliance.verdict", payload={}, kind="judgment").model_copy(
            update={"statement": "The switchgear is rated 480 V."}
        ),
        [EV_RATING],
        SCOPE_A,
    )
    return store


def pairwise_store() -> EvidenceFindings:
    store = EvidenceFindings()
    store.add_cited(
        producer_finding(
            "F-SYNBL0000000000000000000201", "bid_leveling.line_match", kind="judgment"
        ),
        [EV_OFFER],
        SCOPE_B,
    )
    store.add_cited(
        producer_finding("F-SYNBL0000000000000000000202", "compliance.verdict", kind="judgment"),
        [EV_RATING],
        SCOPE_A,
    )
    store.add_cited(
        producer_finding("F-SYNBL0000000000000000000203", "compliance.verdict", kind="judgment"),
        [EV_OFFER],
        SCOPE_B,
    )
    return store


BASIS = {"start_event": "PO_PLACED", "end_event": "DELIVERED_TO_SITE", "calendar": "CALENDAR_DAYS"}


def consistency_store() -> EvidenceFindings:
    """Same p50 days, different calendars: code marks `needs_interpretation` (R-CC-1 unit)."""
    store = EvidenceFindings()
    store.add_cited(
        producer_finding(
            "F-SYNLT0000000000000000000001",
            "lead_time.lead_time_estimate",
            payload={
                "item_id": "SYN-IT-GEN",
                "p50_days": 63,
                "p80_days": 80,
                "milestone_pair": BASIS | {"calendar_id": None},
                "method": "REFERENCE_POOL",
            },
            values={"item_id": "SYN-IT-GEN"},
        ),
        [EV_LEAD],
        SCOPE_A,
    )
    store.add_cited(
        producer_finding(
            "F-SYNSR0000000000000000000001",
            "schedule_risk.procurement_chain",
            payload={
                "milestone_pair": {k: v for k, v in BASIS.items() if k != "calendar"},
                "stages": [
                    {
                        "source": "lead_time",
                        "source_ref": "F-SYNLT0000000000000000000001",
                        "source_p50_days": 63,
                        "source_p80_days": 80,
                        "source_calendar": "WORKING_DAYS",
                    }
                ],
            },
        ),
        [EV_RATING],
        SCOPE_B,
    )
    return store


# --- scenarios ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Scenario:
    name: str
    tool: str
    mode: str
    task: dict[str, Any]
    store: Callable[[], EvidenceFindings]
    replies: list[Reply]
    private: bool = False
    settings: dict[str, Any] | None = None
    checker: bool = False


REVIEW_SS = {
    "target_finding_ids": [T1],
    "check_kinds": ["source_support"],
    "producer_model_family": "alpha",
    "producer_model_id": "alpha-strong-1",
}
PAIRWISE = {
    "comparison_finding_id": "F-SYNBL0000000000000000000201",
    "left_ref": {"finding_id": "F-SYNBL0000000000000000000202"},
    "right_ref": {"finding_id": "F-SYNBL0000000000000000000203"},
    "question": "same_meaning",
}
EQ_ANY = ["R-EQ-2", "R-ANY-0"]

SCENARIOS: dict[str, Scenario] = {
    s.name: s
    for s in (
        # the model reads the item, quotes the producer's line and answers every statement TRUE
        Scenario(
            "rf_agentic_supported",
            ids.REVIEW_FINDINGS,
            "agentic",
            REVIEW_SS,
            lead_time_target,
            _agentic(T1, SS_TRUE, doc=DOC_QUOTE, page=2, quote=LEAD_QUOTE),
        ),
        # R-SS-1 FALSE: code maps not_supported -> source_mismatch
        Scenario(
            "rf_agentic_mismatch",
            ids.REVIEW_FINDINGS,
            "agentic",
            REVIEW_SS,
            lead_time_target,
            [
                *_agentic(T1, SS_MISMATCH, doc=DOC_QUOTE, page=2, quote=LEAD_QUOTE),
                # RC-17 second trial (code, no tools): agrees, so the flag is released
                _flat(SS_MISMATCH, [OWN_LEAD], "The quoted line does not state that claim."),
            ],
        ),
        # pipeline mode on the same item: one structured answer (parity with rf_agentic_supported)
        Scenario(
            "rf_pipeline_supported",
            ids.REVIEW_FINDINGS,
            "pipeline",
            REVIEW_SS,
            lead_time_target,
            [_flat(SS_TRUE, [OWN_LEAD], "The quoted line states the lead time for the item.")],
        ),
        # the model keeps reading pages: the item's 4 tool calls run out before submit_verdict
        Scenario(
            "rf_agentic_budget",
            ids.REVIEW_FINDINGS,
            "agentic",
            REVIEW_SS,
            lead_time_target,
            [
                _call("tc1", ids.T_GET_FINDING, {"finding_id": T1}),
                _call("tc2", ids.T_READ_PAGE, {"document_id": DOC_QUOTE, "page_no": 2}),
                _call("tc3", ids.T_READ_PAGE, {"document_id": DOC_QUOTE, "page_no": 1}),
                _call("tc4", ids.T_READ_PAGE, {"document_id": DOC_QUOTE, "page_no": 2}),
            ],
        ),
        # trial 1 spends all 4 of its calls (the last one submits not_supported); the call held
        # back for RC-17 is still there, so the second trial runs and agrees
        Scenario(
            "rf_agentic_full_trial",
            ids.REVIEW_FINDINGS,
            "agentic",
            REVIEW_SS,
            lead_time_target,
            [
                _call("tc1", ids.T_GET_FINDING, {"finding_id": T1}),
                _call("tc2", ids.T_READ_PAGE, {"document_id": DOC_QUOTE, "page_no": 2}),
                *_agentic(T1, SS_MISMATCH, doc=DOC_QUOTE, page=2, quote=LEAD_QUOTE)[1:3],
                _flat(SS_MISMATCH, [OWN_LEAD], "The quoted line does not state that claim."),
            ],
        ),
        # two targets in two scopes, one unit each (units run in item-id order: T2 first). The T2
        # unit reaches for the other item and the other scope's document and is refused, then
        # quotes and submits its own item with its last tool call; the T1 unit runs clean
        Scenario(
            "rf_agentic_isolation",
            ids.REVIEW_FINDINGS,
            "agentic",
            {"target_finding_ids": [T1, T2], "check_kinds": ["source_support"]},
            two_targets,
            [
                _call("tc1", ids.T_GET_FINDING, {"finding_id": T1}),
                _call("tc2", ids.T_READ_PAGE, {"document_id": DOC_QUOTE, "page_no": 2}),
                *_agentic(T2, SS_TRUE, doc=DOC_SPEC, page=2, quote=RATING_QUOTE)[1:3],
                *_agentic(T1, SS_TRUE, doc=DOC_QUOTE, page=2, quote=LEAD_QUOTE),
            ],
        ),
        # both orders, one trial each; the BA answer differs, so the comparison flips
        Scenario(
            "pw_pipeline_flip",
            ids.CHALLENGE_PAIRWISE,
            "pipeline",
            PAIRWISE,
            pairwise_store,
            [
                _flat(dict.fromkeys(EQ_ANY, "TRUE"), [OWN_RATING], "Both lines name 480 V."),
                _flat({"R-EQ-2": "FALSE", "R-ANY-0": "TRUE"}, [OWN_OFFER], "The forms differ."),
            ],
        ),
        # needs_interpretation (calendar basis differs) -> one R-CC-1 unit answering FALSE
        Scenario(
            "cc_pipeline_inconsistent",
            ids.CHECK_CONSISTENCY,
            "pipeline",
            {
                "subject": {"kind": "item", "ref_id": "SYN-IT-GEN"},
                "finding_ids": ["F-SYNLT0000000000000000000001", "F-SYNSR0000000000000000000001"],
                "fields": ["p50_days"],
            },
            consistency_store,
            [
                _flat({"R-CC-1": "FALSE", "R-ANY-0": "TRUE"}, [], "One counts working days."),
                _flat({"R-CC-1": "FALSE", "R-ANY-0": "TRUE"}, [], "The calendars differ."),
            ],
        ),
        # a memo line that asserts more than its cited finding (R-CC-2 FALSE)
        Scenario(
            "memo_pipeline_mismatch",
            ids.REVIEW_FINDINGS,
            "pipeline",
            {
                "target_finding_ids": [T1],
                "check_kinds": ["memo_line"],
                "memo_lines": [
                    {
                        "memo_line_id": "ML-1",
                        "text": "Switchgear arrives in 14 weeks and is ready to order.",
                        "cited_finding_ids": [T1],
                    }
                ],
            },
            lead_time_target,
            [
                _flat(
                    {"R-CC-2": "FALSE", "R-ANY-0": "TRUE"},
                    [OWN_LEAD],
                    "The finding states a lead time only.",
                ),
                _flat(
                    {"R-CC-2": "FALSE", "R-ANY-0": "TRUE"},
                    [OWN_LEAD],
                    "Nothing in the finding says ready to order.",
                ),
            ],
        ),
        # E17: trial 1 not_supported, the shuffled trial 2 supported -> trials_disagree
        Scenario(
            "rf_pipeline_trials_disagree",
            ids.REVIEW_FINDINGS,
            "pipeline",
            REVIEW_SS,
            lead_time_target,
            [
                _flat(SS_MISMATCH, [OWN_LEAD], "The quoted line does not state that claim."),
                _flat(SS_TRUE, [OWN_LEAD], "The quoted line states the lead time."),
            ],
        ),
        # E34: second signal on; the reviewer says supported, the checker cannot find "median"
        # in the quote -> reviewer_disagreement (RC-19), severity never above review
        Scenario(
            "rf_pipeline_checker_disagrees",
            ids.REVIEW_FINDINGS,
            "pipeline",
            REVIEW_SS,
            lead_time_with_values,
            [_flat(SS_TRUE, [OWN_LEAD], "The quoted line states the lead time.")],
            settings={"second_signal.enabled": True},
            checker=True,
        ),
        # private profile: a LOCAL reviewer answers in two steps (rv_core_local, then rv_format)
        Scenario(
            "rf_local_two_step",
            ids.REVIEW_FINDINGS,
            "pipeline",
            REVIEW_SS,
            lead_time_target,
            [
                Reply(
                    content=f"QUOTE: {LEAD_QUOTE} ({OWN_LEAD})\nR-SS-1: TRUE\nR-SS-2: TRUE\n"
                    "R-SS-3: TRUE\nR-SS-4: TRUE\nR-ANY-0: TRUE\nREASON: the line states it."
                ),
                _flat(SS_TRUE, [OWN_LEAD], "the line states it."),
            ],
            private=True,
        ),
    )
}


def profile_id(name: str) -> str:
    return "private" if SCENARIOS[name].private else "cloud"


async def run_scenario(name: str, gateway: LLMGateway) -> ModelRun:
    s = SCENARIOS[name]
    return await run_model_tool(
        s.store(),
        s.task,
        tool=s.tool,
        mode=s.mode,
        llm=gateway,
        private=s.private,
        settings=s.settings,
    )


async def record(name: str) -> Envelope:
    server = FakeOpenAIServer().script(*SCENARIOS[name].replies)
    inner: Any = server.transport()
    if SCENARIOS[name].checker:
        inner = CheckerRouter(inner, FakeChecker().transport())
    recorder = RecordingTransport(inner)
    run = await run_scenario(name, gateway_over(recorder, profile_id(name)))
    recorder.save(FIXTURES / f"{name}.json", specialist="reviewer_challenger", name=name)
    return run.envelope


def record_all() -> None:
    FIXTURES.mkdir(parents=True, exist_ok=True)
    for name in SCENARIOS:
        env = asyncio.run(record(name))
        types = ", ".join(f.type for f in env.findings)
        print(f"{name}: {env.status}; {types}; errors={[e.code for e in env.errors]}")


if __name__ == "__main__":
    record_all()
