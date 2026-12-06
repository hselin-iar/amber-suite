"""The six item tools (DOC3-RC §P.3.7; E13, E14, E15): ids only, item scope, page window,
own quotes through V1-V2, and `submit_verdict` that answers statements (code maps the verdict)."""

from __future__ import annotations

from typing import Any

import pytest

from amber.core.llm import LLMGateway, load_models
from amber.core.specialist import RunContext
from amber.core.tools import ToolArgsInvalid, ToolSet, evidence_ledger
from amber.core.wiring import CONFIG_ROOT
from amber.specialists.reviewer import ids
from amber.specialists.reviewer.config import ReviewerConfig
from amber.specialists.reviewer.domain.spans import build_spans
from amber.specialists.reviewer.models import EvidenceView, ItemSession, ReviewItem
from amber.specialists.reviewer.tools import SubmitArgs, build_toolset, start_trial
from tests.integration.reviewer.rv_model_harness import (
    DOC_QUOTE,
    DOC_SPEC,
    EvidenceFindings,
    make_ctx,
)
from tests.unit.reviewer.rv_helpers import view

TARGET, OTHER = "F-SYNRVT000000000000000000001", "F-SYNRVT000000000000000000002"
RUBRIC = ReviewerConfig.load().rubric
SS_TRUE = {i: "TRUE" for i, _ in RUBRIC.statements_for("source_support")}


def _evidence(doc: str, page: int, quote: str) -> EvidenceView:
    return EvidenceView(
        evidence_id=f"E-{doc}-{page}",
        tier="document_text",
        side="claim",
        verified=True,
        document_id=doc,
        document_version_hash="sha-" + doc,
        locator={"page": page, "bbox": None},  # type: ignore[arg-type]
        quote=quote,
        content_hash="c",
    )


def _session(
    kind: Any = "source_support", *, doc: str = DOC_SPEC, page: int = 3, window: int = 1
) -> ItemSession:
    quote = "Short-circuit rating: 65 kA symmetrical at 480 V."
    t = view(TARGET, "spec_submittal_compliance", "verdict").model_copy(
        update={"evidence": [_evidence(doc, page, quote)], "evidence_read": True}
    )
    item = ReviewItem(
        item_id=f"{TARGET}:{kind}",
        check_kind=kind,
        targets=[t],
        spans=build_spans(t),
        scope_ids=frozenset({"SCOPE-PKG"}),
        window=window,
    )
    return ItemSession(item=item)


def _ctx(tools: int = 20) -> RunContext:
    evidence_ledger({})  # what a runner binds for each unit
    llm = LLMGateway(load_models(CONFIG_ROOT / "models.yaml"), "cloud", environ={})
    return make_ctx(
        EvidenceFindings(),
        {"target_finding_ids": [TARGET]},
        tool=ids.REVIEW_FINDINGS,
        mode="pipeline",
        llm=llm,
        tools=tools,
    )


def _tools(session: ItemSession) -> ToolSet:
    return build_toolset(session, RUBRIC)


def test_toolset_has_exactly_the_six_read_only_tools() -> None:
    tools = _tools(_session())
    assert sorted(tools) == sorted(
        [
            ids.T_READ_PAGE,
            ids.T_GET_TABLE,
            ids.T_GET_FINDING,
            ids.T_CONVERT_UNITS,
            ids.T_QUOTE_SPAN,
            ids.T_SUBMIT_VERDICT,
        ]
    )
    assert all(tools[n].read_only for n in tools)


@pytest.mark.asyncio
async def test_out_of_item_scope() -> None:
    """E14: an id outside the item answers OUT_OF_ITEM_SCOPE and still costs a tool call."""
    session, ctx = _session(), _ctx()
    tools = _tools(session)
    got = await tools.call(ids.T_GET_FINDING, {"finding_id": OTHER}, ctx)
    assert got.model_dump()["error"] == ids.OUT_OF_ITEM_SCOPE
    page = await tools.call(ids.T_READ_PAGE, {"document_id": DOC_QUOTE, "page_no": 1}, ctx)
    assert page.model_dump()["error"] == ids.OUT_OF_ITEM_SCOPE
    assert ctx.budget.used().tools == 2
    assert session.refusals == 2
    own = await tools.call(ids.T_GET_FINDING, {"finding_id": TARGET}, ctx)
    brief = own.model_dump()["brief"]
    assert "<<CLAIM id=" in brief
    assert "<<SPAN id=" in brief
    assert "R-SS-1:" in brief


@pytest.mark.asyncio
async def test_read_page_outside_window_refused() -> None:
    """E13: cited page 3, window 1: pages 2-4 open, page 5 is refused."""
    session, ctx = _session(page=3, window=1), _ctx()
    tools = _tools(session)
    near = await tools.call(ids.T_READ_PAGE, {"document_id": DOC_SPEC, "page_no": 4}, ctx)
    assert near.model_dump()["error"] is None
    assert "NEMA 1" in near.model_dump()["text"]
    far = await tools.call(ids.T_READ_PAGE, {"document_id": DOC_SPEC, "page_no": 5}, ctx)
    assert far.model_dump()["error"] == ids.PAGE_OUTSIDE_WINDOW
    quote = await tools.call(
        ids.T_QUOTE_SPAN, {"document_id": DOC_SPEC, "page_no": 1, "quote": "Section"}, ctx
    )
    assert quote.model_dump()["error"] == ids.PAGE_OUTSIDE_WINDOW


@pytest.mark.asyncio
async def test_quote_span_mints_own_evidence_or_fails_v2() -> None:
    session, ctx = _session(), _ctx()
    tools = _tools(session)
    bad = await tools.call(
        ids.T_QUOTE_SPAN, {"document_id": DOC_SPEC, "page_no": 3, "quote": "rated 600 V"}, ctx
    )
    assert bad.model_dump()["error"] == ids.V2_FAIL
    assert session.v2_failures == 1
    good = await tools.call(
        ids.T_QUOTE_SPAN, {"document_id": DOC_SPEC, "page_no": 3, "quote": "65 kA symmetrical"}, ctx
    )
    eid = good.model_dump()["evidence_id"]
    assert session.minted[eid].side == "reviewer"
    assert session.minted[eid].verified is True


@pytest.mark.asyncio
async def test_submit_unknown_evidence() -> None:
    """E15: an evidence id this item's quote_span did not mint is refused."""
    session, ctx = _session(), _ctx()
    tools = _tools(session)
    args = {
        "target_finding_id": TARGET,
        "check_kind": "source_support",
        "answers": SS_TRUE,
        "evidence_ids": ["E-PRODUCER-NOT-MINTED"],
        "rationale": "The span states it.",
    }
    refused = await tools.call(ids.T_SUBMIT_VERDICT, args, ctx)
    assert refused.model_dump()["error"].startswith("UNKNOWN_EVIDENCE")
    assert session.submitted is None
    minted = await tools.call(
        ids.T_QUOTE_SPAN, {"document_id": DOC_SPEC, "page_no": 3, "quote": "65 kA symmetrical"}, ctx
    )
    args["evidence_ids"] = [minted.model_dump()["evidence_id"]]
    ok = (await tools.call(ids.T_SUBMIT_VERDICT, args, ctx)).model_dump()
    assert (ok["verdict"], ok["rubric_item"], ok["error"]) == ("supported", "R-SS-1", None)
    again = await tools.call(ids.T_SUBMIT_VERDICT, args, ctx)
    assert again.model_dump()["error"] == "ALREADY_SUBMITTED"


@pytest.mark.asyncio
async def test_submit_checks_target_kind_answers_and_rationale() -> None:
    session, ctx = _session(), _ctx()
    tools = _tools(session)
    base: dict[str, Any] = {
        "target_finding_id": TARGET,
        "check_kind": "source_support",
        "answers": SS_TRUE,
        "evidence_ids": [],
        "rationale": "short",
    }
    cases = [
        ({"target_finding_id": OTHER}, ids.OUT_OF_ITEM_SCOPE),
        ({"check_kind": "equivalence"}, "check_kind must be source_support"),
        ({"answers": {"R-SS-1": "TRUE"}}, "missing"),
        ({"rationale": "word " * 61}, "rationale over 60 words"),
    ]
    for change, expected in cases:
        out = (await tools.call(ids.T_SUBMIT_VERDICT, base | change, ctx)).model_dump()
        assert expected in out["error"], change
    assert session.submitted is None


def test_submit_verdict_has_no_verdict_argument() -> None:
    """D-3: the model answers statements; the schema has no `verdict` and refuses one."""
    schema = SubmitArgs.model_json_schema()
    assert "verdict" not in schema["properties"]
    tool = _tools(_session())[ids.T_SUBMIT_VERDICT]
    with pytest.raises(ToolArgsInvalid):
        tool.parse_args(
            {
                "target_finding_id": TARGET,
                "check_kind": "source_support",
                "answers": SS_TRUE,
                "rationale": "x",
                "verdict": "supported",
            }
        )


@pytest.mark.asyncio
async def test_incompatible_units_map_r_eq_3_to_not_supported() -> None:
    session, ctx = _session("equivalence"), _ctx()
    tools = _tools(session)
    out = await tools.call(
        ids.T_CONVERT_UNITS, {"value": "500", "from_unit": "kVA", "to_unit": "kW"}, ctx
    )
    assert out.model_dump()["error"] == ids.INCOMPATIBLE_QUANTITY
    ok = await tools.call(
        ids.T_CONVERT_UNITS, {"value": "1", "from_unit": "kW", "to_unit": "W"}, ctx
    )
    assert (ok.model_dump()["value"], ok.model_dump()["error"]) == ("1000", None)
    minted = await tools.call(
        ids.T_QUOTE_SPAN, {"document_id": DOC_SPEC, "page_no": 3, "quote": "65 kA"}, ctx
    )
    answers = {i: "TRUE" for i, _ in RUBRIC.statements_for("equivalence")}
    result = await tools.call(
        ids.T_SUBMIT_VERDICT,
        {
            "target_finding_id": TARGET,
            "check_kind": "equivalence",
            "answers": answers,
            "evidence_ids": [minted.model_dump()["evidence_id"]],
            "rationale": "x",
        },
        ctx,
    )
    assert (result.model_dump()["verdict"], result.model_dump()["rubric_item"]) == (
        "not_supported",
        "R-EQ-3",
    )


@pytest.mark.asyncio
async def test_a_spent_item_budget_refuses_the_next_call() -> None:
    from amber.core.tools import BudgetExhausted

    session, ctx = _session(), _ctx(tools=1)
    tools = _tools(session)
    await tools.call(ids.T_GET_FINDING, {"finding_id": TARGET}, ctx)
    with pytest.raises(BudgetExhausted):
        await tools.call(ids.T_GET_FINDING, {"finding_id": TARGET}, ctx)


# --- private span budget per trial (§P.3.5 pre_core step 7) -------------------------------------


def _budgeted(tokens: int) -> ItemSession:
    session = _session(page=3, window=1)
    item = session.item.model_copy(update={"span_tokens": tokens})
    return ItemSession(item=item)


@pytest.mark.asyncio
async def test_read_page_text_is_trimmed_to_the_span_budget() -> None:
    session, ctx = _budgeted(5), _ctx()
    page = await _tools(session).call(ids.T_READ_PAGE, {"document_id": DOC_SPEC, "page_no": 4}, ctx)
    assert page.model_dump()["text"] == "Enclosure: NEMA 1 in"  # 5 tokens = 20 chars


@pytest.mark.asyncio
async def test_two_read_pages_in_one_trial_share_the_span_budget() -> None:
    session, ctx = _budgeted(20), _ctx()
    tools = _tools(session)
    a = await tools.call(ids.T_READ_PAGE, {"document_id": DOC_SPEC, "page_no": 4}, ctx)
    b = await tools.call(ids.T_READ_PAGE, {"document_id": DOC_SPEC, "page_no": 2}, ctx)
    shown = len(a.model_dump()["text"]) + len(b.model_dump()["text"])
    assert shown <= 20 * 4
    assert a.model_dump()["text"].endswith("drawing E-101.")  # the first page fits whole
    assert b.model_dump()["text"]  # the second gets what is left, not a fresh budget


@pytest.mark.asyncio
async def test_brief_partial_trim_draws_once_per_trial_and_resets_for_trial_two() -> None:
    session, ctx = _budgeted(5), _ctx()
    tools = _tools(session)
    first = (await tools.call(ids.T_GET_FINDING, {"finding_id": TARGET}, ctx)).model_dump()
    assert ">>Short-circuit rating<</SPAN>>" in first["brief"]  # the quote cut to 20 chars
    again = (await tools.call(ids.T_GET_FINDING, {"finding_id": TARGET}, ctx)).model_dump()
    assert again["brief"] == first["brief"]  # the same spans, not drawn twice
    page = await tools.call(ids.T_READ_PAGE, {"document_id": DOC_SPEC, "page_no": 3}, ctx)
    assert page.model_dump()["text"] == ""  # the brief spent this trial's span budget
    start_trial(session)
    page = await tools.call(ids.T_READ_PAGE, {"document_id": DOC_SPEC, "page_no": 3}, ctx)
    assert page.model_dump()["text"] == "Short-circuit rating"
