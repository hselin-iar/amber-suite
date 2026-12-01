import json
from datetime import date
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

import pytest

from amber.specialists.vendor_discovery.adapters.snapshot import (
    DiscoveryIndex,
    RegistryColumns,
    load_registry_snapshot,
)
from amber.specialists.vendor_discovery.domain.linkage import LinkageRow, block_keys, score_blocked

ROOT = Path(__file__).resolve().parents[3]


def test_snapshot_hash_as_of_and_coverage() -> None:
    path = ROOT / "fixtures/vendor_discovery/synthetic_registry.csv"
    columns = RegistryColumns.from_file(
        ROOT / "config/vendor_discovery/registry_columns/synthetic.yaml"
    )
    today = date(2026, 11, 29)
    digest = "sha256:" + sha256(path.read_bytes()).hexdigest()
    snapshot = load_registry_snapshot(
        path,
        columns,
        snapshot_id="SYN-OFFLINE",
        as_of=today,
        today=today,
        content_hash=digest,
    )
    assert snapshot.coverage_note == columns.coverage_note
    assert DiscoveryIndex(snapshot).lookup("postal_code", "23220")[0].record_ref == "SYN-VD-001"
    with pytest.raises(ValueError, match="hash"):
        load_registry_snapshot(
            path,
            columns,
            snapshot_id="SYN-OFFLINE",
            as_of=today,
            today=today,
            content_hash="sha256:other",
        )
    with pytest.raises(ValueError, match="newer"):
        load_registry_snapshot(
            path,
            columns,
            snapshot_id="SYN-OFFLINE",
            as_of=date(2026, 11, 30),
            today=today,
            content_hash=digest,
        )


def test_linkage_is_blocked_and_fixed() -> None:
    left = LinkageRow("SYN-L", None, None, None, "synthetic|232")
    right = LinkageRow("SYN-R", None, None, None, "synthetic|232")
    unrelated = LinkageRow("SYN-X", None, None, None, "unrelated|123")
    settings = json.loads((ROOT / "config/vendor_discovery/splink_settings.json").read_bytes())
    assert block_keys(left) == block_keys(right)
    (result,) = score_blocked([left], [right, unrelated], settings)
    assert result[:2] == ("SYN-L", "SYN-R")
    assert abs(result[2] - Decimal("0.5")) < Decimal("0.00001")
