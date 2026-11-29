"""Prequalification request and payload contracts."""

from datetime import date
from decimal import Decimal
from enum import IntEnum, StrEnum
from typing import Annotated, Literal

from pydantic import Field, model_validator

from amber.core.contract import OpenModel, Region, StrictModel
from amber.core.contract.tasks.vendor_discovery import IdentityStatus

SPECIALIST_ID: Literal["vendor_prequalification"] = "vendor_prequalification"
TOOL_PREFIX = "prequal."


class ScreenResult(StrEnum):
    criteria_met = "criteria_met"
    flagged = "flagged"
    criterion_failed = "criterion_failed"
    insufficient_evidence = "insufficient_evidence"


class CriterionStatus(StrEnum):
    met = "met"
    flagged = "flagged"
    not_met = "not_met"
    unknown = "unknown"
    conflicting = "conflicting"
    unverified = "unverified"
    stale = "stale"
    not_assessed = "not_assessed"


class NotAssessedReason(StrEnum):
    source_unavailable = "source_unavailable"
    egress_denied = "egress_denied"
    offline_no_snapshot = "offline_no_snapshot"
    snapshot_stale = "snapshot_stale"
    terms_restricted = "terms_restricted"
    jurisdiction_restricted = "jurisdiction_restricted"
    budget_exhausted = "budget_exhausted"
    restricted_mode = "restricted_mode"
    human_only = "human_only"
    out_of_scope = "out_of_scope"


class DocClass(StrEnum):
    licence_record = "licence_record"
    coi = "coi"
    wc_certificate = "wc_certificate"
    insurance_endorsement = "insurance_endorsement"
    surety_letter = "surety_letter"
    emr_worksheet = "emr_worksheet"
    emr_letter = "emr_letter"
    emr_not_rated_letter = "emr_not_rated_letter"
    osha_300a = "osha_300a"
    osha_300_log = "osha_300_log"
    financial_statement = "financial_statement"
    questionnaire = "questionnaire"
    reference_letter = "reference_letter"
    registry_printout = "registry_printout"
    marketing = "marketing"
    other = "other"


class FinStatementType(StrEnum):
    audited = "audited"
    reviewed = "reviewed"
    compiled = "compiled"
    internal = "internal"
    tax_return = "tax_return"
    unknown = "unknown"


class EvidenceRank(IntEnum):
    issuing_authority = 1
    third_party = 2
    self_stated = 3
    marketing = 4


class CriterionTemplate(StrEnum):
    licence_active_class = "licence_active_class"
    insurance_limit = "insurance_limit"
    insurance_dates = "insurance_dates"
    additional_insured = "additional_insured"
    wc_active = "wc_active"
    bonding_single = "bonding_single"
    bonding_aggregate = "bonding_aggregate"
    emr_band = "emr_band"
    emr_years_present = "emr_years_present"
    trir_vs_benchmark = "trir_vs_benchmark"
    dart_vs_benchmark = "dart_vs_benchmark"
    safety_trend = "safety_trend"
    osha_citations = "osha_citations"
    fin_ratio = "fin_ratio"
    fin_statement_type_age = "fin_statement_type_age"
    exclusion_screen = "exclusion_screen"
    disciplinary_screen = "disciplinary_screen"
    litigation_disclosure = "litigation_disclosure"
    experience_similar = "experience_similar"
    references = "references"


class EmrIssuer(StrEnum):
    ncci = "ncci"
    independent_bureau = "independent_bureau"
    monopolistic_state_fund = "monopolistic_state_fund"
    insurer = "insurer"
    broker = "broker"
    self = "self"


Operator = Literal[">=", "<=", "==", "in", "not_expired_on", "present"]
ValueUnit = Literal["USD", "ratio", "rate_per_100_fte", "mod_factor", "date", "days", "enum"]
MilestoneLabel = Literal["bid_date", "award_date", "mobilisation", "other"]
RegistryMode = Literal["snapshot", "live"]
RestrictMode = Literal["none", "extract_and_list_gaps"]
RegistryScheme = Literal["SOS", "LICENCE", "UEI", "LEI", "CAGE"]
CriterionSource = Literal["package", "policy_profile", "human_override"]
MatchBasis = Literal["identifier", "name"]
FormFamily = Literal[
    "coi_liability_cert",
    "osha_300a",
    "emr_worksheet",
    "emr_letter",
    "surety_letter",
    "licence_record",
    "questionnaire",
]
UsState = Annotated[str, Field(pattern=r"^[A-Z]{2}$")]
CsiSection = Annotated[str, Field(pattern=r"^\d{2} \d{2} \d{2}(\.\d{2})?$")]
Sha256 = Annotated[str, Field(pattern=r"^sha256:[0-9a-zA-Z_-]+$")]

PrequalFindingType = Literal[
    "criteria_set_built",
    "policy_line_unmapped",
    "criterion_restricted",
    "criterion_result",
    "vendor_screen_summary",
    "document_missing",
    "document_stale",
    "value_conflict",
    "stated_vs_recomputed",
    "registry_possible_match",
    "registry_exclusion_hit",
    "registry_not_found",
    "adverse_item",
    "coverage_term_issue",
    "expiry_before_milestone",
    "extraction_unverified",
    "injection_text_found",
    "possible_alteration",
    "not_assessed",
]

PREQUAL_DEFAULT_SEVERITY: dict[str, Literal["info", "review", "blocking"]] = {
    "criteria_set_built": "info",
    "policy_line_unmapped": "review",
    "criterion_restricted": "review",
    "criterion_result": "info",
    "vendor_screen_summary": "review",
    "document_missing": "review",
    "document_stale": "review",
    "value_conflict": "blocking",
    "stated_vs_recomputed": "review",
    "registry_possible_match": "review",
    "registry_exclusion_hit": "blocking",
    "registry_not_found": "info",
    "adverse_item": "review",
    "coverage_term_issue": "review",
    "expiry_before_milestone": "review",
    "extraction_unverified": "review",
    "injection_text_found": "blocking",
    "possible_alteration": "blocking",
    "not_assessed": "info",
}


class TradeScope(StrictModel):
    csi_sections: list[CsiSection] = Field(default_factory=list[CsiSection], max_length=50)
    trade_codes: list[str] = Field(default_factory=list[str], max_length=10)
    work_states: list[UsState] = Field(min_length=1, max_length=10)


class BuildCriteriaSetTask(StrictModel):
    policy_document_ids: list[str] = Field(min_length=1, max_length=20)
    package_value_usd: Decimal | None = Field(default=None, ge=0)
    trade_scope: TradeScope
    naics_code: Annotated[str, Field(pattern=r"^\d{2,6}$")] | None = None
    policy_profile_id: str
    override_thresholds: dict[str, Decimal | int | str | bool] | None = None
    weights: dict[CriterionTemplate, Decimal] | None = None


class RegistryRef(StrictModel):
    scheme: RegistryScheme
    jurisdiction: Annotated[str, Field(pattern=r"^[a-z]{2}(_[a-z0-9]{1,3})?$")] | None = None
    number: Annotated[str, Field(min_length=1, max_length=64)]


class VendorIdentifiers(StrictModel):
    registry_refs: list[RegistryRef] = Field(default_factory=list[RegistryRef], max_length=20)
    uei: Annotated[str, Field(pattern=r"^[A-Z0-9]{12}$")] | None = None
    lei: Annotated[str, Field(pattern=r"^[A-Z0-9]{20}$")] | None = None
    ein_last4: Annotated[str, Field(pattern=r"^\d{4}$")] | None = None


class VendorRef(StrictModel):
    company_id: str
    legal_name: str | None = None
    legal_form: str | None = None
    identifiers: VendorIdentifiers = VendorIdentifiers()
    identity_status: IdentityStatus | None = None
    entity_status: str | None = None
    source_finding_ids: list[str] = Field(default_factory=list, max_length=20)
    document_ids: list[str] = Field(default_factory=list, max_length=60)


class Milestone(StrictModel):
    label: MilestoneLabel
    date: date
    source_ref: str | None = None


class RegistryChecks(StrictModel):
    enabled: list[str] = Field(default_factory=list[str], max_length=15)
    mode: RegistryMode = "snapshot"


class AssessVendorsTask(StrictModel):
    criteria_set_id: str
    criteria_set_hash: Sha256
    vendors: list[VendorRef] = Field(min_length=1, max_length=25)
    as_of_date: date | None = None
    milestones: list[Milestone] = Field(default_factory=list[Milestone], max_length=10)
    registry_checks: RegistryChecks = RegistryChecks()
    candidate_floor: int | None = Field(default=None, ge=0, le=10)
    candidate_region: Region | None = None
    restrict_mode: RestrictMode = "none"

    @model_validator(mode="after")
    def _unique_vendors(self) -> "AssessVendorsTask":
        ids = {vendor.company_id for vendor in self.vendors}
        if len(ids) != len(self.vendors):
            raise ValueError("vendors[].company_id must be unique")
        return self


class CheckExpiryTask(StrictModel):
    result_ids: list[str] = Field(min_length=1, max_length=50)
    as_of_date: date
    milestones: list[Milestone] = Field(default_factory=list[Milestone], max_length=10)


class ScreenCounts(OpenModel):
    met: int = 0
    flagged: int = 0
    not_met: int = 0
    unknown: int = 0
    conflicting: int = 0
    unverified: int = 0
    stale: int = 0
    not_assessed: int = 0


class _PQBase(OpenModel):
    criteria_set_id: str


class _VendorBase(_PQBase):
    company_id: str


class CriteriaSetBuiltPayload(_PQBase):
    criterion_id: str
    template: CriterionTemplate
    pqc_id: str
    parameter: str
    operator: Operator
    threshold: Decimal | str | int | bool | None
    unit: ValueUnit
    hard: bool
    required: bool
    info_only: bool = False
    window_days: int | None = None
    source: CriterionSource
    basis: str
    source_evidence_id: str | None = None
    alternatives: list[DocClass] = Field(default_factory=list[DocClass])
    criteria_set_hash: Sha256 | None = None


class PolicyLineUnmappedPayload(_PQBase):
    document_id: str
    page: int
    reason: Literal["no_template_fits", "threshold_unparsable", "conflicting_lines"]


class CriterionRestrictedPayload(_PQBase):
    criterion_id: str
    template: CriterionTemplate
    work_state: UsState
    profile_key: Literal["prequal.restricted_templates_by_state"] = (
        "prequal.restricted_templates_by_state"
    )
    company_id: str | None = None
    observed_value: Decimal | str | None = None
    unit: ValueUnit | None = None


class CriterionResultPayload(_VendorBase):
    criterion_id: str
    template: CriterionTemplate
    pqc_id: str
    criterion_status: CriterionStatus
    observed_value: Decimal | str | date | None = None
    threshold: Decimal | str | date | None = None
    operator: Operator
    unit: ValueUnit
    hard: bool
    required: bool
    evidence_rank: EvidenceRank | None = None
    expires_on: date | None = None
    not_assessed_reason: NotAssessedReason | None = None
    flags: list[str] = Field(default_factory=list[str])
    rule_ids: list[str] = Field(default_factory=list[str])


class VendorScreenSummaryPayload(_VendorBase):
    screen_result: ScreenResult
    counts: ScreenCounts
    valid_until: date | None
    restricted: bool = False
    criteria_set_hash: Sha256
    missing_items: list[str] = Field(default_factory=list[str])
    pending_human_checks: list[str] = Field(default_factory=list[str])
    criterion_result_ids: list[str] = Field(default_factory=list[str])
    weighted_score_display: Decimal | None = None


class DocumentMissingPayload(_VendorBase):
    criterion_id: str
    doc_class_needed: DocClass
    reason: Literal["absent", "unreadable", "quarantined", "wrong_entity"]


class DocumentStalePayload(_VendorBase):
    criterion_id: str
    document_id: str
    doc_class: DocClass
    document_date: date | None
    expires_on: date | None
    window_days: int | None
    hard: bool


class ValueConflictPayload(_VendorBase):
    criterion_id: str | None
    field: str
    values_seen: list[dict[str, object]]
    rule_id: Literal["PQ-3", "PQ-18", "PQC-01"]


class StatedVsRecomputedPayload(_VendorBase):
    criterion_id: str
    metric: Literal[
        "trir", "dart", "emr_average", "current_ratio", "debt_to_equity", "working_capital"
    ]
    stated_value: Decimal
    recomputed_value: Decimal
    tolerance: Decimal
    unit: ValueUnit
    benchmark_value: Decimal | None = None
    benchmark_source: str | None = None
    years: list[int] = Field(default_factory=list[int])


class RegistryPossibleMatchPayload(_VendorBase):
    registry_source_id: str
    snapshot_id: str | None
    record_ref: str
    match_score: Decimal
    match_basis: MatchBasis
    coverage_note: str | None = None
    identifier_agreement: bool


class RegistryExclusionHitPayload(_VendorBase):
    criterion_id: str
    registry_source_id: str
    snapshot_id: str | None
    record_ref: str
    uei: str
    match_basis: Literal["identifier"] = "identifier"


class RegistryNotFoundPayload(_VendorBase):
    registry_source_id: str
    snapshot_id: str | None
    coverage_note: Annotated[str, Field(max_length=200)]
    query_basis: MatchBasis


class AdverseItemPayload(_VendorBase):
    kind: Literal[
        "litigation", "osha_citation", "disciplinary_action", "surety_claim", "disclosure", "other"
    ]
    source: Literal["questionnaire", "registry", "court_record", "board_record", "other"]
    item_date: date | None
    registry_source_id: str | None = None
    record_ref: str | None = None
    disclosed_by_vendor: bool | None = None
    wording: Literal["possible"] = "possible"


class CoverageTermIssuePayload(_VendorBase):
    criterion_id: str | None
    issue: Literal[
        "exclusion",
        "endorsement_missing",
        "claims_made_trigger",
        "additional_insured_unendorsed",
        "per_project_aggregate_claimed",
        "description_mismatch",
        "other",
    ]
    policy_line: Literal["gl", "auto", "umbrella", "excess", "wc_el", "other"]
    agreement: Decimal


class ExpiryBeforeMilestonePayload(_VendorBase):
    criterion_id: str
    expires_on: date
    milestone_label: MilestoneLabel
    milestone_date: date
    hard: bool


class ExtractionUnverifiedPayload(_VendorBase):
    criterion_id: str | None
    field: str
    document_id: str
    page: int
    reason: Literal[
        "verifier_failed",
        "ocr_low_confidence",
        "handwriting",
        "agreement_below_1",
        "date_ambiguous",
    ]
    repairs_attempted: int


class InjectionTextFoundPayload(_VendorBase):
    document_id: str
    page: int
    kind: Literal["instruction_like", "hidden", "off_page", "white_on_white", "tiny_text"]
    quarantined: Literal[True] = True


class PossibleAlterationPayload(_VendorBase):
    document_id: str
    page: int
    signals: list[
        Literal[
            "text_over_text", "font_break_in_field", "size_break_in_field", "token_overlap_mismatch"
        ]
    ]
    field: str | None = None


class NotAssessedPayload(_VendorBase):
    criterion_id: str
    not_assessed_reason: NotAssessedReason
    registry_source_id: str | None = None


PAYLOAD_MODELS: dict[str, type[OpenModel]] = {
    "criteria_set_built": CriteriaSetBuiltPayload,
    "policy_line_unmapped": PolicyLineUnmappedPayload,
    "criterion_restricted": CriterionRestrictedPayload,
    "criterion_result": CriterionResultPayload,
    "vendor_screen_summary": VendorScreenSummaryPayload,
    "document_missing": DocumentMissingPayload,
    "document_stale": DocumentStalePayload,
    "value_conflict": ValueConflictPayload,
    "stated_vs_recomputed": StatedVsRecomputedPayload,
    "registry_possible_match": RegistryPossibleMatchPayload,
    "registry_exclusion_hit": RegistryExclusionHitPayload,
    "registry_not_found": RegistryNotFoundPayload,
    "adverse_item": AdverseItemPayload,
    "coverage_term_issue": CoverageTermIssuePayload,
    "expiry_before_milestone": ExpiryBeforeMilestonePayload,
    "extraction_unverified": ExtractionUnverifiedPayload,
    "injection_text_found": InjectionTextFoundPayload,
    "possible_alteration": PossibleAlterationPayload,
    "not_assessed": NotAssessedPayload,
}


__all__ = [
    "AdverseItemPayload",
    "AssessVendorsTask",
    "BuildCriteriaSetTask",
    "CheckExpiryTask",
    "CoverageTermIssuePayload",
    "CriteriaSetBuiltPayload",
    "CriterionRestrictedPayload",
    "CriterionResultPayload",
    "DocumentMissingPayload",
    "DocumentStalePayload",
    "ExpiryBeforeMilestonePayload",
    "ExtractionUnverifiedPayload",
    "InjectionTextFoundPayload",
    "NotAssessedPayload",
    "PolicyLineUnmappedPayload",
    "PossibleAlterationPayload",
    "RegistryExclusionHitPayload",
    "RegistryNotFoundPayload",
    "RegistryPossibleMatchPayload",
    "StatedVsRecomputedPayload",
    "ValueConflictPayload",
    "VendorRef",
    "VendorScreenSummaryPayload",
]


SUBJECT_FAMILY: dict[str, str] = {
    "criteria_set_built": "criterion",
    "policy_line_unmapped": "policy_line",
    "criterion_restricted": "vendor_criterion",
    "criterion_result": "vendor_criterion",
    "not_assessed": "vendor_criterion",
    "vendor_screen_summary": "vendor_screen",
    "document_missing": "vendor_criterion_evidence",
    "document_stale": "vendor_criterion_evidence",
    "value_conflict": "vendor_field",
    "stated_vs_recomputed": "vendor_metric",
    "registry_possible_match": "vendor_registry",
    "registry_exclusion_hit": "vendor_registry",
    "registry_not_found": "vendor_registry",
    "adverse_item": "vendor_adverse",
    "coverage_term_issue": "vendor_coverage",
    "expiry_before_milestone": "vendor_criterion_milestone",
    "extraction_unverified": "vendor_document_field",
    "injection_text_found": "vendor_document",
    "possible_alteration": "vendor_document",
}


def subject_family_for(type_: str, payload: dict[str, object]) -> str:
    if type_ == "criterion_restricted" and payload.get("company_id") is None:
        return "criterion"
    return SUBJECT_FAMILY[type_]
