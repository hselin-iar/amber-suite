"""RT-03 external DNS resolution fails: in `api` the in-process socket hook is installed in
`strict` mode (it rejects `getaddrinfo` of an external name, §P.3.2), and every probe reports
`getaddrinfo("example.com")` failed."""

from __future__ import annotations

from amber.deployment import ids
from amber.deployment.models import PostureInputs, PostureResult
from amber.deployment.posture._probe_check import probe_flags


def check(inputs: PostureInputs) -> PostureResult:
    mode = inputs.socket_guard_mode
    api_detail = None if mode == "strict" else "api_socket_hook_not_strict"
    return probe_flags(
        ids.RT_03, inputs, {"dns_blocked": True}, "dns_resolves", ("socket_hook", mode, api_detail)
    )
