import pytest
from pydantic import ValidationError

from amber.core.contract.tasks.prequal import RegistryRef, VendorIdentifiers


def test_registry_identifiers_round_trip() -> None:
    identifiers = VendorIdentifiers(
        registry_refs=[RegistryRef(scheme="LICENCE", jurisdiction="us_va", number="SYN-001")],
        ein_last4="0010",
    )
    assert VendorIdentifiers.model_validate_json(identifiers.model_dump_json()) == identifiers


def test_registry_identifiers_reject_invalid_values() -> None:
    with pytest.raises(ValidationError, match="jurisdiction"):
        RegistryRef(scheme="SOS", jurisdiction="US-VA", number="SYN-001")
    with pytest.raises(ValidationError, match="uei"):
        VendorIdentifiers(uei="invalid")
    with pytest.raises(ValidationError, match="Extra inputs"):
        VendorIdentifiers.model_validate({"vendor_id": "SYN-001"})
