"""Egress manifests: loader, registry and the PD-2 manifest match (DOC3-private_deployment §P.3.1).

`config/egress_manifests/<caller>.yaml` holds one `EgressManifest` per caller. A call is
permitted when `(caller, kind, purpose, destination_ref)` matches an entry and every field path
it sends is declared: exactly, or under a `prefix.*` entry, which covers any path that starts
with `prefix.`.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from amber.core.contract.tasks.deployment import CallIntent, EgressManifest
from amber.deployment.config import config_hash, load_manifest_file
from amber.deployment.models import ManifestMatch


def manifest_hash(manifest: EgressManifest) -> str:
    return config_hash(manifest)


def path_declared(path: str, declared: Iterable[str]) -> bool:
    """`path` equals a declared path, or a declared `prefix.*` covers it."""
    for entry in declared:
        if entry.endswith(".*"):
            if path.startswith(entry[:-1]):
                return True
        elif path == entry:
            return True
    return False


@dataclass(frozen=True)
class ManifestRegistry:
    manifests: Mapping[str, EgressManifest]
    hashes: Mapping[str, str]

    @classmethod
    def of(cls, manifests: Iterable[EgressManifest]) -> ManifestRegistry:
        by_caller: dict[str, EgressManifest] = {}
        for manifest in manifests:
            if manifest.specialist_id in by_caller:
                raise ValueError(f"two manifests for caller {manifest.specialist_id}")
            by_caller[manifest.specialist_id] = manifest
        return cls(
            manifests=MappingProxyType(by_caller),
            hashes=MappingProxyType({c: manifest_hash(m) for c, m in by_caller.items()}),
        )

    def permits(
        self, intent: CallIntent, *, destination_ref: str | None = None
    ) -> ManifestMatch | None:
        """The matching entry, or None (PD-2 `NOT_IN_MANIFEST`). `destination_ref` is the
        AllowEntry id the guard resolved for an external destination; a local destination
        (`local:<svc>`) is its own ref. A `socket` call is never in a manifest."""
        manifest = self.manifests.get(intent.caller)
        if manifest is None:
            return None
        ref = destination_ref if destination_ref is not None else intent.destination
        for entry in manifest.entries:
            if (
                entry.kind == intent.call_kind
                and entry.purpose == intent.purpose
                and entry.destination_ref == ref
                and all(path_declared(p, entry.fields_sent) for p in intent.field_paths)
            ):
                return ManifestMatch(
                    caller=intent.caller, entry=entry, manifest_hash=self.hashes[intent.caller]
                )
        return None


def load_manifests(directory: Path) -> ManifestRegistry:
    return ManifestRegistry.of(
        load_manifest_file(path) for path in sorted(directory.glob("*.yaml"))
    )
