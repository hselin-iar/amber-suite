"""SYS- system artefacts and their verifier resolver (DOC3-private_deployment §P.2.4,
CR-DOC3-private_deployment-01; A12 row 10).

Deployment findings cite system artefacts (an EgressLog segment, a profile or manifest file, a
capture summary, a probe or host-facts file), not documents. A step mints the artefact here with
the canonical text it read and the artefact hash, then cites it with `evidence()`. The verifier
resolves `SYS-` evidence through `resolve`, registered once on `ARTEFACT_RESOLVERS` by
`register_resolver()`: V1 = the artefact exists, belongs to the run being verified and its hash
equals `document_version_hash`; V2 = the quote is in the stored text under the locator.

Scope: an artefact is in scope only for the run that minted it, while that run is live. The
specialist binds its run with `bind_run(ctx.run_id)` (in `pre_core`, so the binding is visible to
the shell's verifier in the same task; it marks the run live) and ends it with `unbind_run(token)`
+ `release_run(run_id)` in `assemble` (after the verifier). The shell awaits `run()` in the
caller's task, so a run that raises after `pre_core` leaves its binding behind: `bind_run` and
`release_stale` release any other run still bound in this context (not live, artefacts
discarded), so its artefacts never resolve in scope for a later run. With no live run bound,
nothing is in scope (fail closed).

The table is in-process and holds only canonical renderings of enumerated fields (ids, hashes,
counts, enums, hostnames), never document text, a prompt, a secret or a canary string.
"""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass, field
from typing import Final, Literal

from amber.core.contract import ids
from amber.core.contract.evidence import Evidence, Locator
from amber.core.contract.registries import DataClass, EvidenceSide, EvidenceTier
from amber.core.verifier.registry import (
    ARTEFACT_RESOLVERS,
    ArtefactResolverRegistry,
    ResolvedArtefact,
)

__all__ = [
    "ARTEFACTS",
    "TIER_BY_KIND",
    "ArtefactKind",
    "ArtefactTable",
    "SystemArtefact",
    "bind_run",
    "bound_run",
    "discard_run",
    "evidence",
    "is_live",
    "mint",
    "register_resolver",
    "release_run",
    "release_stale",
    "resolve",
    "run_scope",
    "text_hash",
    "unbind_run",
]

ArtefactKind = Literal["egress_log", "profile", "manifest", "capture_summary", "probe", "hostfact"]
"""`Locator.table_id` of a system artefact (§P.2.4)."""

TIER_BY_KIND: Final[Mapping[str, EvidenceTier]] = {
    "egress_log": EvidenceTier.SYSTEM_LOG,
    "profile": EvidenceTier.SYSTEM_CONFIG,
    "manifest": EvidenceTier.SYSTEM_CONFIG,
    "probe": EvidenceTier.SYSTEM_CONFIG,
    "hostfact": EvidenceTier.SYSTEM_CONFIG,
    "capture_summary": EvidenceTier.HOST_CAPTURE,
}


def text_hash(text: str) -> str:
    """`"sha256:" + sha256(text)`: the artefact hash when the caller has no file or row hash."""
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class SystemArtefact:
    """One minted artefact. `rows` (seq -> canonical row text) is set for row-addressed
    artefacts such as an EgressLog segment; `text` is the whole rendering."""

    document_id: str
    kind: ArtefactKind
    tier: EvidenceTier
    run_id: str
    text: str
    version_hash: str
    rows: Mapping[int, str] = field(default_factory=dict[int, str])

    def text_at(self, row: int | None) -> str | None:
        if row is None:
            return self.text
        return self.rows.get(row)


class ArtefactTable:
    """In-process SYS- table keyed by document id. Thread-safe; minting is idempotent."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._by_id: dict[str, SystemArtefact] = {}

    def mint(
        self,
        *,
        run_id: str,
        kind: ArtefactKind,
        text: str,
        version_hash: str | None = None,
        rows: Mapping[int, str] | None = None,
    ) -> SystemArtefact:
        """Record an artefact the run read and return it with its `SYS-<26>` id.

        The id is h(run_id, kind, version_hash), so each run mints its own id for the same file
        and a re-mint in the same run returns the same artefact. A re-mint under that id with
        different text or rows is an error (an artefact never changes once cited)."""
        tier = TIER_BY_KIND.get(kind)
        if tier is None:
            raise ValueError(f"unknown system artefact kind {kind!r}")
        if not run_id:
            raise ValueError("a system artefact needs the run that minted it")
        vhash = version_hash or text_hash(text)
        doc_id = ids.system_document_id({"run_id": run_id, "kind": kind, "version_hash": vhash})
        art = SystemArtefact(
            document_id=doc_id,
            kind=kind,
            tier=tier,
            run_id=run_id,
            text=text,
            version_hash=vhash,
            rows=dict(rows or {}),
        )
        with self._lock:
            existing = self._by_id.get(doc_id)
            if existing is not None:
                if existing != art:
                    raise ValueError(f"{doc_id} already minted with different content")
                return existing
            self._by_id[doc_id] = art
        return art

    def get(self, document_id: str) -> SystemArtefact | None:
        with self._lock:
            return self._by_id.get(document_id)

    def resolve(self, ev: Evidence, *, run_id: str | None) -> ResolvedArtefact | None:
        """None when the id is unknown or the locator does not address the artefact (kind or
        row); otherwise the stored text and hash, in scope only for `run_id`'s own artefacts."""
        if ev.document_id is None or ev.locator is None:
            return None
        art = self.get(ev.document_id)
        if art is None or ev.locator.table_id != art.kind or ev.locator.page != 1:
            return None
        text = art.text_at(ev.locator.row)
        if text is None:
            return None
        return ResolvedArtefact(
            current_hash=art.version_hash,
            in_scope=run_id is not None and run_id == art.run_id,
            text=text,
        )

    def of_run(self, run_id: str) -> list[SystemArtefact]:
        """The artefacts `run_id` minted (still held)."""
        with self._lock:
            return [a for a in self._by_id.values() if a.run_id == run_id]

    def discard_run(self, run_id: str) -> int:
        """Drop a finished run's artefacts; returns how many were dropped."""
        with self._lock:
            gone = [k for k, a in self._by_id.items() if a.run_id == run_id]
            for k in gone:
                del self._by_id[k]
        return len(gone)


ARTEFACTS = ArtefactTable()
"""The process-wide table the resolver reads."""

_RUN: ContextVar[str | None] = ContextVar("amber_deployment_artefact_run", default=None)
_LIVE: set[str] = set()
_LIVE_LOCK = threading.Lock()


def is_live(run_id: str | None) -> bool:
    with _LIVE_LOCK:
        return run_id is not None and run_id in _LIVE


def release_run(run_id: str) -> int:
    """End `run_id`: no longer live (nothing of it resolves in scope) and its artefacts are
    discarded. Returns how many artefacts were dropped."""
    with _LIVE_LOCK:
        _LIVE.discard(run_id)
    return ARTEFACTS.discard_run(run_id)


def release_stale(current: str | None = None) -> str | None:
    """Release a run other than `current` still bound in this context (left behind by a run
    that raised before `assemble`) and clear the binding. Returns the released run id."""
    prev = _RUN.get()
    if prev is None or prev == current:
        return None
    release_run(prev)
    _RUN.set(None)
    return prev


def bind_run(run_id: str) -> Token[str | None]:
    """Make `run_id` the live run whose artefacts are in scope in this context, releasing any
    stale run still bound here first."""
    release_stale(run_id)
    with _LIVE_LOCK:
        _LIVE.add(run_id)
    return _RUN.set(run_id)


def unbind_run(token: Token[str | None]) -> None:
    """Restore the previous binding; the run this token bound is no longer live."""
    run_id = _RUN.get()
    _RUN.reset(token)
    if run_id is not None and run_id != _RUN.get():
        with _LIVE_LOCK:
            _LIVE.discard(run_id)


def bound_run() -> str | None:
    return _RUN.get()


@contextmanager
def run_scope(run_id: str) -> Generator[None]:
    """`bind_run` / `unbind_run` around a block."""
    token = bind_run(run_id)
    try:
        yield
    finally:
        unbind_run(token)


def mint(
    *,
    run_id: str,
    kind: ArtefactKind,
    text: str,
    version_hash: str | None = None,
    rows: Mapping[int, str] | None = None,
) -> SystemArtefact:
    """`ARTEFACTS.mint` (see `ArtefactTable.mint`)."""
    return ARTEFACTS.mint(run_id=run_id, kind=kind, text=text, version_hash=version_hash, rows=rows)


def discard_run(run_id: str) -> int:
    return ARTEFACTS.discard_run(run_id)


def evidence(art: SystemArtefact, *, quote: str | None = None, row: int | None = None) -> Evidence:
    """Unverified evidence citing `art` (whole text, or one row by seq).

    `quote` defaults to the text under the locator and must occur in it. `content_hash` is
    sha256 of the quote (what verifier V2 checks); the artefact's file or row hash is
    `document_version_hash` (V1). side = computed, data_class = system (§P.2.4)."""
    under = art.text_at(row)
    if under is None:
        raise KeyError(f"{art.document_id} has no row {row}")
    text = under if quote is None else quote
    if not text or text not in under:
        raise ValueError(f"quote is not in {art.document_id} at row {row}")
    locator = Locator(page=1, bbox=None, table_id=art.kind, row=row)
    return Evidence(
        evidence_id=ids.evidence_id(
            {
                "document_id": art.document_id,
                "document_version_hash": art.version_hash,
                "locator": locator,
                "quote": text,
            }
        ),
        tier=art.tier,
        side=EvidenceSide.COMPUTED,
        document_id=art.document_id,
        document_version_hash=art.version_hash,
        locator=locator,
        content_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        quote=text,
        verified=False,
        data_class=DataClass.SYSTEM,
    )


def resolve(evidence: Evidence) -> ResolvedArtefact | None:
    """The verifier hook: resolve against `ARTEFACTS` for the live run bound in this context."""
    run_id = _RUN.get()
    return ARTEFACTS.resolve(evidence, run_id=run_id if is_live(run_id) else None)


def register_resolver(registry: ArtefactResolverRegistry = ARTEFACT_RESOLVERS) -> None:
    """Register `resolve` on the verifier's artefact hook. Idempotent (the registry accepts the
    same function again and refuses a different one)."""
    registry.register(resolve)
