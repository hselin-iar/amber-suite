"""Code-first vendor identity resolution for the fixed pipeline runner."""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from amber.core.agent import PipelineSpec, Step, UnitState
from amber.core.contract import (
    CheckRun,
    Confidence,
    DataClass,
    Evidence,
    EvidenceSide,
    Finding,
    OpenItem,
    ids,
)
from amber.core.contract.registries import OpenItemReason
from amber.core.contract.tasks.vendor_discovery import (
    DocumentSourceRef,
    EntityRecord,
    EntityResolvedPayload,
    EntityStatus,
    EntityStatusChangedPayload,
    FindVendorsTask,
    IdentityStatus,
    RecheckEntitiesTask,
    RegistryRefOut,
    ResolveEntityTask,
    ResolveIdentifier,
    RoleBasis,
    SourceClass,
    VendorLeadUnrankedPayload,
)
from amber.core.domain import name_match
from amber.core.evidence import CiteError
from amber.core.specialist import RunContext
from amber.core.store import CompanyRepo, SchemaInvalid
from amber.core.tools import Tool
from amber.specialists.vendor_discovery.config import DiscoveryConfig
from amber.specialists.vendor_discovery.findings import FindingFactory
from amber.specialists.vendor_discovery.ids import lead_id, record_ref
from amber.specialists.vendor_discovery.mint import CompanyMinter, MintBlocked
from amber.specialists.vendor_discovery.prepass.listing_extract import extract_listings
from amber.specialists.vendor_discovery.prepass.source_scan import scan_source
from amber.specialists.vendor_discovery.tools import VerifiedIdentity, lookup_identifier


@dataclass(frozen=True)
class ResolveState:
    task: ResolveEntityTask | RecheckEntitiesTask
    config: DiscoveryConfig


CONFIG_ROOT = Path(__file__).resolve().parents[4] / "config"
_CONFIDENCE = Confidence(
    band="medium", kind="match", calibration="uncalibrated", method="verified_registry_identifier"
)


def _review(state: UnitState, ctx: RunContext, ref: str) -> None:
    state.open_items.append(
        OpenItem(
            open_item_id="OI-" + ids.digest26([ctx.run_id, ref, "POSSIBLE_MATCH"]),
            reason_code=OpenItemReason.POSSIBLE_MATCH,
            needed=f"Resolve the registry identity for {ref}.",
            from_role="vendor_master_data_owner",
            question="Which registry identifier identifies this company?",
            answer_schema={"identifier": "string"},
            blocking=True,
            deadline=None,
            finding_ids=[],
            owner_role="vendor_master_data_owner",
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


async def _match(
    ctx: RunContext, config: DiscoveryConfig, record: EntityRecord
) -> Mapping[tuple[str, str, str], VerifiedIdentity]:
    return await _lookup_all(ctx, config, record.identifiers)


async def _lookup_all(
    ctx: RunContext, config: DiscoveryConfig, identifiers: list[ResolveIdentifier]
) -> Mapping[tuple[str, str, str], VerifiedIdentity]:
    matches: dict[tuple[str, str, str], VerifiedIdentity] = {}
    for identifier in identifiers:
        for verified in await lookup_identifier(ctx, config, identifier):
            key = (verified.source_id, verified.row.record_ref, verified.row.content_hash)
            matches[key] = verified
    return matches


def _with_name_evidence(finding: Finding, evidence: Evidence | None = None) -> Finding:
    return finding.model_copy(
        update={
            "values": [
                value.model_copy(
                    update={
                        "evidence_ids": [evidence.evidence_id]
                        if evidence is not None and value.field == "legal_name"
                        else []
                    }
                )
                for value in finding.values
            ]
        }
    )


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
        matches = await _match(ctx, data.config, record)
        if len(matches) > 1:
            _review(state, ctx, ref)
        elif matches:
            verified = next(iter(matches.values()))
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
                continue
            score = name_match(record.surface_name, row.legal_name)
            differences: list[Literal["name", "address", "postal_code", "identifier"]] = []
            if score.normalised_a != score.normalised_b:
                differences.append("name")
            if (
                record.postal_code
                and "postal_code" in verified.evidence
                and record.postal_code != row.postal_code
            ):
                differences.append("postal_code")
            registry_status = EntityStatus.STATUS_UNKNOWN
            # Provider-specific status vocabularies are not implied by identifier verification.
            body = EntityResolvedPayload(
                record_ref=ref,
                surface_name=record.surface_name,
                company_id=mint.company_id,
                legal_name=row.legal_name,
                identity_status="REGISTRY_MATCHED",
                entity_status=registry_status,
                registry_refs=[
                    RegistryRefOut.model_validate(
                        {
                            "scheme": row.scheme,
                            "jurisdiction": row.jurisdiction,
                            "number": row.number,
                            "source_id": verified.source_id,
                            "evidence_id": verified.evidence["number"].evidence_id,
                        }
                    )
                ],
                matched_via="identifier",
                stated_name_score=score.score,
                stated_differences=differences,
            )
            evidence = verified.evidence
            finding = factory.build(
                "entity_resolved",
                body.model_dump(mode="json"),
                statement="The supplied identifier matched a verified registry record.",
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
    for company_id in data.task.company_ids:
        company = companies.get(company_id)
        live_ids = companies.resolve_id(company_id)
        if live_ids != [company_id]:
            _review(state, ctx, company_id)
            continue
        if company is None:
            raise SchemaInvalid(f"Unknown company_id {company_id!r}")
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
            continue

        verified = next(iter(matches.values()))
        row = verified.row
        before: dict[str, str] = {}
        after: dict[str, str] = {}
        changed: list[Literal["name", "status", "address", "redirect"]] = []
        compared: set[str] = set()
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
        state.checks_run.extend(
            CheckRun(
                check_id="A3-H10",
                result="pass" if check in compared else "skipped",
                location=f"{company_id}/{check}",
                message="Compared with verified registry evidence."
                if check in compared
                else "The requested comparison needs additional source evidence.",
            )
            for check in data.task.checks
        )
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


RECHECK_PIPELINE = PipelineSpec(steps=(Step("recheck_entities", _recheck),))


def _find_project_list(ctx: RunContext, state: UnitState) -> None:
    task = state.data
    if not isinstance(task, FindVendorsTask):
        raise TypeError("Vendor discovery task is missing")
    if ctx.request.mode != "OFFLINE_SNAPSHOT" or not ctx.request.snapshot_id:
        return
    if task.source_classes is not None and SourceClass.PROJECT_LIST not in task.source_classes:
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
        for row in extract_listings(pages):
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
            state.findings.append(
                finding.model_copy(
                    update={
                        "values": [
                            value
                            if value.field == "surface_name"
                            else value.model_copy(update={"evidence_ids": []})
                            for value in finding.values
                        ]
                    }
                )
            )
            state.evidence[evidence.evidence_id] = evidence
            seen.add(ident)
            if len(seen) == task.target_count:
                return


FIND_PIPELINE = PipelineSpec(steps=(Step("find_project_list", _find_project_list),))
