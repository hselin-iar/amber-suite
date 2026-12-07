"""Live Gemini HTTP demo server (`create_app` + `LiveWiring` on `SYN-DC1-GEN`).

Starts the real FastAPI + Coordinator + ProductionRunWiring with Google Gemini free-tier models
(`config/models.yaml`), pre-seeded synthetic hero documents and presets (`BL`, `SC`, `SR`, `LT`,
`PQ`), streaming `POST /v1/chat`, multipart file/image upload (`POST /v1/documents`), rendered
page/crop PNG endpoints, and `answer_open_item`.

    source ~/.amber-keys.env && uv run python -m tests.e2e.live_server --port 8767
"""

from __future__ import annotations

import argparse
import asyncio
import tempfile
from pathlib import Path
from typing import Any

from amber.servers.http_app import create_app
from tests.e2e.hero_server import HERO_KEY, build_app, seed_runs
from tests.e2e.hero_wiring import build_env
from tests.e2e.live_run import _seed_lt_and_pq  # pyright: ignore[reportPrivateUsage]
from tests.e2e.live_wiring import LiveWiring


async def serve(port: int, seed: bool) -> None:
    import uvicorn

    with tempfile.TemporaryDirectory(prefix="amber-live-") as td:
        root = Path(td)
        env = await build_env(root, LiveWiring)
        await _seed_lt_and_pq(env, root)
        for case in env.cases:
            env.coordinator.register_preset(case.case_id, path=case.path, body=case.body)
        app = build_app(env, key=HERO_KEY)
        # Note: `build_app` already mounts `create_app`; expose `/v1/health` + seeded status.
        if seed:
            for r in await seed_runs(app, env):
                print(
                    f"{r['case_id']}: {r['status']}, {r['findings']} findings, "
                    f"http://127.0.0.1:3000/runs/{r['run_id']}",
                    flush=True,
                )
        else:
            print(
                f"Live Gemini server ready on http://127.0.0.1:{port} "
                f"({len(env.coordinator.list_documents())} documents pre-loaded)",
                flush=True,
            )
        server = uvicorn.Server(
            uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
        )
        try:
            await server.serve()
        finally:
            flush_fn = getattr(env.coordinator.log, "flush", None)
            if callable(flush_fn):
                await asyncio.to_thread(flush_fn)
            await env.store.stop()
            env.store.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8767)
    parser.add_argument("--seed-runs", action=argparse.BooleanOptionalAction, default=False)
    args = parser.parse_args()
    asyncio.run(serve(args.port, args.seed_runs))


_ = create_app
_ = Any

if __name__ == "__main__":
    main()
