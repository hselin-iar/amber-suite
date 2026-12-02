from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal, cast

from pydantic import Field, model_validator

from amber.core.contract.base import (
    DocumentId,
    EvidenceId,
    FindingId,
    OpenModel,
    StrictModel,
)
from amber.core.contract.evidence import Locator
from amber.core.contract.finding import Value
from amber.core.contract.shared_types import EquipmentClass

__all__ = [
    "PAYLOAD_BY_TYPE",
    "SUBJECT_FAMILY",
    "VERDICT_TO_TYPE",
    "BuildRequirementSetTask",
    "CheckCandidateTask",
    "CheckSubmittalTask",
    "ComplianceFindingType",
    "Condition",
    "DispositionSuggestion",
    "DispositionSuggestionPayload",
    "DocRef",
    "DocumentIdentityMismatchPayload",
    "DocumentSupersededPayload",
    "DraftQuestionPayload",
    "ExtractionRoute",
    "HiddenTextPayload",
    "InjectionTextPayload",
    "MappingBasis",
    "Measurement",
    "NonEmptyIds",
    "Obligation",
    "OfferedItem",
    "Operator",
    "Origin",
    "PackageCheckPayload",
    "PerformanceClass",
    "Qualifier",
    "RangeValue",
    "RatingClass",
    "RequiredValue",
    "RequirementConflictPayload",
    "RequirementRecordPayload",
    "RequirementStatus",
    "RoutedToDesignProfessionalPayload",
    "ScRequirementAmbiguousPayload",
    "Scalar",
    "SourceKind",
    "SubmittalSummaryPayload",
    "SupplierDocType",
    "UpsMode",
    "Verdict",
    "VerdictPayload",
    "Weighting",
    "subject_family_for",
]


NonEmptyIds = Annotated[list[DocumentId], Field(min_length=1)]


class DocRef(StrictModel):
    document_id: DocumentId
    locator: Locator


Verdict = Literal[
    "compliant",
    "deviation_declared",
    "deviation_undisclosed",
    "missing_evidence",
    "conflicting_evidence",
    "cannot_assess",
]
Operator = Literal[
    "ge",
    "gt",
    "le",
    "lt",
    "eq",
    "range",
    "nominal_tol",
    "in_set",
    "has_feature",
    "listed_to",
    "dimension_max",
    "text_judgment",
]
SourceKind = Literal[
    "spec_part1",
    "spec_part2",
    "spec_part3",
    "drawing_schedule",
    "single_line",
    "addendum",
    "referenced_standard",
]
Obligation = Literal["required", "preferred", "informational"]
RequirementStatus = Literal[
    "active", "superseded_by_addendum", "deleted_by_addendum", "ambiguous", "conflict"
]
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
PerformanceClass = Literal["G1", "G2", "G3", "G4"]
UpsMode = Literal["double_conversion", "eco", "bypass"]
SupplierDocType = Literal[
    "SD-02",
    "SD-03",
    "SD-05",
    "SD-06",
    "SD-07",
    "SD-09",
    "nrtl_listing",
    "transmittal",
    "warranty",
    "marketing",
    "other",
]
Qualifier = Literal["firm", "typical", "approx", "max", "min", "nominal", "unstated"]
MappingBasis = Literal["explicit_article_ref", "parameter_named", "general_statement"]
Origin = Literal["bid_alternate", "discovery_candidate", "mitigation_candidate", "direct"]
DispositionSuggestion = Literal[
    "no_exceptions_noted",
    "exceptions_noted",
    "revise_and_resubmit_suggested",
    "not_reviewable",
]
ExtractionRoute = Literal["text", "ocr", "vlm"]
ComplianceFindingType = Literal[
    "requirement_record",
    "requirement_ambiguous",
    "requirement_conflict",
    "verdict_compliant",
    "verdict_deviation_declared",
    "verdict_deviation_undisclosed",
    "verdict_missing_evidence",
    "verdict_conflicting_evidence",
    "verdict_cannot_assess",
    "package_item_missing",
    "package_contractor_review_missing",
    "package_deviation_statement_missing",
    "document_superseded",
    "document_identity_mismatch",
    "routed_to_design_professional",
    "submittal_summary",
    "suspicious_hidden_text",
    "injection_text_quoted",
    "rfi_draft",
    "supplier_question_draft",
    "disposition_suggestion",
]

VERDICT_TO_TYPE: dict[str, str] = {verdict: f"verdict_{verdict}" for verdict in Verdict.__args__}


class Condition(StrictModel):
    rating_class: RatingClass | None = None
    load_pct: Decimal | None = None
    power_factor: Decimal | None = None
    ambient_c: Decimal | None = None
    altitude_m: Decimal | None = None
    distance_m: Decimal | None = None
    measurement: Measurement | None = None
    weighting: Weighting | None = None
    octave_band_hz: Decimal | None = None
    voltage_v: Decimal | None = None
    frequency_hz: Decimal | None = None
    test_standard: str | None = None
    performance_class: PerformanceClass | None = None
    mode: UpsMode | None = None
    temperature_c: Decimal | None = None
    end_voltage: str | None = None
    duration: str | None = None

    def keys_set(self) -> frozenset[str]:
        return frozenset(name for name, value in self.model_dump().items() if value is not None)


Scalar = Decimal | str
RangeValue = Annotated[list[Decimal], Field(min_length=2, max_length=2)]
RequiredValue = Scalar | RangeValue | list[str] | None


class BuildRequirementSetTask(StrictModel):
    spec_document_ids: NonEmptyIds
    spec_sections: list[str] = Field(default_factory=list)
    drawing_document_ids: list[DocumentId] = Field(default_factory=list)
    addendum_document_ids: list[DocumentId] = Field(default_factory=list)
    item_id: str | None = None
    equipment_class: EquipmentClass
    include_part3: bool = False


class _InlineBuildFields(StrictModel):
    requirement_set_id: str | None = None
    spec_document_ids: list[DocumentId] = Field(default_factory=list)
    spec_sections: list[str] = Field(default_factory=list)
    drawing_document_ids: list[DocumentId] = Field(default_factory=list)
    addendum_document_ids: list[DocumentId] = Field(default_factory=list)
    equipment_class: EquipmentClass | None = None

    @model_validator(mode="after")
    def _one_of_set_or_spec(self) -> _InlineBuildFields:
        if not self.requirement_set_id and not self.spec_document_ids:
            raise ValueError("one of requirement_set_id / spec_document_ids is required")
        if self.requirement_set_id and self.spec_document_ids:
            raise ValueError("give requirement_set_id or spec_document_ids, not both")
        if self.spec_document_ids and self.equipment_class is None:
            raise ValueError("equipment_class is required for an inline build")
        return self

    def as_build_task(
        self, item_id: str | None, include_part3: bool = False
    ) -> BuildRequirementSetTask:
        if self.equipment_class is None:
            raise ValueError("equipment_class is required for an inline build")
        return BuildRequirementSetTask(
            spec_document_ids=self.spec_document_ids,
            spec_sections=self.spec_sections,
            drawing_document_ids=self.drawing_document_ids,
            addendum_document_ids=self.addendum_document_ids,
            item_id=item_id,
            equipment_class=self.equipment_class,
            include_part3=include_part3,
        )


class OfferedItem(StrictModel):
    item_id: str
    tag: str | None = None
    quantity: Annotated[int, Field(ge=1)] | None = None


class CheckSubmittalTask(_InlineBuildFields):
    submittal_id: str
    submittal_revision: str
    submittal_document_ids: NonEmptyIds
    transmittal_document_id: DocumentId | None = None
    offered_items: Annotated[list[OfferedItem], Field(min_length=1)]
    review_due_date: date | None = None
    long_lead: bool = False
    suggest_disposition: bool = False
    request_alternatives: bool = True


class CheckCandidateTask(_InlineBuildFields):
    item_id: str | None = None
    candidate_document_ids: NonEmptyIds
    product_id: str | None = None
    product_version: str | None = None
    product_ref: DocRef | None = None
    bidder_scope_id: str | None = None
    declared_deviation_refs: list[DocRef] = Field(default_factory=lambda: list[DocRef]())
    origin: Origin
    caller_finding_ids: list[FindingId] = Field(default_factory=list)


class _Payload(OpenModel):
    def to_values(self, evidence_for: dict[str, list[EvidenceId]]) -> list[Value]:
        result: list[Value] = []

        def append_values(prefix: str, value: object) -> None:
            if value is None:
                return
            if isinstance(value, dict):
                typed_dict = cast(dict[str, object], value)
                for child_name, child_value in typed_dict.items():
                    append_values(f"{prefix}.{child_name}", child_value)
                return
            if isinstance(value, (list, tuple)):
                return
            if isinstance(value, Decimal):
                value = int(value) if value == value.to_integral_value() else float(value)
            result.append(
                Value(
                    field=prefix,
                    value=value,
                    evidence_ids=evidence_for.get(prefix, []),
                    status="ok",
                )
            )

        for field_name, field_value in self.model_dump(mode="python").items():
            append_values(field_name, field_value)
        return result


class RequirementRecordPayload(_Payload):
    requirement_id: str
    requirement_set_id: str
    source_kind: SourceKind
    section: str
    article: str
    parameter: str
    operator: Operator
    value: RequiredValue
    unit: str | None
    condition: Condition = Condition()
    obligation: Obligation
    applies_to: list[str] = Field(default_factory=list)
    safety_class: bool
    must_check: bool
    edition: str | None = None
    status: RequirementStatus
    split_from: EvidenceId | None = None
    addendum_ref: str | None = None
    precedence_rule: str | None = None


class VerdictPayload(_Payload):
    offered_key: str
    pair_key: str
    requirement_id: str
    requirement_set_id: str
    offered_item_id: str | None
    product_id: str | None = None
    origin: Origin | None = None
    submittal_id: str | None = None
    parameter: str
    operator: Operator
    required_value: RequiredValue
    required_unit: str | None
    required_condition: Condition
    offered_value: RequiredValue = None
    offered_unit: str | None = None
    offered_condition: Condition | None = None
    offered_qualifier: Qualifier | None = None
    normalized_required: Decimal | None = None
    normalized_offered: Decimal | None = None
    margin: Decimal | None = None
    verdict: Verdict
    evidence_rank: Annotated[int, Field(ge=1, le=7)] | None = None
    declared_ref: EvidenceId | None = None
    safety_class: bool
    must_check: bool
    precedence_rule: str | None = None
    computation_id: str
    value_unverified: bool = False
    reason: str


class ScRequirementAmbiguousPayload(_Payload):
    requirement_id: str | None
    parameter: str | None
    cause: Literal[
        "blank",
        "bracket_option",
        "wording_table_conflict",
        "must_check_absent",
        "unmapped_parameter",
        "rating_class_family",
    ]
    rule_id: Literal["SC-15", "SC-19", "SC-3"]
    rfi_finding_id: FindingId | None = None


class RequirementConflictPayload(_Payload):
    requirement_ids: Annotated[list[str], Field(min_length=2)]
    parameter: str
    source_kinds: list[SourceKind]
    values: list[RequiredValue]
    safety_class: bool
    precedence_rule: str | None
    rfi_finding_id: FindingId | None = None


class PackageCheckPayload(_Payload):
    submittal_id: str
    submittal_revision: str
    check: Literal["sd_item", "contractor_review", "deviation_statement"]
    sd_code: str | None = None
    requirement_id: str | None = None


class DocumentSupersededPayload(_Payload):
    document_id: DocumentId
    cause: Literal["predates_addendum", "newer_revision_registered", "certificate_expired"]
    superseding_ref: str | None
    affected_requirement_ids: list[str] = Field(default_factory=list)
    printed_expiry: date | None = None


class DocumentIdentityMismatchPayload(_Payload):
    document_ids: Annotated[list[DocumentId], Field(min_length=2)]
    identities: list[dict[str, Any]]
    field_differing: Literal["maker", "model", "options", "serial"]
    similarity: Decimal


class RoutedToDesignProfessionalPayload(_Payload):
    requirement_id: str
    verdict_finding_id: FindingId
    category: str
    reviewer_role: Literal["design_professional"] = "design_professional"


class SubmittalSummaryPayload(_Payload):
    submittal_id: str | None
    submittal_revision: str | None
    item_id: str | None
    open_blocking: int
    open_review: int
    by_verdict: dict[Verdict, int]
    review_due_date: date | None
    long_lead: bool
    result_id: str
    requirements_checked: int
    requirements_unchecked: int


class HiddenTextPayload(_Payload):
    document_id: DocumentId
    page: int
    kind: Literal["near_white", "tiny_font", "off_page", "zero_opacity"]
    ordinal: int = 1
    text_sha256: str


class InjectionTextPayload(_Payload):
    document_id: DocumentId
    page: int
    targets_run: bool
    pattern_id: str
    ordinal: int = 1


class DraftQuestionPayload(_Payload):
    audience: Literal["design_team", "supplier_via_human"]
    question: str
    answer_schema: dict[str, Any]
    about_finding_ids: list[FindingId]
    template_id: str


class DispositionSuggestionPayload(_Payload):
    suggestion: DispositionSuggestion
    label: Literal["suggestion, not a disposition"] = "suggestion, not a disposition"
    basis_counts: dict[Verdict, int]


SUBJECT_FAMILY: dict[str, str] = {
    "requirement_record": "requirement",
    "requirement_ambiguous": "requirement",
    "requirement_conflict": "requirement_group",
    **{finding_type: "requirement_offered_pair" for finding_type in VERDICT_TO_TYPE.values()},
    "routed_to_design_professional": "requirement_offered_pair",
    "package_item_missing": "submittal_package_check",
    "package_contractor_review_missing": "submittal_package_check",
    "package_deviation_statement_missing": "submittal_package_check",
    "document_superseded": "document_currency",
    "document_identity_mismatch": "document_set_identity",
    "submittal_summary": "submittal",
    "disposition_suggestion": "submittal_disposition",
    "suspicious_hidden_text": "document_hidden_text",
    "injection_text_quoted": "document_injection_text",
    "rfi_draft": "question_draft",
    "supplier_question_draft": "question_draft",
}


def subject_family_for(type_: str, payload: Mapping[str, Any]) -> str:
    if type_ == "requirement_ambiguous" and payload.get("requirement_id") is None:
        return "requirement_parameter"
    return SUBJECT_FAMILY[type_]


PAYLOAD_BY_TYPE: dict[str, type[_Payload]] = {
    "requirement_record": RequirementRecordPayload,
    **{finding_type: VerdictPayload for finding_type in VERDICT_TO_TYPE.values()},
    "requirement_ambiguous": ScRequirementAmbiguousPayload,
    "requirement_conflict": RequirementConflictPayload,
    "package_item_missing": PackageCheckPayload,
    "package_contractor_review_missing": PackageCheckPayload,
    "package_deviation_statement_missing": PackageCheckPayload,
    "document_superseded": DocumentSupersededPayload,
    "document_identity_mismatch": DocumentIdentityMismatchPayload,
    "routed_to_design_professional": RoutedToDesignProfessionalPayload,
    "submittal_summary": SubmittalSummaryPayload,
    "suspicious_hidden_text": HiddenTextPayload,
    "injection_text_quoted": InjectionTextPayload,
    "rfi_draft": DraftQuestionPayload,
    "supplier_question_draft": DraftQuestionPayload,
    "disposition_suggestion": DispositionSuggestionPayload,
}
