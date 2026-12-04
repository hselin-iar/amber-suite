"""Run-scoped scratchpad session for bid leveling (DOC3 §P.3.4, §P.3.6)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from amber.core.contract import StrictModel
from amber.core.contract.evidence import Evidence
from amber.core.contract.tasks.bid_leveling import (
    ArithVariant,
    BidDocKind,
    BidEntry,
    BidIdentifier,
    CurrencyAddenda,
    DocIntake,
    IntakeProblem,
    ItemSpec,
    OwnerEstimateClass,
    PlugBasis,
    ProcurementMode,
    RequestedOutput,
    UpstreamResultRef,
)
from amber.specialists.bid_leveling.budgets import BudgetAllocation
from amber.specialists.bid_leveling.config import BlConfig
from amber.specialists.bid_leveling.isolation import IsolationMonitor
from amber.specialists.bid_leveling.models import (
    AdjustmentRec,
    BaselineLineRec,
    BidderBundle,
    BidLineRec,
    BidTermRec,
    ClauseRec,
    DeliveryClaimRec,
    LineMappingRec,
    PpiSnapshot,
    RuleEffect,
)

__all__ = [
    "BaselineConflictRec",
    "BidLevelingSession",
    "BidderIdentityRec",
    "ClarificationDraftRec",
    "HandoffProposalRec",
    "PlugProposalRec",
    "StructureNoteRec",
]


@dataclass(frozen=True)
class BaselineConflictRec:
    baseline_id: str
    baseline_line_ids: tuple[str, ...]
    variant: str
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True)
class StructureNoteRec:
    bidder_id: str
    document_id: str
    doc_kind: BidDocKind
    governs: bool
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True)
class BidderIdentityRec:
    bidder_id: str
    surface_name: str
    address_text: str | None
    postal_code: str | None
    country: str | None
    domain: str | None
    phone_business: str | None
    identifiers: tuple[BidIdentifier, ...]
    source_document_id: str
    source_page: int
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True)
class PlugProposalRec:
    proposal_id: str
    bidder_id: str
    baseline_line_id: str
    basis: PlugBasis
    ref: str
    evidence_ids: tuple[str, ...]
    low: Decimal | None = None
    high: Decimal | None = None
    valid: bool = True
    reject_reason: str | None = None


@dataclass(frozen=True)
class HandoffProposalRec:
    proposal_id: str
    reason_code: str
    bidder_id: str | None
    finding_ids: tuple[str, ...]


@dataclass(frozen=True)
class ClarificationDraftRec:
    draft_id: str
    bidder_id: str
    issue_finding_id: str
    template_id: str
    template_set_version: str
    question_text: str
    cg2_pass: bool
    cg3_flag: bool
    rewrites_used: int
    status: str = "draft"


@dataclass
class BidLevelingSession:
    run_id: str
    request_id: str
    tool: str
    package_id: str
    task: StrictModel
    cfg: BlConfig
    procurement_mode: ProcurementMode
    as_of: date
    currency_basis: str
    has_price_view: bool
    package_scope_ids: frozenset[str]
    all_scope_ids: frozenset[str]
    scope_doc_ids: tuple[str, ...] = ()
    owner_estimate_document_id: str | None = None
    owner_estimate_class: OwnerEstimateClass = "unknown"
    fx_basis_document_id: str | None = None
    index_snapshot_id: str | None = None
    snapshot: PpiSnapshot | None = None
    offline_no_snapshot: bool = False
    bids_by_id: dict[str, BidEntry] = field(default_factory=dict[str, BidEntry])
    item: ItemSpec | None = None
    expected_award_date: date | None = None
    expected_shipment_month: str | None = None
    need_by_date: date | None = None
    need_by_evidence_id: str | None = None
    scenario_labels: dict[str, str] = field(default_factory=dict[str, str])
    requested_outputs: tuple[RequestedOutput, ...] = (
        "matrix",
        "commercial_risk",
        "screens",
        "ordering",
        "handoffs",
    )
    raw_task_keys: tuple[str, ...] = ()
    upstream_results: tuple[UpstreamResultRef, ...] = ()

    # Baseline scratchpad
    baseline_id: str | None = None
    needs_build_baseline: bool = True
    baseline_stale: bool = False
    baseline_lines: dict[str, BaselineLineRec] = field(default_factory=dict[str, BaselineLineRec])
    baseline_conflicts: list[BaselineConflictRec] = field(default_factory=list[BaselineConflictRec])
    addenda_issued: tuple[int, ...] = ()
    addenda_unlogged: dict[str, list[int]] = field(default_factory=dict[str, list[int]])
    owner_estimate_by_line: dict[str, Decimal] = field(default_factory=dict[str, Decimal])
    owner_estimate_total: Decimal | None = None
    owner_estimate_evidence_by_line: dict[str, str] = field(default_factory=dict[str, str])

    # Per-bidder scratchpads
    structure_notes: dict[str, list[StructureNoteRec]] = field(
        default_factory=dict[str, list[StructureNoteRec]]
    )
    doc_intakes: dict[str, list[DocIntake]] = field(default_factory=dict[str, list[DocIntake]])
    intake_problems: dict[str, list[IntakeProblem]] = field(
        default_factory=dict[str, list[IntakeProblem]]
    )
    identities: dict[str, BidderIdentityRec] = field(default_factory=dict[str, BidderIdentityRec])
    acknowledged_addenda: dict[str, list[int]] = field(default_factory=dict[str, list[int]])
    bid_lines: dict[str, list[BidLineRec]] = field(default_factory=dict[str, list[BidLineRec]])
    stated_totals: dict[str, list[tuple[str, Decimal, str]]] = field(
        default_factory=dict[str, list[tuple[str, Decimal, str]]]
    )
    clauses: dict[str, list[ClauseRec]] = field(default_factory=dict[str, list[ClauseRec]])
    terms: dict[str, list[BidTermRec]] = field(default_factory=dict[str, list[BidTermRec]])
    delivery_claims: dict[str, DeliveryClaimRec] = field(
        default_factory=dict[str, DeliveryClaimRec]
    )
    synonym_sweeps: dict[str, dict[str, set[str]]] = field(
        default_factory=dict[str, dict[str, set[str]]]
    )
    mappings: dict[str, dict[str, LineMappingRec]] = field(
        default_factory=dict[str, dict[str, LineMappingRec]]
    )
    plug_proposals: dict[str, dict[str, PlugProposalRec]] = field(
        default_factory=dict[str, dict[str, PlugProposalRec]]
    )
    adjustments: dict[str, list[AdjustmentRec]] = field(
        default_factory=dict[str, list[AdjustmentRec]]
    )
    bundles: dict[str, BidderBundle] = field(default_factory=dict[str, BidderBundle])
    injection_hits: dict[str, list[dict[str, Any]]] = field(
        default_factory=dict[str, list[dict[str, Any]]]
    )
    arith_variants: dict[str, ArithVariant | None] = field(
        default_factory=dict[str, ArithVariant | None]
    )

    # Drafts & coordination scratchpad
    handoff_proposals: list[HandoffProposalRec] = field(default_factory=list[HandoffProposalRec])
    drafts: list[ClarificationDraftRec] = field(default_factory=list[ClarificationDraftRec])
    draft_source_summaries: dict[str, dict[str, Any]] = field(
        default_factory=dict[str, dict[str, Any]]
    )
    recorded_evidence: dict[str, Evidence] = field(default_factory=dict[str, Evidence])
    price_evidence_ids: set[str] = field(default_factory=set[str])
    accepted_upstream: list[Any] = field(default_factory=list[Any])
    decisions_read: dict[str, str] = field(default_factory=dict[str, str])
    rule_effects: list[RuleEffect] = field(default_factory=list[RuleEffect])
    currency_status_by_bidder: dict[str, CurrencyAddenda] = field(
        default_factory=dict[str, CurrencyAddenda]
    )
    budget_alloc: BudgetAllocation | None = None
    budget_exhausted_bidders: set[str] = field(default_factory=set[str])
    isolation: IsolationMonitor = field(default_factory=IsolationMonitor)
    agreement_scores: dict[str, Decimal] = field(default_factory=dict[str, Decimal])
    config_views_meta: Mapping[str, Any] = field(default_factory=dict[str, Any])

    def peer_amounts_for(self, baseline_line_id: str, exclude_bidder_id: str) -> list[Decimal]:
        """Collect peer bidder priced amounts for `baseline_line_id` (typed decimals only)."""
        by_bidder: dict[str, Decimal] = {}
        for bidder_id, lines in self.bid_lines.items():
            if bidder_id == exclude_bidder_id:
                continue
            for ln in lines:
                if ln.baseline_line_id == baseline_line_id and ln.amount > 0:
                    by_bidder[bidder_id] = by_bidder.get(bidder_id, Decimal("0")) + ln.amount
        return list(by_bidder.values())
