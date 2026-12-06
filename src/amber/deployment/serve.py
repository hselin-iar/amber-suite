"""`python -m amber.deployment.serve`: the `api` image's command (Dockerfile.api, user decision U1).

Guard-only bootstrap (12d-1, user decision): it opens the store, builds the deployment runtime
from `AMBER_PROFILE_PATH`, installs the egress guard and the socket hook, binds the runtime and
`audit_run`'s sources over the same store, then refuses to serve, because no production RunWiring
is built yet: it flushes the runtime and exits 2. So a private stack never serves, and never serves
without the guard.

Environment: `AMBER_PROFILE_PATH` (required), `AMBER_PROFILE` (if set, must equal the profile's
id), `AMBER_CORE_SUBNET` (a CIDR network; required for a `private` profile), `AMBER_DB_URL`
(store, default as `make db-upgrade`), `AMBER_LOGS_DIR`, `AMBER_PROBE_DIR`, `AMBER_HOSTFACTS_DIR`
(default to the api container's mounts).
"""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Mapping
from pathlib import Path

from amber.core.store import open_store
from amber.core.store.migrate import default_url
from amber.deployment.audit import StoreAuditSources, bind_audit_sources
from amber.deployment.models import ProfileInvalidError
from amber.deployment.runtime import (
    CoreSubnetInvalid,
    CoreSubnetMissing,
    bind_runtime,
    build_runtime,
    install_runtime,
)

__all__ = ["EXIT_REFUSED", "NOT_WIRED", "main"]

EXIT_REFUSED = 2
NOT_WIRED = (
    "amber.deployment.serve: egress guard and socket hook installed; "
    "RunWiring is not built (12d-2), refusing to serve"
)
_PREFIX = "amber.deployment.serve: "
DEFAULT_LOGS_DIR = "/var/amber/logs"
DEFAULT_PROBE_DIR = "/run/probes"
DEFAULT_HOSTFACTS_DIR = "/run/hostfacts"


class _Refused(Exception):
    """A start-up refusal: the message goes to stderr and the exit status is 2."""


async def _bootstrap(env: Mapping[str, str]) -> None:
    profile_path = env.get("AMBER_PROFILE_PATH")
    if not profile_path:
        raise _Refused("AMBER_PROFILE_PATH is not set")
    store = await open_store(env.get("AMBER_DB_URL") or default_url())
    try:
        try:
            rt = build_runtime(
                profile_path=Path(profile_path),
                store=store,
                logs_dir=Path(env.get("AMBER_LOGS_DIR") or DEFAULT_LOGS_DIR),
                probe_dir=Path(env.get("AMBER_PROBE_DIR") or DEFAULT_PROBE_DIR),
                hostfacts_dir=Path(env.get("AMBER_HOSTFACTS_DIR") or DEFAULT_HOSTFACTS_DIR),
                core_subnet=env.get("AMBER_CORE_SUBNET") or None,
            )
        except (CoreSubnetMissing, CoreSubnetInvalid, ProfileInvalidError) as exc:
            raise _Refused(str(exc)) from exc
        try:
            expected = env.get("AMBER_PROFILE")
            if expected and expected != rt.profile.file.profile_id:
                raise _Refused(
                    f"AMBER_PROFILE={expected} but {profile_path} is "
                    f"profile {rt.profile.file.profile_id}"
                )
            install_runtime(rt)
            bind_runtime(rt)
            bind_audit_sources(StoreAuditSources.for_runtime(rt, store))
        finally:
            await rt.close()
    finally:
        await store.stop()
        store.close()


def main(env: Mapping[str, str] | None = None) -> int:
    """Install the guard, then refuse (exit 2). Every start-up refusal also exits 2."""
    try:
        asyncio.run(_bootstrap(os.environ if env is None else env))
    except _Refused as exc:
        sys.stderr.write(_PREFIX + str(exc) + "\n")
        return EXIT_REFUSED
    sys.stderr.write(NOT_WIRED + "\n")
    return EXIT_REFUSED


if __name__ == "__main__":
    raise SystemExit(main())
