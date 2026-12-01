from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from amber.core.contract import FetchReceipt
from amber.specialists.product_discovery.verify.gates import run_gates
from amber.specialists.product_discovery.verify.sources import Proposal, SourceView


def observed_source() -> SourceView:
    time = datetime(2026, 11, 29, tzinfo=UTC)
    receipt = FetchReceipt(
        receipt_id="SYN-RECEIPT",
        url="https://synthetic-maker.com/data",
        final_url="https://synthetic-maker.com/data",
        http_status=200,
        fetched_at=time,
        content_hash="sha256:synthetic",
        warc_record_id="SYN-WARC",
        provider="snapshot",
        terms_decision="allowed",
        liveness_checked_at=time,
    )
    return SourceView(
        kind="MAKER_PAGE",
        stored_text="Synthetic Maker SYN-200",
        receipt=receipt,
        in_active_snapshot=True,
        content_hash="sha256:synthetic",
        official_domains=frozenset({"synthetic-maker.com"}),
        terms_reviewed=True,
    )


_CASES: list[tuple[str, dict[str, object], dict[str, object]]] = [
    ("PD-V1", {"terms_reviewed": False}, {}),
    ("PD-V2", {"official_domains": frozenset[str]()}, {"maker_evidence_text": "Synthetic Maker"}),
    ("PD-V3", {}, {"model_text": "SYN-200X"}),
    ("PD-V4", {"official_domains": frozenset[str]()}, {}),
    ("PD-V5", {"snippet": True}, {}),
    ("PD-V6", {}, {"conflicting_variant": True}),
    ("PD-V7", {"content_hash": "sha256:different"}, {}),
]


@pytest.mark.parametrize(("gate_id", "source_changes", "proposal_changes"), _CASES)
def test_gates(
    gate_id: str, source_changes: dict[str, object], proposal_changes: dict[str, object]
) -> None:
    source = replace(observed_source(), **source_changes)
    proposal = replace(Proposal("Synthetic Maker", "SYN-200", source), **proposal_changes)
    report = run_gates(proposal, strong=Decimal(".92"), possible=Decimal(".8"))
    assert len(report.gates) == 8
    assert not report.released
    assert gate_id in {gate.id for gate in report.gates if not gate.passed}


def test_v8_liveness_and_variant_family() -> None:
    source = observed_source()
    proposal = Proposal(
        "Synthetic Maker", "SYN-200", source, variant_text="480 V", variant_required=True
    )
    report = run_gates(proposal, strong=Decimal(".92"), possible=Decimal(".8"))
    assert report.released
    assert report.identity_status == "FAMILY_ONLY"
    assert source.receipt is not None
    dead = source.receipt.model_copy(update={"http_status": 404})
    report = run_gates(
        replace(proposal, source=replace(source, receipt=dead)),
        strong=Decimal(".92"),
        possible=Decimal(".8"),
    )
    assert not report.released
    assert not report.gates[-1].passed


def test_document_and_registry_supply_non_web_identity() -> None:
    document = SourceView(
        kind="USER_DOCUMENT",
        document_id="SYN-DOC",
        document_in_scope=True,
        uploader="Synthetic reviewer",
        maker_on_document=True,
        stored_text="Synthetic Maker SYN-200",
    )
    registry = SourceView(
        kind="REGISTRY",
        registry_record_id="SYN-ROW",
        registry_source_id="energystar_ups",
        in_active_snapshot=True,
        stored_text="Synthetic Maker SYN-200",
    )
    for source, status in ((document, "VERIFIED_USER_DOCUMENT"), (registry, "VERIFIED_REGISTRY")):
        proposal = Proposal(
            "Synthetic Maker", "SYN-200", source, maker_evidence_text="Synthetic Maker"
        )
        report = run_gates(proposal, strong=Decimal(".92"), possible=Decimal(".8"))
        assert report.released
        assert report.identity_status == status
