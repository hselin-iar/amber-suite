"""Local API for the console's Playwright flows (A11): the real A8 HTTP app plus labelled stand-ins.

Real: `create_app` over a real `Coordinator` (toy chain, in-memory event log), so the console's
SSE stream, `id=seq` resume, `/state`, `/results` and every control A8 implements
(`pause_run`, `resume_run`, `set_budget`, `approve_handoff`, `deny_handoff`, `switch_profile`) are
the production code paths.

Stand-ins for what A8 does not serve yet (DOC4 A11 STUB/MOCK STRATEGY; each listed as an open item
in the A11 report), all behind this test server only:
- `GET /v1/documents/{id}/original`: the cited PDF (`fixtures/ingest/table60.pdf`);
- the `answer_open_item` control: appends the recorded answer events from `console_fixtures`;
- the recorded review run and its envelope are preloaded into the log and the result lookup;
- the reviewer-challenged run (`console_fixtures.reviewer_run`: the real reviewer replaying its
  recorded replies, inside a stand-in run) and its two envelopes are preloaded the same way;
  answering its REVIEW_CHALLENGE appends `reviewer_answer_events` and stores the target with
  `dispute_state="resolved"` (what `reviewer_trigger.resolve_by_human` writes through the review
  store; no coordinator serves `answer_open_item` yet).
- node results: `GET /v1/results/{id}` also answers a node's envelope from the coordinator's own
  live runs (`finding_ref` points at a node result, which A8 does not serve);
- `GET /v1/documents`: the documents the toy wiring holds (D-A, D-B) and the recorded PDF, so the
  console's "Attach from this package" lists real ids (A8 has no document list or upload route).
Ask Amber chain (the console's chat front door): bid_leveling answers to `read_value` and to the
real entry `level_bids` (so `suite.assess_package` runs), hands off to lead_time (BL-HO-2) and
schedule_risk (BL-HO-3); lead_time hands off to schedule_risk (LT-HO-1), as in `make demo`. Each
toy node is paced (`PACE_S` before and after its steps) and the wiring keeps wall-clock time, so a
person can watch the plan advance; nothing else about the run changes.
Test hooks: `POST /e2e/live` starts a held Medium run (bid_leveling -> lead_time) and returns its
run id once the first node is in flight; `POST /e2e/release` lets that node finish. Outside a held
run the hold is open, so chat runs go straight through.

    uv run python -m tests.e2e.server --port 8766
"""

from __future__ import annotations

import argparse
import asyncio
import json
from collections.abc import Mapping
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, ClassVar

from fastapi import FastAPI
from fastapi import Request as HttpRequest
from fastapi.responses import FileResponse, JSONResponse, Response
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from amber.core.agent.pipeline import CoreOutcome
from amber.core.contract.base import StrictModel
from amber.core.contract.envelope import Access, Envelope
from amber.core.coordinator import Coordinator
from amber.core.events import MemoryEventLog
from amber.core.specialist import RunContext, ToolEntry
from amber.servers.auth import ApiKeys, Principal
from amber.servers.http_app import create_app
from tests.e2e import console_fixtures as fx
from tests.e2e import demo_fixtures as demo_fx
from tests.e2e import track_b_fixtures as tb_fx
from tests.fakes import FakeClock
from tests.integration.coordinator.demo import LEVEL_BIDS
from tests.integration.coordinator.harness import (
    OPERATOR,
    ChainToy,
    ToyWiring,
    handoff,
    request,
    tool_of,
    toy,
)
from tests.integration.toy.toy import DOC_A, DOC_B, ToyTask

E2E_KEY = "e2e-key"
SCORECARD = Path(__file__).resolve().parents[2] / "fixtures" / "eval" / "scorecard.dev.json"
PRINCIPAL = Principal(
    caller="amber", roles=("caller", "viewer", "operator"), price_view=False, human="e2e"
)
PACE_S = 0.6
"""Seconds a toy node waits before and after its steps, so the chain can be watched live."""
DOCUMENTS: list[dict[str, Any]] = [
    # page-1 text the toy wiring serves (`harness.ToyWiring.context`)
    {
        "document_id": DOC_A,
        "title": "Switchgear rated 480 V, 3 phase.",
        "pages": 1,
        "source": "toy wiring",
        "original": False,
    },
    {
        "document_id": DOC_B,
        "title": "Generator rated 480 V standby.",
        "pages": 1,
        "source": "toy wiring",
        "original": False,
    },
    {
        "document_id": fx.DOC_ID,
        "title": fx.PDF.name,
        "pages": 1,
        "source": "recorded review run",
        "original": True,
    },
]


class WallClock(FakeClock):
    """Wall-clock time, so recorded steps on the chat chain have real durations."""

    def now(self) -> datetime:
        return datetime.now(UTC)

    def today(self) -> date:
        return self.now().date()


def paced(cls: type[ChainToy], extra_tools: tuple[str, ...] = ()) -> type[ChainToy]:
    """The toy, waiting `PACE_S` before and after its steps; optionally under more tool names."""

    class Paced(cls):  # type: ignore[valid-type, misc]
        tools: ClassVar[Mapping[str, ToolEntry]] = {
            **cls.tools,
            **{
                t: ToolEntry(ToyTask, ("toy_value",), "small", f"Read a value ({t}).")
                for t in extra_tools
            },
        }

        async def pre_core(self, tool: str, task: StrictModel, ctx: RunContext) -> Any:
            await asyncio.sleep(PACE_S)
            return await super().pre_core(tool, task, ctx)

        async def post_core(self, tool: str, outcome: CoreOutcome, ctx: RunContext) -> CoreOutcome:
            await asyncio.sleep(PACE_S)
            return await super().post_core(tool, outcome, ctx)

    Paced.__name__ = cls.__name__
    return Paced


class ConsoleCoordinator(Coordinator):
    """The real coordinator, plus the recorded review envelope in its result lookup."""

    def __init__(self, *args: Any, recorded: dict[str, Envelope], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.recorded = recorded

    def result(self, result_id: str, access: Access | None = None) -> Envelope | None:
        found = self.recorded.get(result_id) or super().result(result_id, access)
        if found is not None:
            return found
        # stand-in: a node's envelope, as the coordinator holds it for its live runs
        for live in self._runs.values():
            for env in live.envelopes.values():
                if env.result_id == result_id:
                    return env
        return None


class Live:
    """The held Medium run behind flow 1."""

    def __init__(self, coord: Coordinator, log: MemoryEventLog) -> None:
        self.coord, self.log = coord, log
        self.hold = asyncio.Event()
        self.task: asyncio.Task[Any] | None = None


def build() -> tuple[FastAPI, Live]:
    hold = asyncio.Event()
    hold.set()  # open unless /e2e/live holds a run
    sr = paced(toy("schedule_delivery_risk"))
    lt = paced(
        toy("lead_time_prediction", handoffs=[handoff("schedule_delivery_risk", reason="LT-HO-1")])
    )
    bl = paced(
        toy(
            "bid_leveling",
            handoffs=[
                handoff("lead_time_prediction", reason="BL-HO-2"),
                handoff("schedule_delivery_risk", reason="BL-HO-3"),
            ],
            hold=hold,
        ),
        extra_tools=(LEVEL_BIDS,),
    )
    log = MemoryEventLog()
    env = fx.review_envelope()
    producer, reviewer, reviewer_own = fx.reviewer_run()
    rv_item = fx.reviewer_challenge_item(reviewer)
    recorded: dict[str, Envelope] = {e.result_id: e for e in (env, producer, reviewer)}
    track_b_meta = tb_fx.preload_track_b(log, recorded)
    deployment_ids = demo_fx.preload_deployment(log, recorded)
    coord = ConsoleCoordinator(
        ToyWiring(clock=WallClock()),
        log=log,
        active_profile="cloud",
        registry={s.id: s for s in (bl, lt, sr)},
        recorded=recorded,
    )
    fx.review_events(log, env)
    fx.reviewer_run_events(log, producer, reviewer, reviewer_own)
    live = Live(coord, log)
    live.hold = hold
    answered: dict[str, dict[str, Any]] = {}
    app = create_app(coord, ApiKeys.from_plain({E2E_KEY: PRINCIPAL}), heartbeat_s=5.0)

    async def answer_stand_in(http: HttpRequest, call_next: RequestResponseEndpoint) -> Response:
        if http.method != "POST" or http.url.path != "/v1/controls":
            return await call_next(http)
        raw = await http.body()
        body: dict[str, Any] = json.loads(raw or b"{}")
        cmd = body.get("command")
        if cmd not in ("answer_open_item", "inject_revision"):
            return await call_next(_replay(http, raw))
        cid = str(body.get("command_id", ""))
        if cid in answered:
            return JSONResponse(answered[cid])
        args: dict[str, Any] = body.get("args") or {}
        if cmd == "inject_revision":
            run_id = str(body.get("run_id") or "")
            if run_id not in track_b_meta:
                return JSONResponse(
                    {
                        "command_id": cid,
                        "command": "inject_revision",
                        "state": "rejected",
                        "reason": "unknown run_id for inject_revision",
                        "detail": {},
                    }
                )
            addendum_ref = str(args.get("addendum_ref") or "REV-2")
            tb_fx.emit_inject_revision(log, track_b_meta[run_id], addendum_ref=addendum_ref)
            inject_result: dict[str, Any] = {
                "command_id": cid,
                "command": "inject_revision",
                "state": "applied",
                "reason": None,
                "detail": {"addendum_ref": addendum_ref, "stand_in": True},
            }
            answered[cid] = inject_result
            return JSONResponse(inject_result)
        oi_id = args.get("open_item_id")
        if oi_id == rv_item and isinstance(args.get("answer"), dict):
            target = fx.reviewer_answer_events(log, reviewer, "human:e2e")
            recorded[producer.result_id] = producer.model_copy(
                update={
                    "findings": [
                        f.model_copy(update={"dispute_state": "resolved"})
                        if f.finding_id == target
                        else f
                        for f in producer.findings
                    ]
                }
            )
            dec_id = fx.RV_DECISION_ID
        elif oi_id == fx.OPEN_ITEM_ID and isinstance(args.get("answer"), dict):
            fx.answer_events(log, env, "human:e2e")
            dec_id = fx.DECISION_ID
        else:
            matched_run = next(
                (
                    m
                    for m in track_b_meta.values()
                    if any(oi.open_item_id == oi_id for oi in m["env"].open_items)
                ),
                None,
            )
            if matched_run is None or not isinstance(args.get("answer"), dict):
                return JSONResponse(
                    {
                        "command_id": cid,
                        "command": "answer_open_item",
                        "state": "rejected",
                        "reason": "unknown open item or missing answer",
                        "detail": {},
                    }
                )
            dec_id = tb_fx.emit_open_item_answer(log, matched_run, str(oi_id))
        result = {
            "command_id": cid,
            "command": "answer_open_item",
            "state": "applied",
            "reason": None,
            "detail": {"decision_id": dec_id, "stand_in": True},
        }
        answered[cid] = result
        return JSONResponse(result)

    app.add_middleware(BaseHTTPMiddleware, dispatch=answer_stand_in)

    @app.get("/v1/runs", include_in_schema=False)
    async def run_index() -> dict[str, Any]:
        """Stand-in index: run ids in this server's event log (the A8 API has no run list)."""
        return {"runs": [{"run_id": rid} for rid in log.events]}

    @app.get("/v1/scorecard", include_in_schema=False)
    async def scorecard() -> Response:
        """Stand-in: the committed dev scorecard `make eval` wrote (fixtures/eval)."""
        return FileResponse(SCORECARD, media_type="application/json")

    @app.get("/e2e/demo", include_in_schema=False)
    async def demo_links() -> dict[str, Any]:
        """Deep links for the recorded demo: review run, reviewer run, deployment results."""
        return {
            "review_run": env.run.run_id,
            "reviewer_run": reviewer.run.run_id,
            "deployment": (
                f"/deployment?check={deployment_ids['check_profile']}"
                f"&audit={deployment_ids['audit_run']}"
            ),
        }

    @app.get("/v1/documents", include_in_schema=False)
    async def documents() -> dict[str, Any]:
        """Stand-in list: the documents this server's runs can read or cite."""
        return {"documents": DOCUMENTS, "stand_in": True}

    @app.get("/v1/documents/{document_id}/original", include_in_schema=False)
    async def original(document_id: str) -> Response:
        if document_id != fx.DOC_ID:
            return JSONResponse({"code": "NOT_FOUND", "message": document_id}, status_code=404)
        return FileResponse(fx.PDF, media_type="application/pdf")

    @app.post("/e2e/live", include_in_schema=False)
    async def start_live() -> dict[str, str]:
        hold.clear()
        bl.in_flight.clear()
        before = set(log.events)
        live.task = asyncio.create_task(
            coord.run(
                request(request_id="REQ-E2E-LIVE", size_hint="medium"),
                access=OPERATOR,
                specialist="bid_leveling",
                tool=tool_of("bid_leveling"),
            )
        )
        await asyncio.wait_for(bl.in_flight.wait(), timeout=10)
        (run_id,) = [r for r in log.events if r not in before]
        return {"run_id": run_id}

    @app.post("/e2e/release", include_in_schema=False)
    async def release() -> dict[str, bool]:
        hold.set()
        return {"released": True}

    return app, live


def _replay(http: HttpRequest, raw: bytes) -> HttpRequest:
    """The request with its consumed body put back for the real route."""

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": raw, "more_body": False}

    return HttpRequest(http.scope, receive)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args()
    import uvicorn

    app, _ = build()
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
