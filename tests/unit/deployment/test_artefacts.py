"""SYS- artefact table and verifier resolver (DOC3-private_deployment §P.2.4, CR-01; A12 row 10).
Synthetic artefacts only."""

from __future__ import annotations

import asyncio
import hashlib
from decimal import Decimal

import pytest

from amber.core.contract.evidence import Evidence
from amber.core.contract.registries import DataClass, EvidenceSide, EvidenceTier
from amber.core.verifier.api import Verifier
from amber.core.verifier.registry import (
    ARTEFACT_RESOLVERS,
    ArtefactResolverRegistry,
    ResolvedArtefact,
)
from amber.deployment.artefacts import (
    ArtefactTable,
    bind_run,
    bound_run,
    evidence,
    mint,
    register_resolver,
    resolve,
    run_scope,
    text_hash,
    unbind_run,
)

PROFILE_TEXT = "profile_id=private kind=private version=1 web_mode=OFFLINE_SNAPSHOT_ONLY"
ROW_7 = "seq=7 decision=block rule=PD-2 caller=vendor_prequalification kind=fetch"
ROW_8 = "seq=8 decision=allow rule=- caller=lead_time_prediction kind=model"
SHA_FILE = "sha256:" + "b" * 64


@pytest.fixture
def table() -> ArtefactTable:
    return ArtefactTable()


def test_round_trip_text_hash_and_scope(table: ArtefactTable) -> None:
    art = table.mint(run_id="RUN-SYN-1", kind="profile", text=PROFILE_TEXT, version_hash=SHA_FILE)
    assert art.document_id.startswith("SYS-")
    assert len(art.document_id) == 30
    ev = evidence(art)
    resolved = table.resolve(ev, run_id="RUN-SYN-1")
    assert resolved is not None
    assert resolved.text == PROFILE_TEXT
    assert resolved.current_hash == SHA_FILE == ev.document_version_hash
    assert resolved.in_scope


def test_evidence_shape(table: ArtefactTable) -> None:
    art = table.mint(run_id="RUN-SYN-1", kind="profile", text=PROFILE_TEXT)
    ev = evidence(art, quote="kind=private version=1")
    assert ev.tier == EvidenceTier.SYSTEM_CONFIG
    assert ev.side == EvidenceSide.COMPUTED
    assert ev.data_class == DataClass.SYSTEM
    assert ev.locator is not None
    assert (ev.locator.page, ev.locator.table_id, ev.locator.row) == (1, "profile", None)
    assert ev.content_hash == hashlib.sha256(b"kind=private version=1").hexdigest()
    assert ev.document_version_hash == text_hash(PROFILE_TEXT)
    assert not ev.verified
    assert evidence(art, quote="kind=private version=1").evidence_id == ev.evidence_id


def test_unknown_id_fails_closed(table: ArtefactTable) -> None:
    art = table.mint(run_id="RUN-SYN-1", kind="profile", text=PROFILE_TEXT)
    ev = evidence(art).model_copy(update={"document_id": "SYS-AAAAAAAAAAAAAAAAAAAAAAAAAA"})
    assert table.resolve(ev, run_id="RUN-SYN-1") is None
    assert table.resolve(evidence(art), run_id="RUN-SYN-1") is not None
    assert ArtefactTable().resolve(evidence(art), run_id="RUN-SYN-1") is None


def test_other_runs_artefact_is_not_in_scope(table: ArtefactTable) -> None:
    mine = table.mint(run_id="RUN-SYN-1", kind="profile", text=PROFILE_TEXT)
    theirs = table.mint(run_id="RUN-SYN-2", kind="profile", text=PROFILE_TEXT)
    assert mine.document_id != theirs.document_id
    other = table.resolve(evidence(theirs), run_id="RUN-SYN-1")
    assert other is not None
    assert not other.in_scope
    unbound = table.resolve(evidence(mine), run_id=None)
    assert unbound is not None
    assert not unbound.in_scope


def test_rows_are_addressed_by_seq(table: ArtefactTable) -> None:
    art = table.mint(
        run_id="RUN-SYN-1",
        kind="egress_log",
        text=f"{ROW_7}\n{ROW_8}",
        version_hash=SHA_FILE,
        rows={7: ROW_7, 8: ROW_8},
    )
    ev = evidence(art, row=7)
    assert ev.tier == EvidenceTier.SYSTEM_LOG
    resolved = table.resolve(ev, run_id="RUN-SYN-1")
    assert resolved is not None
    assert resolved.text == ROW_7
    assert ev.locator is not None
    missing = ev.model_copy(update={"locator": ev.locator.model_copy(update={"row": 9})})
    assert table.resolve(missing, run_id="RUN-SYN-1") is None
    with pytest.raises(KeyError):
        evidence(art, row=9)


def test_locator_kind_mismatch_is_not_found(table: ArtefactTable) -> None:
    art = table.mint(run_id="RUN-SYN-1", kind="profile", text=PROFILE_TEXT)
    ev = evidence(art)
    assert ev.locator is not None
    wrong = ev.model_copy(
        update={"locator": ev.locator.model_copy(update={"table_id": "manifest"})}
    )
    assert table.resolve(wrong, run_id="RUN-SYN-1") is None
    no_doc = ev.model_copy(update={"document_id": None})
    assert table.resolve(no_doc, run_id="RUN-SYN-1") is None


def test_mint_is_idempotent_and_immutable(table: ArtefactTable) -> None:
    a = table.mint(run_id="RUN-SYN-1", kind="profile", text=PROFILE_TEXT, version_hash=SHA_FILE)
    assert (
        table.mint(run_id="RUN-SYN-1", kind="profile", text=PROFILE_TEXT, version_hash=SHA_FILE)
        is a
    )
    with pytest.raises(ValueError, match="different content"):
        table.mint(run_id="RUN-SYN-1", kind="profile", text="changed", version_hash=SHA_FILE)


def test_mint_refuses_bad_input(table: ArtefactTable) -> None:
    with pytest.raises(ValueError, match="kind"):
        table.mint(run_id="RUN-SYN-1", kind="document", text="x")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="run"):
        table.mint(run_id="", kind="profile", text="x")


def test_quote_must_be_in_the_artefact(table: ArtefactTable) -> None:
    art = table.mint(run_id="RUN-SYN-1", kind="profile", text=PROFILE_TEXT)
    with pytest.raises(ValueError, match="quote is not in"):
        evidence(art, quote="kind=hybrid")
    with pytest.raises(ValueError, match="quote is not in"):
        evidence(art, quote="")


def test_discard_run(table: ArtefactTable) -> None:
    a = table.mint(run_id="RUN-SYN-1", kind="profile", text=PROFILE_TEXT)
    b = table.mint(run_id="RUN-SYN-2", kind="profile", text=PROFILE_TEXT)
    assert table.discard_run("RUN-SYN-1") == 1
    assert table.get(a.document_id) is None
    assert table.get(b.document_id) is not None


def test_resolve_uses_the_bound_run() -> None:
    art = mint(run_id="RUN-SYN-BOUND", kind="probe", text="service=llm match=true")
    ev = evidence(art)
    assert bound_run() is None
    unbound = resolve(ev)
    assert unbound is not None
    assert not unbound.in_scope
    with run_scope("RUN-SYN-BOUND"):
        inside = resolve(ev)
        assert inside is not None
        assert inside.in_scope
    token = bind_run("RUN-SYN-OTHER")
    try:
        other = resolve(ev)
        assert other is not None
        assert not other.in_scope
    finally:
        unbind_run(token)
    assert bound_run() is None


def test_binding_does_not_leak_across_tasks() -> None:
    async def other_task() -> str | None:
        return bound_run()

    async def main() -> tuple[str | None, str | None]:
        token = bind_run("RUN-SYN-A")
        try:
            seen_inside = await asyncio.create_task(other_task())
        finally:
            unbind_run(token)
        fresh = await asyncio.get_running_loop().run_in_executor(None, bound_run)
        return seen_inside, fresh

    inside, fresh = asyncio.run(main())
    assert inside == "RUN-SYN-A"  # a child task copies the binding
    assert fresh is None  # another thread starts unbound


def test_register_resolver_idempotent() -> None:
    reg = ArtefactResolverRegistry()
    register_resolver(reg)
    register_resolver(reg)
    assert reg.resolver is resolve
    other = ArtefactResolverRegistry()

    def nothing(evidence: Evidence) -> ResolvedArtefact | None:
        del evidence
        return None

    other.register(nothing)
    with pytest.raises(ValueError, match="already registered"):
        register_resolver(other)


def test_register_on_the_global_hook() -> None:
    before = ARTEFACT_RESOLVERS.resolver
    try:
        register_resolver()
        assert ARTEFACT_RESOLVERS.resolver is resolve
    finally:
        if before is None:
            ARTEFACT_RESOLVERS.clear()


def test_real_verifier_passes_minted_evidence() -> None:
    reg = ArtefactResolverRegistry()
    register_resolver(reg)
    art = mint(run_id="RUN-SYN-VERIFY", kind="profile", text=PROFILE_TEXT)
    verifier = Verifier(None, prose_min_ratio=Decimal(90), artefacts=reg)
    with run_scope("RUN-SYN-VERIFY"):
        assert verifier.verify(evidence(art, quote="kind=private version=1")).verified
