"""Calc registry and artefact-resolver hook (DOC4 A4; prequal CR-03, private_deployment CR-01).

Computed evidence names a registered calculation by `expr_id`; the verifier re-runs it over the
input evidence and compares exactly. Specialists register their calcs at import
(`register_calcs(CALCS)`, schedule_risk `sr.*.v1`, prequal ratios); core never imports a
specialist. System evidence (`SYS-` documents, tiers system_log / system_config / host_capture)
is resolved by a hook that `amber.deployment` registers (A12 row 10); with no resolver the
verifier fails closed.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol, cast

from amber.core.contract import ids
from amber.core.contract.evidence import Evidence

__all__ = [
    "ARTEFACT_RESOLVERS",
    "CALCS",
    "ArtefactResolver",
    "ArtefactResolverRegistry",
    "Calc",
    "CalcFn",
    "CalcRegistry",
    "ResolvedArtefact",
    "computed_content_hash",
    "register_artefact_resolver",
    "register_calcs",
]

CalcFn = Callable[[Sequence[Evidence], Mapping[str, Any]], Any]
"""(input evidence in `verifier_log.inputs` order, `verifier_log.params` or {}) -> value."""


@dataclass(frozen=True)
class Calc:
    expr_id: str
    """e.g. `sr.cpm.v1`, `pq.trir_3yr.v1`."""
    version: str
    fn: CalcFn
    function: str = ""
    """Qualified name logged with each re-run; defaults to the function's module.qualname."""

    @property
    def function_name(self) -> str:
        if self.function:
            return self.function
        return f"{getattr(self.fn, '__module__', '?')}.{getattr(self.fn, '__qualname__', '?')}"


def computed_content_hash(
    function: str,
    version: str,
    inputs: Sequence[str],
    params: Mapping[str, Any] | None = None,
) -> str:
    """`Evidence.content_hash` of computed evidence = h(function, version, inputs[, params]).

    Producers call this so the verifier can check the evidence names the calc it claims to.
    `params` (`verifier_log.params`) are bound into the hash so they cannot change silently.
    """
    payload: dict[str, Any] = {"function": function, "version": version, "inputs": list(inputs)}
    if params:
        payload["params"] = dict(params)
    return ids.digest26(payload)


class CalcRegistry:
    def __init__(self) -> None:
        self._calcs: dict[str, Calc] = {}

    def register(self, calc: Calc) -> None:
        """Idempotent for the same calc; a different calc under a known expr_id is an error."""
        existing = self._calcs.get(calc.expr_id)
        if existing is not None and (
            existing.version != calc.version or existing.fn is not calc.fn
        ):
            raise ValueError(f"calc {calc.expr_id!r} already registered differently")
        self._calcs[calc.expr_id] = calc

    def register_all(self, calcs: Mapping[str, Calc] | Iterable[Calc]) -> None:
        items: Iterable[Calc] = (
            cast("Mapping[str, Calc]", calcs).values() if isinstance(calcs, Mapping) else calcs
        )
        for calc in items:
            self.register(calc)

    def get(self, expr_id: str) -> Calc | None:
        return self._calcs.get(expr_id)

    def __contains__(self, expr_id: object) -> bool:
        return expr_id in self._calcs

    def clear(self) -> None:
        """Tests only."""
        self._calcs.clear()


CALCS = CalcRegistry()
"""The process-wide registry; specialists fill it at import."""


def register_calcs(calcs: Mapping[str, Calc] | Iterable[Calc]) -> None:
    """The one-line loader a specialist's `calcs.py` calls at import."""
    CALCS.register_all(calcs)


@dataclass(frozen=True)
class ResolvedArtefact:
    """What a system-artefact resolver reports for one piece of evidence."""

    current_hash: str
    """Current content hash of the artefact (compared with `document_version_hash`)."""
    in_scope: bool
    text: str
    """Stored text under the evidence locator (e.g. the egress_log row), for V2."""


class ArtefactResolver(Protocol):
    def __call__(self, evidence: Evidence) -> ResolvedArtefact | None: ...


class ArtefactResolverRegistry:
    def __init__(self) -> None:
        self._resolver: ArtefactResolver | None = None

    def register(self, resolver: ArtefactResolver) -> None:
        if self._resolver is not None and self._resolver is not resolver:
            raise ValueError("an artefact resolver is already registered")
        self._resolver = resolver

    @property
    def resolver(self) -> ArtefactResolver | None:
        return self._resolver

    def clear(self) -> None:
        """Tests only."""
        self._resolver = None


ARTEFACT_RESOLVERS = ArtefactResolverRegistry()


def register_artefact_resolver(resolver: ArtefactResolver) -> None:
    """Called by amber.deployment (A12 row 10) to verify SYS- evidence."""
    ARTEFACT_RESOLVERS.register(resolver)
