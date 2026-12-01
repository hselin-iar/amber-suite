"""Console <-> backend drift guards (A11).

- The UI's EventSource listens for each core kind by name (`ui/src/lib/event-kinds.ts`); a kind
  added to `CORE_EVENT_PAYLOADS` and not to the UI would be dropped silently by the stream.
- The recorded review run is regenerated from the real emitter, reducer and contract and must match
  the committed shared fixtures byte for byte (the TS reducer test reads the same files).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from amber.core.contract.events import CORE_EVENT_PAYLOADS, RunEvent
from amber.core.events import MemoryEventLog, fold
from tests.e2e import console_fixtures as fx

ROOT = Path(__file__).resolve().parents[2]


def test_ui_listens_for_every_core_event_kind() -> None:
    source = (ROOT / "ui" / "src" / "lib" / "event-kinds.ts").read_text()
    block = source.split("CORE_EVENT_KINDS = [", 1)[1].split("]", 1)[0]
    ui_kinds = re.findall(r'"([a-z_.]+)"', block)
    assert ui_kinds == list(CORE_EVENT_PAYLOADS)


def test_console_review_fixture_is_reproducible() -> None:
    env = fx.review_envelope()
    log = MemoryEventLog()
    fx.review_events(log, env)
    fx.answer_events(log, env, "human:estimator")
    events = log.list(fx.RUN_ID)
    body = json.loads((fx.EVENTS / "console_review.json").read_text())
    assert body["events"] == [e.model_dump(mode="json") for e in events]
    assert body["state"] == fold(events)
    committed = json.loads((fx.EVENTS / "console" / "console_review.envelope.json").read_text())
    assert committed == env.model_dump(mode="json")


def test_review_run_covers_the_console_flows() -> None:
    body = json.loads((fx.EVENTS / "console_review.json").read_text())
    events = [RunEvent.model_validate(e) for e in body["events"]]
    kinds = {e.kind for e in events}
    assert {
        "open_item.created",
        "open_item.answered",
        "finding.stale",
        "finding.recomputed",
    } <= kinds
    env = fx.review_envelope()
    assert all(ev.locator is not None and ev.locator.bbox is not None for ev in env.evidence)
