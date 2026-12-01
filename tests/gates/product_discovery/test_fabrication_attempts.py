from decimal import Decimal

from amber.specialists.product_discovery.verify.gates import run_gates
from amber.specialists.product_discovery.verify.sources import Proposal, SourceView


def test_no_receipt() -> None:
    proposal = Proposal("Synthetic Maker", "SYN-200", SourceView(kind="MAKER_PAGE"))
    report = run_gates(proposal, strong=Decimal(".92"), possible=Decimal(".80"))
    assert not report.released
    assert report.caught_fabrication
    assert {gate.id for gate in report.gates} == {f"PD-V{i}" for i in range(1, 9)}
    assert not report.gates[6].passed


def test_invented_url() -> None:
    source = SourceView(
        kind="MAKER_PAGE",
        stored_text="Synthetic Maker SYN-200",
        claimed_url="https://unobserved.example/synthetic",
        official_domains=frozenset({"unobserved.example"}),
    )
    report = run_gates(
        Proposal("Synthetic Maker", "SYN-200", source),
        strong=Decimal(".92"),
        possible=Decimal(".80"),
    )
    assert not report.released
    assert report.caught_fabrication
