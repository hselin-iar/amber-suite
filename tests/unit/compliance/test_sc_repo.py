"""Step B4 repo tests: SQLite WAL migrations (`b4_sc_store`) and scoped compliance repos."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect

from amber.core.contract import Access
from amber.core.store import ScopeGuard, ScopeViolation, open_store, sqlite_url
from amber.core.store.schema import metadata
from amber.specialists.compliance.models import (
    ClaimDraft,
    ClaimRecord,
    DeclarationDraft,
    Identity,
    RequirementDraft,
    RequirementRecord,
)
from amber.specialists.compliance.store import (
    ClaimRepo,
    DeclarationRepo,
    RequirementRepo,
    RequirementSetRec,
    RequirementSetRepo,
)


def _no_example(obj: object, name: str | None, type_: str, *_: object) -> bool:
    tname = name if type_ == "table" else getattr(getattr(obj, "table", None), "name", "")
    return not str(tname).startswith("example_")


@pytest.mark.asyncio
async def test_compliance_store_repos_and_wal_migration(tmp_path: Path) -> None:
    store = await open_store(sqlite_url(tmp_path / "compliance.db"))
    created_at = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    guard = ScopeGuard.for_run(["SCOPE-1"], Access(roles=["submittal_reviewer"], price_view=False))
    try:
        with store.read() as conn:
            assert conn.exec_driver_sql("PRAGMA journal_mode").scalar_one() == "wal"
            assert (
                compare_metadata(
                    MigrationContext.configure(conn, opts={"include_object": _no_example}),
                    metadata,
                )
                == []
            )
            names = set(inspect(conn).get_table_names())
            assert {
                "compliance_requirement_set",
                "compliance_requirement",
                "compliance_claim",
                "compliance_declaration",
            } <= names

        set_repo = RequirementSetRepo(store)
        req_repo = RequirementRepo(store)
        claim_repo = ClaimRepo(store)
        decl_repo = DeclarationRepo(store)

        rset = RequirementSetRec(
            requirement_set_id="RS-SYN-1",
            result_id="RES-BUILD-1",
            source_doc_hashes={"DOC-SPEC": "sha256:spec1"},
            precedence_hash="sha256:prec",
            dictionary_version="dict-v1",
            rule_pack_version="rp-v1",
            equipment_class="generator_diesel",
            item_id="IT-1",
            freshness="fresh",
            created_at=created_at,
        )
        await set_repo.save(rset, guard=guard, scope_id="SCOPE-1")
        assert set_repo.get(guard, "SCOPE-1", "RS-SYN-1") == rset
        assert set_repo.find_in_scopes(guard, ["SCOPE-1"], "RS-SYN-1") == ("SCOPE-1", rset)

        req = RequirementRecord(
            requirement_id="REQ-263215-2.1-PWR-01",
            requirement_set_id="RS-SYN-1",
            draft=RequirementDraft(
                source_kind="spec_part2",
                section="26 32 15",
                article="2.1",
                span_evidence_id="EV-REQ-1",
                term="rated_output_power",
                parameter="rated_output_power",
                operator="ge",
                value=Decimal("2000"),
                unit="kW",
                obligation_word="shall",
            ),
            obligation="required",
            safety_class=False,
            must_check=True,
            status="active",
            canonical_unit="kW",
            normalized_value=Decimal("2000"),
        )
        await req_repo.save_many(guard, "SCOPE-1", [req], finding_ids={req.requirement_id: "F-1"})
        loaded_reqs = req_repo.list_for_set(guard, "SCOPE-1", "RS-SYN-1")
        assert [r.model_dump(mode="json") for r in loaded_reqs] == [req.model_dump(mode="json")]

        claim = ClaimRecord(
            claim_id="CL-SYN-1",
            draft=ClaimDraft(
                document_id="DOC-SUB-1",
                evidence_id="EV-CLM-1",
                document_type="SD-03",
                identity=Identity(maker="Cat", model="3516C", options=[], serial=None),
                parameter="rated_output_power",
                value=Decimal("2000"),
                unit="kW",
            ),
            evidence_rank=1,
            evidence_tier="document_text",
            admissible=True,
            inadmissible_reason=None,
            extraction_route="text",
            agreement=Decimal("1"),
            normalized_value=Decimal("2000"),
            canonical_unit="kW",
            unverified=False,
        )
        await claim_repo.save_many(
            guard,
            "SCOPE-1",
            "RES-SUB-1",
            {"DOC-SUB-1": "sha256:sub1"},
            [claim],
        )
        assert [
            c.model_dump(mode="json")
            for c in claim_repo.list_for_result(guard, "SCOPE-1", "RES-SUB-1")
        ] == [claim.model_dump(mode="json")]
        assert [
            c.model_dump(mode="json")
            for c in claim_repo.list_for_document(guard, "SCOPE-1", "DOC-SUB-1")
        ] == [claim.model_dump(mode="json")]

        decl = DeclarationDraft(
            document_id="DOC-TR-1",
            evidence_id="EV-DECL-1",
            requirement_ids=[req.requirement_id],
            mapping_basis="explicit_article_ref",
        )
        await decl_repo.save_many(guard, "SCOPE-1", "RES-SUB-1", {"DC-SYN-1": decl})
        loaded_decls = decl_repo.list_for_result(guard, "SCOPE-1", "RES-SUB-1")
        assert loaded_decls["DC-SYN-1"][1].requirement_ids == [req.requirement_id]

        await set_repo.set_freshness(guard, "SCOPE-1", "RS-SYN-1", "stale")
        loaded_after = set_repo.get(guard, "SCOPE-1", "RS-SYN-1")
        assert loaded_after is not None
        assert loaded_after.freshness == "stale"

        with pytest.raises(ScopeViolation):
            set_repo.get(guard, "SCOPE-OTHER", "RS-SYN-1")
        with pytest.raises(ScopeViolation):
            await req_repo.save_many(guard, "SCOPE-OTHER", [req])
    finally:
        await store.stop()
        store.close()
