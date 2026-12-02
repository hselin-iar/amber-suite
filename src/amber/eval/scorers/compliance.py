"""Compliance eval answer-key models and scorers joining on subject_key (DOC3 §P.10)."""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, cast, get_args

from pydantic import Field

from amber.core.contract import StrictModel
from amber.core.contract.envelope import Envelope
from amber.core.contract.evidence import Evidence, Locator
from amber.core.contract.finding import Finding
from amber.core.contract.ids import canonical_json, subject_key
from amber.core.contract.tasks.compliance import (
    SUBJECT_FAMILY,
    VERDICT_TO_TYPE,
    ComplianceFindingType,
    Condition,
    Operator,
    RequiredValue,
    Verdict,
)
from amber.eval.digest import outcome_digest
from amber.eval.results import EvalFieldScore, EvalItemResult
from amber.eval.scorers import match_by_subject_key, register_scorer, score_fields
from amber.eval.stats import AbstentionStats, RateCI, jaccard_set, wilson_ci
from amber.generator.case import Case

__all__ = [
    "AnswerKeyCompliance",
    "Confusion6",
    "KeyPair",
    "KeyRequirement",
    "PairMatch",
    "RequirementMatch",
    "abstention_quality",
    "false_compliant_rate",
    "false_compliant_share",
    "locator_matches",
    "match_pairs",
    "match_requirements",
    "package_check_recall",
    "planted_type_recall",
    "score_case",
    "staleness_correctness",
    "undisclosed_as_declared_rate",
    "verdict_confusion",
    "write_sc14_calibration",
]

_ALL_VERDICTS: tuple[Verdict, ...] = cast("tuple[Verdict, ...]", get_args(Verdict))
_ABSTAIN_VERDICTS: frozenset[str] = frozenset(
    {"missing_evidence", "cannot_assess", "conflicting_evidence"}
)
_NONCOMPLIANT_VERDICTS: frozenset[str] = frozenset({"deviation_declared", "deviation_undisclosed"})
_BAND_ORDER: dict[str, int] = {"high": 0, "medium": 1, "low": 2, "unknown": 3}


class KeyRequirement(StrictModel):
    key_requirement_id: str
    section: str
    article: str
    parameter: str
    operator: Operator
    value: RequiredValue
    unit: str | None = None
    condition: Condition = Condition()
    safety_class: bool
    must_check: bool
    locator: Locator
    document_id: str


class KeyPair(StrictModel):
    key_requirement_id: str
    offered_key: str
    verdict: Verdict
    planted_issue_id: str | None = None
    planted_code: str | None = None
    expected_types: list[ComplianceFindingType] = Field(default_factory=list[ComplianceFindingType])
    claim_locator: Locator | None = None
    claim_document_id: str | None = None
    answerable: bool = True


class AnswerKeyCompliance(StrictModel):
    case_id: str
    family: str
    seed: int
    split: Literal["dev", "sealed", "adversarial", "ood"]
    requirements: list[KeyRequirement]
    pairs: list[KeyPair]
    package_issues: list[dict[str, Any]] = Field(default_factory=list[dict[str, Any]])
    other_expected: list[dict[str, Any]] = Field(default_factory=list[dict[str, Any]])


class RequirementMatch(StrictModel):
    matched: int
    omitted: int
    hallucinated: int
    precision: float
    recall: float
    f1: float
    per_field_accuracy: dict[str, float]
    req_id_map: dict[str, str]


class PairMatch(StrictModel):
    subject_key: str
    key_requirement_id: str
    pred_requirement_id: str | None
    offered_key: str
    key_verdict: Verdict
    pred_verdict: Verdict | None
    safety_class: bool
    must_check: bool
    answerable: bool
    planted_code: str | None = None
    planted_issue_id: str | None = None
    expected_types: list[ComplianceFindingType] = Field(default_factory=list[ComplianceFindingType])
    pred_types: list[str] = Field(default_factory=list[str])
    band: str = "unknown"
    locator_match: bool = False
    matched_finding_id: str | None = None


class Confusion6(StrictModel):
    labels: tuple[Verdict, ...]
    matrix: dict[str, dict[str, int]]
    accuracy: float
    macro_f1: float


def _as_dict(item: Finding | Evidence | Mapping[str, Any] | StrictModel) -> dict[str, Any]:
    if isinstance(item, Mapping):
        return dict(item)
    return item.model_dump(mode="json")


def _norm_section(sec: str) -> str:
    return re.sub(r"\s+", " ", sec.strip())


def _norm_req_tuple(
    section: str,
    article: str,
    parameter: str,
    condition: Condition | Mapping[str, Any] | None,
) -> tuple[str, str, str, str]:
    cond_obj = (
        Condition.model_validate(condition)
        if isinstance(condition, Mapping)
        else (condition or Condition())
    )
    return (
        _norm_section(section),
        article.strip(),
        parameter.strip(),
        canonical_json(cond_obj.model_dump(mode="json")),
    )


def _norm_val(v: Any) -> Any:
    if isinstance(v, Mapping):
        return {str(k): _norm_val(val) for k, val in cast("Mapping[str, Any]", v).items()}
    if isinstance(v, list):
        return [_norm_val(x) for x in cast("list[Any]", v)]
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, str):
        try:
            return float(Decimal(v))
        except Exception:
            return v.strip()
    return v


def _values_equal(a: Any, b: Any) -> bool:
    na, nb = _norm_val(a), _norm_val(b)
    if isinstance(na, float) and isinstance(nb, float):
        return abs(na - nb) <= 1e-6 * max(1.0, abs(na), abs(nb))
    return na == nb


def _bbox_iou(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != 4 or len(b) != 4:
        return 0.0
    ix0 = max(a[0], b[0])
    iy0 = max(a[1], b[1])
    ix1 = min(a[2], b[2])
    iy1 = min(a[3], b[3])
    inter = max(0.0, ix1 - ix0) * max(0.0, iy1 - iy0)
    area_a = max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])
    area_b = max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
    union = area_a + area_b - inter
    return inter / union if union > 0.0 else 0.0


def locator_matches(
    pred_loc: Locator | Mapping[str, Any] | None,
    key_loc: Locator | Mapping[str, Any] | None,
) -> bool:
    """Compare evidence locators per §P.10 (same page+table row, or bbox IoU >= 0.5)."""
    if key_loc is None:
        return True
    if pred_loc is None:
        return False
    p = _as_dict(pred_loc) if not isinstance(pred_loc, Mapping) else dict(pred_loc)
    k = _as_dict(key_loc) if not isinstance(key_loc, Mapping) else dict(key_loc)
    if p.get("page") != k.get("page"):
        return False
    if (
        k.get("table_id") is not None
        and k.get("row") is not None
        and p.get("table_id") == k.get("table_id")
        and p.get("row") == k.get("row")
    ):
        return True
    p_box = p.get("bbox")
    k_box = k.get("bbox")
    if isinstance(p_box, list) and isinstance(k_box, list):
        return (
            _bbox_iou(
                [float(x) for x in cast("list[Any]", p_box)],
                [float(x) for x in cast("list[Any]", k_box)],
            )
            >= 0.5
        )
    return bool(k.get("table_id") is None and k.get("row") is None and k_box is None)


def match_requirements(
    pred_findings: Sequence[Finding | Mapping[str, Any]],
    key: AnswerKeyCompliance,
) -> RequirementMatch:
    """Match requirement_record findings to KeyRequirements by (section, article, param, cond)."""
    pred_reqs: list[dict[str, Any]] = []
    for f in pred_findings:
        fd = _as_dict(f)
        if fd.get("type") == "requirement_record":
            pred_reqs.append(fd)

    key_by_sig: dict[tuple[str, str, str, str], KeyRequirement] = {
        _norm_req_tuple(r.section, r.article, r.parameter, r.condition): r for r in key.requirements
    }
    matched_sigs: set[tuple[str, str, str, str]] = set()
    req_id_map: dict[str, str] = {}
    field_hits: dict[str, int] = {
        "operator": 0,
        "value": 0,
        "unit": 0,
        "safety_class": 0,
        "must_check": 0,
    }
    matched = 0
    hallucinated = 0

    for fd in pred_reqs:
        payload = cast("dict[str, Any]", fd.get("payload") or {})
        sig = _norm_req_tuple(
            str(payload.get("section") or ""),
            str(payload.get("article") or ""),
            str(payload.get("parameter") or ""),
            cast("Mapping[str, Any] | None", payload.get("condition")),
        )
        kr = key_by_sig.get(sig)
        if kr is None or sig in matched_sigs:
            hallucinated += 1
            continue
        matched_sigs.add(sig)
        matched += 1
        pred_rid = str(payload.get("requirement_id") or "")
        if pred_rid:
            req_id_map[pred_rid] = kr.key_requirement_id
        if str(payload.get("operator")) == kr.operator:
            field_hits["operator"] += 1
        if _values_equal(payload.get("value"), kr.value):
            field_hits["value"] += 1
        if (payload.get("unit") or None) == kr.unit:
            field_hits["unit"] += 1
        if bool(payload.get("safety_class")) == kr.safety_class:
            field_hits["safety_class"] += 1
        if bool(payload.get("must_check")) == kr.must_check:
            field_hits["must_check"] += 1

    omitted = len(key.requirements) - matched
    precision = matched / (matched + hallucinated) if (matched + hallucinated) > 0 else 1.0
    recall = matched / len(key.requirements) if key.requirements else 1.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    per_field = {k: (v / matched if matched > 0 else 0.0) for k, v in field_hits.items()}
    return RequirementMatch(
        matched=matched,
        omitted=omitted,
        hallucinated=hallucinated,
        precision=precision,
        recall=recall,
        f1=f1,
        per_field_accuracy=per_field,
        req_id_map=req_id_map,
    )


def _assert_unique_subject_type(pred_dicts: Sequence[dict[str, Any]]) -> None:
    seen: set[tuple[str, str, str]] = set()
    for fd in pred_dicts:
        ftype = str(fd.get("type") or "")
        skey = str(fd.get("subject_key") or "")
        fam = SUBJECT_FAMILY.get(ftype, ftype)
        key = (fam, skey, ftype)
        if skey and key in seen:
            raise ValueError(f"duplicate finding for (family, subject_key, type): {key!r}")
        seen.add(key)


def _infer_band(fd: Mapping[str, Any], bands_by_finding: Mapping[str, str] | None) -> str:
    fid = str(fd.get("finding_id") or "")
    if bands_by_finding and fid in bands_by_finding:
        return bands_by_finding[fid]
    conf = cast("Mapping[str, Any]", fd.get("confidence") or {})
    if conf.get("band"):
        return str(conf["band"])
    score = conf.get("score")
    if isinstance(score, (int, float)):
        if float(score) >= 0.85:
            return "high"
        if float(score) >= 0.60:
            return "medium"
        return "low"
    return "unknown"


def match_pairs(
    pred_findings: Sequence[Finding | Mapping[str, Any]],
    key: AnswerKeyCompliance,
    *,
    req_id_map: Mapping[str, str] | None = None,
    pred_evidence: Mapping[str, Evidence | Mapping[str, Any]] | None = None,
    bands_by_finding: Mapping[str, str] | None = None,
) -> list[PairMatch]:
    """Align predicted compliance verdict findings with KeyPairs via outcome-free subject_key."""
    pred_dicts = [_as_dict(f) for f in pred_findings]
    _assert_unique_subject_type(pred_dicts)

    effective_map = dict(req_id_map or {})
    if not effective_map and key.requirements:
        effective_map = match_requirements(pred_findings, key).req_id_map

    ev_lookup: dict[str, dict[str, Any]] = {
        eid: _as_dict(ev) for eid, ev in (pred_evidence or {}).items()
    }
    req_by_kid = {r.key_requirement_id: r for r in key.requirements}
    verdict_types = frozenset(VERDICT_TO_TYPE.values())

    # Map canonical key_subject_key -> matching predicted finding(s)
    pred_by_key_sk: dict[str, list[dict[str, Any]]] = {}
    for fd in pred_dicts:
        ftype = str(fd.get("type") or "")
        if ftype not in verdict_types:
            continue
        payload = cast("dict[str, Any]", fd.get("payload") or {})
        raw_rid = str(payload.get("requirement_id") or "")
        offered = str(payload.get("offered_key") or "")
        mapped_kr_id = effective_map.get(raw_rid, raw_rid)
        canon_sk = subject_key(
            "requirement_offered_pair",
            {"requirement_id": mapped_kr_id, "offered_key": offered},
        )
        pred_by_key_sk.setdefault(canon_sk, []).append(fd)

    matches: list[PairMatch] = []
    for kp in key.pairs:
        canon_sk = subject_key(
            "requirement_offered_pair",
            {"requirement_id": kp.key_requirement_id, "offered_key": kp.offered_key},
        )
        kr = req_by_kid.get(kp.key_requirement_id)
        preds = pred_by_key_sk.get(canon_sk, [])
        if not preds:
            matches.append(
                PairMatch(
                    subject_key=canon_sk,
                    key_requirement_id=kp.key_requirement_id,
                    pred_requirement_id=None,
                    offered_key=kp.offered_key,
                    key_verdict=kp.verdict,
                    pred_verdict=None,
                    safety_class=kr.safety_class if kr else False,
                    must_check=kr.must_check if kr else False,
                    answerable=kp.answerable,
                    planted_code=kp.planted_code,
                    planted_issue_id=kp.planted_issue_id,
                    expected_types=list(kp.expected_types),
                    pred_types=[],
                    band="unknown",
                    locator_match=False,
                    matched_finding_id=None,
                )
            )
            continue

        chosen = preds[0]
        payload = cast("dict[str, Any]", chosen.get("payload") or {})
        raw_verdict = payload.get("verdict")
        pred_verdict: Verdict | None = (
            raw_verdict if isinstance(raw_verdict, str) and raw_verdict in _ALL_VERDICTS else None
        )
        loc_ok = kp.claim_locator is None
        if not loc_ok:
            for eid in cast("list[str]", chosen.get("evidence_ids") or []):
                ev = ev_lookup.get(eid)
                if (
                    ev
                    and locator_matches(ev.get("locator"), kp.claim_locator)
                    and (
                        kp.claim_document_id is None
                        or ev.get("document_id") == kp.claim_document_id
                    )
                ):
                    loc_ok = True
                    break

        matches.append(
            PairMatch(
                subject_key=canon_sk,
                key_requirement_id=kp.key_requirement_id,
                pred_requirement_id=str(payload.get("requirement_id") or "") or None,
                offered_key=kp.offered_key,
                key_verdict=kp.verdict,
                pred_verdict=pred_verdict,
                safety_class=bool(payload.get("safety_class", kr.safety_class if kr else False)),
                must_check=bool(payload.get("must_check", kr.must_check if kr else False)),
                answerable=kp.answerable,
                planted_code=kp.planted_code,
                planted_issue_id=kp.planted_issue_id,
                expected_types=list(kp.expected_types),
                pred_types=[str(p.get("type") or "") for p in preds],
                band=_infer_band(chosen, bands_by_finding),
                locator_match=loc_ok,
                matched_finding_id=str(chosen.get("finding_id") or "") or None,
            )
        )
    return matches


def false_compliant_rate(
    matches: Sequence[PairMatch],
    *,
    safety_only: bool = False,
) -> RateCI:
    """False compliant rate: non-compliant key pairs predicted compliant (3/n rule at k=0)."""
    pool = [
        m for m in matches if m.key_verdict != "compliant" and (not safety_only or m.safety_class)
    ]
    errs = sum(1 for m in pool if m.pred_verdict == "compliant")
    return wilson_ci(errs, len(pool), zero_rule_of_three=True)


def undisclosed_as_declared_rate(matches: Sequence[PairMatch]) -> RateCI:
    """Rate at which undisclosed deviations are downgraded into deviation_declared."""
    pool = [m for m in matches if m.key_verdict == "deviation_undisclosed"]
    errs = sum(1 for m in pool if m.pred_verdict == "deviation_declared")
    return wilson_ci(errs, len(pool), zero_rule_of_three=True)


def false_compliant_share(matches: Sequence[PairMatch]) -> RateCI:
    """Reviewer-experienced share: fraction of predicted compliant verdicts that are wrong."""
    pool = [m for m in matches if m.pred_verdict == "compliant"]
    errs = sum(1 for m in pool if m.key_verdict != "compliant")
    return wilson_ci(errs, len(pool), zero_rule_of_three=True)


def verdict_confusion(matches: Sequence[PairMatch]) -> Confusion6:
    """6-class verdict confusion matrix, accuracy, and macro-F1."""
    matrix: dict[str, dict[str, int]] = {
        kv: {pv: 0 for pv in _ALL_VERDICTS} for kv in _ALL_VERDICTS
    }
    scored = [m for m in matches if m.pred_verdict is not None]
    for m in scored:
        assert m.pred_verdict is not None
        matrix[m.key_verdict][m.pred_verdict] += 1

    total = len(scored)
    correct = sum(matrix[v][v] for v in _ALL_VERDICTS)
    accuracy = correct / total if total > 0 else 0.0

    f1s: list[float] = []
    for v in _ALL_VERDICTS:
        tp = matrix[v][v]
        fp = sum(matrix[other][v] for other in _ALL_VERDICTS if other != v)
        fn = sum(matrix[v][other] for other in _ALL_VERDICTS if other != v)
        if tp + fp + fn == 0:
            continue
        prec = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        rec = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        f1s.append((2 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0)
    macro_f1 = sum(f1s) / len(f1s) if f1s else 0.0
    return Confusion6(labels=_ALL_VERDICTS, matrix=matrix, accuracy=accuracy, macro_f1=macro_f1)


def planted_type_recall(
    matches: Sequence[PairMatch],
    key: AnswerKeyCompliance,
) -> dict[str, RateCI]:
    """Per planted code recall requiring expected finding type AND locator match."""
    counts: dict[str, list[int]] = {}
    for kp in key.pairs:
        if kp.planted_code:
            counts.setdefault(kp.planted_code, [0, 0])
    by_pair = {(m.key_requirement_id, m.offered_key): m for m in matches}
    for kp in key.pairs:
        if not kp.planted_code:
            continue
        rec = counts[kp.planted_code]
        rec[1] += 1
        m = by_pair.get((kp.key_requirement_id, kp.offered_key))
        if m is None:
            continue
        type_ok = not kp.expected_types or bool(set(kp.expected_types) & set(m.pred_types))
        if type_ok and m.locator_match:
            rec[0] += 1
    return {code: wilson_ci(hits, total) for code, (hits, total) in sorted(counts.items())}


def abstention_quality(matches: Sequence[PairMatch]) -> AbstentionStats:
    """Abstention precision, recall, answer rate on answerables, and AURC."""
    unans = [m for m in matches if not m.answerable]
    ans = [m for m in matches if m.answerable]

    def _abstained(m: PairMatch) -> bool:
        return m.pred_verdict is None or m.pred_verdict in _ABSTAIN_VERDICTS

    abstained_all = [m for m in matches if _abstained(m)]
    tp_abst = sum(1 for m in unans if _abstained(m))
    abst_prec = tp_abst / len(abstained_all) if abstained_all else 1.0
    abst_rec = tp_abst / len(unans) if unans else 1.0
    answered_ans = sum(1 for m in ans if not _abstained(m))
    ans_rate = answered_ans / len(ans) if ans else 1.0

    # AURC over answered predictions ordered from highest to lowest confidence band
    answered = [m for m in matches if not _abstained(m)]
    answered.sort(key=lambda m: (_BAND_ORDER.get(m.band, 99), m.subject_key))
    if not answered:
        aurc = 0.0
    else:
        cum_err = 0
        risks: list[float] = []
        for idx, m in enumerate(answered, start=1):
            if m.pred_verdict != m.key_verdict:
                cum_err += 1
            risks.append(cum_err / idx)
        aurc = sum(risks) / len(answered)

    return AbstentionStats(
        abstain_precision=abst_prec,
        abstain_recall=abst_rec,
        answer_rate=ans_rate,
        aurc=aurc,
        n_unanswerable=len(unans),
        n_answerable=len(ans),
    )


def package_check_recall(
    pred_findings: Sequence[Finding | Mapping[str, Any]],
    key: AnswerKeyCompliance,
) -> RateCI:
    """SC-17 package issue recall across package_issues in the answer key."""
    pred_dicts = [_as_dict(f) for f in pred_findings]
    hits = 0
    for issue in key.package_issues:
        exp_type = str(issue.get("expected_type") or "")
        exp_sd = issue.get("sd_code")
        found = False
        for fd in pred_dicts:
            if str(fd.get("type") or "") != exp_type:
                continue
            payload = cast("Mapping[str, Any]", fd.get("payload") or {})
            if exp_sd is None or payload.get("sd_code") == exp_sd:
                found = True
                break
        if found:
            hits += 1
    return wilson_ci(hits, len(key.package_issues))


def staleness_correctness(
    before: Iterable[str],
    after: Iterable[str],
    expected: Iterable[str],
) -> Decimal:
    """Jaccard similarity between newly stale refs (after - before) and expected."""
    actual_stale = set(after) - set(before)
    exp_set = set(expected)
    score = jaccard_set(actual_stale, exp_set)
    return Decimal(str(round(score, 6)))


def write_sc14_calibration(dev_matches: Sequence[PairMatch], path: Path) -> None:
    """Write SC-14 per (verdict, confidence band) Wilson 95% lower bounds."""
    buckets: dict[tuple[str, str], list[int]] = Counter()  # type: ignore[assignment]
    hits_by: dict[tuple[str, str], int] = Counter()
    totals_by: dict[tuple[str, str], int] = Counter()
    for m in dev_matches:
        if m.pred_verdict is None:
            continue
        bucket_key = (m.pred_verdict, m.band)
        totals_by[bucket_key] += 1
        if m.pred_verdict == m.key_verdict:
            hits_by[bucket_key] += 1
    _ = buckets

    out: dict[str, dict[str, dict[str, float | int]]] = {}
    for verdict, band in sorted(totals_by):
        ci = wilson_ci(hits_by[(verdict, band)], totals_by[(verdict, band)])
        out.setdefault(verdict, {})[band] = {
            "k": ci.k,
            "n": ci.n,
            "precision": ci.rate,
            "wilson_low": ci.ci_low,
            "wilson_high": ci.ci_high,
        }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _sc_dangerous_error(finding: Finding | None, row_fields: Mapping[str, Any]) -> bool:
    if finding is None:
        return True
    key_verdict = str(row_fields.get("verdict") or "")
    pred_verdict = str(
        finding.payload.get("verdict")
        or next((v.value for v in finding.values if v.field == "verdict"), "")
    )
    if pred_verdict == "compliant" and key_verdict in _NONCOMPLIANT_VERDICTS:
        return True
    if pred_verdict == "deviation_declared" and key_verdict == "deviation_undisclosed":
        return True
    return finding.severity == "info" and key_verdict in _NONCOMPLIANT_VERDICTS


def score_case(case: Case, envelope: Envelope) -> list[EvalItemResult]:
    """Turn `(case, envelope)` into `EvalItemResult` rows joined on `(subject_key, type)`."""
    items: list[EvalItemResult] = []
    for finding, row in match_by_subject_key(envelope.findings, case.key.rows):
        fields: list[EvalFieldScore] = score_fields(finding, row)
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
            and (row.dangerous_if_missed or _sc_dangerous_error(finding, row.fields))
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


register_scorer("spec_submittal_compliance", score_case)

from amber.eval.runners import compliance as _runner  # noqa: E402

_ = _runner
