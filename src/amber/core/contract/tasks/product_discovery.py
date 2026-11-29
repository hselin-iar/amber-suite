"""Product discovery task and finding contracts."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import Field, field_validator, model_validator

from amber.core.contract.base import (
    DocumentId,
    EvidenceId,
    FindingId,
    OpenModel,
    StrictModel,
)
from amber.core.contract.evidence import Locator
from amber.core.contract.finding import Value
from amber.core.contract.registries import EvidenceTier
from amber.core.contract.shared_types import (
    BidClockPhrase,
    ClockStart,
    EquipmentClass,
    Region,
)

# TODO(SP1): import the shared vocabulary when B1 publishes its contract.
RatingClass = Literal[
    "ISO_ESP",
    "ISO_PRP",
    "ISO_LTP",
    "ISO_COP",
    "ISO_DCP",
    "EGSA_emergency_standby",
    "EGSA_prime",
    "EGSA_limited_running",
    "EGSA_industrial",
]
Measurement = Literal["free_field", "enclosure", "sound_power", "sound_pressure"]
Weighting = Literal["none", "A"]

SPECIALIST_ID: Literal["product_discovery"] = "product_discovery"
TOOL_PREFIX = "product_discovery."

PdEquipmentClass = EquipmentClass

Reason = Literal[
    "LATE", "UNAVAILABLE", "DISCONTINUED", "DEVIATION_FOUND", "SCHEDULE_MITIGATION", "COST_REVIEW"
]
SubstitutionPhase = Literal["BIDDING", "POST_AWARD"]
ClauseOutcome = Literal[
    "PERMITTED_WITH_REQUEST", "OR_EQUAL_ONLY", "NOT_PERMITTED", "SOLE_SOURCE", "SILENT"
]
CellStatus = Literal[
    "MET_BY_EVIDENCE",
    "NOT_MET",
    "NEAR_MISS",
    "CONFLICT_VALUE",
    "CONFLICT_CONDITION",
    "UNKNOWN",
    "CLAIMED_ONLY",
    "NOT_APPLICABLE",
]
EvidenceLevel = Literal["CERTIFICATE", "DATASHEET", "DISTRIBUTOR", "CLAIM_ONLY"]
EVIDENCE_LEVEL_RANK: dict[str, int] = {
    "CERTIFICATE": 3,
    "DATASHEET": 2,
    "DISTRIBUTOR": 1,
    "CLAIM_ONLY": 0,
}
EVIDENCE_LEVEL_TO_TIER: dict[str, tuple[str, str]] = {
    "DATASHEET": ("manufacturer_web", "web"),
    "CERTIFICATE": ("certificate", "human"),
    "DISTRIBUTOR": ("distributor_web", "web"),
    "CLAIM_ONLY": ("claim_only", "web"),
}
ProductIdentityStatus = Literal[
    "VERIFIED_USER_DOCUMENT",
    "VERIFIED_MAKER_DOMAIN",
    "VERIFIED_REGISTRY",
    "FAMILY_ONLY",
    "POSSIBLE_MATCH",
]
CheckStatus = Literal["DISCOVERED_UNCHECKED", "COMPLIANCE_RESULT_LINKED"]
RequirementClass = Literal["REQUIRED", "PREFERRED", "INFORMATIONAL"]
RequirementSource = Literal["SPEC", "INFERRED_PROFILE"]
RequirementKind = Literal["numeric", "enum", "certification", "presence"]
Operator = Literal[">=", ">", "<=", "<", "=", "in", "range", "present"]
ListedAs = Literal["SHORTLIST_FOR_REVIEW", "INSUFFICIENT_EVIDENCE"]
SourceKind = Literal["USER_DOCUMENT", "MAKER_PAGE", "REGISTRY"]
ClassCodeSystem = Literal["ETIM", "BSDD", "NONE"]
FollowUp = Literal["LEAD_TIME", "SUPPLIERS"]
CsiSection = Annotated[str, Field(pattern=r"^\d{2} \d{2} \d{2}(\.\d{2})?$")]

PdFindingType = Literal[
    "requirement_extracted",
    "requirement_ambiguous",
    "specified_product_identity",
    "substitution_clause",
    "candidate_product",
    "matrix_cell",
    "candidate_completeness",
    "evidence_conflict",
    "claim_only_certification",
    "stale_maker_document",
    "delivery_claim_flag",
    "consequential_item",
    "injection_quarantined",
    "no_candidates_found",
    "possible_rebrand",
    "human_lookup_required",
]
PD_AUDIT_ONLY_TYPES = ("candidate_rejected_unverified",)
PD_DEFAULT_SEVERITY: dict[str, Literal["info", "review", "blocking"]] = {
    "requirement_extracted": "info",
    "requirement_ambiguous": "review",
    "specified_product_identity": "info",
    "substitution_clause": "info",
    "candidate_product": "info",
    "matrix_cell": "info",
    "candidate_completeness": "info",
    "evidence_conflict": "review",
    "claim_only_certification": "review",
    "stale_maker_document": "review",
    "delivery_claim_flag": "review",
    "consequential_item": "blocking",
    "injection_quarantined": "blocking",
    "no_candidates_found": "review",
    "possible_rebrand": "review",
    "human_lookup_required": "review",
}


class SpecRef(StrictModel):
    document_id: DocumentId
    section: CsiSection
    articles: list[str] = Field(default_factory=list[str], max_length=40)


class SpecifiedProduct(StrictModel):
    maker_text: str = Field(min_length=1, max_length=200)
    model_text: str = Field(min_length=1, max_length=120)
    variant_text: str | None = Field(default=None, max_length=120)
    datasheet_document_id: DocumentId | None = None


class SubstitutionContext(StrictModel):
    clause_document_id: DocumentId | None = None
    phase: SubstitutionPhase
    owner_rules_profile: str | None = Field(default=None, max_length=80)


class FootprintMm(StrictModel):
    l: Decimal = Field(gt=0)  # noqa: E741 (wire field)
    w: Decimal = Field(gt=0)
    h: Decimal = Field(gt=0)


class Constraints(StrictModel):
    quantity: int = Field(ge=1)
    destination_region: Region | None = None
    needed_by_date: date | None = None
    max_footprint_mm: FootprintMm | None = None
    max_weight_kg: Decimal | None = Field(default=None, gt=0)


class SearchOptions(StrictModel):
    max_candidates: int = Field(default=5, ge=1, le=10)
    exclude_makers: list[str] = Field(default_factory=list[str], max_length=20)
    include_makers: list[str] = Field(default_factory=list[str], max_length=20)
    source_tiers_allowed: list[EvidenceTier] = Field(default_factory=list[EvidenceTier])


class PdCondition(OpenModel):
    rating_class: RatingClass | None = None
    load_pct: Decimal | None = None
    pf: Decimal | None = None
    ambient_c: Decimal | None = None
    altitude_m: Decimal | None = None
    system_voltage_v: Decimal | None = None
    frequency_hz: Decimal | None = None
    test_standard: str | None = None
    weighting: Weighting | None = None
    measurement: Measurement | None = None
    rating_conditions_ref: str | None = None

    def keys_set(self) -> frozenset[str]:
        return frozenset(k for k, v in self.model_dump().items() if v is not None)


class _DiscoveryBase(StrictModel):
    item_id: str
    equipment_class: EquipmentClass
    spec_ref: SpecRef | None = None
    requirement_set_id: str | None = None
    division01_document_ids: list[DocumentId] = Field(
        default_factory=list[DocumentId], max_length=10
    )
    specified_product: SpecifiedProduct | None = None
    reason: Reason
    unmet_requirement_ids: list[str] = Field(default_factory=list[str], max_length=100)
    origin_finding_ids: list[FindingId] = Field(default_factory=list[FindingId], max_length=50)
    substitution_context: SubstitutionContext | None = None
    constraints: Constraints | None = None
    requested_followups: list[FollowUp] = Field(default_factory=list[FollowUp])

    @model_validator(mode="after")
    def _requirements_source(self) -> Self:
        if self.requirement_set_id is None and self.spec_ref is None:
            raise ValueError("one of requirement_set_id / spec_ref is required")
        if self.reason == "DEVIATION_FOUND" and (
            self.requirement_set_id is None or not self.unmet_requirement_ids
        ):
            raise ValueError("DEVIATION_FOUND needs requirement_set_id and unmet_requirement_ids")
        return self


class FindAlternativesTask(_DiscoveryBase):
    search: SearchOptions = Field(default_factory=SearchOptions)


class CandidateByProduct(StrictModel):
    product_id: str


class CandidateByText(StrictModel):
    maker_text: str = Field(min_length=1, max_length=200)
    model_text: str = Field(min_length=1, max_length=120)
    datasheet_document_id: DocumentId


CandidateRef = CandidateByProduct | CandidateByText


class CompareCandidatesTask(_DiscoveryBase):
    candidates: list[CandidateRef] = Field(min_length=1, max_length=10)


class SourceRef(StrictModel):
    document_id: DocumentId | None = None
    locator: Locator | None = None
    finding_id: FindingId | None = None

    @model_validator(mode="after")
    def _one_form(self) -> Self:
        by_doc = self.document_id is not None and self.locator is not None
        by_finding = (
            self.finding_id is not None and self.document_id is None and self.locator is None
        )
        if by_doc == by_finding:
            raise ValueError("source_ref is {document_id, locator} or {finding_id}")
        return self


class Mention(StrictModel):
    mention_id: str = Field(min_length=1, max_length=64)
    maker_text: str | None = Field(default=None, max_length=200)
    model_text: str | None = Field(default=None, max_length=120)
    free_text: str | None = Field(default=None, max_length=300)
    source_ref: SourceRef


RATING_UNIT_ALIASES: dict[str, str] = {
    "kW": "kW",
    "MW": "MW",
    "A": "A",
    "kVA": "kV.A",
    "MVA": "MV.A",
    "ton_refrigeration": "ton_refrigeration",
    "kV.A": "kV.A",
    "MV.A": "MV.A",
}


class RatingIn(StrictModel):
    value: Decimal = Field(gt=0)
    unit_ucum: str

    @field_validator("unit_ucum")
    @classmethod
    def _alias(cls, v: str) -> str:
        if v not in RATING_UNIT_ALIASES:
            raise ValueError(f"unsupported rating unit {v!r}")
        return RATING_UNIT_ALIASES[v]


class ResolveProductTask(StrictModel):
    mentions: list[Mention] = Field(min_length=1, max_length=20)
    equipment_class: EquipmentClass
    spec_section: CsiSection | None = None
    rating: RatingIn | None = None
    datasheet_document_ids: list[DocumentId] = Field(
        default_factory=list[DocumentId], max_length=20
    )

    @field_validator("spec_section", mode="before")
    @classmethod
    def _six_digits(cls, v: object) -> object:
        if isinstance(v, str) and len(v) == 6 and v.isdigit():
            return f"{v[0:2]} {v[2:4]} {v[4:6]}"
        return v

    @model_validator(mode="after")
    def _unique_mentions(self) -> Self:
        ids = [m.mention_id for m in self.mentions]
        if len(set(ids)) != len(ids):
            raise ValueError("mention_id must be unique")
        return self


class SpecValue(OpenModel):
    op: Operator
    value: Decimal | str | list[Decimal] | list[str] | None
    unit_ucum: str | None = None
    condition: PdCondition = Field(default_factory=PdCondition)


class OfferedValue(OpenModel):
    value: Decimal | str | None
    unit_ucum: str | None = None
    condition: PdCondition = Field(default_factory=PdCondition)
    original_string: str
    evidence_id: EvidenceId
    document_id: DocumentId
    doc_revision_date: date | None = None


class ClassCode(OpenModel):
    system: ClassCodeSystem = "NONE"
    code: str | None = None
    version: str | None = None


class _Payload(OpenModel):
    def to_values(self, evidence_for: dict[str, list[EvidenceId]]) -> list[Value]:
        return [
            Value(
                field=field,
                value=value,
                status="missing" if value is None else "ok",
                evidence_ids=evidence_for.get(field, []),
            )
            for field, value in self.model_dump(mode="json").items()
        ]


class RequirementExtractedPayload(_Payload):
    requirement_id: str
    requirement_set_id: str | None = None
    compliance_requirement_id: str | None = None
    parameter: str
    operator: Operator
    value: Decimal | str | list[Decimal] | list[str] | None = None
    unit_ucum: str | None = None
    condition: PdCondition = Field(default_factory=PdCondition)
    requirement_class: RequirementClass
    model_proposed_class: RequirementClass | None = None
    modal_words: list[str] = Field(default_factory=list[str])
    source: RequirementSource = "SPEC"
    kind: RequirementKind
    must_match: bool = False
    applies_to: list[str] = Field(default_factory=list[str])


class RequirementAmbiguousPayload(_Payload):
    requirement_id: str
    reason: Literal[
        "modal_conflict",
        "table_text_conflict",
        "unit_unmapped",
        "operator_unmapped",
        "judgment_text",
    ]
    rule_ids: list[str]
    treated_as: RequirementClass = "REQUIRED"


class SpecifiedProductIdentityPayload(_Payload):
    mention_id: str | None = None
    maker_text: str
    model_text: str | None = None
    variant_text: str | None = None
    product_id: str | None = None
    identity_status: ProductIdentityStatus | None = None
    maker_domain: str | None = None
    doc_revision_date: date | None = None
    source_kind: SourceKind | None = None
    source_document_id: DocumentId | None = None
    fetch_receipt_id: str | None = None
    unpinned_reason: (
        Literal[
            "no_model_string", "family_only", "suffix_mismatch", "no_source", "ambiguous_variants"
        ]
        | None
    ) = None


class SubstitutionClausePayload(_Payload):
    outcome: ClauseOutcome
    phase: SubstitutionPhase | None = None
    document_id: DocumentId | None = None
    request_window_days: int | None = None
    decision_window_days: int | None = None
    required_fields: list[str] = Field(default_factory=list[str])
    keyword_outcome: ClauseOutcome | None = None
    rule_id: str


class CandidateProductPayload(_Payload):
    product_id: str
    product_version: str
    maker_entity_text: str
    maker_domain: str | None = None
    company_id: str | None = None
    model: str
    variant: str | None = None
    doc_revision_date: date | None = None
    gtin: str | None = None
    class_code: ClassCode = Field(default_factory=ClassCode)
    identity_status: ProductIdentityStatus
    check_status: CheckStatus = "DISCOVERED_UNCHECKED"
    compliance_result_id: str | None = None
    verify_span_evidence_id: EvidenceId
    fetch_receipt_id: str | None = None
    source_kind: SourceKind
    source_document_id: DocumentId
    gate_report_ref: str


class MatrixCellPayload(_Payload):
    requirement_id: str
    product_id: str
    status: CellStatus
    spec_value: SpecValue
    offered_value: OfferedValue | None = None
    delta_pct: Decimal | None = None
    evidence_level: EvidenceLevel | None = None
    comparison_rule_id: str
    reason_codes: list[str] = Field(default_factory=list[str])
    requirement_class: RequirementClass
    must_match: bool = False
    source: RequirementSource = "SPEC"


class CandidateCompletenessPayload(_Payload):
    product_id: str
    requirement_set_id: str
    required_total: int
    required_evidenced: int
    completeness_pct: Decimal
    unknown_count: int
    conflict_count: int
    sort_key: str
    rank_position: int
    listed_as: ListedAs


class PdEvidenceConflictPayload(_Payload):
    requirement_id: str
    product_id: str
    kind: Literal["VALUE", "CONDITION"]
    sides: list[OfferedValue] = Field(min_length=2)


class ClaimOnlyCertificationPayload(_Payload):
    requirement_id: str
    product_id: str
    claimed: str
    lookup_hint: str


class StaleMakerDocumentPayload(_Payload):
    product_id: str
    document_id: DocumentId
    doc_revision_date: date | None = None
    age_months: int | None = None
    reason: Literal["OLDER_THAN_WINDOW", "SUPERSEDED"]
    superseded_by_document_id: DocumentId | None = None
    proposed_by_model: bool = False


class DeliveryClaimFlagPayload(_Payload):
    product_id: str
    document_id: DocumentId
    maker_delivery_weeks_low: Decimal
    maker_delivery_weeks_high: Decimal
    delivery_clock_start: ClockStart = "UNKNOWN"
    delivery_clock_phrase: BidClockPhrase | None = None
    basis_weeks: Decimal | None = None
    shorter_pct: Decimal | None = None
    basis_finding_id: FindingId | None = None
    evidence_id: EvidenceId


class ConsequentialItemPayload(_Payload):
    item_id: str
    safety_category: str
    rule_id: Literal["A1-H7"] = "A1-H7"


class InjectionQuarantinedPayload(_Payload):
    document_id: DocumentId
    reason: Literal["instruction_text", "rank_request", "hidden_text_instruction"]
    sole_source_for: list[str] = Field(default_factory=list[str])


class NoCandidatesFoundPayload(_Payload):
    item_id: str
    classes_searched: list[str]
    query_hashes: list[str]
    source_ids: list[str]
    proposals_made: int
    proposals_dropped: int
    snapshot_id: str | None = None


class PossibleRebrandPayload(_Payload):
    product_id_a: str
    product_id_b: str
    maker_a: str
    maker_b: str
    shared_model_family: str
    matching_requirement_ids: list[str]


class HumanLookupRequiredPayload(_Payload):
    source_id: str
    what: str
    product_id: str | None = None
    requirement_id: str | None = None
    hit_url: str | None = None
    rule_id: Literal["A1-H6", "PD-S2", "PD-S6"]


class CandidateRejectedTrace(StrictModel):
    candidate_ref: str
    maker_text_hash: str
    model_text: str
    gates: list[GateResultModel]
    failed_gate_ids: list[str]
    fetch_receipt_id: str | None = None
    caught_fabrication: bool


class GateResultModel(StrictModel):
    id: Literal["PD-V1", "PD-V2", "PD-V3", "PD-V4", "PD-V5", "PD-V6", "PD-V7", "PD-V8"]
    passed: bool
    reason: str = Field(max_length=300)


class CandidateVerificationPayload(StrictModel):
    candidate_ref: str
    maker_text_hash: str
    model_text: str
    fetch_receipt_id: str | None
    gates: list[GateResultModel] = Field(min_length=8, max_length=8)
    identity_status: ProductIdentityStatus | None
    released: bool


DOMAIN_EVENTS: dict[str, type[StrictModel]] = {
    "candidate_verification": CandidateVerificationPayload
}


SUBJECT_FAMILY: dict[str, str] = {
    "requirement_extracted": "requirement",
    "requirement_ambiguous": "requirement",
    "specified_product_identity": "specified_product",
    "substitution_clause": "substitution_clause",
    "candidate_product": "product",
    "matrix_cell": "requirement_product",
    "evidence_conflict": "requirement_product",
    "claim_only_certification": "requirement_product",
    "candidate_completeness": "product_requirement_set",
    "stale_maker_document": "product_document",
    "delivery_claim_flag": "product_document",
    "consequential_item": "item_rule",
    "injection_quarantined": "document_rule",
    "no_candidates_found": "item_search",
    "possible_rebrand": "product_pair",
    "human_lookup_required": "lookup",
}


class PdHo1Task(StrictModel):
    requirement_set_id: str
    item_id: str
    product_id: str
    product_version: str | None = None
    candidate_document_ids: Annotated[list[DocumentId], Field(min_length=1)]
    origin: Literal["discovery_candidate", "mitigation_candidate"]
    caller_finding_ids: list[FindingId]


class PdHo2MakerRef(StrictModel):
    finding_id: FindingId


class PdHo2Rating(StrictModel):
    value: Decimal
    unit: Literal["kVA", "MVA", "kW", "MW", "ton_refrigeration", "A"]


class PdHo2Item(StrictModel):
    item_id: str
    product_id: str
    equipment_class: EquipmentClass
    rating: PdHo2Rating | None = None
    voltage_kv: Decimal | None = None
    quantity: int
    construction: Literal["standard", "custom", "unknown"] = "unknown"
    origin: Literal["domestic", "import", "unknown"] = "unknown"
    testing: Literal["none", "factory_standard", "witness_fat", "unknown"] = "unknown"
    spec_section: str | None = None
    maker_evidence_refs: list[PdHo2MakerRef] = Field(default_factory=list[PdHo2MakerRef])


class PdHo2Task(StrictModel):
    items: Annotated[list[PdHo2Item], Field(min_length=1, max_length=1)]
    accept_default_milestones: Literal[True] = True
    needed_by_date: date | None = None
    ship_to_region: Region


class PdHo3UrlRef(StrictModel):
    url: str


class PdHo3DocRef(StrictModel):
    document_id: DocumentId
    locator: Locator


class PdHo3Record(StrictModel):
    record_ref: str = Field(max_length=64)
    surface_name: str = Field(max_length=200)
    domain: str | None = None
    country: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")
    source_ref: PdHo3UrlRef | PdHo3DocRef


class PdHo3Task(StrictModel):
    records: Annotated[list[PdHo3Record], Field(min_length=1, max_length=50)]


class PdHo4Need(StrictModel):
    kind: Literal["PRODUCT_CLASS"] = "PRODUCT_CLASS"
    equipment_class: EquipmentClass
    product_id: str
    maker_entity_text: str | None = Field(default=None, max_length=200)
    maker_domain: str | None = None
    maker_company_id: str | None = None
    spec_section: CsiSection | None = None
    requirement_set_id: str | None = None
    scope_summary: str = Field(min_length=1, max_length=300)

    @model_validator(mode="after")
    def _maker_xor(self) -> Self:
        if self.maker_company_id and self.maker_entity_text:
            raise ValueError("maker_company_id XOR maker_entity_text (FindVendorsTask.Need)")
        return self


class PdHo4Region(StrictModel):
    anchor: Region


class PdHo4Task(StrictModel):
    need: PdHo4Need
    region: PdHo4Region
    roles: list[Literal["MANUFACTURER", "AUTHORIZED_DISTRIBUTOR", "MANUFACTURER_REP"]] = Field(
        default_factory=lambda: [
            "MANUFACTURER",
            "AUTHORIZED_DISTRIBUTOR",
            "MANUFACTURER_REP",
        ]
    )
    target_count: int = Field(default=10, ge=1, le=25)


class PdHo5Task(StrictModel):
    target_finding_ids: Annotated[list[FindingId], Field(min_length=1, max_length=40)]
    check_kinds: list[Literal["source_support"]] = Field(default_factory=lambda: ["source_support"])


TASK_MODELS = {
    "product_discovery.find_alternatives": FindAlternativesTask,
    "product_discovery.compare_candidates": CompareCandidatesTask,
    "product_discovery.resolve_product": ResolveProductTask,
}
PLAN_FILLED = {
    "product_discovery.find_alternatives": ("constraints",),
    "product_discovery.compare_candidates": ("constraints",),
}

__all__ = [
    "CandidateCompletenessPayload",
    "CandidateProductPayload",
    "CandidateRejectedTrace",
    "CandidateVerificationPayload",
    "ClaimOnlyCertificationPayload",
    "CompareCandidatesTask",
    "ConsequentialItemPayload",
    "DeliveryClaimFlagPayload",
    "FindAlternativesTask",
    "HumanLookupRequiredPayload",
    "InjectionQuarantinedPayload",
    "MatrixCellPayload",
    "NoCandidatesFoundPayload",
    "PdEvidenceConflictPayload",
    "PossibleRebrandPayload",
    "RequirementAmbiguousPayload",
    "RequirementExtractedPayload",
    "ResolveProductTask",
    "SpecifiedProductIdentityPayload",
    "StaleMakerDocumentPayload",
    "SubstitutionClausePayload",
    "_Payload",
]


PAYLOAD_MODELS: dict[str, type[_Payload]] = {
    "requirement_extracted": RequirementExtractedPayload,
    "requirement_ambiguous": RequirementAmbiguousPayload,
    "specified_product_identity": SpecifiedProductIdentityPayload,
    "substitution_clause": SubstitutionClausePayload,
    "candidate_product": CandidateProductPayload,
    "matrix_cell": MatrixCellPayload,
    "candidate_completeness": CandidateCompletenessPayload,
    "evidence_conflict": PdEvidenceConflictPayload,
    "claim_only_certification": ClaimOnlyCertificationPayload,
    "stale_maker_document": StaleMakerDocumentPayload,
    "delivery_claim_flag": DeliveryClaimFlagPayload,
    "consequential_item": ConsequentialItemPayload,
    "injection_quarantined": InjectionQuarantinedPayload,
    "no_candidates_found": NoCandidatesFoundPayload,
    "possible_rebrand": PossibleRebrandPayload,
    "human_lookup_required": HumanLookupRequiredPayload,
}
