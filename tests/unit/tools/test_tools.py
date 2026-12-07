"""Tool base and shared tools (DOC3-overall §3.6; vendor_discovery CR-02 `transient_result`)."""

from __future__ import annotations

import asyncio
import dataclasses
import json
from decimal import Decimal
from typing import Any, ClassVar

import pytest

from amber.core.agent.budget import Budget, BudgetHandle
from amber.core.contract.base import OpenModel, StrictModel
from amber.core.evidence.errors import ScopeViolation
from amber.core.specialist import RunContext
from amber.core.tools.base import BudgetExhausted, Tool, ToolArgsInvalid, ToolSet, evidence_ledger
from amber.core.tools.shared import SHARED_TOOL_NAMES, shared_toolset
from amber.core.verifier.registry import Calc, CalcRegistry
from tests.integration.toy.toy import DOC_A, DOC_B, SCOPE_A, Harness, make_context


class Args(StrictModel):
    query: str


class Hits(OpenModel):
    hits: list[str]


class Search(Tool[Args, Hits]):
    name: ClassVar[str] = "search"
    description: ClassVar[str] = "search"
    args_model = Args
    result_model = Hits
    transient_result: ClassVar[bool] = True

    async def run(self, args: Args, ctx: RunContext) -> Hits:
        return Hits(hits=[f"{args.query}-1", f"{args.query}-2"])


class Stored(Search):
    name: ClassVar[str] = "stored"
    transient_result: ClassVar[bool] = False


def call(h: Harness, toolset: ToolSet, name: str, args: dict[str, Any]) -> Any:
    async def go() -> Any:
        evidence_ledger({})
        return await toolset.call(name, args, h.ctx)

    return asyncio.run(go())


def test_a_write_tool_cannot_be_defined() -> None:
    with pytest.raises(TypeError, match="read-only"):

        class Writer(Search):  # pyright: ignore[reportUnusedClass]
            read_only: ClassVar[bool] = False


def test_transient_result_stores_only_hash_and_count() -> None:
    h = make_context({"label": "x"})
    result = call(h, ToolSet.of(Search()), "search", {"query": "acme"})
    assert result.hits == ["acme-1", "acme-2"]
    (event,) = [e for e in h.sink.events if e.kind == "tool.call"]
    stored = json.loads(h.blobs.get(event.payload["result_ref"]))
    assert set(stored) == {"sha256", "count"}
    assert stored["count"] == 2
    assert b"acme-1" not in b"".join(h.blobs.blobs.values())


def test_non_transient_result_is_kept_as_a_trace_blob() -> None:
    h = make_context({"label": "x"})
    call(h, ToolSet.of(Stored()), "stored", {"query": "acme"})
    (event,) = [e for e in h.sink.events if e.kind == "tool.call"]
    assert json.loads(h.blobs.get(event.payload["result_ref"]))["hits"] == ["acme-1", "acme-2"]
    assert [e.kind for e in h.sink.events] == ["tool.started", "tool.call"]


def test_tool_calls_charge_one_and_refuse_an_exhausted_budget() -> None:
    h = make_context({"label": "x"})
    ctx = dataclasses.replace(
        h.ctx,
        budget=BudgetHandle(Budget(tools=1, tokens=10, cost=None, wall_ms=1000), clock=h.clock),
    )
    tools = ToolSet.of(Search())

    async def go() -> None:
        await tools.call("search", {"query": "a"}, ctx)
        with pytest.raises(BudgetExhausted):
            await tools.call("search", {"query": "b"}, ctx)

    asyncio.run(go())


def test_invalid_args_are_refused_before_any_charge() -> None:
    h = make_context({"label": "x"})
    with pytest.raises(ToolArgsInvalid):
        call(h, ToolSet.of(Search()), "search", {"query": "a", "extra": 1})
    assert h.ctx.budget.used().tools == 0


def test_the_shared_set_has_the_ten_tools() -> None:
    assert tuple(shared_toolset()) == SHARED_TOOL_NAMES
    assert len(SHARED_TOOL_NAMES) == 10


def test_document_tools_are_scope_locked_to_the_unit() -> None:
    h = make_context({"label": "x"})
    unit = dataclasses.replace(h.ctx, scope_ids=frozenset({SCOPE_A}))
    tools = shared_toolset()

    async def go() -> None:
        evidence_ledger({})
        page = await tools.call("read_page", {"document_id": DOC_A, "page": 1}, unit)
        assert "480 V" in page.text  # type: ignore[attr-defined]
        with pytest.raises(ScopeViolation):
            await tools.call("read_page", {"document_id": DOC_B, "page": 1}, unit)
        listed = await tools.call("list_documents", {}, unit)
        assert [d.document_id for d in listed.documents] == [DOC_A]  # type: ignore[attr-defined]

    asyncio.run(go())


def test_cite_tool_maps_spec_doc_type_to_requirement_side() -> None:
    h = make_context({"label": "x"})
    orig_doc = h.ctx.docs.document
    orig_cite = h.ctx.docs.cite
    called: list[str | None] = []

    def spec_doc(document_id: str) -> Any:
        rec = orig_doc(document_id)
        return dataclasses.replace(rec, doc_type="spec")

    def spy_cite(
        document_id: str,
        locator: Any,
        quote: str | None = None,
        *,
        side: str | None = None,
        claim_supported: str | None = None,
    ) -> Any:
        called.append(side)
        return orig_cite(
            document_id, locator, quote, side=side or "requirement", claim_supported=claim_supported
        )

    h.ctx.docs.document = spec_doc  # type: ignore[method-assign]
    h.ctx.docs.cite = spy_cite  # type: ignore[method-assign]
    ev = call(
        h,
        shared_toolset(),
        "cite",
        {"document_id": DOC_A, "locator": {"page": 1, "bbox": None}, "quote": "rated 480 V"},
    )
    assert called == ["requirement"]
    assert ev.quote == "rated 480 V"


def test_search_doc_convert_units_and_cite() -> None:
    h = make_context({"label": "x"})
    tools = shared_toolset()
    hits = call(h, tools, "search_doc", {"document_id": DOC_A, "query": "RATED"})
    assert [(x.page, x.char_span) for x in hits.hits] == [(1, (11, 16))]
    assert hits.hits[0].matched_text == "rated"
    converted = call(h, tools, "convert_units", {"value": "1", "from_unit": "ft", "to_unit": "in"})
    assert converted.value == Decimal(12)
    ev = call(
        h,
        tools,
        "cite",
        {"document_id": DOC_A, "locator": {"page": 1, "bbox": None}, "quote": "rated 480 V"},
    )
    assert ev.quote == "rated 480 V"


def test_vlm_page_reports_unavailable_without_a_caller() -> None:
    h = make_context({"label": "x"})
    page = call(h, shared_toolset(), "vlm_page", {"document_id": DOC_A, "page": 1})
    assert page.available is False
    assert "not enabled" in page.reason


def test_calc_reads_evidence_cited_in_this_unit_only() -> None:
    h = make_context({"label": "x"})
    calcs = CalcRegistry()
    calcs.register(Calc("toy.count.v1", "1", lambda evidence, params: len(evidence)))
    tools = shared_toolset(calcs=calcs)

    async def go() -> None:
        evidence_ledger({})
        with pytest.raises(KeyError, match="not cited"):
            await tools.call("calc", {"expr_id": "toy.count.v1", "evidence_ids": ["E-1"]}, h.ctx)
        ev = await tools.call(
            "cite",
            {"document_id": DOC_A, "locator": {"page": 1, "bbox": None}, "quote": "rated 480 V"},
            h.ctx,
        )
        ev_id = ev.evidence_id  # type: ignore[attr-defined]
        out = await tools.call("calc", {"expr_id": "toy.count.v1", "evidence_ids": [ev_id]}, h.ctx)
        assert out.value == 1  # type: ignore[attr-defined]
        with pytest.raises(KeyError, match="no calculation"):
            await tools.call("calc", {"expr_id": "nope", "evidence_ids": []}, h.ctx)

    asyncio.run(go())
