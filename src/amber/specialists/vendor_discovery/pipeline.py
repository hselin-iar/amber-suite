"""Code-first vendor identity resolution for the fixed pipeline runner."""

import re
from base64 import b32encode
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from pathlib import Path
from typing import Any, Literal, cast

from pydantic import TypeAdapter, ValidationError

from amber.core.agent import CLAIMS, AgentClaim, PipelineSpec, Step, UnitState
from amber.core.contract import (
    CheckRun,
    Confidence,
    DataClass,
    Evidence,
    EvidenceSide,
    EvidenceTier,
    Finding,
    ids,
)
from amber.core.contract.tasks.vendor_discovery import (
    ConflictRecord,
    DistanceBasis,
    DocumentSourceRef,
    EntityRecord,
    EntityResolvedPayload,
    EntityStatus,
    EntityStatusChangedPayload,
    FindVendorsTask,
    FitBasis,
    FitItem,
    GeoPoint,
    IdentityConflictPayload,
    IdentityStatus,
    InactiveEntityPayload,
    MatchCandidate,
    MatchCandidatesPayload,
    NearestSite,
    RecheckEntitiesTask,
    RegistryRefOut,
    ResolveEntityTask,
    ResolveIdentifier,
    Role,
    RoleBasis,
    SourceClass,
    VendorCandidatePayload,
    VendorLeadUnrankedPayload,
)
from amber.core.domain import name_match, split_name
from amber.core.evidence import CiteError
from amber.core.specialist import RunContext
from amber.core.store import CompanyRepo, SchemaInvalid
from amber.core.tools import Tool
from amber.specialists.vendor_discovery.config import DiscoveryConfig
from amber.specialists.vendor_discovery.domain.geo import (
    border_flag,
    haversine_km,
    local_offsets_km,
)
from amber.specialists.vendor_discovery.domain.lint import lint_neutral
from amber.specialists.vendor_discovery.domain.pairs import PairScore, ResolutionParams, decide_pair
from amber.specialists.vendor_discovery.domain.ranking import (
    SortKey,
    evidence_completeness,
    is_eligible,
    sort_key,
    tie_groups,
)
from amber.specialists.vendor_discovery.findings import FindingFactory
from amber.specialists.vendor_discovery.ids import lead_id, need_key, record_ref
from amber.specialists.vendor_discovery.mint import CompanyMinter, MintBlocked
from amber.specialists.vendor_discovery.open_items import possible_match_open_item
from amber.specialists.vendor_discovery.prepass.listing_extract import extract_listings
from amber.specialists.vendor_discovery.prepass.source_scan import scan_source
from amber.specialists.vendor_discovery.redirects import resolve_excluded_companies
from amber.specialists.vendor_discovery.tools import (
    VerifiedIdentity,
    VerifiedTrade,
    confirmed_redirect,
    extract_labelled_project_listings,
    lookup_identifier,
    lookup_registry_name,
    offline_channel_listings,
    offline_dataset_leads,
    ranked_trade_rows,
)


@dataclass(frozen=True)
class ResolveState:
    task: ResolveEntityTask | RecheckEntitiesTask
    config: DiscoveryConfig


@dataclass(frozen=True)
class FindState:
    task: FindVendorsTask
    config: DiscoveryConfig


CONFIG_ROOT = Path(__file__).resolve().parents[4] / "config"
_CONFIDENCE = Confidence(
    band="medium", kind="match", calibration="uncalibrated", method="verified_registry_identifier"
)


def _review(state: UnitState, ctx: RunContext, ref: str, finding_id: str | None = None) -> None:
    state.open_items.append(
        possible_match_open_item(
            "OI-" + ids.digest26([ctx.run_id, ref, "POSSIBLE_MATCH"]),
            ctx.tool,
            [finding_id] if finding_id else [],
        )
    )


def _reference(ctx: RunContext, record: EntityRecord) -> str:
    source = record.source_ref
    if isinstance(source, DocumentSourceRef):
        Tool.check_document(ctx, source.document_id)
        source_key = ids.digest26([source.document_id, source.locator.model_dump(mode="json")])
    else:
        source_key = source.url
    normalized = name_match(record.surface_name, record.surface_name).normalised_a
    return record_ref(normalized, source_key, record.record_ref)


async def _lookup_all(
    ctx: RunContext, config: DiscoveryConfig, identifiers: list[ResolveIdentifier]
) -> Mapping[tuple[str, str, str], VerifiedIdentity]:
    matches: dict[tuple[str, str, str], VerifiedIdentity] = {}
    for identifier in identifiers:
        for verified in await lookup_identifier(ctx, config, identifier):
            key = (verified.source_id, verified.row.record_ref, verified.row.content_hash)
            matches[key] = verified
    return matches


def _company_only(name: str) -> str:
    """The company name without the address and phone number written after it."""
    head = re.split(r",\s*(?=P\.?\s?O\.?\s?Box|\d|Ph\b|Phone\b|Tel\b|www\.)", name)[0]
    return re.sub(r"\s+(?:Headquarters|HQ|P\d+|Plant \d+)$", "", head)


def _with_name_evidence(
    finding: Finding, evidence: Evidence | None = None, *, field: str = "legal_name"
) -> Finding:
    return finding.model_copy(
        update={
            "values": [
                value.model_copy(
                    update={
                        "evidence_ids": [evidence.evidence_id]
                        if evidence is not None and value.field == field
                        else []
                    }
                )
                for value in finding.values
            ]
        }
    )


def _release_identity_conflict(
    ctx: RunContext,
    state: UnitState,
    factory: FindingFactory,
    ref: str,
    surface_name: str,
    matches: Mapping[tuple[str, str, str], VerifiedIdentity],
) -> None:
    evidence: dict[str, Evidence] = {}
    records: list[ConflictRecord] = []
    for _, verified in sorted(matches.items()):
        row = verified.row
        evidence.update((item.evidence_id, item) for item in verified.evidence.values())
        records.append(
            ConflictRecord(
                source_id=verified.source_id,
                record_ref=row.record_ref,
                legal_name=row.legal_name,
                identifiers=[
                    {"scheme": row.scheme, "jurisdiction": row.jurisdiction, "number": row.number}
                ],
                evidence_id=verified.evidence["legal_name"].evidence_id,
            )
        )
    normalized = name_match(surface_name, surface_name).normalised_a
    payload = IdentityConflictPayload(
        lead_id=lead_id(normalized, SourceClass.REGISTRY_IDENTITY, ref),
        surface_name=surface_name,
        records=records,
        conflict_kind="multiple_registry_records",
    )
    finding = factory.build(
        "identity_conflict",
        payload.model_dump(mode="json"),
        statement="The supplied identifiers returned multiple verified registry records.",
        confidence=_CONFIDENCE,
        evidence_ids=list(evidence),
    )
    state.findings.append(_with_name_evidence(finding))
    state.evidence.update(evidence)
    _review(state, ctx, ref, finding.finding_id)


def _emit_match_candidates(
    ctx: RunContext,
    state: UnitState,
    factory: FindingFactory,
    ref: str,
    surface_name: str,
    candidates: list[MatchCandidate],
    evidence: dict[str, Evidence],
    reason: Literal["several_close", "below_t_match", "uncorroborated"],
) -> None:
    payload = MatchCandidatesPayload(
        record_ref=ref,
        surface_name=surface_name,
        candidates=candidates,
        reason=reason,
    )
    finding = factory.build(
        "match_candidates",
        payload.model_dump(mode="json"),
        statement="A registry name match needs identity confirmation.",
        confidence=Confidence(
            band="low", kind="match", calibration="uncalibrated", method="registry_name_match"
        ),
        evidence_ids=list(evidence),
    )
    state.findings.append(_with_name_evidence(finding))
    state.evidence.update(evidence)
    _review(state, ctx, ref, finding.finding_id)


def _resolve_domain(
    ctx: RunContext,
    state: UnitState,
    factory: FindingFactory,
    domain: str,
    ref: str,
    rows: Sequence[VerifiedIdentity],
) -> VerifiedIdentity | None:
    ordered = sorted(rows, key=lambda item: (item.source_id, item.row.record_ref))
    if len(ordered) == 1:
        return ordered[0]
    if not ordered:
        return None
    candidates: list[MatchCandidate] = []
    evidence: dict[str, Evidence] = {}
    for verified in ordered[:10]:
        candidates.append(
            MatchCandidate(
                source_id=verified.source_id,
                record_ref=verified.row.record_ref,
                legal_name=verified.row.legal_name,
                name_match_score=Decimal(0),
                shared_fields=["domain"],
                evidence_id=verified.evidence["legal_name"].evidence_id,
            )
        )
        evidence.update((item.evidence_id, item) for item in verified.evidence.values())
    _emit_match_candidates(ctx, state, factory, ref, domain, candidates, evidence, "several_close")
    return None


def _resolve_name(
    ctx: RunContext,
    state: UnitState,
    config: DiscoveryConfig,
    factory: FindingFactory,
    name: str,
    ref: str,
    rows: Sequence[VerifiedIdentity],
    *,
    postal_code: str | None = None,
    domain: str | None = None,
    identifiers: Sequence[ResolveIdentifier] = (),
) -> VerifiedIdentity | None:
    if not rows:
        return None
    rules = config.rules.vendor_discovery
    decimal = TypeAdapter(Decimal)
    low, high = TypeAdapter(tuple[Decimal, Decimal]).validate_python(
        rules["resolution.splink_band"].value
    )
    params = ResolutionParams(
        decimal.validate_python(rules["resolution.t_match"].value),
        decimal.validate_python(rules["resolution.t_near"].value),
        low,
        high,
    )
    scored: list[tuple[VerifiedIdentity, PairScore, str]] = []
    for verified in rows:
        row = verified.row
        shared = {
            field
            for field, stated in (("postal_code", postal_code), ("domain", domain))
            if stated and field in verified.evidence and stated == getattr(row, field)
        }
        score = PairScore(
            name_score=name_match(name, row.legal_name).score,
            shared_fields=frozenset(shared),
            contradicting_identifier=any(
                identifier.scheme == row.scheme
                and identifier.jurisdiction == row.jurisdiction
                and identifier.value != row.number
                for identifier in identifiers
            ),
        )
        if score.name_score >= params.t_near:
            scored.append((verified, score, decide_pair(score, params)))
    scored.sort(key=lambda item: (-item[1].name_score, item[0].source_id, item[0].row.record_ref))
    if len(scored) == 1 and scored[0][2] == "same":
        return scored[0][0]
    if not scored:
        return None

    candidates: list[MatchCandidate] = []
    evidence: dict[str, Evidence] = {}
    for verified, score, _ in scored[:10]:
        candidates.append(
            MatchCandidate(
                source_id=verified.source_id,
                record_ref=verified.row.record_ref,
                legal_name=verified.row.legal_name,
                name_match_score=score.name_score,
                shared_fields=sorted(score.shared_fields),
                evidence_id=verified.evidence["legal_name"].evidence_id,
            )
        )
        evidence.update((item.evidence_id, item) for item in verified.evidence.values())
    reason: Literal["several_close", "below_t_match", "uncorroborated"] = (
        "several_close"
        if len(scored) > 1
        else "below_t_match"
        if scored[0][1].name_score < params.t_match
        else "uncorroborated"
    )
    _emit_match_candidates(ctx, state, factory, ref, name, candidates, evidence, reason)
    return None


async def _resolve(ctx: RunContext, state: UnitState) -> None:
    data = state.data
    if not isinstance(data, ResolveState) or not isinstance(data.task, ResolveEntityTask):
        raise TypeError("Vendor identity resolution state is missing")
    factory = FindingFactory()
    minter = ctx.store.repo(CompanyMinter)
    records = [(_reference(ctx, record), record) for record in data.task.records]
    if len({ref for ref, _ in records}) != len(records):
        raise ValueError("Vendor records need distinct record references")

    for ref, record in records:
        matches = await _lookup_all(ctx, data.config, record.identifiers)
        if len(matches) > 1:
            _release_identity_conflict(ctx, state, factory, ref, record.surface_name, matches)
            continue
        verified = next(iter(matches.values()), None)
        if verified is None:
            rows = await lookup_registry_name(
                ctx, data.config, record.surface_name, data.task.jurisdiction_hint
            )
            verified = _resolve_name(
                ctx,
                state,
                data.config,
                factory,
                record.surface_name,
                ref,
                rows,
                postal_code=record.postal_code,
                domain=record.domain,
                identifiers=record.identifiers,
            )
        if verified is not None:
            await _release_resolved(
                ctx,
                state,
                factory,
                minter,
                verified,
                ref,
                record.surface_name,
                postal_code=record.postal_code,
                identifier_match=bool(matches),
            )


async def _release_resolved(
    ctx: RunContext,
    state: UnitState,
    factory: FindingFactory,
    minter: CompanyMinter,
    verified: VerifiedIdentity,
    ref: str,
    name: str,
    *,
    postal_code: str | None = None,
    identifier_match: bool = False,
) -> None:
    row = verified.row
    mint = await minter.mint_or_reuse(
        IdentityStatus.REGISTRY_MATCHED,
        [(row.scheme, row.jurisdiction or "", row.number)],
        unresolved_match=False,
        legal_name=row.legal_name,
        source_id=verified.source_id,
        observed_at=ctx.clock.now(),
        evidence_id=verified.evidence["number"].evidence_id,
    )
    if isinstance(mint, MintBlocked):
        _review(state, ctx, ref)
        return
    score = name_match(name, row.legal_name)
    differences: list[Literal["name", "address", "postal_code", "identifier"]] = []
    if score.normalised_a != score.normalised_b:
        differences.append("name")
    if postal_code and "postal_code" in verified.evidence and postal_code != row.postal_code:
        differences.append("postal_code")
    evidence = verified.evidence
    body = EntityResolvedPayload(
        record_ref=ref,
        surface_name=name,
        company_id=mint.company_id,
        legal_name=row.legal_name,
        identity_status="REGISTRY_MATCHED",
        entity_status=EntityStatus.STATUS_UNKNOWN,
        registry_refs=[
            RegistryRefOut.model_validate(
                {
                    "scheme": row.scheme,
                    "jurisdiction": row.jurisdiction,
                    "number": row.number,
                    "source_id": verified.source_id,
                    "evidence_id": evidence["number"].evidence_id,
                }
            )
        ],
        matched_via="identifier" if identifier_match else "name_corroborated",
        stated_name_score=score.score,
        stated_differences=differences,
    )
    finding = factory.build(
        "entity_resolved",
        body.model_dump(mode="json"),
        statement=(
            "The supplied identifier matched a verified registry record."
            if identifier_match
            else "The supplied name and corroborating field matched a verified registry record."
        ),
        confidence=_CONFIDENCE,
        evidence_ids=[item.evidence_id for item in evidence.values()],
    )
    state.findings.append(_with_name_evidence(finding, evidence["legal_name"]))
    state.evidence.update((item.evidence_id, item) for item in evidence.values())


RESOLVE_PIPELINE = PipelineSpec(steps=(Step("resolve_entities", _resolve),))


async def _recheck(ctx: RunContext, state: UnitState) -> None:
    data = state.data
    if not isinstance(data, ResolveState) or not isinstance(data.task, RecheckEntitiesTask):
        raise TypeError("Vendor recheck state is missing")
    companies = ctx.store.repo(CompanyRepo)
    factory = FindingFactory()
    checks = data.task.checks
    comparisons: dict[str, set[str]] = {}
    for requested_id in data.task.company_ids:
        company_id = requested_id
        company = companies.get(company_id)
        live_ids = companies.resolve_id(company_id)
        compared: set[str] = set()
        if live_ids != [company_id]:
            confirmation = confirmed_redirect(ctx, company_id)
            if confirmation is None:
                _review(state, ctx, company_id)
                continue
            redirect, evidence = confirmation
            if "REDIRECT" in checks:
                finding = factory.build(
                    "entity_redirect",
                    redirect.model_dump(mode="json"),
                    statement="A recorded identity decision redirects this company ID.",
                    confidence=_CONFIDENCE,
                    evidence_ids=[evidence.evidence_id],
                )
                state.findings.append(_with_name_evidence(finding))
                state.evidence[evidence.evidence_id] = evidence
                compared.add("REDIRECT")
            if redirect.kind != "merge" or live_ids != redirect.new_company_ids:
                _log_rechecks(state, requested_id, checks, compared)
                if any(check != "REDIRECT" for check in checks):
                    _review(state, ctx, company_id)
                continue
            company_id = redirect.new_company_ids[0]
            company = companies.get(company_id)
        if company is None:
            raise SchemaInvalid(f"Unknown company_id {company_id!r}")
        if "REDIRECT" in checks:
            compared.add("REDIRECT")
        if company_id in comparisons:
            compared.update(comparisons[company_id])
            _log_rechecks(state, requested_id, checks, compared)
            continue
        comparisons[company_id] = compared
        if all(check == "REDIRECT" for check in checks):
            _log_rechecks(state, requested_id, checks, compared)
            continue
        identifiers = [
            ResolveIdentifier.model_validate(
                {
                    "scheme": row["scheme"],
                    "jurisdiction": row["jurisdiction"] or None,
                    "value": row["value"],
                }
            )
            for row in companies.identifiers(company_id)
            if row["scheme"] in {"SOS", "LEI", "UEI", "LICENCE", "SEC_CIK"}
        ]
        matches = await _lookup_all(ctx, data.config, identifiers)
        if len(matches) > 1:
            _review(state, ctx, company_id)
            continue
        if not matches:
            _log_rechecks(state, requested_id, checks, compared)
            continue

        verified = next(iter(matches.values()))
        row = verified.row
        before: dict[str, str] = {}
        after: dict[str, str] = {}
        changed: list[Literal["name", "status", "address", "redirect"]] = []
        if "NAME" in data.task.checks:
            compared.add("NAME")
            score = name_match(company.legal_name, row.legal_name)
            if score.normalised_a != score.normalised_b:
                changed.append("name")
                before["name"], after["name"] = company.legal_name, row.legal_name
        if "STATUS" in data.task.checks and "status" in verified.evidence:
            raw_status = row.status
            if (
                raw_status
                in {
                    EntityStatus.ACTIVE_PER_REGISTRY,
                    EntityStatus.INACTIVE_PER_REGISTRY,
                    EntityStatus.STATUS_UNKNOWN,
                }
                and raw_status is not None
            ):
                compared.add("STATUS")
                previous = company.entity_status or EntityStatus.STATUS_UNKNOWN.value
                if previous != raw_status:
                    changed.append("status")
                    before["status"], after["status"] = previous, raw_status
        if "ADDRESS" in checks and row.postal_code and "postal_code" in verified.evidence:
            registered = {
                postal
                for site in companies.sites(company_id)
                if site["kind"] == "registered"
                and isinstance(postal := site["postal_code"], str)
                and postal.strip()
            }
            if len(registered) == 1:
                compared.add("ADDRESS")
                previous = next(iter(registered))
                if "".join(previous.upper().split()) != "".join(row.postal_code.upper().split()):
                    changed.append("address")
                    before["address"], after["address"] = previous, row.postal_code
        _log_rechecks(state, requested_id, checks, compared)
        if changed:
            body = EntityStatusChangedPayload(
                company_id=company_id,
                changed=changed,
                before=before,
                after=after,
                registry_source_id=verified.source_id,
                record_ref=row.record_ref,
            )
            evidence = verified.evidence
            finding = factory.build(
                "entity_status_changed",
                body.model_dump(mode="json"),
                statement="The registry record differs from the stored company record.",
                confidence=_CONFIDENCE,
                evidence_ids=[item.evidence_id for item in evidence.values()],
            )
            state.findings.append(_with_name_evidence(finding))
            state.evidence.update((item.evidence_id, item) for item in evidence.values())
            if after.get("status") == EntityStatus.INACTIVE_PER_REGISTRY:
                payload = InactiveEntityPayload(
                    company_id=company_id,
                    registry_source_id=verified.source_id,
                    record_ref=row.record_ref,
                    status_text=EntityStatus.INACTIVE_PER_REGISTRY,
                    observed_on=ctx.clock.now().date(),
                )
                inactive = factory.build(
                    "inactive_entity",
                    payload.model_dump(mode="json"),
                    statement="The verified registry status marks this entity inactive.",
                    confidence=_CONFIDENCE,
                    evidence_ids=[evidence["status"].evidence_id],
                )
                state.findings.append(_with_name_evidence(inactive))


def _log_rechecks(
    state: UnitState,
    company_id: str,
    checks: Sequence[str],
    compared: set[str],
) -> None:
    state.checks_run.extend(
        CheckRun(
            check_id="A3-H10",
            result="pass" if check in compared else "skipped",
            location=f"{company_id}/{check}",
            message="The requested comparison ran against the available records."
            if check in compared
            else "The requested comparison needs additional source evidence.",
        )
        for check in checks
    )


RECHECK_PIPELINE = PipelineSpec(steps=(Step("recheck_entities", _recheck),))


async def _resolve_maker(ctx: RunContext, state: UnitState) -> None:
    data = state.data
    if not isinstance(data, FindState):
        return
    need = data.task.need
    if need.maker_company_id:
        companies = ctx.store.repo(CompanyRepo)
        live = companies.resolve_id(need.maker_company_id)
        known = len(live) == 1 and companies.get(live[0]) is not None
        state.checks_run.append(
            CheckRun(
                check_id="VD-MAKER-STORE",
                result="pass" if known else "skipped",
                location=need.maker_company_id,
                message=(
                    "The stored maker company was found."
                    if known
                    else "The maker company is unresolved."
                ),
            )
        )
        return
    name = (need.maker_entity_text or "").strip()
    domain = need.maker_domain.strip().lower() if need.maker_domain else None
    if not name and not domain:
        return
    factory = FindingFactory()
    if name:
        core = split_name(name).core
        if not core:
            return
        ref = "MK-" + b32encode(sha256(core.encode()).digest()).decode("ascii")[:12]
        rows = await lookup_registry_name(ctx, data.config, name, None, maker_only=True)
        verified = _resolve_name(
            ctx, state, data.config, factory, name, ref, rows, domain=need.maker_domain
        )
        surface_name = name
    else:
        assert domain is not None
        ref = "MK-" + b32encode(sha256(domain.encode()).digest()).decode("ascii")[:12]
        rows = await lookup_registry_name(
            ctx, data.config, None, None, domain=domain, maker_only=True
        )
        verified = _resolve_domain(ctx, state, factory, domain, ref, rows)
        surface_name = verified.row.legal_name if verified is not None else domain
    if verified is not None:
        await _release_resolved(
            ctx, state, factory, ctx.store.repo(CompanyMinter), verified, ref, surface_name
        )


def _vendor_count(state: UnitState) -> int:
    return sum(
        item.type in {"vendor_discovery.vendor_lead_unranked", "vendor_discovery.vendor_candidate"}
        for item in state.findings
    )


async def _find_project_list(ctx: RunContext, state: UnitState) -> None:
    data = state.data
    if not isinstance(data, FindState):
        raise TypeError("Vendor discovery task is missing")
    task = data.task
    if ctx.request.mode != "OFFLINE_SNAPSHOT" or not ctx.request.snapshot_id:
        return
    if task.source_classes is not None and SourceClass.PROJECT_LIST not in task.source_classes:
        return
    if _vendor_count(state) >= task.target_count:
        return

    factory = FindingFactory()
    seen: set[str] = set()
    confidence = Confidence(
        band="low", kind="extraction", calibration="uncalibrated", method="project_vendor_list"
    )
    for document_id in dict.fromkeys(ctx.request.document_ids):
        Tool.check_document(ctx, document_id)
        document = ctx.docs.document(document_id)
        if document.doc_type != "project_vendor_list":
            continue
        pages = tuple(
            ctx.docs.page(document_id, number)
            for number in range(1, ctx.docs.page_count(document_id) + 1)
        )
        if scan_source(ctx, document, pages, is_pdf=True) is not None:
            state.checks_run.append(
                CheckRun(
                    check_id="A3-H6",
                    result="fail",
                    location=document_id,
                    message="The source was quarantined during the document scan.",
                )
            )
            continue
        rows = list(extract_listings(pages))
        table_pages = {row.locator.page for row in rows}
        for page in pages:
            if page.page_no not in table_pages:
                rows.extend(await extract_labelled_project_listings(ctx, document_id, page))
        for row in rows:
            normalized = name_match(row.surface_name, row.surface_name).normalised_a
            ident = lead_id(normalized, SourceClass.PROJECT_LIST, document_id)
            if ident in seen:
                continue
            try:
                evidence = ctx.docs.cite(
                    document_id, row.locator, row.surface_name, side=EvidenceSide.CLAIM
                )
            except CiteError:
                continue
            if evidence.data_class == DataClass.PRICE or not ctx.verifier.verify(evidence).verified:
                continue
            body = VendorLeadUnrankedPayload(
                need_key=need_key(task),
                lead_id=ident,
                surface_name=row.surface_name,
                role_basis=RoleBasis.PROJECT_LIST,
                reason="fewer_than_m_features",
                source_ids=[document_id],
                rule_ids=["A3-H10"],
            )
            finding = factory.build(
                "vendor_lead_unranked",
                body.model_dump(mode="json"),
                statement="The project list names this company.",
                confidence=confidence,
                evidence_ids=[evidence.evidence_id],
            )
            state.findings.append(_with_name_evidence(finding, evidence, field="surface_name"))
            state.evidence[evidence.evidence_id] = evidence.model_copy(update={"verified": True})
            seen.add(ident)
            if _vendor_count(state) >= task.target_count:
                return


async def _find_snapshot_listings(ctx: RunContext, state: UnitState) -> None:
    data = state.data
    if (
        not isinstance(data, FindState)
        or ctx.fetch is None
        or _vendor_count(state) >= data.task.target_count
    ):
        return
    gateway = ctx.fetch
    factory = FindingFactory()
    seen: set[str] = set()
    confidence = Confidence(
        band="low", kind="extraction", calibration="uncalibrated", method="snapshot_listing"
    )
    async for channel in offline_channel_listings(ctx, data.task, data.config):
        prepared = channel.prepared
        if prepared.quarantine_signal:
            state.checks_run.append(
                CheckRun(
                    check_id="A3-H6",
                    result="fail",
                    location=channel.source_id,
                    message="The captured source was quarantined during the document scan.",
                )
            )
        document_id = prepared.document_id
        receipt = gateway.get_receipt(prepared.receipt_id) if prepared.receipt_id else None
        if not document_id or receipt is None:
            continue
        maker = channel.source_class == SourceClass.MAKER_CHANNEL
        for row in prepared.listings:
            if _vendor_count(state) >= data.task.target_count:
                return
            normalized = name_match(row.surface_name, row.surface_name).normalised_a
            ident = lead_id(normalized, channel.source_class, channel.source_id)
            if not normalized or ident in seen:
                continue
            try:
                evidence = ctx.docs.cite(
                    document_id,
                    row.locator,
                    row.surface_name,
                    side=EvidenceSide.WEB,
                    tier=EvidenceTier.MANUFACTURER_WEB if maker else EvidenceTier.CLAIM_ONLY,
                ).model_copy(
                    update={
                        "url": receipt.final_url,
                        "retrieved_at": receipt.fetched_at,
                        "fetch_receipt_id": receipt.receipt_id,
                    }
                )
            except CiteError:
                continue
            if evidence.data_class == DataClass.PRICE or not ctx.verifier.verify(evidence).verified:
                continue
            payload = VendorLeadUnrankedPayload(
                lead_id=ident,
                surface_name=row.surface_name,
                role_basis=RoleBasis.MAKER_CHANNEL if maker else RoleBasis.DIRECTORY_LISTED,
                reason="no_registry_match" if maker else "directory_only",
                source_ids=[channel.source_id],
                fetch_receipt_ids=[receipt.receipt_id],
                rule_ids=["A3-H10" if maker else "A3-H2"],
            )
            finding = factory.build(
                "vendor_lead_unranked",
                payload.model_dump(mode="json"),
                statement="The captured source lists this company.",
                confidence=confidence,
                evidence_ids=[evidence.evidence_id],
            )
            state.findings.append(_with_name_evidence(finding, evidence, field="surface_name"))
            state.evidence[evidence.evidence_id] = evidence.model_copy(update={"verified": True})
            seen.add(ident)
            if _vendor_count(state) >= data.task.target_count:
                return


async def _find_dataset_listings(ctx: RunContext, state: UnitState) -> None:
    data = state.data
    if not isinstance(data, FindState) or _vendor_count(state) >= data.task.target_count:
        return
    factory = FindingFactory()
    seen: set[str] = set()
    confidence = Confidence(
        band="low", kind="extraction", calibration="uncalibrated", method="snapshot_dataset_listing"
    )
    async for item in offline_dataset_leads(ctx, data.task, data.config):
        row = item.row
        normalized = name_match(row.legal_name, row.legal_name).normalised_a
        ident = lead_id(normalized, item.source_id, row.record_ref)
        if not normalized or ident in seen:
            continue
        payload = VendorLeadUnrankedPayload(
            need_key=need_key(data.task),
            lead_id=ident,
            surface_name=row.legal_name,
            role_basis=RoleBasis.DIRECTORY_LISTED,
            reason="fewer_than_m_features",
            source_ids=[item.source_id],
            fetch_receipt_ids=[row.fetch_receipt_id],
            rule_ids=["A3-H2"],
        )
        finding = factory.build(
            "vendor_lead_unranked",
            payload.model_dump(mode="json"),
            statement="The captured dataset lists this name for the requested scope.",
            confidence=confidence,
            evidence_ids=[ev.evidence_id for ev in item.evidence.values()],
        )
        state.findings.append(
            _with_name_evidence(finding, item.evidence["legal_name"], field="surface_name")
        )
        state.evidence.update((ev.evidence_id, ev) for ev in item.evidence.values())
        seen.add(ident)
        if _vendor_count(state) >= data.task.target_count:
            return


# Registry class evidence establishes the same role tier for every row in this lane.
_REGISTRY_CLASS_TIER = 2


@dataclass(frozen=True)
class RankedTrade:
    candidate: VendorCandidatePayload
    evidence: dict[str, Evidence]
    key: SortKey


@dataclass(frozen=True)
class TradeDistance:
    nearest: NearestSite | None = None
    distance: Decimal | None = None
    border: bool = False


def _distance(task: FindVendorsTask, verified: VerifiedTrade) -> TradeDistance | None:
    anchor = task.region.anchor_point
    if anchor is None:
        return TradeDistance()
    required = {"lat_deg", "lon_deg", "precision_km", "registered_address"}
    if not required <= verified.evidence.keys():
        return None
    row = verified.row
    if row.lat_deg is None or row.lon_deg is None or row.precision_km is None:
        return None
    try:
        point = GeoPoint.model_validate({"lat_deg": row.lat_deg, "lon_deg": row.lon_deg})
        precision = Decimal(row.precision_km)
    except (ValidationError, InvalidOperation):
        return None
    if not precision.is_finite() or precision < 0:
        return None
    distance = haversine_km(anchor, point)
    if distance > task.region.radius_km:
        return None
    east, north = local_offsets_km(anchor, point)
    return TradeDistance(
        nearest=NearestSite(
            lat_deg=point.lat_deg,
            lon_deg=point.lon_deg,
            precision_km=precision,
            east_km=east,
            north_km=north,
            postal_code=row.postal_code if "postal_code" in verified.evidence else None,
        ),
        distance=distance,
        border=border_flag(distance, task.region.radius_km, precision),
    )


def _shortlist_rows(
    task: FindVendorsTask, rows: tuple[VerifiedTrade, ...]
) -> tuple[tuple[VerifiedTrade, TradeDistance], ...]:
    by_identifier: dict[tuple[str | None, str], list[VerifiedTrade]] = defaultdict(list)
    for verified in rows:
        by_identifier[verified.row.jurisdiction, verified.row.number].append(verified)

    shortlisted: list[tuple[VerifiedTrade, TradeDistance]] = []
    for group in by_identifier.values():
        names = {name_match(row.row.legal_name, row.row.legal_name).normalised_a for row in group}
        roles = {row.row.role for row in group}
        statuses = {row.row.status for row in group}
        if len(names) != 1 or len(roles) != 1 or statuses != {EntityStatus.ACTIVE_PER_REGISTRY}:
            continue
        reachable = [
            (row, distance)
            for row in group
            if row.row.role in task.roles and (distance := _distance(task, row)) is not None
        ]
        if reachable:
            shortlisted.append(min(reachable, key=_site_order))
    return tuple(shortlisted)


def _site_order(row: tuple[VerifiedTrade, TradeDistance]) -> tuple[Decimal, int, str, str]:
    verified, distance = row
    return (
        distance.distance or Decimal(0),
        verified.age_days,
        verified.source_id,
        verified.row.record_ref,
    )


async def _rank_registry(ctx: RunContext, state: UnitState) -> None:
    data = state.data
    if not isinstance(data, FindState):
        raise TypeError("Vendor discovery task is missing")
    task = data.task
    shortlisted = _shortlist_rows(task, await ranked_trade_rows(ctx, task, data.config))
    if not shortlisted:
        return
    rules = data.config.rules.vendor_discovery
    min_features = TypeAdapter(int).validate_python(rules["features.m"].value, strict=True)
    bands = TypeAdapter(list[int]).validate_python(rules["radius.bands_km"].value, strict=True)
    companies = ctx.store.repo(CompanyRepo)
    minter = ctx.store.repo(CompanyMinter)
    excluded = resolve_excluded_companies(companies, task.exclude_company_ids)
    ranked: dict[str, RankedTrade] = {}
    for verified, distance in shortlisted:
        row = verified.row
        evidence = verified.evidence
        mint = await minter.mint_or_reuse(
            IdentityStatus.REGISTRY_MATCHED,
            [("LICENCE", row.jurisdiction or "", row.number)],
            unresolved_match=False,
            legal_name=row.legal_name,
            source_id=verified.source_id,
            observed_at=ctx.clock.now(),
            evidence_id=evidence["number"].evidence_id,
        )
        if isinstance(mint, MintBlocked) or mint.company_id in excluded:
            continue
        body = VendorCandidatePayload(
            need_key=need_key(task),
            company_id=mint.company_id,
            legal_name=row.legal_name,
            registry_refs=[
                RegistryRefOut(
                    scheme="LICENCE",
                    jurisdiction=row.jurisdiction,
                    number=row.number,
                    source_id=verified.source_id,
                    evidence_id=evidence["number"].evidence_id,
                )
            ],
            identity_status="REGISTRY_MATCHED",
            entity_status=EntityStatus.ACTIVE_PER_REGISTRY,
            role=Role(row.role),
            role_basis=RoleBasis.REGISTRY_CLASS,
            products_or_trades=[
                FitItem(code=row.licence_class, basis=FitBasis.LICENCE_CLASS_RECORD)
            ],
            anchor_precision="POINT" if distance.nearest else "REGION",
            nearest_site=distance.nearest,
            distance_km=distance.distance,
            distance_basis=DistanceBasis.REGISTERED_ADDRESS if distance.nearest else None,
            border=distance.border,
            evidence_completeness=evidence_completeness(True, True, True, True),
            source_age_days=verified.age_days,
            rank=0,
            sort_key=[],
            snapshot_only=True,
            fetch_receipt_ids=[row.fetch_receipt_id],
        )
        if not is_eligible(
            body, role_matches=row.role in task.roles, in_scope=True, min_features=min_features
        ):
            continue
        key = sort_key(body, role_tier=_REGISTRY_CLASS_TIER, bands_km=bands)
        current = ranked.get(mint.company_id)
        if current is None or key < current.key:
            ranked[mint.company_id] = RankedTrade(body, evidence, key)

    keys = {company_id: item.key for company_id, item in ranked.items()}
    by_tie = tie_groups(keys)
    factory = FindingFactory()
    for position, item in enumerate(
        sorted(ranked.values(), key=lambda row: row.key)[: task.target_count], 1
    ):
        body = item.candidate.model_copy(
            update={
                "rank": position,
                "sort_key": [str(entry) for entry in item.key],
                "tie_group": by_tie[item.candidate.company_id],
            }
        )
        finding = factory.build(
            "vendor_candidate",
            body.model_dump(mode="json"),
            statement="The registry links this company to the requested trade and jurisdiction.",
            confidence=_CONFIDENCE,
            evidence_ids=[evidence.evidence_id for evidence in item.evidence.values()],
        )
        state.findings.append(_with_name_evidence(finding, item.evidence["legal_name"]))
        state.evidence.update((piece.evidence_id, piece) for piece in item.evidence.values())


def _ingest_agent_claims(ctx: RunContext, state: UnitState) -> None:
    data = state.data
    if not isinstance(data, FindState):
        return
    raw_claims = state.observations.get(CLAIMS)
    if not isinstance(raw_claims, list):
        return
    claims_seq = cast("list[Any]", raw_claims)
    existing = {
        name_match(str(name), str(name)).normalised_a
        for finding in state.findings
        if (name := finding.payload.get("surface_name"))
    }
    factory = FindingFactory()
    confidence = Confidence(
        band="low", kind="extraction", calibration="uncalibrated", method="project_vendor_list"
    )
    for claim in claims_seq:
        if not isinstance(claim, AgentClaim):
            continue
        evidences = [
            ev
            for eid in claim.evidence_ids
            if (ev := state.evidence.get(eid)) is not None and ctx.verifier.verify(ev).verified
        ]
        if not evidences:
            continue
        primary = evidences[0]
        surface_name = (claim.value or primary.quote or "").strip()
        if not surface_name or lint_neutral(surface_name):
            continue
        normalized = name_match(surface_name, surface_name).normalised_a
        if not normalized or normalized in existing:
            continue
        source_id = primary.document_id or "agent"
        payload = VendorLeadUnrankedPayload(
            need_key=need_key(data.task),
            lead_id=lead_id(normalized, SourceClass.PROJECT_LIST, source_id),
            surface_name=surface_name,
            role_basis=RoleBasis.PROJECT_LIST,
            reason="fewer_than_m_features",
            source_ids=[source_id],
            rule_ids=["A3-H2"],
        )
        finding = factory.build(
            "vendor_lead_unranked",
            payload.model_dump(mode="json"),
            statement=(
                f"{_company_only(surface_name)} is named in your documents. It was not checked "
                "against a vendor registry."
            ),
            confidence=confidence,
            evidence_ids=[ev.evidence_id for ev in evidences],
        )
        state.findings.append(_with_name_evidence(finding, primary, field="surface_name"))
        for ev in evidences:
            state.evidence[ev.evidence_id] = ev.model_copy(update={"verified": True})
        existing.add(normalized)
        if _vendor_count(state) >= data.task.target_count:
            return


FIND_PIPELINE = PipelineSpec(
    steps=(
        Step("resolve_maker", _resolve_maker),
        Step("rank_registry", _rank_registry),
        Step("find_project_list", _find_project_list),
        Step("find_snapshot_listings", _find_snapshot_listings),
        Step("find_dataset_listings", _find_dataset_listings),
        Step("ingest_agent_claims", _ingest_agent_claims),
    )
)
