"""`ReviewerFindingReader` over `ctx.findings` (DOC3-RC §P.5): keeps only the fields of
`config/reviewer/read_fields.yaml`; the only way reviewer code reads another specialist's finding.

The locked `ctx.findings.get` returns a bare `Finding` (no producer id or scope), so: the
producer is resolved from the wire type (`<prefix>.<type>`, or a bare type listed under exactly
one producer in read_fields.yaml); `output_hash` is core's `output_hash` of the finding as read;
`scope_id` stays None. Cited evidence is read through `ctx.findings.evidence`
(CR-DOC3-reviewer_challenger-02) when the reader offers it (`evidence_read=True`); an evidence id
that is unknown or in another scope is left out. Without the port `evidence` stays empty, RC-1
checks `evidence_ids` only, RC-16 checks freshness only, and a `checks_run` row says so.
"""

from __future__ import annotations

from typing import cast, get_args

from amber.core.contract.base import PRICE_FIELDS, SpecialistId
from amber.core.contract.envelope import Access
from amber.core.contract.evidence import Evidence
from amber.core.contract.finding import Finding
from amber.core.contract.registries import DataClass, ErrorCode
from amber.core.contract.tasks.reviewer import ReviewFindingType
from amber.core.errors import map_exception
from amber.core.specialist import FindingEvidenceReader, FindingReader
from amber.core.store import output_hash
from amber.specialists.reviewer.config import ReadFields, TypeFields
from amber.specialists.reviewer.domain.paths import type_matches
from amber.specialists.reviewer.models import EvidenceView, TargetView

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
        view = self.view(finding)
        if not isinstance(self._findings, FindingEvidenceReader):
            return view
        evidence = [e for e in map(self.evidence_view, finding.evidence_ids) if e is not None]
        return view.model_copy(update={"evidence": evidence, "evidence_read": True})

    def evidence_view(self, evidence_id: str) -> EvidenceView | None:
        """One evidence by id through the port; None when unknown, in another scope, or when
        `ctx.findings` has no evidence port."""
        if not isinstance(self._findings, FindingEvidenceReader):
            return None
        try:
            ev: Evidence = self._findings.evidence(evidence_id)
        except KeyError:
            return None
        except Exception as exc:
            if map_exception(exc).code == ErrorCode.SCOPE_VIOLATION:
                return None
            raise
        hidden = not self.price_view and ev.data_class == DataClass.PRICE
        return EvidenceView(
            evidence_id=ev.evidence_id,
            tier=str(ev.tier),
            side=str(ev.side),
            verified=ev.verified,
            document_id=ev.document_id,
            document_version_hash=ev.document_version_hash,
            locator=ev.locator,
            quote="" if hidden else ev.quote,
            url=ev.url,
            content_hash=ev.content_hash,
            normalized=None if ev.normalized is None else ev.normalized.model_dump(mode="json"),
            data_class=None if ev.data_class is None else str(ev.data_class),
        )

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
