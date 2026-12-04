"""Payload classification for the egress guard (DOC3-private_deployment §P.2.6, §P.3.2 step 5).

`classify(field_paths, doc_types)` looks each path up in the class registry: an exact key first,
then the longest `prefix.*` subtree key; a path also takes the class of every row below it (a
parent object carries its children). Ambiguity resolves to confidential, never lower:
- a path with no row is `unclassified` (PD-4; the guard treats it as confidential, PD-3);
- document text is free text, so every doc type is `unclassified` (`doc:<type>` in
  `unclassified_paths`), whether or not `free_text_doc_types` lists it;
- an empty description (no field paths, no doc types) is `unclassified`: the payload's content
  is unknown.
Payload policy class = max over fields (public < internal < confidential; any unclassified field
makes it `unclassified`). TraceBlob class mapping (§P.2.6): public -> public, internal ->
internal, confidential + `price` -> price, confidential otherwise and unclassified ->
vendor_confidential; max order public < internal < vendor_confidential < price (price is served
only with `price_view`).
"""

from __future__ import annotations

from collections.abc import Sequence

from amber.core.contract.tasks.deployment import Classification, PolicyClass, TraceDataClass
from amber.deployment.config import ClassPolicy, ClassRegistry, ClassRow

POLICY_ORDER: dict[PolicyClass, int] = {
    "public": 0,
    "internal": 1,
    "confidential": 2,
    "unclassified": 3,
}
TRACE_ORDER: dict[TraceDataClass, int] = {
    "public": 0,
    "internal": 1,
    "vendor_confidential": 2,
    "price": 3,
}


def lookup(path: str, registry: ClassRegistry) -> ClassRow | None:
    """Exact key first, then the longest `prefix.*` key whose prefix (with its dot) starts
    `path`."""
    row = registry.rows.get(path)
    if row is not None:
        return row
    best: tuple[int, ClassRow] | None = None
    for key, candidate in registry.rows.items():
        subtree = key.endswith(".*") and path.startswith(key[:-1])
        if subtree and (best is None or len(key) > best[0]):
            best = (len(key), candidate)
    return best[1] if best else None


def covered_rows(path: str, registry: ClassRegistry) -> list[ClassRow]:
    """Rows for data a path can carry: its own row (`lookup`) plus every row at or below it
    (a key that, without `.*`, equals the path or starts with `path.`). Sending a parent object
    sends its children, so the parent is never classed below them. A path with no row of its
    own is still unclassified (the caller checks `lookup`), but its children's rows are returned
    so a price row under it keeps the payload at `price`."""
    own = lookup(path, registry)
    below = [
        row
        for key, row in registry.rows.items()
        if (stem := key.removesuffix(".*")) == path or stem.startswith(path + ".")
    ]
    return [own, *below] if own is not None else below


def trace_class(row: ClassRow) -> TraceDataClass:
    if row.policy_class == "confidential":
        return "price" if row.price else "vendor_confidential"
    return row.policy_class


def classify(
    field_paths: Sequence[str],
    doc_types: Sequence[str],
    *,
    registry: ClassRegistry,
    policy: ClassPolicy,
) -> Classification:
    if policy.registry_version != registry.version:
        raise ValueError("class policy and class registry versions differ")
    unclassified: list[str] = []
    policy_class: PolicyClass = "public"
    data_class: TraceDataClass = "public"
    for path in field_paths:
        if lookup(path, registry) is None:
            unclassified.append(path)
        for row in covered_rows(path, registry):
            if POLICY_ORDER[row.policy_class] > POLICY_ORDER[policy_class]:
                policy_class = row.policy_class
            if TRACE_ORDER[trace_class(row)] > TRACE_ORDER[data_class]:
                data_class = trace_class(row)
    unclassified.extend(f"doc:{doc_type}" for doc_type in doc_types)
    if unclassified or not (field_paths or doc_types):
        policy_class = "unclassified"
        if TRACE_ORDER["vendor_confidential"] > TRACE_ORDER[data_class]:
            data_class = "vendor_confidential"
    return Classification(
        data_class=data_class,
        policy_class=policy_class,
        unclassified_paths=sorted(set(unclassified)),
    )
