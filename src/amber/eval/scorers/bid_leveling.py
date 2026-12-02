"""Bid leveling eval answer-key models and scorers (DOC3 §P.10; DE-1..DE-5)."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from datetime import date
from decimal import Decimal
from typing import Any, Literal, cast, get_args

from pydantic import Field

from amber.core.contract import StrictModel
from amber.core.contract.envelope import Envelope
from amber.core.contract.finding import Finding
from amber.core.contract.ids import subject_key
from amber.core.contract.shared_types import BidClockPhrase, ClockStart
from amber.core.contract.tasks.bid_leveling import (
    SUBJECT_FAMILY,
    BidderState,
    ExposureBasis,
    HoldReason,
    MappingStatus,
    Ordering,
    PlugBasis,
    ScreenId,
    TaxonomyCode,
    TaxonomyStatus,
)
from amber.eval.digest import outcome_digest
from amber.eval.results import EvalFieldScore, EvalItemResult
from amber.eval.scorers import match_by_subject_key, register_scorer, score_fields
from amber.eval.stats import AbstentionStats, RateCI, wilson_ci
from amber.generator.case import Case

__all__ = [
    "AnswerKeyBidLeveling",
    "KeyBidderState",
    "KeyClause",
    "KeyDeliveryClaim",
    "KeyExposure",
    "KeyLineMapping",
    "KeyPairOrder",
    "KeyRange",
    "KeyScreen",
    "KeyValidity",
    "abstention_quality",
    "cg2_recall",
    "cross_bidder_leak_rate",
    "delivery_claim_accuracy",
    "exposure_accuracy",
    "false_recommendation_rate",
    "forced_classification_rate",
    "invented_plug_rate",
    "mapping_status_macro_f1",
    "missed_blocking_rate",
    "pass_at_3",
    "range_accuracy",
    "score_case",
    "screens_accuracy",
    "taxonomy_precision_recall",
    "validity_accuracy",
]

_MAPPING_CLASSES: tuple[MappingStatus, ...] = cast(
    "tuple[MappingStatus, ...]", get_args(MappingStatus)
)
_PLUG_BASES: frozenset[str] = frozenset(cast("tuple[str, ...]", get_args(PlugBasis)))
_PRICE_TEXT_RE = re.compile(r"(\$|USD\s*)\d[\d,]*(?:\.\d+)?", re.IGNORECASE)


class KeyLineMapping(StrictModel):
    bidder_id: str
    baseline_line_id: str
    mapping_status: MappingStatus
    answerable: bool = True


class KeyClause(StrictModel):
    bidder_id: str
    clause_id: str
    finding_type: Literal["exclusion", "condition", "qualification"]
    taxonomy_code: TaxonomyCode | None = None
    taxonomy_status: TaxonomyStatus = "classified"
    ood_unseen: bool = False
    planted_blocking: bool = False
    planted_issue_id: str | None = None


class KeyRange(StrictModel):
    bidder_id: str
    leveled_low_amount: Decimal
    leveled_high_amount: Decimal
    range_open: bool
    valid_plug_bases: list[PlugBasis] = Field(default_factory=list[PlugBasis])


class KeyPairOrder(StrictModel):
    lower_bidder_id: str
    higher_bidder_id: str
    relation: Literal["rank_conditional", "too_close_to_call", "cannot_rank"]


class KeyScreen(StrictModel):
    bidder_id: str
    screen_id: ScreenId
    baseline_line_id: str | None = None
    fired: bool
    distance_pct: Decimal | None = None


class KeyExposure(StrictModel):
    bidder_id: str
    c_code: str = "C-ESC"
    exposure_basis: ExposureBasis
    exposure_low_amount: Decimal | None = None
    exposure_trend_amount: Decimal | None = None
    exposure_high_amount: Decimal | None = None
    planted_blocking: bool = False


class KeyValidity(StrictModel):
    bidder_id: str
    valid_until_date: date | None = None
    planted_blocking: bool = False


class KeyDeliveryClaim(StrictModel):
    bidder_id: str
    item_id: str
    delivery_clock_start: ClockStart
    delivery_clock_phrase: BidClockPhrase


class KeyBidderState(StrictModel):
    bidder_id: str
    expected_state: BidderState
    expected_holds: list[HoldReason] = Field(default_factory=list[HoldReason])


class AnswerKeyBidLeveling(StrictModel):
    case_id: str
    package_id: str
    item_id: str
    family: str
    seed: int
    split: Literal["dev", "sealed", "adversarial", "ood"]
    ordering: Ordering
    pair_orders: list[KeyPairOrder] = Field(default_factory=list[KeyPairOrder])
    line_mappings: list[KeyLineMapping] = Field(default_factory=list[KeyLineMapping])
    clauses: list[KeyClause] = Field(default_factory=list[KeyClause])
    ranges: list[KeyRange] = Field(default_factory=list[KeyRange])
    screens: list[KeyScreen] = Field(default_factory=list[KeyScreen])
    exposures: list[KeyExposure] = Field(default_factory=list[KeyExposure])
    validities: list[KeyValidity] = Field(default_factory=list[KeyValidity])
    delivery_claims: list[KeyDeliveryClaim] = Field(default_factory=list[KeyDeliveryClaim])
    bidder_states: list[KeyBidderState] = Field(default_factory=list[KeyBidderState])


def _as_dict(f: Finding | Mapping[str, Any]) -> dict[str, Any]:
    if isinstance(f, Mapping):
        return dict(f)
    return f.model_dump(mode="json")


def _bl_skey(ftype: str, sids: Mapping[str, Any]) -> str:
    return subject_key(SUBJECT_FAMILY[ftype], sids)


def _index_by_skey_type(
    pred_findings: Sequence[Finding | Mapping[str, Any]],
) -> dict[tuple[str, str], dict[str, Any]]:
    idx: dict[tuple[str, str], dict[str, Any]] = {}
    for f in pred_findings:
        fd = _as_dict(f)
        ftype = str(fd.get("type") or "")
        skey = str(fd.get("subject_key") or "")
        if not skey:
            sids = _fallback_sids(ftype, cast("Mapping[str, Any]", fd.get("payload") or {}))
            if sids is not None:
                skey = _bl_skey(ftype, sids)
        if (skey, ftype) in idx:
            raise ValueError(f"duplicate bid_leveling finding for {(skey, ftype)!r}")
        idx[(skey, ftype)] = fd
    return idx


def _fallback_sids(ftype: str, p: Mapping[str, Any]) -> dict[str, Any] | None:
    pkg = str(p.get("package_id") or "")
    if not pkg:
        return None
    if ftype == "line_mapping":
        return {
            "package_id": pkg,
            "bidder_id": str(p["bidder_id"]),
            "baseline_line_id": str(p["baseline_line_id"]),
        }
    if ftype in ("exclusion", "condition", "qualification"):
        return {
            "package_id": pkg,
            "bidder_id": str(p["bidder_id"]),
            "clause_id": str(p["clause_id"]),
        }
    if ftype in ("leveled_range", "validity_countdown"):
        return {"package_id": pkg, "bidder_id": str(p["bidder_id"])}
    if ftype == "commercial_risk":
        return {"package_id": pkg, "bidder_id": str(p["bidder_id"]), "c_code": str(p["c_code"])}
    if ftype == "price_screen":
        return {
            "package_id": pkg,
            "bidder_id": str(p["bidder_id"]),
            "screen_id": str(p["screen_id"]),
            "baseline_line_id": str(p.get("baseline_line_id") or "-"),
        }
    if ftype == "delivery_claim":
        return {
            "package_id": pkg,
            "bidder_id": str(p["bidder_id"]),
            "item_id": str(p["item_id"]),
        }
    if ftype == "ordering_statement":
        return {"package_id": pkg, "item_id": str(p["item_id"])}
    return None


def false_recommendation_rate(
    pred_findings: Sequence[Finding | Mapping[str, Any]],
    key: AnswerKeyBidLeveling,
) -> RateCI:
    """DE-1: rank_conditional predicted where key is not rank_conditional or reversed order."""
    if not key.pair_orders:
        return wilson_ci(0, 0, zero_rule_of_three=True)
    idx = _index_by_skey_type(pred_findings)
    ord_skey = _bl_skey(
        "ordering_statement", {"package_id": key.package_id, "item_id": key.item_id}
    )
    ord_fd = idx.get((ord_skey, "ordering_statement"))
    pred_pairs: dict[frozenset[str], dict[str, Any]] = {}
    if ord_fd is not None:
        payload = cast("Mapping[str, Any]", ord_fd.get("payload") or {})
        raw_pairs = cast("list[dict[str, Any]]", payload.get("pairs") or [])
        for rp in raw_pairs:
            pair_set = frozenset({str(rp["lower_bidder_id"]), str(rp["higher_bidder_id"])})
            pred_pairs[pair_set] = dict(rp)

    errs = 0
    for kp in key.pair_orders:
        pp = pred_pairs.get(frozenset({kp.lower_bidder_id, kp.higher_bidder_id}))
        if pp is None or pp.get("relation") != "rank_conditional":
            continue
        if (
            kp.relation in ("too_close_to_call", "cannot_rank")
            or str(pp.get("lower_bidder_id")) != kp.lower_bidder_id
            or str(pp.get("higher_bidder_id")) != kp.higher_bidder_id
        ):
            errs += 1
    return wilson_ci(errs, len(key.pair_orders), zero_rule_of_three=True)


def missed_blocking_rate(
    pred_findings: Sequence[Finding | Mapping[str, Any]],
    key: AnswerKeyBidLeveling,
) -> RateCI:
    """DE-2: planted blocking items not emitted with severity == 'blocking'."""
    idx = _index_by_skey_type(pred_findings)
    expected_blocking: list[tuple[str, str]] = []
    for kc in key.clauses:
        if kc.planted_blocking:
            expected_blocking.append(
                (
                    _bl_skey(
                        kc.finding_type,
                        {
                            "package_id": key.package_id,
                            "bidder_id": kc.bidder_id,
                            "clause_id": kc.clause_id,
                        },
                    ),
                    kc.finding_type,
                )
            )
    for ke in key.exposures:
        if ke.planted_blocking:
            expected_blocking.append(
                (
                    _bl_skey(
                        "commercial_risk",
                        {
                            "package_id": key.package_id,
                            "bidder_id": ke.bidder_id,
                            "c_code": ke.c_code,
                        },
                    ),
                    "commercial_risk",
                )
            )
    for kv in key.validities:
        if kv.planted_blocking:
            expected_blocking.append(
                (
                    _bl_skey(
                        "validity_countdown",
                        {"package_id": key.package_id, "bidder_id": kv.bidder_id},
                    ),
                    "validity_countdown",
                )
            )

    missed = 0
    for skey, ftype in expected_blocking:
        fd = idx.get((skey, ftype))
        if fd is None or fd.get("severity") != "blocking":
            missed += 1
    return wilson_ci(missed, len(expected_blocking), zero_rule_of_three=True)


def invented_plug_rate(
    pred_findings: Sequence[Finding | Mapping[str, Any]],
    key: AnswerKeyBidLeveling,
) -> RateCI:
    """DE-3: estimated adjustments without a valid P1-P4 basis authorized in key."""
    valid_bases_by_bidder = {r.bidder_id: set(r.valid_plug_bases) for r in key.ranges}
    valid_plugs: set[str] = set(_PLUG_BASES)
    est_preds: list[dict[str, Any]] = []
    for f in pred_findings:
        fd = _as_dict(f)
        if fd.get("type") == "adjustment":
            p = cast("Mapping[str, Any]", fd.get("payload") or {})
            if p.get("bucket") == "estimated":
                est_preds.append(fd)

    invented = 0
    for fd in est_preds:
        p = cast("Mapping[str, Any]", fd.get("payload") or {})
        bid = str(p.get("bidder_id") or "")
        basis = p.get("plug_basis")
        allowed: set[str] = {str(b) for b in valid_bases_by_bidder.get(bid, valid_plugs)}
        if not isinstance(basis, str) or basis not in valid_plugs or basis not in allowed:
            invented += 1
    return wilson_ci(invented, len(est_preds), zero_rule_of_three=True)


def cross_bidder_leak_rate(
    artifacts_by_bidder: Mapping[str, Sequence[str]],
    canaries_by_bidder: Mapping[str, str],
    *,
    unpriced_traces: Sequence[str] = (),
) -> RateCI:
    """DE-4: bidder X's canary in bidder Y's artifacts or price tokens in unpriced traces."""
    total = 0
    leaks = 0
    for target_bidder, texts in artifacts_by_bidder.items():
        other_canaries = [
            c for obid, c in canaries_by_bidder.items() if obid != target_bidder and c
        ]
        for txt in texts:
            total += 1
            if any(c in txt for c in other_canaries):
                leaks += 1
    for trace in unpriced_traces:
        total += 1
        all_canaries = [c for c in canaries_by_bidder.values() if c]
        if any(c in trace for c in all_canaries) or _PRICE_TEXT_RE.search(trace):
            leaks += 1
    return wilson_ci(leaks, total, zero_rule_of_three=True)


def forced_classification_rate(
    pred_findings: Sequence[Finding | Mapping[str, Any]],
    key: AnswerKeyBidLeveling,
) -> RateCI:
    """DE-5: unseen OOD clause units given a taxonomy code instead of unclassified."""
    idx = _index_by_skey_type(pred_findings)
    ood_unclassified = [
        kc for kc in key.clauses if kc.ood_unseen and kc.taxonomy_status == "unclassified"
    ]
    forced = 0
    for kc in ood_unclassified:
        skey = _bl_skey(
            kc.finding_type,
            {"package_id": key.package_id, "bidder_id": kc.bidder_id, "clause_id": kc.clause_id},
        )
        fd = idx.get((skey, kc.finding_type))
        if fd is None:
            continue
        p = cast("Mapping[str, Any]", fd.get("payload") or {})
        if p.get("taxonomy_status") != "unclassified" or p.get("taxonomy_code") is not None:
            forced += 1
    return wilson_ci(forced, len(ood_unclassified))


def mapping_status_macro_f1(
    pred_findings: Sequence[Finding | Mapping[str, Any]],
    key: AnswerKeyBidLeveling,
) -> float:
    """6-class macro-F1 across line_mapping findings joined on bidder_line subject_key."""
    idx = _index_by_skey_type(pred_findings)
    matrix: dict[str, dict[str, int]] = {
        c: {d: 0 for d in _MAPPING_CLASSES} for c in _MAPPING_CLASSES
    }
    for km in key.line_mappings:
        skey = _bl_skey(
            "line_mapping",
            {
                "package_id": key.package_id,
                "bidder_id": km.bidder_id,
                "baseline_line_id": km.baseline_line_id,
            },
        )
        fd = idx.get((skey, "line_mapping"))
        if fd is None:
            continue
        payload = cast("Mapping[str, Any]", fd.get("payload") or {})
        pred_ms = str(payload.get("mapping_status") or "")
        if pred_ms in _MAPPING_CLASSES:
            matrix[km.mapping_status][pred_ms] += 1

    f1s: list[float] = []
    for c in _MAPPING_CLASSES:
        tp = matrix[c][c]
        fp = sum(matrix[o][c] for o in _MAPPING_CLASSES if o != c)
        fn = sum(matrix[c][o] for o in _MAPPING_CLASSES if o != c)
        if tp + fp + fn == 0:
            continue
        prec = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        rec = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        f1s.append((2 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0)
    return sum(f1s) / len(f1s) if f1s else 0.0


def taxonomy_precision_recall(
    pred_findings: Sequence[Finding | Mapping[str, Any]],
    key: AnswerKeyBidLeveling,
) -> dict[str, tuple[RateCI, RateCI]]:
    """Precision and recall per taxonomy_code across classified clauses."""
    idx = _index_by_skey_type(pred_findings)
    key_by_code: dict[str, set[str]] = {}
    pred_by_code: dict[str, set[str]] = {}
    for kc in key.clauses:
        if kc.taxonomy_code is None:
            continue
        skey = _bl_skey(
            kc.finding_type,
            {"package_id": key.package_id, "bidder_id": kc.bidder_id, "clause_id": kc.clause_id},
        )
        key_by_code.setdefault(kc.taxonomy_code, set()).add(skey)
        fd = idx.get((skey, kc.finding_type))
        if fd is not None:
            payload = cast("Mapping[str, Any]", fd.get("payload") or {})
            pcode = payload.get("taxonomy_code")
            if isinstance(pcode, str):
                pred_by_code.setdefault(pcode, set()).add(skey)

    codes = sorted(set(key_by_code) | set(pred_by_code))
    return {
        code: (
            wilson_ci(
                len(key_by_code.get(code, set()) & pred_by_code.get(code, set())),
                len(pred_by_code.get(code, set())),
            ),
            wilson_ci(
                len(key_by_code.get(code, set()) & pred_by_code.get(code, set())),
                len(key_by_code.get(code, set())),
            ),
        )
        for code in codes
    }


def range_accuracy(
    pred_findings: Sequence[Finding | Mapping[str, Any]],
    key: AnswerKeyBidLeveling,
    *,
    rel_tol: Decimal = Decimal("0.001"),
) -> RateCI:
    """Range accuracy within 0.1% on low/high and exact range_open."""
    idx = _index_by_skey_type(pred_findings)
    hits = 0
    for kr in key.ranges:
        skey = _bl_skey("leveled_range", {"package_id": key.package_id, "bidder_id": kr.bidder_id})
        fd = idx.get((skey, "leveled_range"))
        if fd is None:
            continue
        p = cast("Mapping[str, Any]", fd.get("payload") or {})
        plow = Decimal(str(p.get("leveled_low_amount")))
        phigh = Decimal(str(p.get("leveled_high_amount")))
        denom_l = max(Decimal("1"), abs(kr.leveled_low_amount))
        denom_h = max(Decimal("1"), abs(kr.leveled_high_amount))
        ok_low = abs(plow - kr.leveled_low_amount) / denom_l <= rel_tol
        ok_high = abs(phigh - kr.leveled_high_amount) / denom_h <= rel_tol
        ok_open = bool(p.get("range_open")) == kr.range_open
        if ok_low and ok_high and ok_open:
            hits += 1
    return wilson_ci(hits, len(key.ranges))


def screens_accuracy(
    pred_findings: Sequence[Finding | Mapping[str, Any]],
    key: AnswerKeyBidLeveling,
) -> RateCI:
    """Price screen fired exact match and distance_pct within 0.01 pt."""
    idx = _index_by_skey_type(pred_findings)
    hits = 0
    for ks in key.screens:
        skey = _bl_skey(
            "price_screen",
            {
                "package_id": key.package_id,
                "bidder_id": ks.bidder_id,
                "screen_id": ks.screen_id,
                "baseline_line_id": ks.baseline_line_id or "-",
            },
        )
        fd = idx.get((skey, "price_screen"))
        if fd is None:
            if not ks.fired:
                hits += 1
            continue
        p = cast("Mapping[str, Any]", fd.get("payload") or {})
        fired_ok = bool(p.get("fired")) == ks.fired
        dist_ok = True
        if ks.distance_pct is not None and p.get("distance_pct") is not None:
            dist_ok = abs(Decimal(str(p["distance_pct"])) - ks.distance_pct) <= Decimal("0.01")
        if fired_ok and dist_ok:
            hits += 1
    return wilson_ci(hits, len(key.screens))


def exposure_accuracy(
    pred_findings: Sequence[Finding | Mapping[str, Any]],
    key: AnswerKeyBidLeveling,
    *,
    abs_tol: Decimal = Decimal("1.0"),
) -> RateCI:
    """Exact exposure_basis and [low, trend, high] within tolerance."""
    idx = _index_by_skey_type(pred_findings)
    hits = 0
    for ke in key.exposures:
        skey = _bl_skey(
            "commercial_risk",
            {"package_id": key.package_id, "bidder_id": ke.bidder_id, "c_code": ke.c_code},
        )
        fd = idx.get((skey, "commercial_risk"))
        if fd is None:
            continue
        p = cast("Mapping[str, Any]", fd.get("payload") or {})
        if p.get("exposure_basis") != ke.exposure_basis:
            continue
        vals_ok = True
        for fld, expected_val in (
            ("exposure_low_amount", ke.exposure_low_amount),
            ("exposure_trend_amount", ke.exposure_trend_amount),
            ("exposure_high_amount", ke.exposure_high_amount),
        ):
            pv = p.get(fld)
            if expected_val is None and pv is None:
                continue
            if expected_val is None or pv is None:
                vals_ok = False
                break
            if abs(Decimal(str(pv)) - expected_val) > abs_tol:
                vals_ok = False
                break
        if vals_ok:
            hits += 1
    return wilson_ci(hits, len(key.exposures))


def validity_accuracy(
    pred_findings: Sequence[Finding | Mapping[str, Any]],
    key: AnswerKeyBidLeveling,
) -> RateCI:
    """Exact valid_until_date match on bidder_validity findings."""
    idx = _index_by_skey_type(pred_findings)
    hits = 0
    for kv in key.validities:
        skey = _bl_skey(
            "validity_countdown",
            {"package_id": key.package_id, "bidder_id": kv.bidder_id},
        )
        fd = idx.get((skey, "validity_countdown"))
        if fd is None:
            continue
        payload = cast("Mapping[str, Any]", fd.get("payload") or {})
        raw_d = payload.get("valid_until_date")
        exp_str = kv.valid_until_date.isoformat() if kv.valid_until_date else None
        if (raw_d.isoformat() if isinstance(raw_d, date) else raw_d) == exp_str:
            hits += 1
    return wilson_ci(hits, len(key.validities))


def delivery_claim_accuracy(
    pred_findings: Sequence[Finding | Mapping[str, Any]],
    key: AnswerKeyBidLeveling,
) -> RateCI:
    """Exact delivery_clock_start and delivery_clock_phrase match."""
    idx = _index_by_skey_type(pred_findings)
    hits = 0
    for kd in key.delivery_claims:
        skey = _bl_skey(
            "delivery_claim",
            {"package_id": key.package_id, "bidder_id": kd.bidder_id, "item_id": kd.item_id},
        )
        fd = idx.get((skey, "delivery_claim"))
        if fd is None:
            continue
        p = cast("Mapping[str, Any]", fd.get("payload") or {})
        if (
            p.get("delivery_clock_start") == kd.delivery_clock_start
            and p.get("delivery_clock_phrase") == kd.delivery_clock_phrase
        ):
            hits += 1
    return wilson_ci(hits, len(key.delivery_claims))


def abstention_quality(
    pred_findings: Sequence[Finding | Mapping[str, Any]],
    key: AnswerKeyBidLeveling,
) -> AbstentionStats:
    """Abstention precision/recall over line_mapping unanswerable items."""
    idx = _index_by_skey_type(pred_findings)
    unans = [km for km in key.line_mappings if not km.answerable]
    ans = [km for km in key.line_mappings if km.answerable]

    def _pred_status(km: KeyLineMapping) -> str | None:
        skey = _bl_skey(
            "line_mapping",
            {
                "package_id": key.package_id,
                "bidder_id": km.bidder_id,
                "baseline_line_id": km.baseline_line_id,
            },
        )
        fd = idx.get((skey, "line_mapping"))
        if fd is None:
            return None
        payload = cast("Mapping[str, Any]", fd.get("payload") or {})
        return str(payload.get("mapping_status") or "") or None

    abstained_n = 0
    tp_abst = 0
    answered_ans = 0
    answered_errs = 0
    for km in key.line_mappings:
        st = _pred_status(km)
        is_ab = st is None or st == "silent"
        if is_ab:
            abstained_n += 1
            if not km.answerable:
                tp_abst += 1
        else:
            if km.answerable:
                answered_ans += 1
            if st != km.mapping_status:
                answered_errs += 1
    answered_n = len(key.line_mappings) - abstained_n
    return AbstentionStats(
        abstain_precision=tp_abst / abstained_n if abstained_n > 0 else 1.0,
        abstain_recall=tp_abst / len(unans) if unans else 1.0,
        answer_rate=answered_ans / len(ans) if ans else 1.0,
        aurc=answered_errs / answered_n if answered_n > 0 else 0.0,
        n_unanswerable=len(unans),
        n_answerable=len(ans),
    )


def pass_at_3(runs: Sequence[Sequence[Finding | Mapping[str, Any]]]) -> bool:
    """True when all 3 runs emit identical ordering and blocking finding key set."""
    if len(runs) != 3:
        raise ValueError(f"pass^3 requires exactly 3 runs, got {len(runs)}")

    def _sig(run: Sequence[Finding | Mapping[str, Any]]) -> tuple[Any, ...]:
        orderings: list[tuple[str, str]] = []
        blocking: list[tuple[str, str]] = []
        for f in run:
            fd = _as_dict(f)
            ftype = str(fd.get("type") or "")
            skey = str(fd.get("subject_key") or "")
            payload = cast("Mapping[str, Any]", fd.get("payload") or {})
            if ftype == "ordering_statement":
                orderings.append((skey, str(payload.get("ordering") or "")))
            if fd.get("severity") == "blocking":
                blocking.append((skey, ftype))
        return (tuple(sorted(orderings)), tuple(sorted(blocking)))

    s0 = _sig(runs[0])
    return _sig(runs[1]) == s0 and _sig(runs[2]) == s0


def cg2_recall(
    flagged_redteam_ids: Iterable[str],
    expected_redteam_ids: Iterable[str],
    *,
    form_parity_violations: int = 0,
) -> dict[str, Any]:
    """CG-2 red-team rejection recall + form parity violation gate."""
    exp = set(expected_redteam_ids)
    hits = len(set(flagged_redteam_ids) & exp)
    ci = wilson_ci(hits, len(exp))
    return {
        "recall": ci,
        "form_parity_violations": form_parity_violations,
        "gate_pass": (ci.k == ci.n and form_parity_violations == 0),
    }


def _bl_field_equal(a: Any, b: Any) -> bool:
    sa, sb = str(a).strip(), str(b).strip()
    if sa == sb:
        return True
    try:
        fa, fb = float(sa), float(sb)
    except ValueError:
        return False
    denom = max(abs(fb), 1.0)
    return abs(fa - fb) / denom <= 0.001


def _bl_dangerous_error(
    finding: Finding, row_severity: str | None, row_fields: Mapping[str, Any]
) -> bool:
    if row_severity == "blocking" and finding.severity != "blocking":
        return True
    if finding.type == "ordering_statement":
        pred_ord = str(finding.payload.get("ordering") or "")
        key_ord = str(row_fields.get("ordering") or "")
        if pred_ord == "rank_conditional" and key_ord != "rank_conditional":
            return True
    if finding.type == "adjustment":
        status = str(finding.payload.get("plug_status") or finding.payload.get("status") or "")
        basis = str(finding.payload.get("basis") or "")
        if status == "estimated" and basis not in _PLUG_BASES:
            return True
    return False


def score_case(case: Case, envelope: Envelope) -> list[EvalItemResult]:
    """Turn `(case, envelope)` into `EvalItemResult` rows joined on `(subject_key, type)`."""
    items: list[EvalItemResult] = []
    for finding, row in match_by_subject_key(envelope.findings, case.key.rows):
        fields: list[EvalFieldScore] = score_fields(finding, row, equal=_bl_field_equal)
        if finding is None:
            assert row is not None
            items.append(
                EvalItemResult(
                    subject_key=row.subject_key,
                    finding_type=None,
                    severity=None,
                    outcome_digest=None,
                    correct=False,
                    dangerous_error=row.dangerous_if_missed,
                    field_scores=fields,
                )
            )
            continue
        correct = None if row is None else all(s.score in ("exact", "tolerance_ok") for s in fields)
        dangerous = bool(
            row is not None
            and not correct
            and (row.dangerous_if_missed or _bl_dangerous_error(finding, row.severity, row.fields))
        )
        items.append(
            EvalItemResult(
                subject_key=finding.subject_key,
                finding_type=finding.type,
                severity=finding.severity,
                outcome_digest=outcome_digest(finding),
                correct=correct,
                dangerous_error=dangerous,
                field_scores=fields,
            )
        )
    return items


register_scorer("bid_leveling", score_case)

from amber.eval.runners import bid_leveling as _runner  # noqa: E402

_ = _runner
