"""Run-scoped ScheduleSession managing opaque handles and shared state (DOC3 §P.3.3, §P.3.5)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Literal

from amber.core.contract import MilestoneEvent
from amber.core.contract.base import StrictModel
from amber.core.contract.envelope import DependsOn
from amber.core.contract.evidence import Evidence
from amber.core.contract.finding import Finding
from amber.core.contract.ids import digest26
from amber.core.contract.tasks.schedule_risk import (
    ChainStage,
    DeliveryItem,
    MitigationCode,
    ScenarioInput,
)
from amber.specialists.schedule_risk.adapters.registry import ScheduleReaderRegistry
from amber.specialists.schedule_risk.config import (
    ClockAnchorsConfig,
    DcmaCatalogConfig,
    MitigationTableConfig,
)
from amber.specialists.schedule_risk.models import (
    ActualInput,
    ClassDecision,
    ComplianceView,
    CpmResult,
    HealthResult,
    ItemEvaluation,
    LeadTimeView,
    LinkRecord,
    LinkRecordSet,
    PrequalView,
    ProcurementChain,
    RegisterRow,
    RiskSummary,
    RuleOutcome,
    ScheduleModel,
)

__all__ = ["ScheduleSession"]


@dataclass
class ScheduleSession:
    """In-run session holding parsed schedules, opaque handles, CPM runs, links, and evaluations."""

    run_id: str
    request_id: str
    tool: str
    task: StrictModel
    cfg: dict[str, Any]
    dcma_cfg: DcmaCatalogConfig
    mitigation_cfg: MitigationTableConfig
    clock_anchors_cfg: ClockAnchorsConfig
    readers: ScheduleReaderRegistry
    items: list[DeliveryItem] = field(default_factory=lambda: [])
    scenarios: list[ScenarioInput] = field(default_factory=lambda: [])
    package_need_by: date | None = None
    need_by_overrides: dict[str, tuple[date, str]] = field(default_factory=lambda: {})
    actuals_by_item: dict[str, dict[MilestoneEvent, ActualInput]] = field(
        default_factory=lambda: {}
    )
    schedule_document_id: str | None = None
    schedule_source_path: Path | None = None
    document_version_hash: str | None = None
    parse_error: str | None = None
    project_selector: str | None = None
    project_finish_override: str | None = None

    # Opaque handles & cached artifacts
    _handles_to_models: dict[str, ScheduleModel] = field(default_factory=lambda: {})
    _hash_to_handle: dict[str, str] = field(default_factory=lambda: {})
    _cpm_runs: dict[str, CpmResult] = field(default_factory=lambda: {})
    base_cpm_handle: str | None = None
    primary_schedule_handle: str | None = None
    health_result: HealthResult | None = None
    health_outcomes: list[RuleOutcome] = field(default_factory=lambda: [])
    crosscheck_reference: str | None = None
    crosscheck_emitted: bool = False
    crosscheck_outcome: RuleOutcome | None = None

    # Per-item working products
    links_by_item: dict[str, dict[ChainStage, LinkRecord]] = field(default_factory=lambda: {})
    link_sets: dict[str, LinkRecordSet] = field(default_factory=lambda: {})
    chains: dict[str, ProcurementChain] = field(default_factory=lambda: {})
    lead_times: dict[str, list[LeadTimeView]] = field(default_factory=lambda: {})
    compliance_views: dict[str, ComplianceView] = field(default_factory=lambda: {})
    prequal_views: dict[str, PrequalView] = field(default_factory=lambda: {})
    register_rows: dict[str, RegisterRow] = field(default_factory=lambda: {})
    evaluations: dict[
        tuple[str, str | None, Literal["stated", "assumed_alternative"]], ItemEvaluation
    ] = field(default_factory=lambda: {})
    decisions: dict[
        tuple[str, str | None, Literal["stated", "assumed_alternative"]], ClassDecision
    ] = field(default_factory=lambda: {})
    mitigation_picks: dict[str, list[MitigationCode]] = field(default_factory=lambda: {})
    sra_summary: RiskSummary | None = None

    # Provenance & collected outcomes
    rule_outcomes: list[RuleOutcome] = field(default_factory=lambda: [])
    evidence_map: dict[str, Evidence] = field(default_factory=lambda: {})
    depends_on: list[DependsOn] = field(default_factory=lambda: [])
    quote_docs_by_evidence: dict[str, str] = field(default_factory=lambda: {})
    stale_lt_result_ids: set[str] = field(default_factory=lambda: set())
    compliance_missing_long_lead: set[str] = field(default_factory=lambda: set())
    sr14_assumptions: dict[str, list[dict[str, Any]]] = field(default_factory=lambda: {})
    is_stale: bool = False
    is_indicative: bool = False
    built_findings: list[Finding] = field(default_factory=lambda: [])
    dispute_link_items: set[str] = field(default_factory=lambda: set())

    def register_schedule(self, model: ScheduleModel) -> str:
        """Bind a parsed ScheduleModel to a deterministic opaque handle `SCH-<8>`."""
        existing = self._hash_to_handle.get(model.document_version_hash)
        if existing is not None:
            return existing
        handle = "SCH-" + digest26([self.run_id, model.document_version_hash])[:8]
        self._handles_to_models[handle] = model
        self._hash_to_handle[model.document_version_hash] = handle
        if self.primary_schedule_handle is None:
            self.primary_schedule_handle = handle
        return handle

    def get_schedule(self, handle: str) -> ScheduleModel:
        if handle not in self._handles_to_models:
            raise KeyError(f"unknown schedule handle: {handle!r}")
        return self._handles_to_models[handle]

    def register_cpm(self, cpm: CpmResult, *, is_base: bool = False) -> str:
        """Bind a CpmResult to `CPM-<8>`."""
        handle = "CPM-" + digest26([cpm.computation_id])[:8]
        self._cpm_runs[handle] = cpm
        if is_base or self.base_cpm_handle is None:
            self.base_cpm_handle = handle
        return handle

    def get_cpm(self, handle: str) -> CpmResult:
        if handle not in self._cpm_runs:
            raise KeyError(f"unknown CPM handle: {handle!r}")
        return self._cpm_runs[handle]

    def record_dependency(self, dep: DependsOn) -> None:
        if not any(d.ref_id == dep.ref_id and d.kind == dep.kind for d in self.depends_on):
            self.depends_on.append(dep)

    def primary_model(self) -> ScheduleModel | None:
        if self.primary_schedule_handle is None:
            return None
        return self._handles_to_models.get(self.primary_schedule_handle)

    def base_cpm(self) -> CpmResult | None:
        if self.base_cpm_handle is None:
            return None
        return self._cpm_runs.get(self.base_cpm_handle)

    def cpm_runs(self) -> tuple[CpmResult, ...]:
        return tuple(self._cpm_runs.values())

    def choose_lead_time(self, item_id: str) -> LeadTimeView | None:
        views = self.lead_times.get(item_id) or []
        return views[0] if views else None

    def item_by_id(self, item_id: str) -> DeliveryItem | None:
        for item in self.items:
            if item.item_id == item_id:
                return item
        return None

    def schedule_usable(self) -> bool:
        """Phase guard: schedule resolved and not structurally unusable."""
        model = self.primary_model()
        if model is None:
            return False
        return not (
            self.health_result is not None and self.health_result.health_status.value == "unusable"
        )

    def should_mitigate(self) -> bool:
        """Phase guard: non-stale schedule and at least one watch / can_delay_finish item."""
        if not self.schedule_usable() or self.is_stale:
            return False
        return any(
            dec.risk_class.value in ("watch", "can_delay_finish") for dec in self.decisions.values()
        )
