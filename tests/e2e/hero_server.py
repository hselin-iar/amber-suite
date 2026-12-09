"""Keyless hero demo server: the real Amber HTTP app over the real coordinator on SYN-DC1-GEN.

Real: `create_app`, `Coordinator` over `ProductionRunWiring`, the real specialists in
deterministic pipeline mode, ingest, evidence verification, the event log and SSE.
Not run: any model, any web call, any API key. See tests/e2e/HERO_SERVER.md.

    uv run python -m tests.e2e.hero_server --port 8767     # API key: hero-key
"""

from __future__ import annotations

import argparse
import asyncio
import tempfile
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI
from fastapi.responses import JSONResponse, Response

from amber.servers.auth import ApiKeys, Principal
from amber.servers.http_app import create_app
from tests.e2e.hero_wiring import HeroEnv, build_env

HERO_KEY = "hero-key"
PRINCIPAL = Principal(
    caller="amber", roles=("caller", "viewer", "operator"), price_view=True, human="hero"
)
CONSOLE = "http://127.0.0.1:3000"


def build_app(env: HeroEnv, key: str = HERO_KEY) -> FastAPI:
    app = create_app(env.coordinator, ApiKeys.from_plain({key: PRINCIPAL}), heartbeat_s=5.0)

    @app.get("/v1/documents/{document_id}/original", include_in_schema=False)
    async def original(document_id: str) -> Response:
        found = env.originals.get(document_id)
        if found is None:
            return JSONResponse({"code": "NOT_FOUND", "message": document_id}, status_code=404)
        raw, media_type = found
        return Response(raw, media_type=media_type)

    return app


async def seed_runs(app: FastAPI, env: HeroEnv) -> list[dict[str, Any]]:
    """POST the three shown hero requests as the operator (in-process, no socket)."""
    out: list[dict[str, Any]] = []
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://hero", headers={"X-API-Key": HERO_KEY}, timeout=3600
    ) as client:
        for case in env.cases:
            resp = await client.post(case.path, json=case.body)
            resp.raise_for_status()
            envelope = resp.json()
            out.append(
                {
                    "case_id": case.case_id,
                    "run_id": envelope["run"]["run_id"],
                    "result_id": envelope["result_id"],
                    "status": envelope["status"],
                    "findings": len(envelope["findings"]),
                }
            )
    return out


async def serve(port: int, seed: bool) -> None:
    import uvicorn

    with tempfile.TemporaryDirectory(prefix="amber-hero-") as td:
        env = await build_env(Path(td))
        app = build_app(env)
        if seed:
            for r in await seed_runs(app, env):
                print(
                    f"{r['case_id']}: {r['status']}, {r['findings']} findings, "
                    f"{CONSOLE}/runs/{r['run_id']}  (run {r['run_id']})",
                    flush=True,
                )
        server = uvicorn.Server(
            uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
        )
        try:
            await server.serve()
        finally:
            await env.store.stop()
            env.store.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8767)
    parser.add_argument("--seed-runs", action=argparse.BooleanOptionalAction, default=True)
    args = parser.parse_args()
    asyncio.run(serve(args.port, args.seed_runs))


if __name__ == "__main__":
    main()
