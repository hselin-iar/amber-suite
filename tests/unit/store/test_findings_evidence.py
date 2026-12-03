"""`ctx.findings.evidence` (CR-DOC3-reviewer_challenger-02): the evidence a finding cites, read
through the run's ScopeGuard: another scope raises, price quotes are redacted, an unknown id is a
KeyError. `FindingReader` itself is unchanged, so a reader without `evidence` stays valid."""

from __future__ import annotations

import pytest

from amber.core.contract.envelope import Access
from amber.core.contract.finding import Finding
from amber.core.contract.registries import DataClass
from amber.core.specialist import FindingEvidenceReader, FindingReader
from amber.core.store import (
    REDACTED,
    EvidenceRepo,
    FindingRepo,
    ResultRepo,
    ScopeGuard,
    ScopeViolation,
    Store,
)
from amber.core.wiring import GuardedFindings
from tests.unit.store.conftest import make_envelope, make_evidence, make_finding

OWNER = "S-OWNER"
CANARY = "USD 9,104,550.00-CANARY-EV"


def _reader(store: Store, scopes: set[str], *, price_view: bool) -> GuardedFindings:
    guard = ScopeGuard.for_run(scopes, Access(roles=["engineer"], price_view=price_view))
    return GuardedFindings(FindingRepo(store), guard, evidence_repo=EvidenceRepo(store))


async def _plant(store: Store) -> tuple[Finding, str, str]:
    plain = make_evidence("Delivery 14 weeks ARO", document_id="DOC-2")
    price = make_evidence(CANARY, data_class=DataClass.PRICE)
    finding = make_finding("test.delivery", "line-1", [plain, price], payload={"weeks": 14})
    guard = ScopeGuard.for_run({OWNER}, Access(roles=["estimator"], price_view=True))
    await ResultRepo(store).save(guard, OWNER, make_envelope([finding], [plain, price]))
    return finding, plain.evidence_id, price.evidence_id


@pytest.mark.asyncio
async def test_evidence_of_a_finding_is_readable_in_scope(store: Store) -> None:
    finding, plain_id, _ = await _plant(store)
    reader = _reader(store, {OWNER}, price_view=False)
    assert isinstance(reader, FindingEvidenceReader)
    got = [reader.evidence(e) for e in reader.get(finding.finding_id).evidence_ids]
    assert got[0].evidence_id == plain_id
    assert got[0].quote == "Delivery 14 weeks ARO"
    assert got[0].document_id == "DOC-2"


@pytest.mark.asyncio
async def test_evidence_redacts_price_without_price_view(store: Store) -> None:
    _, _, price_id = await _plant(store)
    assert _reader(store, {OWNER}, price_view=False).evidence(price_id).quote == REDACTED
    assert _reader(store, {OWNER}, price_view=True).evidence(price_id).quote == CANARY


@pytest.mark.asyncio
async def test_evidence_of_another_scope_raises(store: Store) -> None:
    _, plain_id, _ = await _plant(store)
    with pytest.raises(ScopeViolation):
        _reader(store, {"S-OTHER"}, price_view=True).evidence(plain_id)


@pytest.mark.asyncio
async def test_unknown_or_unwired_evidence_is_a_key_error(store: Store) -> None:
    _, plain_id, _ = await _plant(store)
    with pytest.raises(KeyError):
        _reader(store, {OWNER}, price_view=False).evidence("EV-NOT-THERE")
    guard = ScopeGuard.for_run({OWNER}, Access(roles=["engineer"], price_view=False))
    with pytest.raises(KeyError):
        GuardedFindings(FindingRepo(store), guard).evidence(plain_id)


def test_finding_reader_is_unchanged() -> None:
    """Additive: a reader with only `get`/`for_result` is still a FindingReader, and is not a
    FindingEvidenceReader (a specialist treats it as "evidence not readable")."""

    class Bare:
        def get(self, finding_id: str) -> Finding:
            raise KeyError(finding_id)

        def for_result(self, result_id: str) -> list[Finding]:
            return []

    assert isinstance(Bare(), FindingReader)
    assert not isinstance(Bare(), FindingEvidenceReader)
