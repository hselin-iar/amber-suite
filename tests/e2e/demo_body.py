"""`make ui-demo-run`: the request body for one toy run on the demo API, and the console URL of
the run it returns (the Makefile posts the body with curl; nothing here opens a socket).

    python -m tests.e2e.demo_body medium        # prints the Request JSON
    ... | python -m tests.e2e.demo_body --print-url   # reads the Envelope, prints the URL
"""

from __future__ import annotations

import json
import sys
import time

from tests.integration.coordinator.demo import LEVEL_BIDS, golden_inputs

CONSOLE = "http://127.0.0.1:3000"


def body(size: str) -> str:
    req = dict(golden_inputs()[LEVEL_BIDS])
    req["request_id"] = f"REQ-UI-{time.time_ns()}"
    req["options"] = {**req["options"], "size_hint": size}
    return json.dumps(req)


def main(argv: list[str]) -> None:
    if argv and argv[0] == "--print-url":
        env = json.load(sys.stdin)
        run_id = env["run"]["run_id"]
        print(f"{env['status']}  {run_id}\n{CONSOLE}/runs/{run_id}")
        return
    print(body(argv[0] if argv else "medium"))


if __name__ == "__main__":
    main(sys.argv[1:])
