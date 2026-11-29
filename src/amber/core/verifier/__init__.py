"""Verifier checks V1-V4, the calc registry, the artefact-resolver hook and the V5 hook
(DOC3-overall §3.4)."""

from amber.core.verifier.api import (
    Verifier,
    VerifierResult,
    apply_result,
    load_prose_min_ratio,
    releasable,
    to_event_payload,
)
from amber.core.verifier.checks import (
    CheckResult,
    Claim,
    VerifierContext,
    evidence_kind,
    run_checks,
)
from amber.core.verifier.registry import (
    ARTEFACT_RESOLVERS,
    CALCS,
    ArtefactResolver,
    Calc,
    CalcFn,
    CalcRegistry,
    ResolvedArtefact,
    computed_content_hash,
    register_artefact_resolver,
    register_calcs,
)
from amber.core.verifier.repair import located, repair_message
from amber.core.verifier.v5 import register_v5_hook, v5_hook

__all__ = [
    "ARTEFACT_RESOLVERS",
    "CALCS",
    "ArtefactResolver",
    "Calc",
    "CalcFn",
    "CalcRegistry",
    "CheckResult",
    "Claim",
    "ResolvedArtefact",
    "Verifier",
    "VerifierContext",
    "VerifierResult",
    "apply_result",
    "computed_content_hash",
    "evidence_kind",
    "load_prose_min_ratio",
    "located",
    "register_artefact_resolver",
    "register_calcs",
    "register_v5_hook",
    "releasable",
    "repair_message",
    "run_checks",
    "to_event_payload",
    "v5_hook",
]
