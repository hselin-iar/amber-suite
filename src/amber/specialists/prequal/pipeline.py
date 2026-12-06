"""Deterministic reevaluation of stored pre-qualification facts."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Self

from pydantic import model_validator

from amber.core.agent import CLAIMS, PipelineSpec, Step, UnitState
from amber.core.contract import (
    CheckRun,
    Confidence,
    DataClass,
    ErrorItem,
    Evidence,
    EvidenceSide,
    Finding,
    Locator,
    OpenItem,
    StrictModel,
    ids,
)
from amber.core.contract.registries import ErrorCode, OpenItemReason
from amber.core.contract.tasks.prequal import (
    AssessVendorsTask,
    BuildCriteriaSetTask,
    CheckExpiryTask,
    CoverageTermIssuePayload,
    CriterionResultPayload,
    CriterionStatus,
    CriterionTemplate,
    EvidenceRank,
    ExpiryBeforeMilestonePayload,
    NotAssessedReason,
    PossibleAlterationPayload,
    RegistryExclusionHitPayload,
    RegistryNotFoundPayload,
    RegistryPossibleMatchPayload,
    ScreenCounts,
    ScreenResult,
    Sha256,
    VendorRef,
    VendorScreenSummaryPayload,
)
from amber.core.evidence import CiteError
from amber.core.specialist import RunContext
from amber.core.store import EvidenceRepo, ResultRepo, ScopeGuard, ScopeViolation, Store
from amber.specialists.prequal.adapters.live import LiveRegistryClient
from amber.specialists.prequal.confidence import confidence_for
from amber.specialists.prequal.config import PrequalConfig, load_config
from amber.specialists.prequal.criteria_builder import (
    PolicyLineMappingClaim,
    build_criteria_set,
)
from amber.specialists.prequal.domain.expiry import expiries_before_milestones
from amber.specialists.prequal.facts_builder import form_facts
from amber.specialists.prequal.findings import FindingFactory
from amber.specialists.prequal.models import CriteriaSet, Criterion
from amber.specialists.prequal.prepass.classify_guess import FormLayout, load_form_families
from amber.specialists.prequal.prepass.runner import PrepassResult
from amber.specialists.prequal.repo import PrequalRepo, StoredVendorScreen
from amber.specialists.prequal.rules.aggregate import CriterionAssessment, screen_result
from amber.specialists.prequal.rules.criteria import CriterionEval, CriterionFacts, check_criterion
from amber.specialists.prequal.tools import (
    VerifiedExclusion,
    VerifiedExclusionCoverage,
    exact_exclusions,
    possible_exclusions,
    read_vendor_prepasses,
    review_coverage,
)

FORM_FAMILIES = Path(__file__).resolve().parents[4] / "config" / "prequal" / "form_families"

DATE_SENSITIVE_TEMPLATES = frozenset(
    {
        CriterionTemplate.licence_active_class,
        CriterionTemplate.insurance_dates,
        CriterionTemplate.additional_insured,
        CriterionTemplate.wc_active,
        CriterionTemplate.bonding_single,
        CriterionTemplate.bonding_aggregate,
        CriterionTemplate.emr_years_present,
        CriterionTemplate.emr_band,
        CriterionTemplate.fin_statement_type_age,
        CriterionTemplate.exclusion_screen,
    }
)


class SavedCriterionEvaluation(StrictModel):
    criterion: Criterion
    facts: CriterionFacts
    previous: CriterionEval
    registry_valid_until: date | None = None

    @model_validator(mode="after")
    def validate_criterion(self) -> Self:
        if self.criterion.criterion_id != self.previous.criterion_id:
            raise ValueError("Saved evaluation belongs to a different criterion")
        return self


class StoredExpiryFacts(StrictModel):
    evaluations: tuple[SavedCriterionEvaluation, ...]
    open_adverse: bool = False
    package_id: str | None = None
    coverage_evidence_ids: tuple[str, ...] = ()


def _decimal_from_store(value: str) -> Decimal | str:
    try:
        parsed = Decimal(value)
    except InvalidOperation:
        return value
    return parsed if parsed.is_finite() else value


def _evaluate(criterion: Criterion, facts: CriterionFacts) -> CriterionEval:
    # JSON stores decimals as strings. Restore them only for numeric operators
    # (or equality on an explicitly numeric unit), preserving textual enum values.
    numeric = criterion.operator in {">=", "<="} or (
        criterion.operator == "=="
        and criterion.unit
        in {
            "USD",
            "ratio",
            "rate_per_100_fte",
            "mod_factor",
            "days",
        }
    )
    if numeric:
        if isinstance(criterion.threshold, str):
            criterion = criterion.model_copy(
                update={"threshold": _decimal_from_store(criterion.threshold)}
            )
        if isinstance(facts.observed_value, str):
            facts = facts.model_copy(
                update={"observed_value": _decimal_from_store(facts.observed_value)}
            )
    if (
        criterion.template == CriterionTemplate.additional_insured
        and facts.has_endorsement
        and (
            (facts.expires_on is not None and facts.expires_on < facts.as_of)
            or (facts.document_date is not None and facts.as_of < facts.document_date)
        )
    ):
        facts = facts.model_copy(
            update={
                "has_endorsement": False,
                "observed_value": "endorsement outside its effective dates",
            }
        )
    return check_criterion(criterion, facts)


def recheck_saved_evaluations(
    rows: Sequence[SavedCriterionEvaluation], as_of: date
) -> tuple[CriterionEval, ...]:
    evaluations: list[CriterionEval] = []
    for row in rows:
        if row.criterion.template not in DATE_SENSITIVE_TEMPLATES:
            evaluations.append(row.previous)
            continue
        registry_status = row.facts.registry_status
        if row.registry_valid_until is not None and row.registry_valid_until < as_of:
            registry_status = NotAssessedReason.snapshot_stale
        elif (
            row.criterion.template == CriterionTemplate.exclusion_screen
            and row.facts.survey_complete
            and row.facts.document_date is not None
            and as_of < row.facts.document_date
        ):
            registry_status = NotAssessedReason.out_of_scope
        facts = row.facts.model_copy(update={"as_of": as_of, "registry_status": registry_status})
        evaluations.append(_evaluate(row.criterion, facts))
    return tuple(evaluations)


_EXPIRY_CONFIDENCE = Confidence(
    band="low", kind="extraction", calibration="uncalibrated", method="prequal.expiry"
)


def _computed(finding: Finding) -> Finding:
    # The underlying saved claim is reverified, while state and counts are derived in code.
    return finding.model_copy(
        update={
            "values": [value.model_copy(update={"evidence_ids": []}) for value in finding.values]
        }
    )


def _verified_ids(
    ctx: RunContext,
    state: UnitState,
    evidence_repo: EvidenceRepo,
    guard: ScopeGuard,
    evidence_ids: tuple[str, ...],
) -> tuple[str, ...]:
    for evidence_id in evidence_ids:
        try:
            evidence = evidence_repo.get(guard, evidence_id)
        except (KeyError, ScopeViolation):
            return ()
        if (
            not evidence.verified
            or evidence.data_class == DataClass.PRICE
            or not ctx.verifier.verify(evidence).verified
        ):
            return ()
        state.evidence[evidence_id] = evidence
    return evidence_ids


def _append_recheck(
    ctx: RunContext,
    state: UnitState,
    task: CheckExpiryTask,
    saved: StoredVendorScreen,
    facts: StoredExpiryFacts,
    guard: ScopeGuard,
    evidence_repo: EvidenceRepo,
    factory: FindingFactory,
    *,
    rechecking: bool = True,
) -> VendorScreenSummaryPayload | None:
    summary = saved.screen
    evals = recheck_saved_evaluations(facts.evaluations, task.as_of_date)
    scope = guard.narrow([saved.scope_id])
    cited = {
        row.criterion_id: _verified_ids(ctx, state, evidence_repo, scope, row.evidence_ids)
        for row in evals
    }
    expiries = {
        row.criterion_id: row.expires_on
        for row in evals
        if row.expires_on is not None and cited[row.criterion_id]
    }
    ahead = {
        key: (expires, milestone)
        for key, expires, milestone in expiries_before_milestones(expiries, task.milestones)
    }
    assessments: list[CriterionAssessment] = []
    count_data: dict[str, int] = {}
    criterion_findings: list[Finding] = []
    for original, row in zip(facts.evaluations, evals, strict=True):
        criterion = original.criterion
        ids = cited[row.criterion_id]
        status = CriterionStatus.unverified if row.evidence_ids and not ids else row.status
        assessments.append(
            CriterionAssessment(
                status=status,
                hard=criterion.hard,
                required=criterion.required,
                info_only=criterion.info_only,
                not_assessed_reason=row.not_assessed_reason,
                has_verified_evidence=bool(ids),
                expires_before_milestone=row.criterion_id in ahead,
            )
        )
        if status is None:
            continue
        count_data[status.value] = count_data.get(status.value, 0) + 1
        if not ids:
            continue
        threshold = criterion.threshold
        if isinstance(threshold, bool):
            threshold = str(threshold).lower()
        elif isinstance(threshold, int):
            threshold = Decimal(threshold)
        body = CriterionResultPayload(
            criteria_set_id=summary.criteria_set_id,
            company_id=summary.company_id,
            criterion_id=criterion.criterion_id,
            template=criterion.template,
            pqc_id=criterion.pqc_id,
            criterion_status=status,
            observed_value=row.observed_value,
            threshold=threshold,
            operator=criterion.operator,
            unit=criterion.unit,
            hard=criterion.hard,
            required=criterion.required,
            evidence_rank=row.evidence_rank,
            expires_on=row.expires_on,
            not_assessed_reason=row.not_assessed_reason,
            flags=list(row.flags),
            rule_ids=list(row.rule_ids),
        )
        criterion_findings.append(
            _computed(
                factory.build(
                    "criterion_result",
                    body.model_dump(mode="json"),
                    statement=(
                        "The criterion was rechecked on the requested date."
                        if rechecking
                        else "The criterion was evaluated using the cited evidence."
                    ),
                    severity="review" if status != CriterionStatus.met else "info",
                    confidence=_EXPIRY_CONFIDENCE,
                    evidence_ids=ids,
                )
            )
        )
        if row.criterion_id in ahead:
            expires, milestone = ahead[row.criterion_id]
            expiry = ExpiryBeforeMilestonePayload(
                criteria_set_id=summary.criteria_set_id,
                company_id=summary.company_id,
                criterion_id=row.criterion_id,
                expires_on=expires,
                milestone_label=milestone.label,
                milestone_date=milestone.date,
                hard=criterion.hard,
            )
            state.findings.append(
                _computed(
                    factory.build(
                        "expiry_before_milestone",
                        expiry.model_dump(mode="json"),
                        statement="The cited evidence expires before the milestone.",
                        severity="review",
                        confidence=_EXPIRY_CONFIDENCE,
                        evidence_ids=ids,
                    )
                )
            )
    state.findings.extend(criterion_findings)
    coverage_ids = _verified_ids(ctx, state, evidence_repo, scope, facts.coverage_evidence_ids)
    all_ids = sorted({ident for ids in cited.values() for ident in ids} | set(coverage_ids))
    if not all_ids:
        return None
    current_expiries = [
        expires
        for key, expires in expiries.items()
        if any(row.criterion_id == key and row.status == CriterionStatus.met for row in evals)
    ]
    refreshed = VendorScreenSummaryPayload(
        criteria_set_id=summary.criteria_set_id,
        company_id=summary.company_id,
        criteria_set_hash=summary.criteria_set_hash,
        screen_result=screen_result(
            assessments,
            restricted=summary.restricted or bool(facts.coverage_evidence_ids and not coverage_ids),
            open_adverse=facts.open_adverse,
        ),
        counts=ScreenCounts.model_validate(count_data),
        valid_until=min(current_expiries, default=None),
        restricted=summary.restricted,
        missing_items=summary.missing_items,
        pending_human_checks=summary.pending_human_checks,
        criterion_result_ids=[f.finding_id for f in criterion_findings],
    )
    state.findings.append(
        _computed(
            factory.build(
                "vendor_screen_summary",
                refreshed.model_dump(mode="json"),
                statement=(
                    "The vendor screen reflects the rechecked criterion dates."
                    if rechecking
                    else "The vendor screen reflects the available verified evidence."
                ),
                severity="info",
                confidence=_EXPIRY_CONFIDENCE,
                evidence_ids=all_ids,
            )
        )
    )

    return refreshed


def _check_expiry(ctx: RunContext, state: UnitState) -> None:
    task = state.data
    if not isinstance(task, CheckExpiryTask):
        raise TypeError("Pre-qualification expiry task is missing")
    guard, repo = assessment_repo(ctx)
    ids = [result_id for result_id in task.result_ids if not result_id.startswith("RUN-")]
    results = ctx.store.repo(ResultRepo)
    for result_id in task.result_ids:
        try:
            envelope = results.get(guard, result_id)
        except (KeyError, ScopeViolation):
            continue
        if envelope.specialist.id == "vendor_prequalification" and any(
            finding.type == "vendor_screen_summary" for finding in envelope.findings
        ):
            ids.append(envelope.run.run_id)
    evidence = ctx.store.repo(EvidenceRepo)
    factory = FindingFactory()
    seen: set[tuple[str, str]] = set()
    for saved in repo.screens_for_results(ids):
        summary = saved.screen
        key = (summary.criteria_set_id, summary.company_id)
        if key in seen:
            continue
        facts = repo.load_vendor_facts(
            saved.result_id, summary.company_id, StoredExpiryFacts, scope_id=saved.scope_id
        )
        if facts.package_id is not None and facts.package_id != ctx.request.package_id:
            raise ScopeViolation("The saved vendor assessment belongs to another package")
        seen.add(key)
        _append_recheck(ctx, state, task, saved, facts, guard, evidence, factory)


CHECK_EXPIRY_PIPELINE = PipelineSpec(steps=(Step("check_expiry", _check_expiry),))


@dataclass(frozen=True)
class BuildCriteriaState:
    task: BuildCriteriaSetTask
    config: PrequalConfig
    criteria_set_id: str
    version: int
    package_id: str
    jurisdiction_profile_id: str
    policy_doc_hashes: Mapping[str, Sha256]
    restricted_by_state: Mapping[str, tuple[CriterionTemplate | str, ...]] | None
    has_unmapped: bool = False
    has_restricted: bool = False
    criteria_set_hash: Sha256 | None = None


async def _build_criteria(ctx: RunContext, state: UnitState) -> None:
    data = state.data
    if not isinstance(data, BuildCriteriaState):
        raise TypeError("Pre-qualification build state is missing")
    _, repo = assessment_repo(ctx)
    claims: list[PolicyLineMappingClaim] = []
    for raw in state.observations.get(CLAIMS, ()):
        if isinstance(raw, PolicyLineMappingClaim):
            claims.append(raw)
        elif isinstance(raw, Mapping):
            claims.append(PolicyLineMappingClaim.model_validate(raw))
    built_at: datetime = ctx.clock.now()
    default_ev_id: str | None = None
    for policy_doc_id in data.task.policy_document_ids:
        if policy_doc_id in ctx.request.document_ids and ctx.docs.page_count(policy_doc_id) >= 1:
            page_text = ctx.docs.page(policy_doc_id, 1).text
            first_line = next((line for line in page_text.splitlines() if line.strip()), "")
            if first_line:
                start = page_text.find(first_line)
                try:
                    ev = ctx.docs.cite(
                        policy_doc_id,
                        Locator(page=1, bbox=None, char_span=(start, start + len(first_line))),
                        first_line,
                        side=EvidenceSide.CLAIM,
                    )
                except CiteError:
                    ev = None
                if ev is not None and ctx.verifier.verify(ev).verified:
                    verified_ev = ev.model_copy(update={"verified": True})
                    state.evidence[verified_ev.evidence_id] = verified_ev
                    default_ev_id = verified_ev.evidence_id
                    break
    result = build_criteria_set(
        claims,
        data.config,
        data.task,
        criteria_set_id=data.criteria_set_id,
        version=data.version,
        package_id=data.package_id,
        jurisdiction_profile_id=data.jurisdiction_profile_id,
        result_id=ctx.run_id,
        policy_doc_hashes=data.policy_doc_hashes,
        restricted_by_state=data.restricted_by_state,
        built_at=built_at,
        default_evidence_id=default_ev_id,
    )
    scope_id = ctx.store.write_scope
    draft = result.criteria_set.model_copy(update={"frozen_at": None, "hash": None})
    await repo.save_criteria_set(draft, scope_id=scope_id, created_at=built_at)
    if result.should_freeze:
        await repo.freeze_criteria_set(
            draft.criteria_set_id, result.computed_hash, scope_id=scope_id, at=built_at
        )
    state.findings.extend(result.findings)
    state.open_items.extend(result.open_items)
    state.data = replace(
        data,
        has_unmapped=result.has_unmapped,
        has_restricted=result.has_restricted,
        criteria_set_hash=result.computed_hash if result.should_freeze else None,
    )


BUILD_CRITERIA_PIPELINE = PipelineSpec(steps=(Step("build_criteria_set", _build_criteria),))


@dataclass(frozen=True)
class AssessmentState:
    task: AssessVendorsTask
    criteria: CriteriaSet
    layouts: tuple[FormLayout, ...]
    as_of: date
    live_errors: list[ErrorItem] = field(default_factory=lambda: [])
    vendor_scopes: Mapping[str, frozenset[str]] | None = None


def assessment_repo(ctx: RunContext) -> tuple[ScopeGuard, PrequalRepo]:
    guard = ScopeGuard.for_run(ctx.scope_ids, ctx.access.model_copy(update={"price_view": False}))

    def build_repo(store: Store) -> PrequalRepo:
        return PrequalRepo.for_run(store, guard, ctx.clock)

    return guard, ctx.store.repo(build_repo)


def assessment_state(
    ctx: RunContext,
    task: AssessVendorsTask,
    criteria: CriteriaSet,
    *,
    vendor_scopes: Mapping[str, frozenset[str]] | None = None,
) -> AssessmentState:
    return AssessmentState(
        task=task,
        criteria=criteria,
        layouts=load_form_families(FORM_FAMILIES),
        as_of=task.as_of_date or ctx.clock.today(),
        vendor_scopes=vendor_scopes,
    )


def _request_security_review(
    ctx: RunContext,
    state: UnitState,
    data: AssessmentState,
    vendor: VendorRef,
    prepass: PrepassResult,
    factory: FindingFactory,
) -> None:
    findings: list[str] = []
    if prepass.alteration_signals:
        signal = prepass.alteration_signals[0]
        try:
            evidence = ctx.docs.cite(prepass.document_id, signal.locator, side=EvidenceSide.CLAIM)
        except CiteError:
            evidence = None
        if (
            evidence is not None
            and evidence.data_class != DataClass.PRICE
            and ctx.verifier.verify(evidence).verified
        ):
            body = PossibleAlterationPayload(
                criteria_set_id=data.criteria.criteria_set_id,
                company_id=vendor.company_id,
                document_id=prepass.document_id,
                page=signal.page,
                signals=["text_over_text"],
                field=signal.field,
            )
            finding = _computed(
                factory.build(
                    "possible_alteration",
                    body.model_dump(mode="json"),
                    statement="Different text tokens occupy the same position in a form field.",
                    severity="blocking",
                    confidence=Confidence(
                        band="low",
                        kind="judgment",
                        calibration="uncalibrated",
                        method="prequal.form_layer_scan",
                    ),
                    evidence_ids=[evidence.evidence_id],
                )
            )
            state.evidence[evidence.evidence_id] = evidence
            state.findings.append(finding)
            findings.append(finding.finding_id)
    state.open_items.append(
        OpenItem(
            open_item_id="OI-"
            + ids.digest26(
                [ctx.run_id, vendor.company_id, prepass.document_id, "REVIEW_CHALLENGE"]
            ),
            reason_code=OpenItemReason.REVIEW_CHALLENGE,
            needed=f"Review quarantined document {prepass.document_id}.",
            from_role="security_reviewer",
            question="Can an independently verified copy of the document be supplied?",
            answer_schema={"replacement_document_id": "string"},
            blocking=True,
            deadline=None,
            finding_ids=findings,
            owner_role="security_reviewer",
        )
    )


def _exclusion_facts(
    ctx: RunContext,
    state: UnitState,
    factory: FindingFactory,
    vendor: VendorRef,
    criterion: Criterion,
    hits: tuple[VerifiedExclusion, ...],
    as_of: date,
    reported: set[str],
) -> tuple[CriterionFacts, tuple[Evidence, ...]]:
    cited: dict[str, Evidence] = {}
    for hit in hits:
        record = hit.record
        cited.update((item.evidence_id, item) for item in hit.evidence)
        if record.record_ref in reported:
            continue
        reported.add(record.record_ref)
        exact = hit.name_score is None
        common = {
            "criteria_set_id": criterion.criteria_set_id,
            "company_id": vendor.company_id,
            "registry_source_id": hit.source_id,
            "snapshot_id": record.snapshot_id,
            "record_ref": record.record_ref,
        }
        payload = (
            RegistryExclusionHitPayload.model_validate(
                {**common, "criterion_id": criterion.criterion_id, "uei": record.uei}
            )
            if hit.name_score is None
            else RegistryPossibleMatchPayload(
                **common,
                match_score=hit.name_score,
                match_basis="name",
                identifier_agreement=False,
            )
        )
        finding = _computed(
            factory.build(
                "registry_exclusion_hit" if exact else "registry_possible_match",
                payload.model_dump(mode="json"),
                statement=(
                    "The vendor identifier matches an active registry record."
                    if exact
                    else "The vendor name may match the cited registry record."
                ),
                severity="blocking" if exact else "review",
                confidence=Confidence(
                    band="medium" if exact else "low",
                    kind="match",
                    calibration="uncalibrated",
                    method="prequal.verified_registry_identifier"
                    if exact
                    else "prequal.registry_name_match",
                ),
                evidence_ids=[item.evidence_id for item in hit.evidence],
            )
        )
        state.findings.append(finding)
        state.open_items.append(
            OpenItem(
                open_item_id="OI-"
                + ids.digest26(
                    [ctx.run_id, criterion.criterion_id, vendor.company_id, record.record_ref]
                ),
                reason_code=OpenItemReason.POLICY_DECISION_NEEDED
                if exact
                else OpenItemReason.POSSIBLE_MATCH,
                needed=f"Review the registry record matched to {vendor.company_id}.",
                from_role="counsel" if exact else "qualification_officer",
                question=(
                    "What action should follow from the exact identifier match?"
                    if exact
                    else "Does this registry record identify the vendor?"
                ),
                answer_schema={"decision": "string"},
                blocking=exact,
                deadline=None,
                finding_ids=[finding.finding_id],
                owner_role="qualification_officer",
            )
        )
    return (
        CriterionFacts(
            as_of=as_of,
            evidence_ids=tuple(sorted(cited)),
            evidence_rank=EvidenceRank.issuing_authority,
            active_exact_exclusion=any(hit.name_score is None for hit in hits),
            possible_registry_hit=any(hit.name_score is not None for hit in hits),
        ),
        tuple(cited.values()),
    )


async def _assess_vendors(ctx: RunContext, state: UnitState) -> None:
    data = state.data
    if not isinstance(data, AssessmentState):
        raise TypeError("Pre-qualification assessment state is missing")
    unit_scopes = ctx.scope_ids
    scope_id = ctx.store.write_scope
    effective_scopes = unit_scopes or frozenset({scope_id})
    ctx = replace(
        ctx,
        scope_ids=effective_scopes,
        access=ctx.access.model_copy(update={"price_view": False}),
    )
    guard, repo = assessment_repo(ctx)
    evidence_repo = ctx.store.repo(EvidenceRepo)
    factory = FindingFactory()
    timing = CheckExpiryTask(
        result_ids=[ctx.run_id], as_of_date=data.as_of, milestones=data.task.milestones
    )
    vendors = list(data.task.vendors)
    if data.vendor_scopes and len(vendors) > 1:
        matching = [v for v in vendors if data.vendor_scopes.get(v.company_id) == unit_scopes]
        if matching:
            vendors = matching
    for vendor in vendors:
        prepasses = read_vendor_prepasses(ctx, vendor.document_ids, data.layouts)
        for prepass in prepasses:
            if prepass.quarantined:
                _request_security_review(ctx, state, data, vendor, prepass, factory)
        rows: list[SavedCriterionEvaluation] = []
        evidence: dict[str, Evidence] = {}
        coverage_ids = await _record_coverage(
            ctx, state, data, vendor, prepasses, factory, evidence
        )
        coverage_evidence_ids = tuple(evidence)
        exclusions: tuple[VerifiedExclusion, ...] | None = None
        exclusion_coverage: VerifiedExclusionCoverage | None = None
        coverage_reported = False
        reported_exclusions: set[str] = set()
        for criterion in data.criteria.criteria:
            restricted = data.task.restrict_mode != "none" or any(
                criterion.template in templates
                for templates in data.criteria.restricted_templates.values()
            )
            facts, citations = form_facts(ctx, vendor, criterion, prepasses, data.as_of)
            registry_valid_until = None
            if (
                criterion.template == CriterionTemplate.exclusion_screen
                and not restricted
                and not criterion.info_only
            ):
                exclusion_coverage = None
                if exclusions is None:
                    if (
                        data.task.registry_checks.mode == "live"
                        and "sam_exclusions" in data.task.registry_checks.enabled
                    ):
                        live_outcome = await LiveRegistryClient(ctx).lookup_uei(
                            vendor.identifiers.uei or "", as_of=data.as_of
                        )
                        if live_outcome.status == "ok":
                            exclusions = live_outcome.hits
                        else:
                            exclusions = ()
                            live_reason = (
                                live_outcome.not_assessed_reason
                                or NotAssessedReason.source_unavailable
                            )
                            err_code = live_outcome.error_code or ErrorCode.SOURCE_UNAVAILABLE
                            if not any(err.code == err_code for err in data.live_errors):
                                data.live_errors.append(
                                    ErrorItem(
                                        code=err_code,
                                        message=live_outcome.detail
                                        or "Live exclusion registry check did not complete.",
                                        retryable=live_outcome.status == "source_unavailable",
                                    )
                                )
                            state.open_items.append(
                                OpenItem(
                                    open_item_id="OI-"
                                    + ids.digest26(
                                        [
                                            ctx.run_id,
                                            vendor.company_id,
                                            criterion.criterion_id,
                                            live_reason.value,
                                        ]
                                    ),
                                    reason_code=OpenItemReason.HUMAN_LOOKUP_REQUIRED,
                                    needed=(
                                        f"Verify SAM exclusions manually for {vendor.company_id}."
                                    ),
                                    from_role="procurement_coordinator",
                                    question="Can an operator verify SAM exclusions manually?",
                                    answer_schema={"cleared": "boolean", "document_id": "string"},
                                    blocking=False,
                                    deadline=None,
                                    finding_ids=[],
                                    owner_role="procurement_coordinator",
                                )
                            )
                            state.checks_run.append(
                                CheckRun(
                                    check_id="PQ-16",
                                    result="fail",
                                    location=criterion.criterion_id,
                                    message=live_outcome.detail
                                    or f"Live registry check {live_reason.value}",
                                )
                            )
                            facts = facts.model_copy(update={"registry_status": live_reason})
                    else:
                        exclusions, exclusion_coverage = await exact_exclusions(
                            ctx, data.task.registry_checks, vendor, data.as_of
                        )
                        if not exclusions and vendor.legal_name:
                            name_query_empty = False
                            try:
                                config = load_config(
                                    FORM_FAMILIES.parents[1], data.criteria.policy_profile_id
                                )
                            except FileNotFoundError:
                                config = None
                            setting = config.profile.get("match.name_possible") if config else None
                            if setting and isinstance(setting.value, (int, float, str)):
                                exclusions, name_query_empty = await possible_exclusions(
                                    ctx,
                                    data.task.registry_checks,
                                    vendor,
                                    data.as_of,
                                    Decimal(str(setting.value)),
                                )
                            if not name_query_empty:
                                exclusion_coverage = None
                if exclusions:
                    facts, citations = _exclusion_facts(
                        ctx,
                        state,
                        factory,
                        vendor,
                        criterion,
                        exclusions,
                        data.as_of,
                        reported_exclusions,
                    )
                    registry_valid_until = max(hit.record.valid_until for hit in exclusions)
                elif exclusion_coverage is not None:
                    coverage_record = exclusion_coverage.record
                    registry_valid_until = coverage_record.valid_until
                    citations = exclusion_coverage.evidence
                    facts = CriterionFacts(
                        as_of=data.as_of,
                        document_date=coverage_record.effective_on,
                        expires_on=registry_valid_until,
                        survey_complete=True,
                        evidence_ids=tuple(item.evidence_id for item in citations),
                        evidence_rank=EvidenceRank.issuing_authority,
                    )
                    if not coverage_reported:
                        payload = RegistryNotFoundPayload(
                            criteria_set_id=criterion.criteria_set_id,
                            company_id=vendor.company_id,
                            registry_source_id=coverage_record.registry_source_id,
                            snapshot_id=coverage_record.snapshot_id,
                            coverage_note=coverage_record.coverage_note,
                            query_basis=coverage_record.query_basis,
                        )
                        state.findings.append(
                            _computed(
                                factory.build(
                                    "registry_not_found",
                                    payload.model_dump(mode="json"),
                                    statement="The snapshot reports no identifier match.",
                                    severity="info",
                                    confidence=_EXPIRY_CONFIDENCE,
                                    evidence_ids=list(facts.evidence_ids),
                                )
                            )
                        )
                        coverage_reported = True
                elif data.task.registry_checks.enabled and facts.registry_status is None:
                    reason = (
                        NotAssessedReason.egress_denied
                        if data.task.registry_checks.mode == "live"
                        else NotAssessedReason.source_unavailable
                        if ctx.request.snapshot_id
                        else NotAssessedReason.offline_no_snapshot
                    )
                    facts = facts.model_copy(update={"registry_status": reason})
            if facts.unverified:
                state.open_items.append(
                    OpenItem(
                        open_item_id="OI-"
                        + ids.digest26(
                            [
                                ctx.run_id,
                                vendor.company_id,
                                criterion.criterion_id,
                                "VALUE_UNVERIFIED",
                            ]
                        ),
                        reason_code=OpenItemReason.VALUE_UNVERIFIED,
                        needed=f"Identify the applicable policy row for {vendor.company_id}.",
                        from_role="qualification_officer",
                        question="Which policy row applies to this project?",
                        answer_schema={"document_id": "string", "row": "integer"},
                        blocking=criterion.required,
                        deadline=None,
                        finding_ids=[],
                        owner_role="qualification_officer",
                    )
                )
            if restricted:
                facts = facts.model_copy(update={"restricted": True})
            rows.append(
                SavedCriterionEvaluation(
                    criterion=criterion,
                    facts=facts,
                    previous=_evaluate(criterion, facts),
                    registry_valid_until=registry_valid_until,
                )
            )
            evidence.update((item.evidence_id, item) for item in citations)

        await evidence_repo.add(guard, scope_id, evidence.values())
        snapshot = StoredExpiryFacts(
            evaluations=tuple(rows),
            package_id=data.criteria.package_id,
            open_adverse=bool(coverage_ids),
            coverage_evidence_ids=coverage_evidence_ids,
        )
        screen = VendorScreenSummaryPayload(
            criteria_set_id=data.task.criteria_set_id,
            criteria_set_hash=data.task.criteria_set_hash,
            company_id=vendor.company_id,
            screen_result=ScreenResult.insufficient_evidence,
            counts=ScreenCounts(),
            valid_until=None,
            restricted=data.task.restrict_mode != "none",
            pending_human_checks=coverage_ids,
        )
        refreshed = _append_recheck(
            ctx,
            state,
            timing,
            StoredVendorScreen(result_id=ctx.run_id, scope_id=scope_id, screen=screen),
            snapshot,
            guard,
            evidence_repo,
            factory,
            rechecking=False,
        )
        if refreshed is not None:
            ref = await repo.save_vendor_facts(snapshot, scope_id=scope_id)
            await repo.save_vendor_screen(
                refreshed, ctx.run_id, ref, scope_id=scope_id, created_at=ctx.clock.now()
            )


async def _record_coverage(
    ctx: RunContext,
    state: UnitState,
    data: AssessmentState,
    vendor: VendorRef,
    prepasses: Sequence[PrepassResult],
    factory: FindingFactory,
    evidence: dict[str, Evidence],
) -> list[str]:
    if data.task.restrict_mode != "none":
        return []
    seen: set[tuple[str, str]] = set()
    open_ids: list[str] = []
    for prepass in prepasses:
        review = await review_coverage(ctx, vendor, prepass)
        if review.unverified:
            state.checks_run.append(
                CheckRun(
                    check_id="PQ-10",
                    result="skipped",
                    location=prepass.document_id,
                    message="Coverage terms could not all be verified by the fixed judgment step.",
                )
            )
        for candidate in review.supported:
            key = (candidate.policy_line, candidate.issue)
            if key in seen:
                continue
            seen.add(key)
            citations = (candidate.trigger, candidate.identity)
            if candidate.row is not None:
                citations = (*citations, candidate.row)
            evidence.update((item.evidence_id, item) for item in citations)
            state.evidence.update((item.evidence_id, item) for item in citations)
            payload = CoverageTermIssuePayload(
                criteria_set_id=data.task.criteria_set_id,
                company_id=vendor.company_id,
                criterion_id=None,
                issue=candidate.issue,
                policy_line=candidate.policy_line,
                agreement=Decimal(1),
            )
            finding = _computed(
                factory.build(
                    "coverage_term_issue",
                    payload.model_dump(mode="json"),
                    statement={
                        "claims_made_trigger": "A claims-made trigger is stated.",
                        "per_project_aggregate_claimed": "Per-project aggregate claimed.",
                        "description_mismatch": "The certificate names a different project ID.",
                    }[candidate.issue],
                    severity="review",
                    confidence=confidence_for(
                        "judgment", "pq_coverage_v1", "table", Decimal(1), "skipped"
                    )
                    if candidate.issue == "claims_made_trigger"
                    else _EXPIRY_CONFIDENCE.model_copy(
                        update={"kind": "judgment", "method": "prequal.verified_certificate_field"}
                    ),
                    evidence_ids=[item.evidence_id for item in citations],
                )
            )
            state.findings.append(finding)
            item_id = "OI-" + ids.digest26([ctx.run_id, finding.finding_id, "COVERAGE_TERM"])
            open_ids.append(item_id)
            state.open_items.append(
                OpenItem(
                    open_item_id=item_id,
                    reason_code=OpenItemReason.COVERAGE_TERM,
                    needed="Review how the cited coverage term applies to this work.",
                    from_role="risk_manager",
                    question="Can the cited coverage term be confirmed for this work?",
                    answer_schema={"document_id": "string"},
                    blocking=False,
                    deadline=None,
                    finding_ids=[finding.finding_id],
                    owner_role="risk_manager",
                )
            )
    return open_ids


ASSESS_VENDORS_PIPELINE = PipelineSpec(steps=(Step("assess_vendors", _assess_vendors),))
