"""MCP Inspector v2 `--cli` smoke over stdio (DOC3-overall §3.10; DOC4 A8 done-when).

For every server (`amber-suite` and one per registered specialist of the demo chain): list the
tools, then call each tool with its golden input, through the real Inspector CLI talking to
`python -m amber.servers.mcp_app` over stdio. Needs Node (npx) and network for the first
download; it is a by-hand / CI step, not part of `pytest`.

    uv run python -m tests.integration.servers.mcp_inspector_smoke
"""

from __future__ import annotations

import json
import subprocess
import sys
from typing import Any

from tests.integration.coordinator.demo import golden_inputs

INSPECTOR = "@modelcontextprotocol/inspector@2.15.0"
FACTORY = "tests.integration.coordinator.demo:mcp_factory"
SERVERS = (
    "amber-suite",
    "amber-bid-leveling",
    "amber-lead-time-prediction",
    "amber-schedule-delivery-risk",
)


def inspector(server: str, *args: str) -> Any:
    # Inspector flags first, then `--` and the server command (the CLI owns `--server`).
    cmd = [
        "npx",
        "-y",
        INSPECTOR,
        "--cli",
        *args,
        "--",
        sys.executable,
        "-m",
        "amber.servers.mcp_app",
        "--factory",
        FACTORY,
        "--server",
        server,
    ]
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=180, check=False)
    if out.returncode != 0:
        raise RuntimeError(f"{' '.join(args)} on {server} failed:\n{out.stderr[-2000:]}")
    return json.loads(out.stdout)


def main() -> int:
    golden = golden_inputs()
    failures = 0
    for server in SERVERS:
        listed = inspector(server, "--method", "tools/list")
        names = [t["name"] for t in listed["tools"]]
        print(f"{server}: tools {names}")
        for name in names:
            if name == "get_result":
                continue
            args: list[str] = []
            for key, value in golden[name].items():
                args += ["--tool-arg", f"{key}={json.dumps(value)}"]
            result = inspector(server, "--method", "tools/call", "--tool-name", name, *args)
            env: dict[str, Any] = result.get("structuredContent") or {}
            status: str | None = env.get("status")
            is_error = bool(result.get("isError"))
            ok = status is not None and is_error == (status == "error")
            failures += 0 if ok else 1
            print(f"  {name}: status={status} isError={is_error} {'ok' if ok else 'MISMATCH'}")
    print("PASS" if failures == 0 else f"FAIL ({failures})")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
