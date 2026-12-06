"""Verifier checks V1-V4 (DOC3-overall §3.4).

V1 locator resolves in scope and the document version is current.
V2 quote matches the stored text under the locator.
V3 the claimed value parses from the quote and equals the claim (units via pint).
V4 claim-type fit (a "max" claim cites a maximum phrase; side/tier allowed for the claim).

Numbers are never fuzzy-matched: V2 requires every number printed in the quote to appear, as
the same characters, in the stored text, and V3 compares `Decimal` values exactly after unit
conversion (a non-zero tolerance only when the claim's rule pack field states one). Fuzzy
matching (rapidfuzz token_set_ratio) applies to prose on OCR/VLM/Docling pages only; text-layer,
tabular and web text is exact, so a quote must be a substring of the normalised stored text.

Evidence kinds: document (incl. WEB- pages), registry (snapshot manifest), computed (calc
re-run), system (SYS- artefacts via the resolver hook).
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Literal, cast

from pydantic import BaseModel
from rapidfuzz import fuzz

from amber.core.contract.evidence import Evidence
from amber.core.contract.registries import DataClass, EvidenceSide, EvidenceTier
from amber.core.domain.units import Quantity, UnitMismatch, normalise_unit, quantities_equal
from amber.core.evidence.errors import EvidenceError
from amber.core.evidence.locator import LocatorError, Resolved
from amber.core.evidence.normalize import bounded_find, normalize_prose, normalize_quote
from amber.core.evidence.numbers import Locale, ParsedNumber, parse_numbers
from amber.core.evidence.view import DocumentView
from amber.core.ingest.models import Route
from amber.core.verifier.registry import (
    ARTEFACT_RESOLVERS,
    CALCS,
    ArtefactResolverRegistry,
    CalcRegistry,
    computed_content_hash,
)

__all__ = [
    "CheckName",
    "CheckResult",
    "CheckStatus",
    "Claim",
    "EvidenceKind",
    "VerifierContext",
    "evidence_kind",
    "run_checks",
]

CheckName = Literal["V1", "V2", "V3", "V4"]
CheckStatus = Literal["pass", "fail", "skipped"]
EvidenceKind = Literal["document", "registry", "computed", "system", "unsupported"]
Comparator = Literal["eq", "max", "min", "contains"]

_EXACT_ROUTES: frozenset[Route] = frozenset({"text", "tabular", "web"})
_FUZZY_ROUTES: frozenset[Route] = frozenset({"ocr", "docling"})
"""VLM pages are not here: DOC3 §3.3 needs their text checked against the text/OCR tokens of
the same region (else `claim_only`); until that check exists V2 fails closed on them."""
_SYSTEM_TIERS = frozenset(
    {EvidenceTier.SYSTEM_LOG, EvidenceTier.SYSTEM_CONFIG, EvidenceTier.HOST_CAPTURE}
)
_MAX_PHRASE = re.compile(
    r"(≤|<=|<|\bmax\b|\bmax\.|\bmaximum\b|\bnot to exceed\b|\bnot exceeding\b|\bno more than\b"
    r"|\bup to\b|\bat most\b|\bless than\b|\bor less\b|\bshall not exceed\b|\bnte\b)",
    re.IGNORECASE,
)
_MIN_PHRASE = re.compile(
    r"(≥|>=|>|\bmin\b|\bmin\.|\bminimum\b|\bat least\b|\bnot less than\b|\bno less than\b"
    r"|\bor more\b|\bor greater\b|\bgreater than\b|\bor higher\b)",
    re.IGNORECASE,
)


class CheckResult(BaseModel):
    status: CheckStatus
    reason: str = ""
    repairable: bool = False
    """True when a re-cite (different locator/quote) could fix it; False for scope, staleness
    and missing records, which a repair cannot change."""


def _pass(reason: str = "") -> CheckResult:
    return CheckResult(status="pass", reason=reason)


def _fail(reason: str, *, repairable: bool) -> CheckResult:
    return CheckResult(status="fail", reason=reason, repairable=repairable)


def _skip(reason: str) -> CheckResult:
    return CheckResult(status="skipped", reason=reason)


@dataclass(frozen=True)
class Claim:
    """What the evidence is cited for. Built by the caller from a `Value` or rule outcome.

    `value` numeric (Decimal/int/str of digits) -> V3 numeric; other str -> V3 text containment;
    None -> V3 skipped. `tolerance` comes from the rule pack field (default exact).
    """

    value: Any = None
    unit: str | None = None
    comparator: Comparator = "eq"
    field: str | None = None
    tolerance: Decimal = Decimal(0)
    allowed_tiers: frozenset[str] | None = None
    allowed_sides: frozenset[str] | None = None
    locale: Locale = "us"
    claim_id: str | None = None


@dataclass
class VerifierContext:
    """Everything a check may read. One per run (`ctx.verifier` holds it)."""

    docs: DocumentView | None
    prose_min_ratio: Decimal
    """config/ingest.yaml verifier.prose_min_token_set_ratio (0-100)."""
    manifest: Mapping[str, Mapping[str, Any]] | None = None
    """The run's snapshot manifest: record content_hash -> stored record fields."""
    evidence_lookup: Callable[[str], Evidence | None] = field(default=lambda _id: None)
    """Input evidence for computed claims (the run's evidence by id)."""
    calcs: CalcRegistry = field(default_factory=lambda: CALCS)
    artefacts: ArtefactResolverRegistry = field(default_factory=lambda: ARTEFACT_RESOLVERS)


def evidence_kind(ev: Evidence) -> EvidenceKind:
    # System tiers first: SYS- evidence carries side="computed" (DOC3 §P.2.4, CR-01) but
    # is resolved through the artefact hook, not re-run as a calc.
    if ev.tier in _SYSTEM_TIERS or (ev.document_id or "").startswith("SYS-"):
        return "system"
    if ev.tier == EvidenceTier.COMPUTED or ev.side == EvidenceSide.COMPUTED:
        return "computed"
    if ev.tier == EvidenceTier.REGISTRY or ev.side == EvidenceSide.REGISTRY:
        return "registry"
    if ev.document_id is not None:
        return "document"
    return "unsupported"


# --- shared helpers ---------------------------------------------------------------------------


def _content_hash_ok(ev: Evidence) -> bool:
    return ev.content_hash == hashlib.sha256(ev.quote.encode("utf-8")).hexdigest()


def _number_unit_pairs(text: str, locale: Locale) -> Counter[tuple[str, str | None]]:
    """Each printed number (characters, sign kept) with the unit printed after it."""
    return Counter(
        (normalize_quote(n.raw).lstrip("+"), n.unit) for n in parse_numbers(text, locale)
    )


def _casefold_same_length(text: str) -> str:
    """Casefold per character, keeping characters whose casefold changes length (ß, İ), so
    alignment offsets index the original string."""
    return "".join(c if len(f := c.casefold()) != 1 else f for c in text)


def _expand_to_tokens(text: str, start: int, end: int) -> str:
    """Widen [start, end) to whitespace boundaries so no token is cut."""
    while start > 0 and not text[start - 1].isspace():
        start -= 1
    while end < len(text) and not text[end].isspace():
        end += 1
    return text[start:end]


_HEADER_UNIT = re.compile(r"[(\[]([^()\[\]]+)[)\]]\s*$")


def _unit_from_header(header: str | None) -> str | None:
    """A unit printed in the column header, e.g. 'Start time (s)' or 'Rate [kW]'."""
    if not header:
        return None
    m = _HEADER_UNIT.search(normalize_quote(header))
    return normalise_unit(m.group(1).strip()) if m else None


def _as_decimal(value: Any) -> Decimal | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        return Decimal(repr(value))
    if isinstance(value, str):
        try:
            return Decimal(value.strip())
        except InvalidOperation:
            return None
    return None


def _values_equal(a: Any, b: Any) -> bool:
    """Exact equality; numbers compared as Decimal (12.070 == 12.07), never via float."""
    da, db = _as_decimal(a), _as_decimal(b)
    if da is not None and db is not None:
        return da == db
    if isinstance(a, date) or isinstance(b, date):
        return str(a) == str(b)
    return a == b


# --- V1 / V2 per kind -------------------------------------------------------------------------


@dataclass(frozen=True)
class _Basis:
    """What V3/V4 read: the document's own text the quote was matched to."""

    text: str
    header_unit: str | None = None


def _v1_v2_document(
    ev: Evidence, ctx: VerifierContext, claim: Claim
) -> tuple[CheckResult, CheckResult, _Basis | None]:
    v1_failed = _skip("V1 failed")
    if ctx.docs is None:
        return _fail("no document reader in this run", repairable=False), v1_failed, None
    if ev.document_id is None or ev.locator is None:
        return (
            _fail("document evidence without document_id or locator", repairable=True),
            v1_failed,
            None,
        )
    try:
        record = ctx.docs.document(ev.document_id)
    except EvidenceError as exc:
        return _fail(exc.message, repairable=False), v1_failed, None
    if ev.document_version_hash != record.document_version_hash:
        return (
            _fail(
                "document version is not current (document_version_hash differs)", repairable=False
            ),
            v1_failed,
            None,
        )
    try:
        resolved: Resolved = ctx.docs.resolve(ev.document_id, ev.locator)
        route = ctx.docs.page(ev.document_id, ev.locator.page).route
    except (LocatorError, EvidenceError) as exc:
        reason = exc.message if isinstance(exc, EvidenceError) else str(exc)
        return _fail(f"locator does not resolve: {reason}", repairable=True), v1_failed, None
    v1 = _pass(f"resolves on {route} page; version current; in scope")

    if not _content_hash_ok(ev):
        return v1, _fail("content_hash does not match the quote", repairable=True), None
    if resolved.data_class == "price" and ev.data_class != DataClass.PRICE:
        return (
            v1,
            _fail("price text under the locator but data_class is not price", repairable=True),
            None,
        )
    header_unit = _unit_from_header(resolved.header)
    stored = normalize_quote(resolved.text)
    quote = normalize_quote(ev.quote)
    if not quote:
        return v1, _fail("empty quote", repairable=True), None
    if route not in _EXACT_ROUTES and route not in _FUZZY_ROUTES:
        return (
            v1,
            _fail(
                f"no V2 rule for {route} pages: their text must be checked against the text or "
                f"OCR tokens of the same region (DOC3 §3.3), else claim_only",
                repairable=False,
            ),
            None,
        )
    if bounded_find(quote, stored) >= 0:
        return (
            v1,
            _pass("quote is in the stored text under the locator"),
            _Basis(quote, header_unit),
        )
    if route in _EXACT_ROUTES:
        return (
            v1,
            _fail(
                f"quote {quote!r} is not a whole-token part of the stored text {stored[:160]!r}",
                repairable=True,
            ),
            None,
        )
    # OCR / Docling: align the quote to the best window of stored text, then require every
    # number (with its unit) in the quote to be printed in that window. V3/V4 read the window.
    q_prose, s_prose = _casefold_same_length(quote), _casefold_same_length(stored)
    if len(q_prose) >= len(s_prose):
        window = stored
    else:
        aligned = fuzz.partial_ratio_alignment(q_prose, s_prose)
        if aligned is None:
            return v1, _fail(f"quote does not align with {stored[:160]!r}", repairable=True), None
        window = _expand_to_tokens(stored, aligned.dest_start, aligned.dest_end)
    missing = sorted(
        (
            _number_unit_pairs(quote, claim.locale) - _number_unit_pairs(window, claim.locale)
        ).elements(),
        key=str,
    )
    if missing:
        nums = ", ".join(f"{raw} {unit or ''}".strip() for raw, unit in missing)
        return (
            v1,
            _fail(
                f"numbers {nums} in the quote are not in the matching text {window!r}",
                repairable=True,
            ),
            None,
        )
    # Score the whole quote against the whole window, so prose the page lacks costs points.
    ratio = Decimal(str(round(fuzz.ratio(q_prose, _casefold_same_length(window)), 2)))
    if ratio >= ctx.prose_min_ratio:
        return (
            v1,
            _pass(f"prose match {ratio} >= {ctx.prose_min_ratio} on {route} page"),
            _Basis(window, header_unit),
        )
    return (
        v1,
        _fail(
            f"prose match {ratio} < {ctx.prose_min_ratio}: stored text reads {window!r}",
            repairable=True,
        ),
        None,
    )


def _v1_v2_registry(ev: Evidence, ctx: VerifierContext) -> tuple[CheckResult, CheckResult]:
    if ctx.manifest is None:
        return _fail("no snapshot manifest in this run", repairable=False), _skip("V1 failed")
    record = ctx.manifest.get(ev.content_hash)
    if record is None:
        return _fail(
            f"snapshot record {ev.content_hash} is not in the run's manifest", repairable=False
        ), _skip("V1 failed")
    v1 = _pass("snapshot record is in the run's manifest")
    log = ev.verifier_log or {}
    field_name = log.get("field")
    if not isinstance(field_name, str):
        return v1, _fail("registry evidence names no field (verifier_log.field)", repairable=True)
    if field_name not in record:
        return v1, _fail(f"snapshot record has no field {field_name!r}", repairable=True)
    stored = normalize_quote(str(record[field_name]))
    if normalize_quote(ev.quote) == stored:
        return v1, _pass(f"quote equals stored field {field_name!r}")
    return v1, _fail(
        f"quote {ev.quote!r} differs from stored field {field_name!r} = {stored!r}",
        repairable=True,
    )


def _v1_v2_system(ev: Evidence, ctx: VerifierContext) -> tuple[CheckResult, CheckResult]:
    resolver = ctx.artefacts.resolver
    if resolver is None:
        return _fail(
            "no artefact resolver registered for system evidence (A12 row 10)", repairable=False
        ), _skip("V1 failed")
    art = resolver(ev)
    if art is None:
        return _fail("system artefact not found", repairable=True), _skip("V1 failed")
    if not art.in_scope:
        return _fail("system artefact outside the run's scopes", repairable=False), _skip(
            "V1 failed"
        )
    if ev.document_version_hash != art.current_hash:
        return _fail("system artefact version is not current", repairable=False), _skip("V1 failed")
    v1 = _pass("system artefact resolves; version current; in scope")
    if not _content_hash_ok(ev):
        return v1, _fail("content_hash does not match the quote", repairable=True)
    if bounded_find(normalize_quote(ev.quote), normalize_quote(art.text)) >= 0:
        return v1, _pass("quote is in the stored artefact text")
    return v1, _fail(
        f"quote {ev.quote!r} is not in the artefact text {art.text[:160]!r}", repairable=True
    )


@dataclass(frozen=True)
class _Computed:
    v1: CheckResult
    v2: CheckResult
    value: Any = None
    log: Mapping[str, Any] = field(default_factory=dict[str, Any])


def _computed(ev: Evidence, ctx: VerifierContext) -> _Computed:
    log = ev.verifier_log or {}
    expr_id = log.get("expr_id")
    inputs_raw = log.get("inputs")
    if not isinstance(expr_id, str) or not isinstance(inputs_raw, list):
        return _Computed(
            _fail("computed evidence needs verifier_log.expr_id and .inputs", repairable=True),
            _skip("V1 failed"),
        )
    input_ids = [str(i) for i in inputs_raw]  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
    inputs: list[Evidence] = []
    problems: list[str] = []
    for input_id in input_ids:
        found = ctx.evidence_lookup(input_id)
        if found is None:
            problems.append(f"{input_id} missing")
        elif not found.verified:
            problems.append(f"{input_id} unverified")
        else:
            inputs.append(found)
    if problems:
        return _Computed(
            _fail("input evidence not verified: " + ", ".join(problems), repairable=False),
            _skip("V1 failed"),
        )
    v1 = _pass(f"all {len(inputs)} input evidence verified")
    calc = ctx.calcs.get(expr_id)
    if calc is None:
        return _Computed(v1, _fail(f"calc {expr_id!r} is not registered", repairable=False))
    version = log.get("version", log.get("function_version"))
    if version != calc.version:
        return _Computed(
            v1,
            _fail(
                f"calc {expr_id!r} version {version!r} != registered {calc.version!r}",
                repairable=False,
            ),
        )
    params_raw = log.get("params", {})
    params: Mapping[str, Any] = (
        cast("Mapping[str, Any]", params_raw) if isinstance(params_raw, Mapping) else {}
    )
    expected_hash = computed_content_hash(calc.function_name, calc.version, input_ids, params)
    if ev.content_hash != expected_hash:
        return _Computed(
            v1,
            _fail(
                "content_hash is not h(function, version, inputs, params) for the registered calc",
                repairable=False,
            ),
        )
    value = calc.fn(inputs, params)
    run_log = {
        "expr_id": expr_id,
        "function": calc.function_name,
        "version": calc.version,
        "inputs": input_ids,
        "params": dict(params),
        "recomputed": str(value),
    }
    claimed = ev.normalized.value if ev.normalized is not None else None
    if claimed is None:
        return _Computed(
            v1,
            _fail("computed evidence carries no normalized.value", repairable=True),
            value,
            run_log,
        )
    if _values_equal(value, claimed):
        return _Computed(v1, _pass(f"re-ran {expr_id}: {value}"), value, run_log)
    return _Computed(
        v1,
        _fail(f"re-ran {expr_id}: got {value}, evidence says {claimed}", repairable=False),
        value,
        run_log,
    )


# --- V3 / V4 ----------------------------------------------------------------------------------


def _claim_from(ev: Evidence, claim: Claim | None) -> Claim:
    if claim is not None:
        return claim
    if ev.normalized is not None:
        comp = ev.normalized.comparator
        return Claim(
            value=ev.normalized.value,
            unit=ev.normalized.unit,
            comparator=comp if comp in ("eq", "max", "min", "contains") else "eq",  # pyright: ignore[reportArgumentType]
        )
    return Claim()


def _unit_of(raw: str | None) -> str | None:
    return normalise_unit(raw) if raw else None


def _v3_numeric(
    claim: Claim, want: Decimal, numbers: Sequence[ParsedNumber], header_unit: str | None
) -> CheckResult:
    """`header_unit` (the column header's unit) is the only fallback when the quoted number has
    no unit after it; the producer's own `normalized.unit` is never trusted."""
    candidates = [n for n in numbers if not n.ambiguous]
    if not candidates:
        if numbers:
            return _fail(
                f"quote's number {numbers[0].raw!r} is ambiguous for locale {claim.locale}",
                repairable=True,
            )
        return _fail("quote states no number", repairable=True)
    claim_unit = _unit_of(claim.unit) if claim.unit else None
    if claim.unit and claim_unit is None:
        return _fail(f"claim unit {claim.unit!r} is not a known unit", repairable=False)
    seen: list[str] = []
    for n in candidates:
        unit = n.unit or header_unit
        seen.append(f"{n.raw} {unit or ''}".strip())
        if claim_unit is None:
            if n.value == want if claim.tolerance == 0 else abs(n.value - want) <= claim.tolerance:
                return _pass(f"quote says {n.raw}")
            continue
        if unit is None:
            continue
        try:
            if quantities_equal(
                Quantity(want, claim_unit), Quantity(n.value, unit), claim.tolerance
            ):
                return _pass(f"quote says {n.raw} {unit}")
        except UnitMismatch:
            continue
    want_s = f"{want} {claim.unit or ''}".strip()
    return _fail(f"quote says {', '.join(seen)}; claim says {want_s}", repairable=True)


def _v3(
    ev: Evidence, claim: Claim, computed_value: Any = None, basis: _Basis | None = None
) -> CheckResult:
    if claim.value is None:
        return _skip("no claimed value")
    if computed_value is not None:
        if _values_equal(computed_value, claim.value) or (
            claim.tolerance != 0
            and (a := _as_decimal(computed_value)) is not None
            and (b := _as_decimal(claim.value)) is not None
            and abs(a - b) <= claim.tolerance
        ):
            return _pass(f"recomputed value {computed_value} equals claim")
        return _fail(
            f"recomputed value {computed_value}; claim says {claim.value}", repairable=False
        )
    want = _as_decimal(claim.value)
    if (want is not None and not isinstance(claim.value, str | date)) or (
        isinstance(claim.value, str) and want is not None
    ):
        assert want is not None
        header_unit = basis.header_unit if basis is not None else None
        return _v3_numeric(claim, want, parse_numbers(ev.quote, claim.locale), header_unit)
    text = normalize_prose(str(claim.value))
    if bounded_find(text, normalize_prose(ev.quote)) >= 0:
        return _pass("claimed text is in the quote")
    return _fail(f"quote does not state {claim.value!r}", repairable=True)


def _v4(ev: Evidence, claim: Claim, basis: _Basis | None = None) -> CheckResult:
    """Comparator wording is read from the document's text the quote matched (`basis`), so a
    fuzzy quote cannot add a 'maximum' the page does not print."""
    text = normalize_quote(basis.text if basis is not None else ev.quote)
    checked: list[str] = []
    if claim.allowed_tiers is not None:
        if str(ev.tier) not in claim.allowed_tiers:
            return _fail(f"tier {ev.tier} is not allowed for this claim", repairable=True)
        checked.append("tier")
    if claim.allowed_sides is not None:
        if str(ev.side) not in claim.allowed_sides:
            return _fail(f"side {ev.side} is not allowed for this claim", repairable=True)
        checked.append("side")
    if claim.comparator == "max":
        if not _MAX_PHRASE.search(text):
            return _fail("a max claim needs a maximum phrase in the quote", repairable=True)
        checked.append("max phrase")
    elif claim.comparator == "min":
        if not _MIN_PHRASE.search(text):
            return _fail("a min claim needs a minimum phrase in the quote", repairable=True)
        checked.append("min phrase")
    if not checked:
        return _skip("no claim-type constraint")
    return _pass(", ".join(checked) + " fit")


def run_checks(
    ev: Evidence, ctx: VerifierContext, claim: Claim | None = None
) -> tuple[dict[CheckName, CheckResult], Mapping[str, Any]]:
    """V1-V4 for one evidence. Returns the checks and a log (computed re-run details)."""
    c = _claim_from(ev, claim)
    kind = evidence_kind(ev)
    log: Mapping[str, Any] = {"kind": kind}
    computed_value: Any = None
    basis: _Basis | None = None
    if kind == "document":
        v1, v2, basis = _v1_v2_document(ev, ctx, c)
    elif kind == "registry":
        v1, v2 = _v1_v2_registry(ev, ctx)
    elif kind == "system":
        v1, v2 = _v1_v2_system(ev, ctx)
    elif kind == "computed":
        comp = _computed(ev, ctx)
        v1, v2 = comp.v1, comp.v2
        log = {"kind": kind, **comp.log}
        if comp.v2.status == "pass":
            computed_value = comp.value
    else:
        v1 = _fail(f"no verification rule for tier {ev.tier} / side {ev.side}", repairable=False)
        v2 = _skip("V1 failed")
    if v1.status != "pass" or v2.status != "pass":
        return {"V1": v1, "V2": v2, "V3": _skip("V1/V2 failed"), "V4": _skip("V1/V2 failed")}, log
    if kind == "computed" and claim is None:
        v3 = _skip("no claim beyond the recomputed value (checked in V2)")
    else:
        v3 = _v3(ev, c, computed_value, basis)
    v4 = _v4(ev, c, basis)
    return {"V1": v1, "V2": v2, "V3": v3, "V4": v4}, log
