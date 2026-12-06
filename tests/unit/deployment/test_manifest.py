"""Egress manifests (DOC3-private_deployment §P.3.1, §P.14 M-6): one per caller, PD-2 match."""

from __future__ import annotations

from typing import Any, get_args

import pytest

from amber.core.contract.base import SpecialistId
from amber.core.contract.tasks.deployment import CallIntent, EgressManifest
from amber.deployment.manifest import ManifestRegistry, load_manifests, path_declared
from tests.unit.deployment.dp_helpers import CONFIG, SHA

SHIPPED = load_manifests(CONFIG / "egress_manifests")
REGISTRY = ManifestRegistry.of(
    [
        EgressManifest.model_validate(
            {
                "specialist_id": "vendor_discovery",
                "version": "1.0.0",
                "entries": [
                    {
                        "kind": "fetch",
                        "purpose": "fetch.page",
                        "destination_ref": "syn-registry",
                        "max_class": "public",
                        "fields_sent": ["query.*", "company_name"],
                    },
                    {
                        "kind": "model",
                        "purpose": "llm.chat",
                        "destination_ref": "local:llm",
                        "max_class": "confidential",
                        "fields_sent": [],
                    },
                ],
            }
        )
    ]
)


def _intent(**update: Any) -> CallIntent:
    data: dict[str, Any] = {
        "run_id": "RUN-1",
        "request_id": "REQ-1",
        "correlation_id": "COR-1",
        "project_id": "P-1",
        "scope_id": "S-1",
        "caller": "vendor_discovery",
        "channel": "core.fetch",
        "call_kind": "fetch",
        "destination": "registry.example.invalid:443",
        "purpose": "fetch.page",
        "field_paths": ["query.text", "company_name"],
        "payload_hash": SHA,
        "payload_bytes": 1,
    }
    return CallIntent.model_validate(data | update)


def test_every_specialist_has_manifest() -> None:
    callers = set(SHIPPED.manifests)
    assert set(get_args(SpecialistId)) <= callers
    assert {"coordinator", "eval", "deployment"} <= callers
    assert len(callers) == 12


def test_shipped_manifests_have_hashes() -> None:
    assert set(SHIPPED.hashes) == set(SHIPPED.manifests)
    assert all(h.startswith("sha256:") for h in SHIPPED.hashes.values())


def test_permits_a_declared_call() -> None:
    match = REGISTRY.permits(_intent(), destination_ref="syn-registry")
    assert match is not None
    assert match.entry.purpose == "fetch.page"
    assert match.manifest_hash == REGISTRY.hashes["vendor_discovery"]


@pytest.mark.parametrize(
    ("update", "ref"),
    [
        ({"caller": "bid_leveling"}, "syn-registry"),
        ({"purpose": "search.query"}, "syn-registry"),
        ({"call_kind": "search"}, "syn-registry"),
        ({}, "other-entry"),
        ({"field_paths": ["query.text", "price_total"]}, "syn-registry"),
        ({"field_paths": ["query"]}, "syn-registry"),
        ({"call_kind": "socket"}, "syn-registry"),
    ],
)
def test_permits_refuses_undeclared(update: dict[str, Any], ref: str) -> None:
    assert REGISTRY.permits(_intent(**update), destination_ref=ref) is None


def test_local_destination_is_its_own_ref() -> None:
    intent = _intent(
        channel="core.llm",
        call_kind="model",
        destination="local:llm",
        purpose="llm.chat",
        field_paths=[],
    )
    assert REGISTRY.permits(intent) is not None
    assert REGISTRY.permits(intent.model_copy(update={"field_paths": ["a"]})) is None


def test_subtree_rule() -> None:
    assert path_declared("a.b.c", ["a.*"])
    assert path_declared("a.b", ["a.b"])
    assert not path_declared("a", ["a.*"])
    assert not path_declared("ab.c", ["a.*"])
    assert not path_declared("a.b.c", ["a.b"])


def test_two_manifests_for_one_caller_are_refused() -> None:
    one = next(iter(REGISTRY.manifests.values()))
    with pytest.raises(ValueError, match="two manifests"):
        ManifestRegistry.of([one, one])
