"""Egress guard, classification, EgressLog chain, posture, audit, compare (DOC3-overall §3.9).

Public API (DOC3-private_deployment §P.1): the only names `core.*` may import; `outcome_digest`
is the eval harness's digest of a finding (§P.2.7).
"""

from amber.deployment.admission import admit_run, guard_envelope
from amber.deployment.compare.align import outcome_digest
from amber.deployment.egress import EgressGuard, check, install, installed
from amber.deployment.egress_types import (
    AuditUnavailable,
    EgressBlocked,
    EgressViolation,
    GuardNotInstalled,
)
from amber.deployment.guard.client import GetHttpClient, get_http_client, http_client_factory
from amber.deployment.guard.context import CallContext, call_context, current_context
from amber.deployment.guard.socket_hook import install_socket_guard
from amber.deployment.hooks import deployment_hooks
from amber.deployment.profile import load_profile
from amber.deployment.runtime import (
    DeploymentRuntime,
    bind_runtime,
    build_runtime,
    current_runtime,
)

__all__: list[str] = [
    "AuditUnavailable",
    "CallContext",
    "DeploymentRuntime",
    "EgressBlocked",
    "EgressGuard",
    "EgressViolation",
    "GetHttpClient",
    "GuardNotInstalled",
    "admit_run",
    "bind_runtime",
    "build_runtime",
    "call_context",
    "check",
    "current_context",
    "current_runtime",
    "deployment_hooks",
    "get_http_client",
    "guard_envelope",
    "http_client_factory",
    "install",
    "install_socket_guard",
    "installed",
    "load_profile",
    "outcome_digest",
]

from amber.deployment.specialist import (
    DeploymentSpecialist as DeploymentSpecialist,
)  # registers SPECIALIST (§P.1)
