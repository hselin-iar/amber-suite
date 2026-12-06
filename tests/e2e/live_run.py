"""Run hero cases on the live Gemini models and print one measurement record per run.

    source ~/.amber-keys.env && uv run python -m tests.e2e.live_run BL            # one case
    source ~/.amber-keys.env && uv run python -m tests.e2e.live_run BL SC SR      # sequential

Cases: BL (bid_leveling, the `suite.assess_package` entry), BLONLY (`bid_leveling.level_bids`
alone), SC, SR. The record carries wall-clock, `llm.call` counts, tokens, retries, quota hits,
findings and errors. Nothing here reads, prints or stores a key or a request header.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select

from amber.core.llm.quota import watch_quota
from amber.core.store import schema as t
from tests.e2e.hero_server import HERO_KEY, build_app
from tests.e2e.hero_wiring import HeroCase, HeroEnv, build_env
from tests.e2e.live_wiring import LiveWiring

SHORT = {
    "BL": "BL-GENSET-dev-2026",
    "SC": "SC-HEROCO-dev-2026",
    "SR": "SR-PA-dev-2026",
}


class _Retries(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        if record.name == "amber.core.llm.gateway":
            self.lines.append(record.getMessage())


def _events(env: HeroEnv, correlation_id: str) -> list[dict[str, Any]]:
    with env.store.read() as conn:
        rows = conn.execute(
            select(t.run_event).where(t.run_event.c.correlation_id == correlation_id)
        ).all()
    return [dict(r._mapping) for r in rows]  # pyright: ignore[reportPrivateUsage]


def _blob(env: HeroEnv, ref: str) -> bytes:
    with env.store.read() as conn:
        row = conn.execute(select(t.trace_blob.c.content).where(t.trace_blob.c.ref == ref)).first()
    return bytes(row[0]) if row else b""


def _llm_summary(env: HeroEnv, events: list[dict[str, Any]]) -> dict[str, Any]:
    calls = [e for e in events if e["kind"] == "llm.call"]
    by_model: Counter[str] = Counter()
    tin = Counter[str]()
    tout = Counter[str]()
    failed: Counter[str] = Counter()
    repairs = 0
    latency_ms = 0
    for e in calls:
        p = e["payload"]
        key = f"{p['role']}:{p['model_id']}"
        by_model[key] += 1
        tin[key] += p["tokens_in"]
        tout[key] += p["tokens_out"]
        latency_ms += p["latency_ms"]
        if p.get("error_type"):
            failed[p["error_type"]] += 1
        elif p.get("response_model") and b"That reply failed validation" in _blob(
            env, p["prompt_ref"]
        ):
            repairs += 1
    return {
        "llm_calls": len(calls),
        "llm_calls_failed": dict(failed),
        "schema_repair_calls": repairs,
        "by_role_model": dict(by_model),
        "tokens_in": dict(tin),
        "tokens_out": dict(tout),
        "tokens_in_total": sum(tin.values()),
        "tokens_out_total": sum(tout.values()),
        "llm_latency_sum_s": round(latency_ms / 1000, 1),
        "runs": sorted({e["run_id"] for e in events}),
        "specialists": dict(Counter(e["specialist"] for e in events if e["kind"] == "llm.call")),
    }


def _envelope_summary(envelope: dict[str, Any]) -> dict[str, Any]:
    findings = envelope.get("findings", [])
    return {
        "status": envelope.get("status"),
        "mode": envelope.get("run", {}).get("mode"),
        "findings": len(findings),
        "finding_types": dict(Counter(f["type"] for f in findings)),
        "severity": dict(Counter(str(f.get("severity")) for f in findings)),
        "errors": [
            {"code": e.get("code"), "message": str(e.get("message"))[:200]}
            for e in envelope.get("errors", [])
        ],
        "open_items": len(envelope.get("open_items", [])),
        "evidence": len(envelope.get("evidence", [])),
    }


async def run_case(env: HeroEnv, app: Any, case: HeroCase, path: str) -> dict[str, Any]:
    handler = _Retries()
    logging.getLogger("amber.core.llm.gateway").addHandler(handler)
    transport = httpx.ASGITransport(app=app)
    started = time.monotonic()
    status_code = 0
    body: dict[str, Any] = {}
    try:
        with watch_quota() as quota:
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://live",
                headers={"X-API-Key": HERO_KEY},
                timeout=3600,
            ) as client:
                resp = await client.post(path, json=case.body)
                status_code = resp.status_code
                body = resp.json()
    finally:
        logging.getLogger("amber.core.llm.gateway").removeHandler(handler)
    wall = time.monotonic() - started
    env.coordinator.log.flush()  # type: ignore[attr-defined]
    events = _events(env, case.body["correlation_id"])
    return {
        "case": case.case_id,
        "path": path,
        "http_status": status_code,
        "wall_s": round(wall, 1),
        **_envelope_summary(body),
        **_llm_summary(env, events),
        "retry_log": handler.lines,
        "quota_hits_429": [{"role": str(h.role), "retry_after_s": h.retry_after_s} for h in quota],
        "result_id": body.get("result_id"),
    }


async def main(names: list[str], out: Path | None) -> int:
    with tempfile.TemporaryDirectory(prefix="amber-live-") as td:
        env = await build_env(Path(td), LiveWiring)
        app = build_app(env, HERO_KEY)
        records: list[dict[str, Any]] = []
        try:
            for name in names:
                only = name == "BLONLY"
                case = next(c for c in env.cases if c.case_id == SHORT["BL" if only else name])
                path = "/v1/bid_leveling/level_bids" if only else case.path
                record = await run_case(env, app, case, path)
                records.append(record)
                print(json.dumps(record, indent=2, sort_keys=True), flush=True)
                if out is not None:
                    out.write_text(json.dumps(records, indent=2, sort_keys=True))
        finally:
            await env.store.stop()
            env.store.close()
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", nargs="+")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    sys.exit(asyncio.run(main(args.cases, args.out)))
