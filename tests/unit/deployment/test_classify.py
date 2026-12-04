"""classify.py (DOC3-private_deployment §P.2.6, §P.11): registry lookup, PD-4, free text, the
TraceBlob mapping, and ambiguity resolving to confidential. Synthetic registry rows only."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from amber.deployment.classify import POLICY_ORDER, TRACE_ORDER, classify
from amber.deployment.config import ClassPolicy, ClassRegistry

REGISTRY = ClassRegistry.model_validate(
    {
        "version": "syn-1",
        "basis": "synthetic",
        "rows": {
            "project.name": {"policy_class": "public", "basis": "synthetic"},
            "project.*": {"policy_class": "internal", "basis": "synthetic"},
            "project.bids.*": {"policy_class": "confidential", "basis": "synthetic"},
            "project.bids.total": {
                "policy_class": "confidential",
                "price": True,
                "basis": "synthetic",
            },
            "spec.section": {"policy_class": "public", "basis": "synthetic"},
        },
    }
)
POLICY = ClassPolicy(registry_version="syn-1", free_text_doc_types=["spec", "rfi"])
PATHS = [
    "project",
    "project.name",
    "project.site",
    "project.bids",
    "project.bids.vendor",
    "project.bids.total",
    "spec",
    "spec.section",
    "unknown.field",
]


def _classify(paths: list[str], doc_types: list[str] | None = None):
    return classify(paths, doc_types or [], registry=REGISTRY, policy=POLICY)


def test_classify_registry() -> None:
    assert _classify(["project.name"]).policy_class == "public"
    assert _classify(["project.site"]).policy_class == "internal"
    assert _classify(["project.bids.vendor"]).policy_class == "confidential"
    # exact key wins over a subtree key, the longest subtree wins over a shorter one
    assert _classify(["project.name", "spec.section"]).data_class == "public"
    assert _classify(["project.bids.x.y"]).policy_class == "confidential"


def test_parent_path_takes_the_class_of_its_children() -> None:
    parent = _classify(["project.bids"])
    assert parent.policy_class == "confidential"
    assert parent.data_class == "price"
    registry = ClassRegistry.model_validate(
        {
            "version": "syn-1",
            "basis": "synthetic",
            "rows": {
                "project": {"policy_class": "public", "basis": "synthetic"},
                "project.bids.total": {
                    "policy_class": "confidential",
                    "price": True,
                    "basis": "synthetic",
                },
            },
        }
    )
    result = classify(["project"], [], registry=registry, policy=POLICY)
    assert result.policy_class == "confidential"
    assert result.data_class == "price"
    sibling = classify(["projectx"], [], registry=registry, policy=POLICY)
    assert sibling.policy_class == "unclassified"
    # a parent with no row of its own stays unclassified, but a price row under it keeps `price`
    price_only = ClassRegistry.model_validate(
        {
            "version": "syn-1",
            "basis": "synthetic",
            "rows": {
                "bid.total": {"policy_class": "confidential", "price": True, "basis": "synthetic"}
            },
        }
    )
    unrowed = classify(["bid"], [], registry=price_only, policy=POLICY)
    assert unrowed.policy_class == "unclassified"
    assert unrowed.unclassified_paths == ["bid"]
    assert unrowed.data_class == "price"


def test_unknown_field_is_unclassified() -> None:
    result = _classify(["project.name", "unknown.field", "project"])
    assert result.policy_class == "unclassified"
    assert result.unclassified_paths == ["project", "unknown.field"]
    # `project` has no row of its own but carries project.bids.total (price) below it
    assert result.data_class == "price"
    only_unknown = _classify(["unknown.field"])
    assert only_unknown.data_class == "vendor_confidential"


def test_free_text_doc_types() -> None:
    listed = _classify(["project.name"], ["spec"])
    assert listed.policy_class == "unclassified"
    assert listed.unclassified_paths == ["doc:spec"]
    unlisted = _classify([], ["drawing_notes"])
    assert unlisted.policy_class == "unclassified"
    assert unlisted.unclassified_paths == ["doc:drawing_notes"]


@pytest.mark.parametrize(
    ("paths", "data_class"),
    [
        (["project.name"], "public"),
        (["project.site"], "internal"),
        (["project.bids.vendor"], "vendor_confidential"),
        (["project.bids.total"], "price"),
        (["project.bids.total", "project.bids.vendor"], "price"),
        (["project.site", "unknown.field"], "vendor_confidential"),
        (["project.bids.total", "unknown.field"], "price"),
    ],
)
def test_mapping_to_trace_data_class(paths: list[str], data_class: str) -> None:
    assert _classify(paths).data_class == data_class


def test_ambiguity_resolves_to_confidential() -> None:
    for result in (_classify(["unknown.field"]), _classify([], ["spec"]), _classify([])):
        assert result.policy_class == "unclassified"
        assert POLICY_ORDER[result.policy_class] > POLICY_ORDER["confidential"]
        assert TRACE_ORDER[result.data_class] >= TRACE_ORDER["vendor_confidential"]


def test_registry_version_must_match() -> None:
    other = ClassPolicy(registry_version="syn-2", free_text_doc_types=[])
    with pytest.raises(ValueError, match="versions differ"):
        classify(["project.name"], [], registry=REGISTRY, policy=other)


@given(
    base=st.lists(st.sampled_from(PATHS), min_size=1, max_size=4),
    extra=st.sampled_from(PATHS),
    docs=st.lists(st.sampled_from(["spec", "rfi", "memo"]), max_size=1),
)
def test_adding_a_field_never_lowers_the_class(
    base: list[str], extra: str, docs: list[str]
) -> None:
    before = _classify(base, docs)
    after = _classify([*base, extra], docs)
    assert POLICY_ORDER[after.policy_class] >= POLICY_ORDER[before.policy_class]
    assert TRACE_ORDER[after.data_class] >= TRACE_ORDER[before.data_class]
