"""Evaluate all eight verification gates over code-supplied source facts."""

from dataclasses import dataclass
from decimal import Decimal

from amber.core.contract.tasks.product_discovery import GateResultModel, ProductIdentityStatus

from ..domain.domains import registrable_domain
from ..domain.identity import maker_ratio
from ..domain.normalize import TokenSpan, find_model_span, normalize_text
from .sources import Proposal


@dataclass(frozen=True)
class GateReport:
    gates: tuple[GateResultModel, ...]
    identity_status: ProductIdentityStatus | None
    released: bool
    pending_possible_match: bool
    caught_fabrication: bool
    verify_span: TokenSpan | None


def run_gates(proposal: Proposal, *, strong: Decimal, possible: Decimal) -> GateReport:
    if not Decimal(0) <= possible <= strong <= Decimal(1):
        raise ValueError("Invalid maker similarity bands")
    source = proposal.source
    web = source.kind == "MAKER_PAGE"
    registry = source.kind == "REGISTRY"
    receipt = source.receipt
    observed = source.in_run_ledger or source.in_active_snapshot
    official = False
    receipt_matches = live = not web
    if web and receipt is not None:
        final_domain = registrable_domain(receipt.final_url)
        official = bool(final_domain and final_domain in source.official_domains)
        receipt_matches = bool(
            observed
            and receipt.warc_record_id
            and source.content_hash == receipt.content_hash
            and source.content_hash
            and (source.claimed_url is None or source.claimed_url == receipt.final_url)
        )
        live = bool(
            200 <= receipt.http_status < 300
            and final_domain
            and final_domain == registrable_domain(receipt.url)
            and (source.in_active_snapshot or receipt.liveness_checked_at is not None)
        )

    if web:
        authorized_source = bool(
            receipt and observed and source.terms_reviewed and receipt.terms_decision == "allowed"
        )
        attributable = official and source.terms_reviewed
        verified_identity: ProductIdentityStatus = "VERIFIED_MAKER_DOMAIN"
    elif registry:
        authorized_source = bool(
            observed and source.registry_record_id and source.registry_source_id == "energystar_ups"
        )
        attributable = authorized_source
        verified_identity = "VERIFIED_REGISTRY"
    else:
        authorized_source = bool(
            source.document_id and source.document_in_scope and source.uploader
        )
        attributable = bool(source.maker_on_document and source.uploader)
        verified_identity = "VERIFIED_USER_DOCUMENT"

    span = find_model_span(source.stored_text, proposal.model_text)
    maker_text = normalize_text(proposal.maker_evidence_text)
    ratio = Decimal(0)
    if maker_text and maker_text in normalize_text(source.stored_text):
        ratio = maker_ratio(proposal.maker_text, maker_text)
    maker_matches = official or ratio >= strong
    variant_found = bool(
        proposal.variant_text and find_model_span(source.stored_text, proposal.variant_text)
    )
    family = not proposal.conflicting_variant and proposal.variant_required and not variant_found
    facts = (
        (authorized_source, "An observed, in-scope verification source is required."),
        (attributable, "The source must support the stated maker."),
        (span is not None, "The stored text must contain the exact model."),
        (maker_matches, "The maker name needs stronger support."),
        (
            bool(source.stored_text and not source.snippet and not source.quarantined),
            "Only stored, non-quarantined evidence is allowed.",
        ),
        (not proposal.conflicting_variant, "The cited variant conflicts with the proposal."),
        (receipt_matches, "The receipt must match the run or snapshot and the stored content."),
        (live, "The URL must resolve successfully on the same registrable domain."),
    )
    gates = tuple(
        GateResultModel.model_validate(
            {
                "id": f"PD-V{index}",
                "passed": passed,
                "reason": "Verified." if passed else failure,
            }
        )
        for index, (passed, failure) in enumerate(facts, 1)
    )
    pending = (
        not maker_matches
        and possible <= ratio < strong
        and all(gate.passed for gate in gates if gate.id != "PD-V4")
    )
    released = all(gate.passed for gate in gates)
    identity: ProductIdentityStatus | None = None
    if released:
        identity = "FAMILY_ONLY" if family else verified_identity
    elif pending:
        identity = "POSSIBLE_MATCH"
    return GateReport(
        gates, identity, released, pending, not (gates[0].passed and gates[6].passed), span
    )
