"""`ReviewerFindingReader` over `ctx.findings` (DOC3-RC §P.5): keeps only the fields of
`config/reviewer/read_fields.yaml`; the only way reviewer code reads another specialist's finding.

The locked `ctx.findings.get` returns a bare `Finding` (no producer id, scope or evidence), so:
the producer is resolved from the wire type (`<prefix>.<type>`, or a bare type listed under exactly
one producer in read_fields.yaml); `output_hash` is core's `output_hash` of the finding as read;
`scope_id` stays None and `evidence` empty (no evidence read port; RC-1 checks `evidence_ids`
only and RC-16 checks freshness only, and a `checks_run` row says so).
"""

from __future__ import annotations

from typing import cast, get_args

from amber.core.contract.base import PRICE_FIELDS, SpecialistId
from amber.core.contract.envelope import Access
from amber.core.contract.finding import Finding
from amber.core.contract.registries import ErrorCode
from amber.core.contract.tasks.reviewer import ReviewFindingType
from amber.core.errors import map_exception
from amber.core.specialist import FindingReader
from amber.core.store import output_hash
from amber.specialists.reviewer.config import ReadFields, TypeFields
from amber.specialists.reviewer.domain.paths import type_matches
from amber.specialists.reviewer.models import TargetView

__all__ = ["ReviewerFindingReader"]

_REVIEWER_TYPES = frozenset(get_args(ReviewFindingType))


class ReviewerFindingReader:
    def __init__(self, findings: FindingReader, fields: ReadFields, *, access: Access) -> None:
        self._findings = findings
        self._fields = fields
        self.price_view = access.price_view
        """False on every reviewer read in 10a (§P.5): price fields are dropped here as well as
        by the store guard, since a specialist cannot narrow the injected guard."""
        self._by_prefix: dict[str, SpecialistId] = {
            p.prefix: spec for spec, p in fields.specialists.items()
        }

    def producer(self, wire_type: str) -> tuple[SpecialistId | None, str]:
        """(producer id or None, bare type)."""
        prefix, dot, bare = wire_type.partition(".")
        if dot and prefix in self._by_prefix:
            return self._by_prefix[prefix], bare
        owners: list[SpecialistId] = [
            spec
            for spec, p in self._fields.specialists.items()
            if any(type_matches(t, wire_type) for t in p.types)
        ]
        if len(owners) == 1:
            return owners[0], wire_type
        if not owners and wire_type in _REVIEWER_TYPES:
            return cast("SpecialistId", "reviewer_challenger"), wire_type
        return None, wire_type

    def _fields_for(self, specialist: SpecialistId | None, type_: str) -> TypeFields | None:
        producer = self._fields.specialists.get(specialist) if specialist else None
        if producer is None:
            return None
        return next((f for t, f in producer.types.items() if type_matches(t, type_)), None)

    def get(self, finding_id: str) -> TargetView | None:
        """None when the finding is unknown or in another scope (no existence leak, RC-16)."""
        try:
            finding = self._findings.get(finding_id)
        except KeyError:
            return None
        except Exception as exc:
            if map_exception(exc).code == ErrorCode.SCOPE_VIOLATION:
                return None
            raise
        return self.view(finding)

    def view(self, finding: Finding) -> TargetView:
        specialist, bare = self.producer(finding.type)
        allowed = self._fields_for(specialist, bare)
        payload = (
            {k: v for k, v in finding.payload.items() if k in allowed.payload} if allowed else {}
        )
        values = [v for v in finding.values if v.field in allowed.values] if allowed else []
        price = None if self.price_view else PRICE_FIELDS.get(finding.type)
        if price is not None:
            top = {p.split(".", 1)[0] for p in price.payload_fields}
            payload = {k: v for k, v in payload.items() if k not in top}
            values = [v for v in values if v.field not in price.value_fields]
        return TargetView(
            finding_id=finding.finding_id,
            subject_key=finding.subject_key,
            specialist_id=specialist,
            type=bare,
            statement=finding.statement,
            severity=finding.severity,
            values=values,
            payload=payload,
            confidence_kind=finding.confidence.kind,
            confidence_band=finding.confidence.band,
            confidence_method=finding.confidence.method,
            reviewer_role=finding.reviewer_role,
            freshness=finding.freshness,
            dispute_state=finding.dispute_state,
            output_hash=output_hash(finding),
            evidence_ids=list(finding.evidence_ids),
        )
