"""Vendor discovery task, finding, decision, and event contracts."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import Field, field_validator, model_validator

from amber.core.contract.base import OpenModel, StrictModel
from amber.core.contract.decisions import register_decision_payload
from amber.core.contract.evidence import Locator
from amber.core.contract.registries import DecisionKind
from amber.core.contract.shared_types import EquipmentClass, Region

SPECIALIST_ID: Literal["vendor_discovery"] = "vendor_discovery"
TOOL_PREFIX = "vendor_discovery."


class Role(StrEnum):
    MANUFACTURER = "MANUFACTURER"
    AUTHORIZED_DISTRIBUTOR = "AUTHORIZED_DISTRIBUTOR"
    DISTRIBUTOR_UNVERIFIED = "DISTRIBUTOR_UNVERIFIED"
    STOCKING_DISTRIBUTOR = "STOCKING_DISTRIBUTOR"
    MANUFACTURER_REP = "MANUFACTURER_REP"
    FABRICATOR = "FABRICATOR"
    INSTALLER = "INSTALLER"
    SUBCONTRACTOR = "SUBCONTRACTOR"
    SERVICE_PROVIDER = "SERVICE_PROVIDER"
    UNKNOWN = "UNKNOWN"


RequestedRole = Literal[
    "MANUFACTURER",
    "AUTHORIZED_DISTRIBUTOR",
    "STOCKING_DISTRIBUTOR",
    "MANUFACTURER_REP",
    "FABRICATOR",
    "INSTALLER",
    "SUBCONTRACTOR",
    "SERVICE_PROVIDER",
]


class RoleBasis(StrEnum):
    MAKER_CHANNEL = "MAKER_CHANNEL"
    REGISTRY_CLASS = "REGISTRY_CLASS"
    PROJECT_LIST = "PROJECT_LIST"
    DIRECTORY_LISTED = "DIRECTORY_LISTED"
    SELF_CLAIMED = "SELF_CLAIMED"


class IdentityStatus(StrEnum):
    UNVERIFIED = "UNVERIFIED"
    REGISTRY_MATCHED = "REGISTRY_MATCHED"
    MULTI_SOURCE_CONFIRMED = "MULTI_SOURCE_CONFIRMED"
    CONFLICT = "CONFLICT"


class EntityStatus(StrEnum):
    ACTIVE_PER_REGISTRY = "ACTIVE_PER_REGISTRY"
    INACTIVE_PER_REGISTRY = "INACTIVE_PER_REGISTRY"
    STATUS_UNKNOWN = "STATUS_UNKNOWN"


class FitBasis(StrEnum):
    MAKER_CHANNEL = "MAKER_CHANNEL"
    LICENCE_CLASS_RECORD = "LICENCE_CLASS_RECORD"
    REGISTRY_SELF_DECLARED = "REGISTRY_SELF_DECLARED"
    AWARD_RECORD = "AWARD_RECORD"
    PROJECT_LIST = "PROJECT_LIST"
    COMPANY_SITE_CLAIMED = "COMPANY_SITE_CLAIMED"
    DIRECTORY_LISTED = "DIRECTORY_LISTED"


class SourceClass(StrEnum):
    PROJECT_LIST = "PROJECT_LIST"
    MAKER_CHANNEL = "MAKER_CHANNEL"
    REGISTRY_IDENTITY = "REGISTRY_IDENTITY"
    REGISTRY_FEDERAL = "REGISTRY_FEDERAL"
    REGISTRY_LICENCE = "REGISTRY_LICENCE"
    AWARD_NOTICE = "AWARD_NOTICE"
    OPEN_POI_DATASET = "OPEN_POI_DATASET"
    TRADE_DIRECTORY = "TRADE_DIRECTORY"
    COMPANY_SITE = "COMPANY_SITE"
    OPEN_WEB = "OPEN_WEB"


class DistanceBasis(StrEnum):
    SITE_ADDRESS_EVIDENCED = "SITE_ADDRESS_EVIDENCED"
    REGISTERED_ADDRESS = "REGISTERED_ADDRESS"
    POSTAL_CENTROID = "POSTAL_CENTROID"
    PLACE_CENTROID = "PLACE_CENTROID"
    SERVICE_AREA_CLAIMED = "SERVICE_AREA_CLAIMED"


class GapItem(StrEnum):
    LICENCE = "LICENCE"
    INSURANCE = "INSURANCE"
    BONDING = "BONDING"
    SAFETY_RECORD = "SAFETY_RECORD"
    FINANCIAL_STANDING = "FINANCIAL_STANDING"
    CAPACITY = "CAPACITY"
    OWNERSHIP = "OWNERSHIP"
    SANCTIONS_EXCLUSIONS = "SANCTIONS_EXCLUSIONS"
    REFERENCES = "REFERENCES"
    LIVE_REGISTRY_CHECK = "LIVE_REGISTRY_CHECK"


AnchorPrecision = Literal["POINT", "POSTAL", "PLACE", "REGION"]
SizeBand = Literal["USD_0_1M", "USD_1M_5M", "USD_5M_25M", "USD_25M_PLUS", "UNSPECIFIED"]
TradeCode = Literal[
    "ELECTRICAL",
    "HVAC_MECHANICAL",
    "PLUMBING",
    "FIRE_SPRINKLER",
    "FIRE_ALARM",
    "LOW_VOLTAGE",
    "CONTROLS_BAS",
    "GENERAL_BUILDING",
]
NeedKind = Literal["PRODUCT_CLASS", "TRADE"]
RequestedBy = Literal[
    "amber",
    "schedule_delivery_risk",
    "product_discovery",
    "vendor_prequalification",
    "lead_time_prediction",
]
ResolveScheme = Literal["SOS", "UEI", "LEI", "LICENCE", "SEC_CIK"]
RecheckKind = Literal["STATUS", "NAME", "ADDRESS", "REDIRECT", "ROLE_SOURCE", "URL_LIVENESS"]
JurisdictionCode = Annotated[str, Field(pattern=r"^[a-z]{2}(_[a-z0-9]{1,3})?$")]
CsiSection = Annotated[str, Field(pattern=r"^\d{2} \d{2} \d{2}(\.\d{2})?$")]
Hostname = Annotated[
    str, Field(max_length=253, pattern=r"^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
]
SourceUrl = Annotated[str, Field(max_length=2048, pattern=r"^(https?|syn)://\S+$")]
Sha256 = Annotated[str, Field(pattern=r"^sha256:[0-9a-zA-Z_-]+$")]
DocumentId = str


VdFindingType = Literal[
    "vendor_candidate",
    "vendor_lead_unranked",
    "possible_duplicate",
    "identity_conflict",
    "inactive_entity",
    "role_unverified",
    "registry_coverage_note",
    "evidence_gap_forwarded",
    "adverse_mention_unverified",
    "source_quarantined",
    "privacy_restricted",
    "radius_shortfall",
    "stale_source",
    "entity_redirect",
    "entity_resolved",
    "match_candidates",
    "entity_status_changed",
    "url_not_live",
    "terms_restricted_source",
]

VD_DEFAULT_SEVERITY: dict[str, Literal["info", "review", "blocking"]] = {
    "vendor_candidate": "info",
    "vendor_lead_unranked": "review",
    "possible_duplicate": "review",
    "identity_conflict": "blocking",
    "inactive_entity": "review",
    "role_unverified": "review",
    "registry_coverage_note": "info",
    "evidence_gap_forwarded": "info",
    "adverse_mention_unverified": "review",
    "source_quarantined": "review",
    "privacy_restricted": "review",
    "radius_shortfall": "review",
    "stale_source": "info",
    "entity_redirect": "info",
    "entity_resolved": "info",
    "match_candidates": "review",
    "entity_status_changed": "review",
    "url_not_live": "info",
    "terms_restricted_source": "info",
}

# SourceClass -> (evidence.tier, evidence.side)   §S.6 (shared registries §2.13)
SOURCE_CLASS_EVIDENCE: dict[SourceClass, tuple[str, str]] = {
    SourceClass.REGISTRY_IDENTITY: ("registry", "registry"),
    SourceClass.REGISTRY_FEDERAL: ("registry", "registry"),
    SourceClass.REGISTRY_LICENCE: ("registry", "registry"),
    SourceClass.AWARD_NOTICE: ("registry", "registry"),
    SourceClass.MAKER_CHANNEL: ("manufacturer_web", "web"),
    SourceClass.COMPANY_SITE: ("distributor_web", "web"),
    SourceClass.OPEN_POI_DATASET: ("claim_only", "web"),
    SourceClass.TRADE_DIRECTORY: ("claim_only", "web"),
    SourceClass.OPEN_WEB: ("claim_only", "web"),
    SourceClass.PROJECT_LIST: ("document_text", "claim"),
}
# a human lookup attachment -> ("human", "human").


class GeoPoint(StrictModel):
    lat_deg: Decimal = Field(ge=-90, le=90)
    lon_deg: Decimal = Field(ge=-180, le=180)


class Need(StrictModel):
    kind: NeedKind
    equipment_class: EquipmentClass | None = None
    trade_code: TradeCode | None = None
    spec_section: CsiSection | None = None
    requirement_set_id: str | None = Field(default=None, max_length=128)
    product_id: str | None = Field(default=None, max_length=128)
    maker_company_id: str | None = Field(default=None, max_length=64)
    maker_entity_text: str | None = Field(default=None, max_length=200)
    maker_domain: Hostname | None = None
    scope_summary: str = Field(min_length=1, max_length=300)
    size_band: SizeBand | None = None

    @model_validator(mode="after")
    def _need_is_resolvable(self) -> Need:
        has_code = bool(self.spec_section or self.requirement_set_id)
        if self.kind == "PRODUCT_CLASS" and not (self.equipment_class or has_code):
            raise ValueError(
                "PRODUCT_CLASS needs equipment_class, spec_section or requirement_set_id"
            )
        if self.kind == "TRADE" and not (self.trade_code or has_code):
            raise ValueError("TRADE needs trade_code, spec_section or requirement_set_id")
        if self.maker_company_id and self.maker_entity_text:
            raise ValueError("give maker_company_id or maker_entity_text, not both")
        if self.kind == "TRADE" and (
            self.maker_company_id or self.maker_entity_text or self.maker_domain or self.product_id
        ):
            raise ValueError("maker_* and product_id apply to PRODUCT_CLASS only")
        return self


class RegionSpec(StrictModel):
    anchor: Region
    anchor_point: GeoPoint | None = None
    radius_km: Decimal = Field(default=Decimal("100"), ge=1, le=1000)
    jurisdictions: list[JurisdictionCode] = Field(
        default_factory=list[JurisdictionCode], max_length=10
    )


class FindContext(StrictModel):
    requested_by: RequestedBy | None = None
    need_by_date: date | None = None
    upstream_result_ids: list[str] = Field(default_factory=list[str], max_length=20)


class FindVendorsTask(StrictModel):
    need: Need
    region: RegionSpec
    roles: list[RequestedRole] = Field(min_length=1, max_length=8)
    target_count: int = Field(default=10, ge=1, le=25)
    exclude_company_ids: list[str] = Field(default_factory=list[str], max_length=200)
    source_classes: list[SourceClass] | None = Field(default=None, max_length=10)
    context: FindContext = FindContext()

    @field_validator("roles")
    @classmethod
    def _distinct_roles(cls, v: list[str]) -> list[str]:
        if len(v) != len(set(v)):
            raise ValueError("roles must be distinct")
        return v


class ResolveIdentifier(StrictModel):
    scheme: ResolveScheme
    jurisdiction: JurisdictionCode | None = None
    value: str = Field(min_length=1, max_length=64)


class DocumentSourceRef(StrictModel):
    document_id: DocumentId
    locator: Locator


class UrlSourceRef(StrictModel):
    url: SourceUrl


SourceRef = DocumentSourceRef | UrlSourceRef


class EntityRecord(StrictModel):
    record_ref: str | None = Field(default=None, max_length=64)

    surface_name: str = Field(min_length=1, max_length=200)
    address_text: str | None = Field(default=None, max_length=300)
    postal_code: str | None = Field(default=None, max_length=12)
    country: Annotated[str, Field(pattern=r"^[A-Z]{2}$")] | None = None
    domain: Hostname | None = None
    phone_business: str | None = Field(default=None, max_length=32)
    identifiers: list[ResolveIdentifier] = Field(
        default_factory=list[ResolveIdentifier], max_length=10
    )
    source_ref: SourceRef


class ResolveEntityTask(StrictModel):
    records: list[EntityRecord] = Field(min_length=1, max_length=50)
    jurisdiction_hint: JurisdictionCode | None = None

    @model_validator(mode="after")
    def _unique_refs(self) -> ResolveEntityTask:
        refs = [r.record_ref for r in self.records if r.record_ref]
        if len(refs) != len(set(refs)):
            raise ValueError("records[].record_ref must be unique")
        return self


class RecheckEntitiesTask(StrictModel):
    company_ids: list[str] = Field(min_length=1, max_length=200)
    checks: list[RecheckKind] = Field(min_length=1, max_length=6)

    @model_validator(mode="after")
    def _distinct(self) -> RecheckEntitiesTask:
        if len(set(self.company_ids)) != len(self.company_ids) or len(set(self.checks)) != len(
            self.checks
        ):
            raise ValueError("company_ids and checks must each be distinct")
        return self


TASK_MODELS = {
    "vendor_discovery.find_vendors": FindVendorsTask,
    "vendor_discovery.resolve_entity": ResolveEntityTask,
    "vendor_discovery.recheck_entities": RecheckEntitiesTask,
}


class RegistryRefOut(OpenModel):
    scheme: Literal["SOS", "LICENCE", "UEI", "LEI", "SEC_CIK", "CAGE"]
    jurisdiction: JurisdictionCode | None = None
    number: str
    source_id: str | None = None
    evidence_id: str | None = None


class LicenceRef(OpenModel):
    state: str
    board: str
    number: str
    class_codes: list[str]
    status_as_listed: str | None = None
    evidence_id: str


class FitItem(OpenModel):
    code: str
    basis: FitBasis


class NearestSite(OpenModel):
    postal_code: str | None = None
    place: str | None = None
    lat_deg: Decimal
    lon_deg: Decimal
    precision_km: Decimal
    east_km: Decimal
    north_km: Decimal


class Completeness(OpenModel):
    evidenced: int
    required: Literal[4] = 4
    features: list[Literal["identity", "role", "fit", "location"]]


class _VD(OpenModel):
    need_key: str | None = None


class VendorCandidatePayload(_VD):
    company_id: str
    legal_name: str
    legal_form: str | None = None
    aliases: list[str] = Field(default_factory=list[str])
    registry_refs: list[RegistryRefOut] = Field(default_factory=list[RegistryRefOut])
    uei: str | None = None
    lei: str | None = None
    sec_cik: str | None = None
    licence_refs: list[LicenceRef] = Field(default_factory=list[LicenceRef])
    identity_status: Literal["REGISTRY_MATCHED", "MULTI_SOURCE_CONFIRMED"]
    entity_status: EntityStatus
    role: Role
    role_basis: RoleBasis
    products_or_trades: list[FitItem] = Field(default_factory=list[FitItem])
    nearest_site: NearestSite | None = None
    distance_km: Decimal | None = None
    distance_basis: DistanceBasis | None = None
    anchor_precision: AnchorPrecision
    border: bool = False
    evidence_completeness: Completeness
    source_age_days: int
    rank: int
    sort_key: list[str]
    tie_group: str | None = None
    has_delivery_evidence: bool | None = None
    name_match_score: Decimal | None = None
    fetch_receipt_ids: list[str] = Field(default_factory=list[str])
    gap_finding_id: str | None = None
    lead_ids: list[str] = Field(default_factory=list[str])
    snapshot_only: bool = False


class VendorLeadUnrankedPayload(_VD):
    lead_id: str
    surface_name: str
    legal_name: str | None = None
    claimed_role: Role | None = None
    role_basis: RoleBasis
    identity_status: Literal["UNVERIFIED"] = "UNVERIFIED"
    reason: Literal[
        "no_registry_match", "directory_only", "fewer_than_m_features", "marketplace_listing"
    ]
    rule_ids: list[str] = Field(default_factory=list[str])
    source_ids: list[str] = Field(default_factory=list[str])
    fetch_receipt_ids: list[str] = Field(default_factory=list[str])


class PairMember(OpenModel):
    entity_id: str
    entity_kind: Literal["company", "lead"]
    display_name: str


class PossibleDuplicatePayload(OpenModel):
    a: PairMember
    b: PairMember
    name_match_score: Decimal
    splink_probability: Decimal | None = None
    shared_fields: list[Literal["postal_code", "street", "domain", "phone"]] = Field(
        default_factory=list[Literal["postal_code", "street", "domain", "phone"]]
    )
    contradicting_fields: list[str] = Field(default_factory=list[str])
    band: Literal["near_band", "uncorroborated", "splink_band"]


class ConflictRecord(OpenModel):
    source_id: str
    record_ref: str
    legal_name: str
    identifiers: list[dict[str, Any]]
    evidence_id: str


class IdentityConflictPayload(_VD):
    lead_id: str
    surface_name: str
    records: list[ConflictRecord] = Field(min_length=2)
    conflict_kind: Literal["multiple_registry_records", "legal_name_mismatch", "number_mismatch"]


class InactiveEntityPayload(_VD):
    company_id: str
    registry_source_id: str
    record_ref: str
    status_text: str = Field(max_length=60)
    observed_on: date
    excluded: Literal[True] = True


class RoleUnverifiedPayload(_VD):
    company_id: str
    claimed_role: Role
    claim_source_id: str
    maker_company_id: str | None = None
    maker_list_checked: bool


class RegistryCoverageNotePayload(OpenModel):
    subject_ref: str
    registry_source_id: str
    snapshot_id: str | None = None
    query_basis: Literal["identifier", "name"]
    coverage_note: str = Field(max_length=200)


class EvidenceGapForwardedPayload(OpenModel):
    company_id: str
    gap_items: list[GapItem] = Field(min_length=1)
    status: Literal["NOT_ASSESSED"] = "NOT_ASSESSED"


class AdverseMentionUnverifiedPayload(OpenModel):
    entity_id: str
    url: SourceUrl
    fetch_receipt_id: str
    source_class: SourceClass
    mention_kind: Literal["news", "notice", "docket", "other"]
    wording: Literal["possible"] = "possible"


class SourceQuarantinedPayload(OpenModel):
    source_id: str
    url: SourceUrl
    document_id: DocumentId | None = None
    kind: Literal[
        "instruction_like", "ranking_request", "hidden", "off_page", "white_on_white", "tiny_text"
    ]
    quarantined: Literal[True] = True


class PrivacyRestrictedPayload(OpenModel):
    entity_id: str
    signal: Literal[
        "registry_entity_type", "residential_phrase", "sole_trader_phrase", "poi_personal_fields"
    ]
    withheld_fields: list[Literal["street", "phone", "email", "personal_name"]]


class RadiusShortfallPayload(OpenModel):
    need_key: str
    inside_count: int
    target_count: int
    k: int
    radius_km: Decimal
    suggested_radius_km: Decimal
    outside_radius_count: int
    anchor_precision: AnchorPrecision
    jurisdiction_mode: bool


class StaleSourcePayload(OpenModel):
    source_id: str
    url: SourceUrl | None = None
    document_id: DocumentId | None = None
    age_days: int
    window_days: int
    action: Literal["refetched_unchanged", "refetched_changed", "label_only"]
    content_hash: Sha256


class EntityRedirectPayload(OpenModel):
    old_company_id: str
    new_company_ids: list[str] = Field(min_length=1)
    kind: Literal["merge", "split"]
    decision_id: str
    at: datetime


class EntityResolvedPayload(OpenModel):
    record_ref: str
    surface_name: str
    company_id: str
    legal_name: str
    identity_status: Literal["REGISTRY_MATCHED", "MULTI_SOURCE_CONFIRMED"]
    entity_status: EntityStatus
    registry_refs: list[RegistryRefOut] = Field(default_factory=list[RegistryRefOut])
    matched_via: Literal["identifier", "name_corroborated"]
    stated_name_score: Decimal
    stated_differences: list[Literal["name", "address", "postal_code", "identifier"]] = Field(
        default_factory=list[Literal["name", "address", "postal_code", "identifier"]]
    )


class MatchCandidate(OpenModel):
    source_id: str
    record_ref: str
    legal_name: str
    name_match_score: Decimal
    shared_fields: list[str] = Field(default_factory=list[str])
    evidence_id: str


class MatchCandidatesPayload(OpenModel):
    record_ref: str
    surface_name: str
    candidates: list[MatchCandidate] = Field(min_length=1, max_length=10)
    reason: Literal["uncorroborated", "below_t_match", "several_close"]


class EntityStatusChangedPayload(OpenModel):
    company_id: str
    changed: list[Literal["status", "name", "address", "redirect"]] = Field(min_length=1)
    before: dict[str, str]
    after: dict[str, str]
    registry_source_id: str
    record_ref: str


class UrlNotLivePayload(OpenModel):
    url: SourceUrl
    evidence_id: str
    fetch_receipt_id: str
    http_status: int | None = None
    error: str = Field(max_length=80)
    checked_at: datetime
    stored_content_hash: Sha256


class TermsRestrictedSourcePayload(OpenModel):
    source_id: str
    channel: SourceClass
    terms_url: SourceUrl | None = None
    automation_allowed: Literal[False] = False


PAYLOAD_MODELS: dict[str, type[OpenModel]] = {
    "vendor_candidate": VendorCandidatePayload,
    "vendor_lead_unranked": VendorLeadUnrankedPayload,
    "possible_duplicate": PossibleDuplicatePayload,
    "identity_conflict": IdentityConflictPayload,
    "inactive_entity": InactiveEntityPayload,
    "role_unverified": RoleUnverifiedPayload,
    "registry_coverage_note": RegistryCoverageNotePayload,
    "evidence_gap_forwarded": EvidenceGapForwardedPayload,
    "adverse_mention_unverified": AdverseMentionUnverifiedPayload,
    "source_quarantined": SourceQuarantinedPayload,
    "privacy_restricted": PrivacyRestrictedPayload,
    "radius_shortfall": RadiusShortfallPayload,
    "stale_source": StaleSourcePayload,
    "entity_redirect": EntityRedirectPayload,
    "entity_resolved": EntityResolvedPayload,
    "match_candidates": MatchCandidatesPayload,
    "entity_status_changed": EntityStatusChangedPayload,
    "url_not_live": UrlNotLivePayload,
    "terms_restricted_source": TermsRestrictedSourcePayload,
}


SUBJECT_FAMILY: dict[str, str] = {
    "vendor_candidate": "need_company",
    "inactive_entity": "need_company",
    "role_unverified": "need_company",
    "vendor_lead_unranked": "need_listing",
    "identity_conflict": "need_listing",
    "possible_duplicate": "entity_pair",
    "registry_coverage_note": "listing_registry",
    "evidence_gap_forwarded": "company_gap",
    "adverse_mention_unverified": "entity_mention",
    "source_quarantined": "source_page",
    "stale_source": "source_page",
    "url_not_live": "source_page",
    "privacy_restricted": "entity_privacy",
    "radius_shortfall": "need",
    "entity_redirect": "company_redirect",
    "entity_resolved": "stated_record",
    "match_candidates": "stated_record",
    "entity_status_changed": "company_status",
    "terms_restricted_source": "source",
}


class PrequalRegistryRef(StrictModel):
    scheme: Literal["SOS", "LICENCE", "UEI", "LEI", "CAGE"]
    jurisdiction: Annotated[str, Field(pattern=r"^[a-z]{2}(_[a-z0-9]{1,3})?$")] | None = None
    number: Annotated[str, Field(min_length=1, max_length=64)]


class PrequalVendorIdentifiers(StrictModel):
    registry_refs: list[PrequalRegistryRef] = Field(
        default_factory=list[PrequalRegistryRef], max_length=20
    )
    uei: Annotated[str, Field(pattern=r"^[A-Z0-9]{12}$")] | None = None
    lei: Annotated[str, Field(pattern=r"^[A-Z0-9]{20}$")] | None = None
    ein_last4: Annotated[str, Field(pattern=r"^\d{4}$")] | None = None


class PrequalVendorRef(StrictModel):
    company_id: str
    legal_name: str | None = None
    legal_form: str | None = None
    identifiers: PrequalVendorIdentifiers = PrequalVendorIdentifiers()
    identity_status: IdentityStatus | None = None
    entity_status: str | None = None
    source_finding_ids: list[str] = Field(default_factory=list[str], max_length=20)


class IdentityConfirmationDecision(StrictModel):
    action: Literal["same", "different", "pick_record", "supply_number", "split"]
    subject_ids: list[str] = Field(min_length=1, max_length=4)
    chosen_record_ref: str | None = None
    registry_ref: PrequalRegistryRef | None = None
    survivor_company_id: str | None = None
    successor_groups: list[list[str]] = Field(default_factory=list[list[str]])


class ChannelStatsPayload(StrictModel):
    channel: SourceClass
    source_id: str | None
    queried: int = Field(ge=0)
    fetched: int = Field(ge=0)
    proposed: int = Field(ge=0)
    kept: int = Field(ge=0)
    ranked: int = Field(ge=0)
    terms_restricted: bool
    unavailable: bool
    unit_id: str | None = None


class CandidateVerdictPayload(StrictModel):
    candidate_id: str
    kept: bool
    reason_code: Annotated[str, Field(max_length=40)]
    cluster_id: str | None = None


DOMAIN_EVENTS: dict[str, type[StrictModel]] = {
    "channel_stats": ChannelStatsPayload,
    "candidate_verdict": CandidateVerdictPayload,
}

register_decision_payload(DecisionKind.IDENTITY_CONFIRMATION, IdentityConfirmationDecision)

__all__ = [
    "AdverseMentionUnverifiedPayload",
    "CandidateVerdictPayload",
    "ChannelStatsPayload",
    "EntityRedirectPayload",
    "EntityResolvedPayload",
    "EntityStatusChangedPayload",
    "EvidenceGapForwardedPayload",
    "FindVendorsTask",
    "IdentityConfirmationDecision",
    "IdentityConflictPayload",
    "InactiveEntityPayload",
    "MatchCandidatesPayload",
    "PossibleDuplicatePayload",
    "PrequalVendorRef",
    "PrivacyRestrictedPayload",
    "RadiusShortfallPayload",
    "RecheckEntitiesTask",
    "RegistryCoverageNotePayload",
    "ResolveEntityTask",
    "RoleUnverifiedPayload",
    "SourceQuarantinedPayload",
    "StaleSourcePayload",
    "TermsRestrictedSourcePayload",
    "UrlNotLivePayload",
    "VendorCandidatePayload",
    "VendorLeadUnrankedPayload",
]
