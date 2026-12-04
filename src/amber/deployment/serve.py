"""`python -m amber.deployment.serve`: the `api` image's command (Dockerfile.api, user decision U1).

Not wired yet: 12d installs the egress guard, builds the run wiring and starts the HTTP app here.
Until then the module refuses to start, so a private stack can never serve without the guard.
"""

from __future__ import annotations

import sys

__all__ = ["NOT_WIRED", "main"]

NOT_WIRED = "amber.deployment.serve: not wired (12d)"


def main() -> int:
    sys.stderr.write(NOT_WIRED + "\n")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
