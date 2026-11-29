from amber.core.contract.tasks.vendor_discovery import IdentityStatus
from amber.specialists.vendor_discovery.mint import MintBlocked, MintPlan, plan_mint


def test_mint_reuses_id_when_a_higher_priority_identifier_arrives() -> None:
    sos = ("SOS", "us_va", "SYN-SOS")
    uei = ("UEI", "", "SYN-UEI")
    owners: dict[tuple[str, str, str], str] = {uei: "CMP-SYN"}
    result = plan_mint(
        IdentityStatus.REGISTRY_MATCHED,
        [sos, uei],
        unresolved_match=False,
        lookup=owners.get,
        resolve_id=lambda company: [company],
        exists=lambda _: False,
    )
    assert result == MintPlan("CMP-SYN", False, (sos,))


def test_mint_never_merges_existing_companies() -> None:
    sos = ("SOS", "us_va", "SYN-SOS")
    uei = ("UEI", "", "SYN-UEI")
    owners: dict[tuple[str, str, str], str] = {uei: "CMP-SYN-2", sos: "CMP-SYN-1"}
    result = plan_mint(
        IdentityStatus.REGISTRY_MATCHED,
        [sos, uei],
        unresolved_match=False,
        lookup=owners.get,
        resolve_id=lambda company: [company],
        exists=lambda _: False,
    )
    assert result == MintBlocked("possible_duplicate", ("CMP-SYN-1", "CMP-SYN-2"))
