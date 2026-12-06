"""Verify product_discovery committed local-safe flat schemas match code cleanly."""

from amber.specialists.product_discovery.tools import flat_schemas, write_local_schemas


def test_product_discovery_local_safe_schemas_are_up_to_date() -> None:
    schemas = flat_schemas()
    assert len(schemas) == 6
    assert write_local_schemas(check=True) == []
