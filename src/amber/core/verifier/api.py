"""verify(evidence, claim) -> VerifierResult; verify_finding(finding) -> list[VerifierResult].

DOC3-overall §3.4. A finding is released only if every evidence it cites is verified. The result
is emitted as a `verifier.result` event (`to_event_payload`). `Verifier` is what `ctx.verifier`
holds for a run.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import yaml

from amber.core.contract.base import OpenModel
from amber.core.contract.events import VerifierResultPayload
from amber.core.contract.evidence import Evidence
from amber.core.contract.finding import Finding
from amber.core.evidence.view import DocumentView
from amber.core.verifier.checks import (
    CheckName,
    CheckResult,
    Claim,
    VerifierContext,
    run_checks,
)
from amber.core.verifier.registry import (
    ARTEFACT_RESOLVERS,
    CALCS,
    ArtefactResolverRegistry,
    CalcRegistry,
)
from amber.core.verifier.repair import located, repair_message

__all__ = [
    "Verifier",
    "VerifierResult",
    "apply_result",
    "load_prose_min_ratio",
    "releasable",
    "to_event_payload",
]

_CONFIG = Path(__file__).resolve().parents[4] / "config" / "ingest.yaml"


class VerifierResult(OpenModel):
    evidence_id: str
    finding_id: str | None = None
    checks: dict[CheckName, CheckResult]
    verified: bool
    repairable: bool
    message: str
    log: dict[str, Any] = {}  # noqa: RUF012 (pydantic copies defaults)


def load_prose_min_ratio(path: Path | None = None) -> Decimal:
    """`verifier.prose_min_token_set_ratio` from config/ingest.yaml (a value needs a basis)."""
    raw = yaml.safe_load((path or _CONFIG).read_text(encoding="utf-8"))
    section = cast("dict[str, Any]", raw).get("verifier") if isinstance(raw, dict) else None
    entry = (
        cast("dict[str, Any]", section).get("prose_min_token_set_ratio")
        if isinstance(section, dict)
        else None
    )
    if not isinstance(entry, dict):
        raise ValueError("config/ingest.yaml verifier.prose_min_token_set_ratio needs value+basis")
    fields = cast("dict[str, Any]", entry)
    if not fields.get("basis") or "value" not in fields:
        raise ValueError("config/ingest.yaml verifier.prose_min_token_set_ratio needs value+basis")
    value = Decimal(str(fields["value"]))
    if not Decimal(0) <= value <= Decimal(100):
        raise ValueError("verifier.prose_min_token_set_ratio must be within 0..100")
    return value


def _result(
    ev: Evidence,
    checks: dict[CheckName, CheckResult],
    log: Mapping[str, Any],
    finding_id: str | None,
) -> VerifierResult:
    failed = [(name, c) for name, c in checks.items() if c.status == "fail"]
    verified = not failed and checks["V1"].status == "pass" and checks["V2"].status == "pass"
    if verified:
        message = f"verified at {located(ev)}"
    else:
        name, check = failed[0] if failed else ("V1", checks["V1"])
        message = repair_message(name, check.reason, ev)
    return VerifierResult(
        evidence_id=ev.evidence_id,
        finding_id=finding_id,
        checks=checks,
        verified=verified,
        repairable=bool(failed) and all(c.repairable for _, c in failed),
        message=message,
        log=dict(log),
    )


class Verifier:
    """`ctx.verifier` for one run."""

    def __init__(
        self,
        docs: DocumentView | None,
        *,
        prose_min_ratio: Decimal | None = None,
        manifest: Mapping[str, Mapping[str, Any]] | None = None,
        evidence_lookup: Callable[[str], Evidence | None] | None = None,
        calcs: CalcRegistry = CALCS,
        artefacts: ArtefactResolverRegistry = ARTEFACT_RESOLVERS,
    ) -> None:
        self.context = VerifierContext(
            docs=docs,
            prose_min_ratio=prose_min_ratio
            if prose_min_ratio is not None
            else load_prose_min_ratio(),
            manifest=manifest,
            evidence_lookup=evidence_lookup or (lambda _id: None),
            calcs=calcs,
            artefacts=artefacts,
        )

    def verify(
        self, evidence: Evidence, claim: Claim | None = None, *, finding_id: str | None = None
    ) -> VerifierResult:
        checks, log = run_checks(evidence, self.context, claim)
        return _result(evidence, checks, log, finding_id)

    def verify_finding(
        self,
        finding: Finding,
        evidence: Mapping[str, Evidence],
        claims: Mapping[str, Claim] | None = None,
    ) -> list[VerifierResult]:
        """One result per cited evidence id. A missing evidence is a failed V1.

        `claims` maps evidence_id -> Claim; when absent, the claim is built from the finding's
        `Value`s that cite the evidence (one numeric value with its unit), else from the
        evidence's own `normalized`.
        """
        results: list[VerifierResult] = []
        for evidence_id in finding.evidence_ids:
            ev = evidence.get(evidence_id)
            if ev is None:
                results.append(
                    VerifierResult(
                        evidence_id=evidence_id,
                        finding_id=finding.finding_id,
                        checks={
                            "V1": CheckResult(status="fail", reason="evidence not found"),
                            "V2": CheckResult(status="skipped", reason="V1 failed"),
                            "V3": CheckResult(status="skipped", reason="V1 failed"),
                            "V4": CheckResult(status="skipped", reason="V1 failed"),
                        },
                        verified=False,
                        repairable=False,
                        message=f"V1 failed: evidence {evidence_id} not found",
                    )
                )
                continue
            explicit = (claims or {}).get(evidence_id)
            wanted = (
                [explicit] if explicit is not None else _claims_from_values(finding, evidence_id)
            )
            results.append(self._verify_all(ev, wanted, finding.finding_id))
        return results

    def _verify_all(self, ev: Evidence, claims: Sequence[Claim], finding_id: str) -> VerifierResult:
        """Every claim made on this evidence must hold; the first failure is the result."""
        if not claims:
            return self.verify(ev, None, finding_id=finding_id)
        results = [self.verify(ev, c, finding_id=finding_id) for c in claims]
        return next((r for r in results if not r.verified), results[0])


def _claims_from_values(finding: Finding, evidence_id: str) -> list[Claim]:
    """One claim per finding Value that cites the evidence (all are checked)."""
    return [
        Claim(value=v.value, unit=v.unit, field=v.field)
        for v in finding.values
        if evidence_id in v.evidence_ids
    ]


def releasable(results: Sequence[VerifierResult], cited: Collection[str]) -> bool:
    """A finding is released only if every evidence it cites has a verified result."""
    verified = {r.evidence_id for r in results if r.verified}
    return bool(cited) and all(e in verified for e in cited)


def apply_result(evidence: Evidence, result: VerifierResult) -> Evidence:
    """The evidence with `verified` and `verifier_log` set from the result."""
    if result.evidence_id != evidence.evidence_id:
        raise ValueError("result is for a different evidence")
    log = dict(evidence.verifier_log or {})
    log["checks"] = {k: v.model_dump() for k, v in result.checks.items()}
    if result.log:
        log["verifier"] = result.log
    return evidence.model_copy(update={"verified": result.verified, "verifier_log": log})


def to_event_payload(
    result: VerifierResult, *, claim_id: str, repair_attempt: int = 0
) -> VerifierResultPayload:
    return VerifierResultPayload(
        claim_id=claim_id,
        checks={k: v.model_dump() for k, v in result.checks.items()},
        repair_attempt=repair_attempt,
        finding_id=result.finding_id,
        evidence_id=result.evidence_id,
    )
