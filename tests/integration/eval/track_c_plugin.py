"""Eval pipeline runners for Track C dev runs (DOC4 C10, MODE=pipeline)."""

from __future__ import annotations

import tempfile
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from time import perf_counter
from typing import Any

from amber.core.contract import Request
from amber.core.contract.tasks.prequal import (
    CriterionTemplate as Template,
)
from amber.core.contract.tasks.prequal import (
    Operator,
    TradeScope,
    ValueUnit,
)
from amber.core.contract.tasks.vendor_discovery import RecheckEntitiesTask
from amber.core.evidence import DocumentReader
from amber.core.ingest import (
    IngestConfig,
    InMemoryDocumentRepo,
    OriginalStore,
    PageData,
    Provenance,
    TableData,
    document_tables,
    load_ingest_config,
    parse_page,
    register_document,
)
from amber.core.ingest.models import DocumentRecord
from amber.core.specialist import BaseSpecialist, RunContext
from amber.core.store import ScopeGuard, open_store, sqlite_url
from amber.core.store.engine import Store
from amber.core.store.repos.company_write import CompanyWriter
from amber.core.store.schema import metadata
from amber.core.verifier import Verifier
from amber.core.wiring import CONFIG_ROOT, Registries, StoreHandle, load_rulepack
from amber.eval.ablations import AblationUnsupported, RunConfig
from amber.eval.harness import RunOutput, register_runner
from amber.eval.results import LatencySample
from amber.generator.case import Case
from amber.generator.keys.company_id import company_id_for
from amber.specialists.lead_time.specialist import LeadTimeSpecialist
from amber.specialists.prequal.adapters.sam_exclusions import ExclusionRow, SamExclusionSnapshot
from amber.specialists.prequal.config import PrequalConfig, load_config
from amber.specialists.prequal.ids import criterion_id
from amber.specialists.prequal.models import CriteriaSet, Criterion
from amber.specialists.prequal.repo import PrequalRepo, criteria_set_hash
from amber.specialists.prequal.rules.criteria import TEMPLATE_TO_PQC
from amber.specialists.prequal.specialist import PrequalSpecialist
from amber.specialists.product_discovery.specialist import ProductDiscoverySpecialist
from amber.specialists.vendor_discovery.specialist import VendorDiscoverySpecialist
from tests.integration.toy.toy import SCOPE_A, make_context

_SPECIALISTS: dict[str, BaseSpecialist] = {
    "lead_time_prediction": LeadTimeSpecialist(),
    "product_discovery": ProductDiscoverySpecialist(),
    "vendor_discovery": VendorDiscoverySpecialist(),
    "vendor_prequalification": PrequalSpecialist(),
}


_RULEPACKS = {
    "lead_time_prediction": "lead_time",
    "product_discovery": "product_discovery",
    "vendor_discovery": "vendor_discovery",
    "vendor_prequalification": "prequal",
}

# Package requirements for synthetic dev families. Threshold values come from the policy file.
_PQ_REQUIREMENTS: dict[str, tuple[tuple[Template, str, Operator, ValueUnit], ...]] = {
    "prequal.insurance": (
        (Template.insurance_dates, "insurance.policy_expiration", "not_expired_on", "date"),
        (Template.insurance_limit, "insurance.gl_each_occurrence_usd", ">=", "USD"),
        (Template.wc_active, "insurance.wc_active", "not_expired_on", "date"),
    ),
    "prequal.licence": (
        (Template.licence_active_class, "licence.min_years_held", "not_expired_on", "date"),
    ),
    "prequal.bonding": ((Template.bonding_single, "bonding.single_multiple", ">=", "USD"),),
    "prequal.emr": ((Template.emr_band, "emr.band_met_max", "<=", "mod_factor"),),
    "prequal.safety": (
        (Template.trir_vs_benchmark, "safety.trir_vs_benchmark", "<=", "rate_per_100_fte"),
    ),
    "prequal.financial": (
        (Template.fin_ratio, "fin.current_ratio_min", ">=", "ratio"),
        (Template.fin_statement_type_age, "fin.max_age_months", "<=", "days"),
    ),
    "prequal.registry_exact_v2": (
        (Template.exclusion_screen, "registry.exclusion_screen", "present", "enum"),
    ),
    "prequal.registry": (
        (Template.exclusion_screen, "registry.exclusion_screen", "present", "enum"),
    ),
    "prequal.narrative": (
        (Template.litigation_disclosure, "legal.litigation_disclosure", "present", "enum"),
        (Template.experience_similar, "experience.n_projects", ">=", "enum"),
    ),
}
_PQ_HARD = {
    Template.insurance_dates,
    Template.wc_active,
    Template.licence_active_class,
    Template.exclusion_screen,
}


def _prequal_criteria(case: Case, set_id: str, config: PrequalConfig) -> tuple[Criterion, ...]:
    requirements = _PQ_REQUIREMENTS.get(case.family, _PQ_REQUIREMENTS["prequal.insurance"][:1])
    criteria: list[Criterion] = []
    for template, parameter, operator, unit in requirements:
        setting = config.profile.get(parameter)
        threshold = setting.value if setting is not None else None
        if isinstance(threshold, float):
            threshold = Decimal(str(threshold))
        if threshold is not None and not isinstance(threshold, Decimal | str | int | bool):
            raise ValueError(f"Invalid synthetic dev threshold for {parameter}")
        criteria.append(
            Criterion(
                criterion_id=criterion_id(set_id, template, "01"),
                criteria_set_id=set_id,
                template=template,
                pqc_id=TEMPLATE_TO_PQC[template],
                parameter=parameter,
                operator=operator,
                threshold=threshold,
                unit=unit,
                hard=template in _PQ_HARD,
                required=True,
                source="policy_profile",
                basis=setting.basis if setting is not None else "DOC3 prequal P.3.2",
                policy_line=(
                    "gl"
                    if template in {Template.insurance_dates, Template.insurance_limit}
                    else None
                ),
            )
        )
    return tuple(criteria)


@dataclass
class _DevIdentitySource:
    row: dict[str, str]
    source_id: str = "synthetic_vendor_discovery"

    async def query(self, query: Mapping[str, str]) -> list[Mapping[str, Any]]:
        fields = ("snapshot_id", "scheme", "number")
        if set(query) == set(fields) and all(query[key] == self.row[key] for key in fields):
            return [self.row]
        return []


async def _seed_vendor_recheck(
    case: Case, request: Request, store: Store, now: datetime
) -> _DevIdentitySource | None:
    task = RecheckEntitiesTask.model_validate(request.task)
    seed = case.provenance.seed
    identifier = f"SYN-VA-{seed:06d}"
    company_id = company_id_for("SOS", "us_va", identifier)
    if company_id not in task.company_ids or request.snapshot_id is None:
        return None
    extract = next(doc for doc in case.documents if doc.file_name == f"sam_extract_{seed:04d}.csv")
    # The generator emits unquoted legal names, which may contain commas.
    _, raw, *_ = extract.content.decode("utf-8").splitlines()
    uei, rest = raw.split(",", 1)
    legal_name, _, observed_status = rest.rsplit(",", 2)
    writer = CompanyWriter(store)
    await writer.write_all(
        writer.mint_op(company_id=company_id, legal_name=legal_name, created_at=now),
        writer.add_identifier_op(
            company_id=company_id,
            scheme="SOS",
            jurisdiction="us_va",
            value=identifier,
            source_id="synthetic_dev",
            observed_at=now,
        ),
        writer.add_identifier_op(
            company_id=company_id,
            scheme="UEI",
            jurisdiction="",
            value=uei,
            source_id="synthetic_dev",
            observed_at=now,
        ),
    )
    status = {"ACTIVE": "ACTIVE_PER_REGISTRY", "INACTIVE": "INACTIVE_PER_REGISTRY"}
    return _DevIdentitySource(
        {
            "snapshot_id": request.snapshot_id,
            "record_ref": extract.document_id,
            "content_hash": extract.sha256,
            "legal_name": legal_name,
            "scheme": "UEI",
            "number": uei,
            "status": status[observed_status],
        }
    )


def _dev_sam_exclusion(
    case: Case, request: Request, task: dict[str, Any]
) -> SamExclusionSnapshot | None:
    if (
        case.family not in {"prequal.registry", "prequal.registry_exact_v2"}
        or request.snapshot_id is None
    ):
        return None
    seed = case.provenance.seed
    extract = next(doc for doc in case.documents if doc.file_name == f"registry_{seed:04d}.csv")
    _, raw = extract.content.decode("utf-8").splitlines()
    legal_name, uei, _, observed_status = raw.rsplit(",", 3)
    if observed_status not in {"excluded_uei", "possible_match"}:
        return None
    as_of = date.fromisoformat(task["as_of_date"])
    if observed_status == "excluded_uei":
        for vendor in task["vendors"]:
            if vendor.get("legal_name") == legal_name:
                vendor.setdefault("identifiers", {})["uei"] = uei
    task["registry_checks"] = {"enabled": ["sam_exclusions"], "mode": "snapshot"}
    # The fixture asserts the observation on its synthetic assessment date only.
    record = ExclusionRow(
        snapshot_id=request.snapshot_id,
        record_ref=f"SAM-{seed:06d}",
        content_hash=extract.sha256,
        uei=uei,
        legal_name=legal_name,
        exclusion_status="active",
        effective_on=as_of,
        valid_until=as_of,
    )
    return SamExclusionSnapshot(request.snapshot_id, (record,))


def _case_page(record: DocumentRecord, path: Path, page_no: int, config: IngestConfig) -> PageData:
    if record.doc_type == "application/pdf":
        return parse_page(record, path, page_no, config)
    text = path.read_text(encoding="utf-8", errors="replace")
    return PageData(record.document_id, page_no, 1, 1, 0, "text", (), text=text)


def _case_tables(record: DocumentRecord, path: Path, config: IngestConfig) -> tuple[TableData, ...]:
    if record.doc_type == "application/pdf":
        return document_tables(record, path, config)
    return ()


class _DevDocumentReader(DocumentReader):
    def document(self, document_id: str) -> DocumentRecord:
        record = super().document(document_id)
        if record.doc_type != "application/pdf":
            # Synthetic text has no PDF original for the specialist's layout prepass.
            return replace(record, path=None)
        return record


def _case_docs(case: Case, root: Path) -> DocumentReader:
    repo = InMemoryDocumentRepo()
    originals = OriginalStore(root / "originals")
    for doc in case.documents:
        register_document(
            repo,
            originals,
            scope_id=SCOPE_A,
            data=doc.content,
            doc_type=doc.media_type,
            provenance=Provenance(
                origin="synthetic",
                generator_version=doc.provenance.generator_version,
                seed=doc.provenance.seed,
            ),
            document_id=doc.document_id,
            page_count=1,
        )
    config = replace(load_ingest_config(), docling_enabled=False, vlm_enabled=False)
    return _DevDocumentReader(
        repo,
        originals,
        config,
        scope_ids={SCOPE_A},
        temp_dir=root,
        page_parser=_case_page,
        table_parser=_case_tables,
    )


async def run_track_c(case: Case, config: RunConfig, repeat: int) -> RunOutput:
    if case.split != "dev":
        raise AblationUnsupported("The Track C synthetic baseline runner is dev-only.")
    if config.profile != "cloud":
        raise AblationUnsupported(
            f"track C pipeline runner expects cloud profile, not {config.profile}"
        )
    del repeat
    started = perf_counter()
    raw_req = deepcopy(case.request)
    if case.tool == "vendor_discovery.resolve_entity":
        # The synthetic generator serializes with exclude_none, which drops Locator.bbox.
        # Restore the required nullable field without changing the locked case or its gold key.
        for record in raw_req["task"]["records"]:
            locator = record["source_ref"].get("locator")
            if locator is not None:
                locator.setdefault("bbox", None)
    h = make_context(dict(raw_req.get("task") or {}), mode=config.mode)
    req = Request.model_validate({**raw_req, "access": h.ctx.access.model_dump(mode="python")})
    specialist = _SPECIALISTS[case.specialist]

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        docs = _case_docs(case, root)
        store = await open_store(sqlite_url(root / "eval.db"))
        try:
            guard = ScopeGuard.for_run(
                {SCOPE_A}, h.ctx.access.model_copy(update={"price_view": False})
            )
            now = datetime(2026, 11, 20, tzinfo=UTC)
            registries = h.ctx.registries
            manifest: dict[str, Mapping[str, object]] = {}
            if case.tool == "vendor_discovery.recheck_entities":
                registry = await _seed_vendor_recheck(case, req, store, now)
                if registry is not None:
                    registries = Registries({registry.source_id: registry})
                    manifest[registry.row["content_hash"]] = registry.row
            if case.specialist == "vendor_prequalification":
                task_data: dict[str, Any] = dict(raw_req["task"])
                exclusion = _dev_sam_exclusion(case, req, task_data)
                if exclusion is not None:
                    registries = Registries({exclusion.source_id: exclusion})
                    manifest = exclusion.verifier_manifest()
                cs_id = str(task_data["criteria_set_id"])
                repo = PrequalRepo(store, guard, tables=metadata.tables)
                policy = load_config(CONFIG_ROOT, "prequal_default_us")
                criteria = CriteriaSet(
                    criteria_set_id=cs_id,
                    package_id=str(raw_req.get("package_id") or "PKG-SYN-PQ"),
                    version=1,
                    policy_profile_id="prequal_default_us",
                    policy_profile_hash=f"sha256:{policy.config_hash}",
                    jurisdiction_profile_id="us_federal_default",
                    work_states=("VA",),
                    package_value_usd=Decimal("2500000"),
                    naics_code="238210",
                    trade_scope=TradeScope(
                        csi_sections=["26 32 13"],
                        trade_codes=["ELECTRICAL"],
                        work_states=["VA"],
                    ),
                    criteria=_prequal_criteria(case, cs_id, policy),
                    source_document_hashes={},
                    restricted_templates={},
                    frozen_at=None,
                    hash=None,
                    created_by_result_id="RES-CS-EVAL",
                )
                digest = criteria_set_hash(criteria)
                await repo.save_criteria_set(criteria, scope_id=SCOPE_A, created_at=now)
                await repo.freeze_criteria_set(cs_id, digest, scope_id=SCOPE_A, at=now)
                raw_req["task"] = {**task_data, "criteria_set_hash": digest}
                req = Request.model_validate(
                    {**raw_req, "access": h.ctx.access.model_dump(mode="python")}
                )

            ctx: RunContext = replace(
                h.ctx,
                specialist_id=case.specialist,
                tool=case.tool,
                scope_ids=frozenset({SCOPE_A}),
                store=StoreHandle(store, guard, SCOPE_A),
                request=req,
                docs=docs,
                registries=registries,
                verifier=Verifier(docs, manifest=manifest),
                rulepack=load_rulepack(_RULEPACKS[case.specialist]),
            )
            env = await specialist.run(case.tool, req, ctx)
            env = env.model_copy(update={"request_id": case.case_id})
        finally:
            await store.stop()
            store.close()

    return RunOutput(
        envelope=env,
        latency=LatencySample(
            per_llm_call_ms=[], specialist_run_ms=round((perf_counter() - started) * 1000)
        ),
    )


for _sid in _SPECIALISTS:
    register_runner(_sid, run_track_c)
