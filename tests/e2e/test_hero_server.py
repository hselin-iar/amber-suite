"""The keyless hero demo server (tests/e2e/hero_server.py), in-process over ASGI.

`tests/conftest.py` already blocks every non-Unix `socket.connect` for each test, and the module
fixture unsets every `AMBER_*` variable, so a green run also shows the server needs neither a key
nor the network.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest

from amber.core.store import FindingRepo, ScopeGuard
from tests.e2e.hero_server import HERO_KEY, build_app, seed_runs
from tests.e2e.hero_wiring import HERO_ROOT, PROFILE_LABEL, build_env


@dataclass
class Collected:
    runs: dict[str, dict[str, Any]]
    envelopes: dict[str, dict[str, Any]]
    docs: dict[str, httpx.Response]
    profile: dict[str, Any]
    health: dict[str, Any]
    sse: str
    unauthorised: int
    missing_doc: int
    bl_persisted_ids: list[str]


async def _collect() -> Collected:
    with tempfile.TemporaryDirectory(prefix="amber-hero-test-") as td:
        env = await build_env(Path(td))
        app = build_app(env)
        try:
            seeded = await seed_runs(app, env)
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://hero", headers={"X-API-Key": HERO_KEY}
            ) as c:
                runs = {r["case_id"]: r for r in seeded}
                envelopes: dict[str, dict[str, Any]] = {}
                for case_id, r in runs.items():
                    got = await c.get(f"/v1/results/{r['result_id']}")
                    got.raise_for_status()
                    envelopes[case_id] = got.json()
                docs = {did: await c.get(f"/v1/documents/{did}/original") for did in env.originals}
                profile = (await c.get("/v1/profile")).json()
                health = (await c.get("/v1/health")).json()
                run_id = runs["BL-GENSET-dev-2026"]["run_id"]
                sse = (await c.get(f"/v1/runs/{run_id}/events")).text
                missing = (await c.get("/v1/documents/DOC-NOPE/original")).status_code
            async with httpx.AsyncClient(transport=transport, base_url="http://hero") as anon:
                unauthorised = (await anon.get("/v1/profile")).status_code
            bl_env = envelopes["BL-GENSET-dev-2026"]
            bl_guard = ScopeGuard(scope_ids=frozenset({"PRJ-HERO-BL"}), price_view=True)
            bl_persisted_ids = [
                FindingRepo(env.store).get(bl_guard, f["finding_id"]).finding_id
                for f in bl_env["findings"]
            ]
            return Collected(
                runs, envelopes, docs, profile, health, sse, unauthorised, missing, bl_persisted_ids
            )
        finally:
            await env.store.stop()
            env.store.close()


@pytest.fixture(scope="module")
def hero() -> Iterator[Collected]:
    mp = pytest.MonkeyPatch()
    for key in [k for k in os.environ if k.startswith("AMBER_")]:
        mp.delenv(key)
    try:
        yield asyncio.run(_collect())
    finally:
        mp.undo()


def test_documents_served_with_media_type_and_fixture_hash(hero: Collected) -> None:
    served = 0
    for case_dir in HERO_ROOT.iterdir():
        meta = json.loads((case_dir / "case.json").read_text())
        for d in meta["documents"]:
            resp = hero.docs.get(d["document_id"])
            if resp is None:
                continue  # lead_time / prequal cases are not shown
            served += 1
            assert resp.status_code == 200
            assert resp.headers["content-type"].split(";")[0] == d["media_type"]
            fixture = (case_dir / "documents" / d["file_name"]).read_bytes()
            assert hashlib.sha256(resp.content).hexdigest() == hashlib.sha256(fixture).hexdigest()
    assert served == 8
    assert hero.missing_doc == 404


def test_bid_leveling_has_26_findings_all_evidence_verified(hero: Collected) -> None:
    env = hero.envelopes["BL-GENSET-dev-2026"]
    assert env["status"] == "needs_human"
    assert len(env["findings"]) == 26
    assert env["errors"] == []
    assert len(env["evidence"]) == 26
    assert all(e["verified"] for e in env["evidence"])
    held = [o for o in env["open_items"] if o["owner_role"] == "operator"]
    assert {o["reason_code"] for o in held} == {"POLICY_DECISION_NEEDED"}
    assert len(held) == 3
    assert hero.bl_persisted_ids == [f["finding_id"] for f in env["findings"]]


def test_compliance_reports_the_blocking_undisclosed_deviation(hero: Collected) -> None:
    env = hero.envelopes["SC-HEROCO-dev-2026"]
    assert env["status"] == "needs_human"
    assert len(env["findings"]) == 3
    blocking = [f for f in env["findings"] if f["type"] == "verdict_deviation_undisclosed"]
    assert len(blocking) == 1
    assert blocking[0]["severity"] == "blocking"
    assert all(e["verified"] for e in env["evidence"])


def test_schedule_risk_returns_findings(hero: Collected) -> None:
    env = hero.envelopes["SR-PA-dev-2026"]
    assert env["errors"] == []
    assert len(env["findings"]) > 0
    assert hero.runs["SR-PA-dev-2026"]["findings"] == len(env["findings"])


def test_events_replay_with_increasing_seq(hero: Collected) -> None:
    ids = [int(x[4:]) for x in hero.sse.splitlines() if x.startswith("id: ")]
    assert len(ids) > 5
    assert ids == sorted(set(ids))
    assert ids[0] == 1
    assert "event: run.finished" in hero.sse


def test_profile_says_what_the_demo_is(hero: Collected) -> None:
    assert hero.profile["id"] == PROFILE_LABEL
    assert "Not a live model" in hero.profile["id"]
    assert hero.health["status"] == "ok"
    assert "reviewer_challenger" not in hero.health["specialists"]
    assert hero.unauthorised in (401, 403)
