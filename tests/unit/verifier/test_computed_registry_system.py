"""Computed evidence re-runs a registered calc; registry evidence checks the snapshot manifest;
SYS- evidence goes through the artefact-resolver hook and fails closed without one."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

import pytest

from amber.core.contract import ids
from amber.core.contract.evidence import Evidence, Locator, Normalized
from amber.core.contract.finding import Confidence, Finding, Value
from amber.core.contract.registries import EvidenceSide, EvidenceTier
from amber.core.verifier import (
    ArtefactResolver,
    Calc,
    CalcRegistry,
    Claim,
    ResolvedArtefact,
    Verifier,
    apply_result,
    computed_content_hash,
    releasable,
    to_event_payload,
)
from amber.core.verifier.registry import ArtefactResolverRegistry


def _sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def _input(eid: str, value: str, *, verified: bool = True) -> Evidence:
    return Evidence(
        evidence_id=eid,
        tier=EvidenceTier.DOCUMENT_TABLE,
        side=EvidenceSide.SCHEDULE,
        document_id="DOC-SYN-SCHED",
        document_version_hash="h",
        locator=Locator(page=1, bbox=None, table_id="TASK", row=1, col=2),
        content_hash=_sha(value),
        quote=value,
        normalized=Normalized(comparator="eq", value=value, unit="day"),
        verified=verified,
    )


def _sum_days(inputs: Sequence[Evidence], params: Mapping[str, Any]) -> Decimal:
    return sum((Decimal(str(e.normalized.value)) for e in inputs if e.normalized), Decimal(0))


CALC = Calc(expr_id="sr.test_sum.v1", version="1", fn=_sum_days, function="tests.sum_days")


def _computed(value: str, inputs: list[str], *, version: str = "1") -> Evidence:
    return Evidence(
        evidence_id=ids.evidence_id({"computed": value, "inputs": inputs}),
        tier=EvidenceTier.COMPUTED,
        side=EvidenceSide.COMPUTED,
        document_id=None,
        document_version_hash=None,
        locator=None,
        content_hash=computed_content_hash("tests.sum_days", version, inputs),
        quote=f"sr.test_sum.v1|C-1|item-1|{value}",
        normalized=Normalized(comparator="eq", value=value, unit="day"),
        verified=False,
        verifier_log={"expr_id": "sr.test_sum.v1", "version": version, "inputs": inputs},
    )


def _verifier(store: dict[str, Evidence], calcs: CalcRegistry) -> Verifier:
    return Verifier(None, prose_min_ratio=Decimal(90), evidence_lookup=store.get, calcs=calcs)


@pytest.fixture
def calcs() -> CalcRegistry:
    reg = CalcRegistry()
    reg.register(CALC)
    return reg


def test_computed_reruns_registered_calc(calcs: CalcRegistry) -> None:
    store = {"E-A": _input("E-A", "10"), "E-B": _input("E-B", "5.50")}
    ev = _computed("15.5", ["E-A", "E-B"])
    res = _verifier(store, calcs).verify(ev)
    assert res.verified, res.message
    assert res.log["expr_id"] == "sr.test_sum.v1"
    assert res.log["inputs"] == ["E-A", "E-B"]
    assert res.log["version"] == "1"
    assert res.log["function"] == "tests.sum_days"
    out = apply_result(ev, res)
    assert out.verified
    assert out.verifier_log is not None
    assert out.verifier_log["expr_id"] == "sr.test_sum.v1"


def test_computed_fails_on_changed_input(calcs: CalcRegistry) -> None:
    store = {"E-A": _input("E-A", "10"), "E-B": _input("E-B", "6")}  # input changed after compute
    res = _verifier(store, calcs).verify(_computed("15.5", ["E-A", "E-B"]))
    assert res.checks["V1"].status == "pass"
    assert res.checks["V2"].status == "fail"
    assert "got 16" in res.checks["V2"].reason
    assert not res.verified
    assert not res.repairable


def test_computed_fails_closed(calcs: CalcRegistry) -> None:
    store = {"E-A": _input("E-A", "10"), "E-B": _input("E-B", "5.5", verified=False)}
    assert (
        _verifier(store, calcs).verify(_computed("15.5", ["E-A", "E-B"])).checks["V1"].status
        == "fail"
    )
    store["E-B"] = _input("E-B", "5.5")
    assert (
        _verifier(store, CalcRegistry())
        .verify(_computed("15.5", ["E-A", "E-B"]))
        .checks["V2"]
        .status
        == "fail"
    )
    wrong_version = _computed("15.5", ["E-A", "E-B"], version="2")
    assert "version" in _verifier(store, calcs).verify(wrong_version).checks["V2"].reason
    claim = Claim(value=Decimal("15.6"))
    assert (
        _verifier(store, calcs).verify(_computed("15.5", ["E-A", "E-B"]), claim).checks["V3"].status
        == "fail"
    )


def test_calc_registry_rejects_conflicting_registration() -> None:
    reg = CalcRegistry()
    reg.register(CALC)
    reg.register(CALC)  # idempotent
    with pytest.raises(ValueError, match="already registered"):
        reg.register(Calc(expr_id="sr.test_sum.v1", version="2", fn=_sum_days))


RECORD = {"legal_name": "SYN-Acme Mechanical LLC", "uei": "SYNUEI000001"}
RECORD_HASH = ids.digest26(RECORD)


def _registry_ev(
    quote: str, field: str = "legal_name", content_hash: str = RECORD_HASH
) -> Evidence:
    return Evidence(
        evidence_id=ids.evidence_id({"registry": quote, "field": field}),
        tier=EvidenceTier.REGISTRY,
        side=EvidenceSide.REGISTRY,
        document_id=None,
        document_version_hash=None,
        locator=None,
        content_hash=content_hash,
        quote=quote,
        verified=False,
        verifier_log={"source_id": "sam_extract", "record_ref": "SYNUEI000001", "field": field},
    )


def test_registry_evidence_with_snapshot_manifest() -> None:
    v = Verifier(None, prose_min_ratio=Decimal(90), manifest={RECORD_HASH: RECORD})
    assert v.verify(_registry_ev("SYN-Acme Mechanical LLC")).verified
    assert v.verify(_registry_ev("SYN-Acme Mechanical Inc")).checks["V2"].status == "fail"
    missing = v.verify(_registry_ev("SYN-Acme Mechanical LLC", content_hash="X" * 26))
    assert missing.checks["V1"].status == "fail"
    assert "manifest" in missing.checks["V1"].reason
    no_manifest = Verifier(None, prose_min_ratio=Decimal(90)).verify(_registry_ev("x"))
    assert no_manifest.checks["V1"].status == "fail"


def _sys_ev(quote: str) -> Evidence:
    return Evidence(
        evidence_id=ids.evidence_id({"sys": quote}),
        tier=EvidenceTier.SYSTEM_LOG,
        side=EvidenceSide.REGISTRY,
        document_id="SYS-S6FWUM7PVB2M3HNLWTYJMIIRDP",
        document_version_hash="sys-hash-1",
        locator=Locator(page=1, bbox=None, table_id="egress_log", row=3),
        content_hash=_sha(quote),
        quote=quote,
        verified=False,
    )


def test_system_evidence_needs_resolver() -> None:
    reg = ArtefactResolverRegistry()
    v = Verifier(None, prose_min_ratio=Decimal(90), artefacts=reg)
    ev = _sys_ev("deny api.example.invalid:443")
    assert "no artefact resolver" in v.verify(ev).checks["V1"].reason

    def resolver(evidence: Evidence) -> ResolvedArtefact | None:
        return ResolvedArtefact(
            current_hash="sys-hash-1", in_scope=True, text="3 deny api.example.invalid:443 tcp"
        )

    typed: ArtefactResolver = resolver
    reg.register(typed)
    assert v.verify(ev).verified
    assert v.verify(_sys_ev("allow api.example.invalid:443")).checks["V2"].status == "fail"


def test_verify_finding_and_release_rule(calcs: CalcRegistry) -> None:
    store = {"E-A": _input("E-A", "10"), "E-B": _input("E-B", "5.5")}
    good = _computed("15.5", ["E-A", "E-B"])
    finding = Finding(
        finding_id="F-1",
        subject_key="SK-1",
        type="schedule_risk.test",
        statement="SYN item finishes 15.5 days late",
        severity="review",
        values=[
            Value(
                field="slip_days",
                value=Decimal("15.5"),
                unit="day",
                status="ok",
                evidence_ids=[good.evidence_id],
            )
        ],
        confidence=Confidence(
            band="high", kind="extraction", calibration="uncalibrated", method="t"
        ),
        evidence_ids=[good.evidence_id, "E-MISSING"],
    )
    v = _verifier(store, calcs)
    results = v.verify_finding(finding, {good.evidence_id: good})
    assert [r.verified for r in results] == [True, False]
    assert not releasable(results, finding.evidence_ids)
    assert releasable(results[:1], [good.evidence_id])
    payload = to_event_payload(results[0], claim_id="C-1")
    assert payload.checks["V2"]["status"] == "pass"
    assert payload.evidence_id == good.evidence_id
