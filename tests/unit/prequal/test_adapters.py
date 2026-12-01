from datetime import date
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

import pytest

from amber.specialists.prequal.adapters.base import RegistryAdapter, SnapshotManifest
from amber.specialists.prequal.adapters.index import RegistryIndex, classify_registry_match
from amber.specialists.prequal.adapters.linkage import LinkageRow, candidate_pairs
from amber.specialists.prequal.domain.addresses import normalise_address

ROOT = Path(__file__).resolve().parents[3]


def test_address_normalization() -> None:
    address = normalise_address("123 Main St, Richmond, VA 23220")
    assert address is not None
    assert address.postal_code == "23220"
    assert address.state == "VA"
    assert normalise_address("") is None


def test_synthetic_snapshot_hash_as_of_and_coverage(tmp_path: Path) -> None:
    raw = (ROOT / "fixtures/prequal/synthetic_registry.csv").read_bytes()
    file = tmp_path / "snapshot.csv"
    file.write_bytes(raw)
    adapter = RegistryAdapter.from_file(ROOT / "config/prequal/registry_columns/synthetic.yaml")
    manifest = SnapshotManifest(
        snapshot_id="synthetic-snapshot",
        source_id="synthetic",
        as_of=date(2026, 11, 1),
        content_hash="sha256:" + sha256(raw).hexdigest(),
    )
    snapshot = adapter.load_snapshot(file, manifest, as_of=date(2026, 11, 29))
    assert snapshot.coverage_note == adapter.coverage_note
    with RegistryIndex(snapshot) as index:
        (hit,) = index.lookup("uei", "SYNTHETIC001")
        assert hit.record_ref == "SYN-001"
        assert not index.lookup("uei", "' OR 1=1 --")
    with pytest.raises(ValueError, match="as-of"):
        adapter.load_snapshot(file, manifest, as_of=date(2026, 10, 31))
    file.write_bytes(raw + b"\n")
    with pytest.raises(ValueError, match="hash"):
        adapter.load_snapshot(file, manifest, as_of=date(2026, 11, 29))


def test_name_only_is_never_an_exact_registry_match() -> None:
    assert classify_registry_match(Decimal("0.99"), False, Decimal(".80")) == "possible"
    assert classify_registry_match(Decimal("0.79"), False, Decimal(".80")) == "none"
    assert classify_registry_match(Decimal("0.01"), True, Decimal(".80")) == "exact_identifier"


def test_splink_candidates_are_cross_source_only() -> None:
    pairs = candidate_pairs(
        [LinkageRow("vendor-1", None, "synthetic"), LinkageRow("vendor-2", "EXACT", "other")],
        [
            LinkageRow("record-1", None, "synthetic"),
            LinkageRow("record-2", "EXACT", "different"),
            LinkageRow("record-3", None, "unrelated"),
        ],
        ROOT / "config/prequal/splink_settings.json",
    )
    assert pairs == (("vendor-1", "record-1"), ("vendor-2", "record-2"))
