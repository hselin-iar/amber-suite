"""Facts supplied by the locked document and fetch interfaces."""

from dataclasses import dataclass

from amber.core.contract import FetchReceipt
from amber.core.contract.tasks.product_discovery import SourceKind


@dataclass(frozen=True)
class SourceView:
    kind: SourceKind
    stored_text: str = ""
    document_id: str | None = None
    document_in_scope: bool = False
    uploader: str | None = None
    maker_on_document: bool = False
    registry_record_id: str | None = None
    registry_source_id: str | None = None
    receipt: FetchReceipt | None = None
    in_run_ledger: bool = False
    in_active_snapshot: bool = False
    content_hash: str | None = None
    claimed_url: str | None = None
    official_domains: frozenset[str] = frozenset()
    terms_reviewed: bool = False
    snippet: bool = False
    quarantined: bool = False


@dataclass(frozen=True)
class Proposal:
    maker_text: str
    model_text: str
    source: SourceView
    variant_text: str | None = None
    variant_required: bool = False
    conflicting_variant: bool = False
    maker_evidence_text: str = ""
