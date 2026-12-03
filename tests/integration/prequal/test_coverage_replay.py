import asyncio
import json
import sys
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from amber.core.contract import Envelope, ids
from amber.core.contract.tasks.prequal import CriterionTemplate, TradeScope
from amber.core.ingest import Cell, PageData, TableData
from amber.core.llm import LLMGateway, RecordingTransport, ReplayTransport
from amber.core.store import ResultRepo, ScopeGuard, open_store, sqlite_url
from amber.core.store.schema import metadata
from amber.core.wiring import StoreHandle
from amber.specialists.prequal.domain.criteria_hash import criteria_set_hash
from amber.specialists.prequal.models import CriteriaSet
from amber.specialists.prequal.repo import PrequalRepo
from amber.specialists.prequal.specialist import PrequalSpecialist
from tests.integration.toy.replays import gateway_over
from tests.integration.toy.toy import DOC_A, SCOPE_A, make_context
from tests.unit.llm.fake_openai import FakeOpenAIServer, Reply
from tests.unit.prequal.test_criteria import criterion

FIXTURE = Path(__file__).resolve().parents[3] / "fixtures/llm/prequal/coverage.json"
CLAIMS_MADE = "Claims-made"


def coverage_reply(policy_line: str = "gl") -> Reply:
    return Reply(
        content=json.dumps(
            {
                "claims": [
                    {
                        "kind": "coverage_term",
                        "issue": "claims_made_trigger",
                        "policy_line": policy_line,
                        "evidence_ids": [ids.evidence_id([DOC_A, 1, CLAIMS_MADE])],
                    }
                ]
            }
        )
    )


async def run_coverage(
    tmp_path: Path,
    gateway: LLMGateway,
    *,
    per_project: bool = False,
    stated_project: str | None = None,
) -> tuple[Envelope, Envelope]:
    rule = criterion(
        CriterionTemplate.insurance_limit,
        policy_line="gl",
        parameter="gl_each_occurrence_usd",
        operator=">=",
        unit="USD",
        threshold=Decimal(1_000_000),
    )
    criteria = CriteriaSet(
        criteria_set_id=rule.criteria_set_id,
        package_id="SYN-PACKAGE",
        version=1,
        policy_profile_id="test",
        policy_profile_hash="sha256:fixture",
        jurisdiction_profile_id="test",
        work_states=("VA",),
        package_value_usd=None,
        naics_code=None,
        trade_scope=TradeScope(work_states=["VA"]),
        criteria=(rule,),
        source_document_hashes={},
        restricted_templates={},
        frozen_at=None,
        hash=None,
        created_by_result_id="SYN-CRITERIA",
    )
    digest = criteria_set_hash(criteria)
    harness = make_context(
        {
            "criteria_set_id": criteria.criteria_set_id,
            "criteria_set_hash": digest,
            "as_of_date": "2026-11-28",
            "vendors": [
                {
                    "company_id": "SYN-COMPANY",
                    "legal_name": "Synthetic Test Company",
                    "document_ids": [DOC_A],
                }
            ],
        },
        texts={
            DOC_A: (
                SCOPE_A,
                "Certificate of Liability Insurance\nACORD 25 (2016/03)\n"
                "Insured: Synthetic Test Company\n"
                "Commercial General Liability 11/30/2026 Claims-made USD 2,000,000"
                + (" Project" if per_project else "")
                + (f"\nProject ID: {stated_project}" if stated_project else ""),
            )
        },
        llm=gateway,
    )
    base_page = harness.ctx.docs.page
    table = TableData(
        table_id="SYN-COI",
        page_no=1,
        header=(
            Cell("TYPE OF INSURANCE"),
            Cell("POLICY EXP (MM/DD/YYYY)"),
            Cell("COVERAGE BASIS"),
            Cell("EACH OCCURRENCE"),
            *((Cell("Aggregate Applies Per"),) if per_project else ()),
        ),
        rows=(
            (
                Cell("Commercial General Liability"),
                Cell("11/30/2026"),
                Cell("Occurrence" if per_project or stated_project else CLAIMS_MADE),
                Cell("USD 2,000,000"),
                *((Cell("Project"),) if per_project else ()),
            ),
        ),
    )

    def policy_page(_reader: object, doc: str, page_number: int) -> PageData:
        return replace(base_page(doc, page_number), tables=(table,))

    store = await open_store(sqlite_url(tmp_path / "coverage.db"))
    try:
        guard = ScopeGuard.for_run({SCOPE_A}, harness.ctx.access)
        now = harness.clock.now()
        repo = PrequalRepo(store, guard, tables=metadata.tables)
        await repo.save_criteria_set(criteria, scope_id=SCOPE_A, created_at=now)
        await repo.freeze_criteria_set(criteria.criteria_set_id, digest, scope_id=SCOPE_A, at=now)
        ctx = replace(
            harness.ctx,
            store=StoreHandle(store, guard, SCOPE_A),
            specialist_id="vendor_prequalification",
            tool="prequal.assess_vendors",
            request=harness.ctx.request.model_copy(
                update={"package_id": criteria.package_id, "document_ids": [DOC_A]}
            ),
        )
        specialist = PrequalSpecialist()
        with pytest.MonkeyPatch.context() as patches:
            patches.setattr(type(ctx.docs), "page", policy_page)
            assessed = await specialist.run(ctx.tool, ctx.request, ctx)
            await ResultRepo(store).save(guard, SCOPE_A, assessed)
            expiry = replace(
                ctx,
                tool="prequal.check_expiry",
                request=ctx.request.model_copy(
                    update={
                        "task": {"result_ids": [assessed.result_id], "as_of_date": "2026-12-03"},
                    }
                ),
            )
            rechecked = await specialist.run(expiry.tool, expiry.request, expiry)
        return assessed, rechecked
    finally:
        await store.stop()
        store.close()


def assert_coverage_keeps_numeric_check(result: Envelope, rechecked: Envelope) -> None:
    assert not result.errors
    assert not rechecked.errors
    (notice,) = [item for item in result.findings if item.type == "coverage_term_issue"]
    assert notice.payload["issue"] == "claims_made_trigger"
    assert notice.payload["policy_line"] == "gl"
    assert notice.confidence.band == "low"
    assert any(
        item.reason_code == "COVERAGE_TERM" and not item.blocking for item in result.open_items
    )
    assert all(item.verified for item in result.evidence)
    assert all(item.verified for item in rechecked.evidence)
    for envelope in (result, rechecked):
        (numeric,) = [item for item in envelope.findings if item.type == "criterion_result"]
        assert numeric.payload["criterion_status"] == "met"
        (summary,) = [item for item in envelope.findings if item.type == "vendor_screen_summary"]
        assert summary.payload["screen_result"] == "flagged"


@pytest.mark.asyncio
async def test_coverage_replay_uses_one_call_and_expiry_uses_zero(tmp_path: Path) -> None:
    replay = ReplayTransport.load(FIXTURE)
    assert replay.remaining == 1
    assert_coverage_keeps_numeric_check(
        *await run_coverage(tmp_path, gateway_over(replay, "cloud"))
    )
    assert replay.remaining == 0


@pytest.mark.asyncio
async def test_wrong_policy_line_cannot_be_inferred_from_the_model(tmp_path: Path) -> None:
    server = FakeOpenAIServer().script(coverage_reply("auto"))
    result, _ = await run_coverage(tmp_path, gateway_over(server.transport(), "cloud"))
    assert not result.errors
    assert all(item.type != "coverage_term_issue" for item in result.findings)
    (numeric,) = [item for item in result.findings if item.type == "criterion_result"]
    assert numeric.payload["criterion_status"] == "met"


async def record() -> None:
    transport = RecordingTransport(FakeOpenAIServer().script(coverage_reply()).transport())
    with TemporaryDirectory(prefix="amber-pq-") as directory:
        assert_coverage_keeps_numeric_check(
            *await run_coverage(Path(directory), gateway_over(transport, "cloud"))
        )
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    transport.save(FIXTURE, specialist="prequal", name="coverage")


if __name__ == "__main__" and sys.argv[1:] == ["--record"]:
    asyncio.run(record())


@pytest.mark.asyncio
async def test_per_project_aggregate_remains_a_coverage_claim(tmp_path: Path) -> None:
    transport = RecordingTransport(FakeOpenAIServer().transport())
    result, _ = await run_coverage(tmp_path, gateway_over(transport, "cloud"), per_project=True)
    assert not result.errors, result.errors
    (notice,) = [finding for finding in result.findings if finding.type == "coverage_term_issue"]
    assert notice.payload["issue"] == "per_project_aggregate_claimed"
    assert notice.confidence.kind == "judgment"
    assert notice.payload["policy_line"] == "gl"
    assert any(item.reason_code == "COVERAGE_TERM" for item in result.open_items)
    (limit,) = [finding for finding in result.findings if finding.type == "criterion_result"]
    assert limit.payload["criterion_status"] == "met"
    assert not transport.interactions


@pytest.mark.asyncio
@pytest.mark.parametrize("stated_project", ["P-1", "P-2"])
async def test_only_a_mismatched_project_id_flags_description(
    tmp_path: Path, stated_project: str
) -> None:
    transport = RecordingTransport(FakeOpenAIServer().transport())
    result, _ = await run_coverage(
        tmp_path, gateway_over(transport, "cloud"), stated_project=stated_project
    )
    assert not result.errors, result.errors
    notices = [finding for finding in result.findings if finding.type == "coverage_term_issue"]
    if stated_project == "P-2":
        (notice,) = notices
        assert notice.payload["issue"] == "description_mismatch"
        assert any(
            item.quote == stated_project
            and item.verified
            and item.evidence_id in notice.evidence_ids
            for item in result.evidence
        )
        assert any(item.reason_code == "COVERAGE_TERM" for item in result.open_items)
    else:
        assert not notices
    (limit,) = [finding for finding in result.findings if finding.type == "criterion_result"]
    assert limit.payload["criterion_status"] == "met"
    assert not transport.interactions
