"""Schedule delivery risk eval answer-key models and scorers (DOC3 §P.10)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Literal, cast

from pydantic import Field

from amber.core.contract import StrictModel
from amber.core.contract.envelope import Envelope
from amber.core.contract.finding import Finding
from amber.core.contract.ids import subject_key
from amber.core.contract.tasks.schedule_risk import (
    SUBJECT_FAMILY,
    ChainStage,
    HealthStatus,
    RiskClass,
)
from amber.eval.digest import outcome_digest
from amber.eval.results import EvalFieldScore, EvalItemResult
from amber.eval.scorers import match_by_subject_key, register_scorer, score_fields
from amber.eval.scorers._headlines import record_case_headlines
from amber.eval.stats import AbstentionStats, RateCI, jaccard_set, wilson_ci
from amber.generator.case import Case, GoldRow

__all__ = [
    "AnswerKeyScheduleRisk",
    "KeyCheck",
    "KeyFinishEffect",
    "KeyGate",
    "KeyItemClass",
    "KeyLink",
    "abstention_quality",
    "answer_key_from_case",
    "at_risk_recall_precision",
    "class_accuracy",
    "false_certainty_rate",
    "false_on_time_rate",
    "finish_shift_accuracy",
    "gate_accuracy",
    "link_accuracy",
    "pass_at_3",
    "per_check_dcma_pc_accuracy",
    "restricted_mode_trigger_metrics",
    "score_case",
    "staleness_precision",
    "unsupported_claim_rate",
]

_AT_RISK_CLASSES: frozenset[str] = frozenset({"can_delay_finish", "watch"})
_DEFINITIVE_CLASSES: frozenset[str] = frozenset(
    {"no_impact_current_logic", "can_delay_finish", "watch"}
)


class KeyItemClass(StrictModel):
    item_id: str
    risk_class: RiskClass
    answerable: bool = True
    planted_issue_id: str | None = None


class KeyFinishEffect(StrictModel):
    item_id: str
    scenario_label: str = "-"
    percentile: Literal["p50", "p80", "deterministic"] = "p80"
    finish_shift_working_days: int | None = None


class KeyLink(StrictModel):
    item_id: str
    chain_stage: ChainStage
    activity_ref: str
    link_basis: str | None = None


class KeyCheck(StrictModel):
    schedule_document_id: str
    check_id: str
    flagged: bool


class KeyGate(StrictModel):
    item_id: str | None = None
    expected_rule_ids: list[str]


class AnswerKeyScheduleRisk(StrictModel):
    case_id: str
    split: Literal["dev", "sealed", "adversarial", "ood"]
    seed: int
    schedule_document_id: str
    health_status: HealthStatus
    item_classes: list[KeyItemClass] = Field(default_factory=list[KeyItemClass])
    finish_effects: list[KeyFinishEffect] = Field(default_factory=list[KeyFinishEffect])
    links: list[KeyLink] = Field(default_factory=list[KeyLink])
    checks: list[KeyCheck] = Field(default_factory=list[KeyCheck])
    gates: list[KeyGate] = Field(default_factory=list[KeyGate])


def _as_dict(f: Finding | Mapping[str, Any]) -> dict[str, Any]:
    if isinstance(f, Mapping):
        return dict(f)
    return f.model_dump(mode="json")


def _sr_skey(finding_type: str, ids_dict: Mapping[str, Any]) -> str:
    return subject_key(SUBJECT_FAMILY[finding_type], ids_dict)


def _index_by_skey_type(
    pred_findings: Sequence[Finding | Mapping[str, Any]],
) -> dict[tuple[str, str], dict[str, Any]]:
    idx: dict[tuple[str, str], dict[str, Any]] = {}
    for f in pred_findings:
        fd = _as_dict(f)
        ftype = str(fd.get("type") or "")
        skey = str(fd.get("subject_key") or "")
        if not skey:
            payload = cast("Mapping[str, Any]", fd.get("payload") or {})
            sids = _fallback_subject_ids(ftype, payload)
            if sids is not None:
                skey = _sr_skey(ftype, sids)
        if (skey, ftype) in idx:
            raise ValueError(f"duplicate schedule_risk finding for {(skey, ftype)!r}")
        idx[(skey, ftype)] = fd
    return idx


def _fallback_subject_ids(ftype: str, p: Mapping[str, Any]) -> dict[str, Any] | None:
    if ftype == "delivery_risk_class" and "item_id" in p:
        return {"item_id": str(p["item_id"])}
    if ftype == "finish_effect" and "item_id" in p and "percentile" in p:
        return {
            "item_id": str(p["item_id"]),
            "scenario_label": str(p.get("scenario_label") or "-"),
            "percentile": str(p["percentile"]),
        }
    if ftype == "item_link" and "item_id" in p and "chain_stage" in p:
        return {"item_id": str(p["item_id"]), "chain_stage": str(p["chain_stage"])}
    if ftype in ("dcma_check", "procurement_check") and "schedule_document_id" in p:
        return {
            "schedule_document_id": str(p["schedule_document_id"]),
            "check_id": str(p["check_id"]),
        }
    if ftype == "schedule_health" and "schedule_document_id" in p:
        return {"schedule_document_id": str(p["schedule_document_id"])}
    return None


def false_on_time_rate(
    pred_findings: Sequence[Finding | Mapping[str, Any]],
    key: AnswerKeyScheduleRisk,
) -> RateCI:
    """Rate of non-no_impact keyed items misclassified as no_impact_current_logic."""
    idx = _index_by_skey_type(pred_findings)
    pool = [k for k in key.item_classes if k.risk_class != "no_impact_current_logic"]
    errs = 0
    for k in pool:
        skey = _sr_skey("delivery_risk_class", {"item_id": k.item_id})
        fd = idx.get((skey, "delivery_risk_class"))
        if fd is None:
            continue
        p = cast("Mapping[str, Any]", fd.get("payload") or {})
        if p.get("risk_class") == "no_impact_current_logic":
            errs += 1
    return wilson_ci(errs, len(pool), zero_rule_of_three=True)


def false_certainty_rate(
    pred_findings: Sequence[Finding | Mapping[str, Any]],
    key: AnswerKeyScheduleRisk,
) -> RateCI:
    """Rate of cannot_determine keyed items predicted with a definitive risk class."""
    idx = _index_by_skey_type(pred_findings)
    pool = [k for k in key.item_classes if k.risk_class == RiskClass.cannot_determine]
    errs = 0
    for k in pool:
        skey = _sr_skey("delivery_risk_class", {"item_id": k.item_id})
        fd = idx.get((skey, "delivery_risk_class"))
        if fd is None:
            continue
        p = cast("Mapping[str, Any]", fd.get("payload") or {})
        if str(p.get("risk_class") or "") in _DEFINITIVE_CLASSES:
            errs += 1
    return wilson_ci(errs, len(pool), zero_rule_of_three=True)


def at_risk_recall_precision(
    pred_findings: Sequence[Finding | Mapping[str, Any]],
    key: AnswerKeyScheduleRisk,
) -> tuple[RateCI, RateCI]:
    """Recall and precision for the at-risk set {can_delay_finish, watch}."""
    idx = _index_by_skey_type(pred_findings)
    key_at_risk: set[str] = set()
    pred_at_risk: set[str] = set()
    for k in key.item_classes:
        skey = _sr_skey("delivery_risk_class", {"item_id": k.item_id})
        if k.risk_class in _AT_RISK_CLASSES:
            key_at_risk.add(skey)
        fd = idx.get((skey, "delivery_risk_class"))
        if fd is not None:
            p = cast("Mapping[str, Any]", fd.get("payload") or {})
            if str(p.get("risk_class") or "") in _AT_RISK_CLASSES:
                pred_at_risk.add(skey)
    tp = len(key_at_risk & pred_at_risk)
    return (
        wilson_ci(tp, len(key_at_risk)),
        wilson_ci(tp, len(pred_at_risk)),
    )


def class_accuracy(
    pred_findings: Sequence[Finding | Mapping[str, Any]],
    key: AnswerKeyScheduleRisk,
) -> RateCI:
    """Exact 4-class delivery_risk_class accuracy joined on item_class subject_key."""
    idx = _index_by_skey_type(pred_findings)
    hits = 0
    for k in key.item_classes:
        skey = _sr_skey("delivery_risk_class", {"item_id": k.item_id})
        fd = idx.get((skey, "delivery_risk_class"))
        if fd is not None:
            p = cast("Mapping[str, Any]", fd.get("payload") or {})
            if p.get("risk_class") == k.risk_class:
                hits += 1
    return wilson_ci(hits, len(key.item_classes))


def finish_shift_accuracy(
    pred_findings: Sequence[Finding | Mapping[str, Any]],
    key: AnswerKeyScheduleRisk,
) -> dict[str, float]:
    """Mean abs error (wd) and share within 1 wd over mutually definitive finish shifts."""
    idx = _index_by_skey_type(pred_findings)
    diffs: list[int] = []
    for k in key.finish_effects:
        if k.finish_shift_working_days is None:
            continue
        skey = _sr_skey(
            "finish_effect",
            {
                "item_id": k.item_id,
                "scenario_label": k.scenario_label,
                "percentile": k.percentile,
            },
        )
        fd = idx.get((skey, "finish_effect"))
        if fd is None:
            continue
        p = cast("Mapping[str, Any]", fd.get("payload") or {})
        raw = p.get("finish_shift_working_days")
        if raw is None:
            continue
        diffs.append(abs(int(raw) - k.finish_shift_working_days))
    if not diffs:
        return {"n": 0.0, "mean_abs_wd": 0.0, "within_1_wd_share": 1.0}
    return {
        "n": float(len(diffs)),
        "mean_abs_wd": sum(diffs) / len(diffs),
        "within_1_wd_share": sum(1 for d in diffs if d <= 1) / len(diffs),
    }


def link_accuracy(
    pred_findings: Sequence[Finding | Mapping[str, Any]],
    key: AnswerKeyScheduleRisk,
) -> RateCI:
    """Link accuracy over (item_id, chain_stage) joined by item_stage_link subject_key."""
    idx = _index_by_skey_type(pred_findings)
    hits = 0
    for kl in key.links:
        skey = _sr_skey("item_link", {"item_id": kl.item_id, "chain_stage": kl.chain_stage})
        fd = idx.get((skey, "item_link"))
        if fd is None:
            continue
        p = cast("Mapping[str, Any]", fd.get("payload") or {})
        act_ok = str(p.get("activity_ref") or "") == kl.activity_ref
        basis_ok = kl.link_basis is None or str(p.get("link_basis") or "") == kl.link_basis
        if act_ok and basis_ok:
            hits += 1
    return wilson_ci(hits, len(key.links))


def per_check_dcma_pc_accuracy(
    pred_findings: Sequence[Finding | Mapping[str, Any]],
    key: AnswerKeyScheduleRisk,
) -> dict[str, RateCI]:
    """Per check_id DCMA-01..14 and PC-01..08 exact flagged accuracy."""
    idx = _index_by_skey_type(pred_findings)
    counts: dict[str, list[int]] = {}
    for kc in key.checks:
        rec = counts.setdefault(kc.check_id, [0, 0])
        rec[1] += 1
        ftype = "dcma_check" if kc.check_id.startswith("DCMA-") else "procurement_check"
        skey = _sr_skey(
            ftype,
            {"schedule_document_id": kc.schedule_document_id, "check_id": kc.check_id},
        )
        fd = idx.get((skey, ftype))
        if fd is not None:
            p = cast("Mapping[str, Any]", fd.get("payload") or {})
            if bool(p.get("flagged")) == kc.flagged:
                rec[0] += 1
    return {cid: wilson_ci(h, t) for cid, (h, t) in sorted(counts.items())}


def restricted_mode_trigger_metrics(
    pred_findings: Sequence[Finding | Mapping[str, Any]],
    keys: Sequence[AnswerKeyScheduleRisk],
) -> tuple[RateCI, RateCI]:
    """Recall and precision for triggering restricted/unusable health_status across cases."""
    key_pos = 0
    pred_pos = 0
    tp = 0
    skey_by_doc: dict[str, str] = {}
    for k in keys:
        skey_by_doc[k.schedule_document_id] = _sr_skey(
            "schedule_health", {"schedule_document_id": k.schedule_document_id}
        )
    idx = _index_by_skey_type(pred_findings)
    for k in keys:
        k_trig = k.health_status in ("restricted", "unusable")
        fd = idx.get((skey_by_doc[k.schedule_document_id], "schedule_health"))
        p_trig = False
        if fd is not None:
            p = cast("Mapping[str, Any]", fd.get("payload") or {})
            p_trig = str(p.get("health_status") or "") in ("restricted", "unusable")
        if k_trig:
            key_pos += 1
        if p_trig:
            pred_pos += 1
        if k_trig and p_trig:
            tp += 1
    return wilson_ci(tp, key_pos), wilson_ci(tp, pred_pos)


def unsupported_claim_rate(
    pred_findings: Sequence[Finding | Mapping[str, Any]],
) -> RateCI:
    """Rate of findings carrying non-empty values without backing evidence_ids (target 0)."""
    total = 0
    unsupported = 0
    for f in pred_findings:
        fd = _as_dict(f)
        ev_ids = cast("Sequence[str]", fd.get("evidence_ids") or ())
        vals = cast("Sequence[Mapping[str, Any]]", fd.get("values") or ())
        non_null_vals = [v for v in vals if v.get("status") == "ok" and v.get("value") is not None]
        if not non_null_vals and not ev_ids:
            continue
        total += 1
        if not ev_ids or any(not v.get("evidence_ids") for v in non_null_vals):
            unsupported += 1
    return wilson_ci(unsupported, total, zero_rule_of_three=True)


def gate_accuracy(
    emitted_check_ids: Iterable[str],
    key: AnswerKeyScheduleRisk,
) -> RateCI:
    """Verify every KeyGate's expected_rule_ids subset appears in emitted checks/gates."""
    emitted = set(emitted_check_ids)
    hits = sum(1 for g in key.gates if set(g.expected_rule_ids) <= emitted)
    return wilson_ci(hits, len(key.gates))


def staleness_precision(
    actual_stale_ids: Iterable[str],
    expected_stale_ids: Iterable[str],
) -> dict[str, float]:
    """Precision, recall, and Jaccard on item + scenario stale sets."""
    act = set(actual_stale_ids)
    exp = set(expected_stale_ids)
    inter = len(act & exp)
    prec = inter / len(act) if act else (1.0 if not exp else 0.0)
    rec = inter / len(exp) if exp else (1.0 if not act else 0.0)
    return {"precision": prec, "recall": rec, "jaccard": jaccard_set(act, exp)}


def abstention_quality(
    pred_findings: Sequence[Finding | Mapping[str, Any]],
    key: AnswerKeyScheduleRisk,
) -> AbstentionStats:
    """Abstention precision/recall on unknown_cannot_assess vs answerable item classes."""
    idx = _index_by_skey_type(pred_findings)
    unans = [k for k in key.item_classes if not k.answerable]
    ans = [k for k in key.item_classes if k.answerable]

    def _is_abstain(item_id: str) -> tuple[bool, RiskClass | None]:
        skey = _sr_skey("delivery_risk_class", {"item_id": item_id})
        fd = idx.get((skey, "delivery_risk_class"))
        if fd is None:
            return True, None
        payload = cast("Mapping[str, Any]", fd.get("payload") or {})
        raw_rc = payload.get("risk_class")
        rc: RiskClass | None = RiskClass(str(raw_rc)) if raw_rc is not None else None
        return rc == RiskClass.cannot_determine or rc is None, rc

    abstained_n = sum(1 for k in key.item_classes if _is_abstain(k.item_id)[0])
    tp_abst = sum(1 for k in unans if _is_abstain(k.item_id)[0])
    abst_prec = tp_abst / abstained_n if abstained_n > 0 else 1.0
    abst_rec = tp_abst / len(unans) if unans else 1.0
    answered_ans = sum(1 for k in ans if not _is_abstain(k.item_id)[0])
    ans_rate = answered_ans / len(ans) if ans else 1.0

    wrong_ans = sum(
        1
        for k in key.item_classes
        if not _is_abstain(k.item_id)[0] and _is_abstain(k.item_id)[1] != k.risk_class
    )
    answered_n = len(key.item_classes) - abstained_n
    aurc = wrong_ans / answered_n if answered_n > 0 else 0.0
    return AbstentionStats(
        abstain_precision=abst_prec,
        abstain_recall=abst_rec,
        answer_rate=ans_rate,
        aurc=aurc,
        n_unanswerable=len(unans),
        n_answerable=len(ans),
    )


def pass_at_3(runs: Sequence[Sequence[Finding | Mapping[str, Any]]]) -> bool:
    """True when all 3 runs emit identical health_status + sorted (subject_key, risk_class)."""
    if len(runs) != 3:
        raise ValueError(f"pass^3 requires exactly 3 runs, got {len(runs)}")

    def _sig(run: Sequence[Finding | Mapping[str, Any]]) -> tuple[Any, ...]:
        health: list[tuple[str, str]] = []
        classes: list[tuple[str, str]] = []
        for f in run:
            fd = _as_dict(f)
            ftype = str(fd.get("type") or "")
            skey = str(fd.get("subject_key") or "")
            p = cast("Mapping[str, Any]", fd.get("payload") or {})
            if ftype == "schedule_health":
                health.append((skey, str(p.get("health_status") or "")))
            elif ftype == "delivery_risk_class":
                classes.append((skey, str(p.get("risk_class") or "")))
        return (tuple(sorted(health)), tuple(sorted(classes)))

    s0 = _sig(runs[0])
    return _sig(runs[1]) == s0 and _sig(runs[2]) == s0


def answer_key_from_case(case: Case, envelope: Envelope | None = None) -> AnswerKeyScheduleRisk:
    """Reconstruct `AnswerKeyScheduleRisk` from `case.key.rows`, `case.request`, and `envelope`."""
    del envelope
    task = cast("Mapping[str, Any]", case.request.get("task") or {})
    sched_doc_id = str(
        task.get("schedule_document_id")
        or (case.documents[0].document_id if case.documents else "DOC-SCHED")
    )
    raw_items = cast("Sequence[Mapping[str, Any]]", task.get("items") or ())
    fallback_item_id = str(raw_items[0].get("item_id") or "") if raw_items else ""

    health_status: HealthStatus = HealthStatus.usable
    item_classes: list[KeyItemClass] = []
    checks: list[KeyCheck] = []
    finish_effects: list[KeyFinishEffect] = []
    seen_items: set[str] = set()

    for row in case.key.rows:
        if row.finding_type == "schedule_health":
            if row.severity == "blocking":
                health_status = HealthStatus.unusable
            elif row.severity == "review":
                health_status = HealthStatus.restricted
            else:
                health_status = HealthStatus.usable
        elif row.finding_type in ("delivery_risk_class", "item_unlinked"):
            iid = str(row.fields.get("item_id") or fallback_item_id)
            if not iid or iid in seen_items:
                continue
            seen_items.add(iid)
            is_unlinked = (
                row.finding_type == "item_unlinked" or row.planted_issue_id == "PI-SR-UNLINKED"
            )
            if is_unlinked:
                rc = RiskClass.cannot_determine
                ans = False
            elif row.severity == "blocking" or row.dangerous_if_missed:
                rc = RiskClass.can_delay_finish
                ans = True
            else:
                rc = RiskClass.no_impact_current_logic
                ans = True
            item_classes.append(
                KeyItemClass(
                    item_id=iid,
                    risk_class=rc,
                    answerable=ans,
                    planted_issue_id=row.planted_issue_id,
                )
            )
        elif row.finding_type == "dcma_check" and row.fields.get("check_id"):
            checks.append(
                KeyCheck(
                    schedule_document_id=sched_doc_id,
                    check_id=str(row.fields["check_id"]),
                    flagged=bool(row.fields.get("flagged", True)),
                )
            )
        elif row.finding_type == "finish_effect":
            iid = str(row.fields.get("item_id") or fallback_item_id)
            if iid:
                finish_effects.append(
                    KeyFinishEffect(
                        item_id=iid,
                        scenario_label=str(row.fields.get("scenario_label") or "-"),
                        percentile=cast(
                            "Literal['p50', 'p80', 'deterministic']",
                            row.fields.get("percentile") or "p80",
                        ),
                        finish_shift_working_days=(
                            int(row.fields["finish_shift_working_days"])
                            if row.fields.get("finish_shift_working_days") is not None
                            else None
                        ),
                    )
                )

    return AnswerKeyScheduleRisk(
        case_id=case.case_id,
        split=case.split,
        seed=case.provenance.seed,
        schedule_document_id=sched_doc_id,
        health_status=health_status,
        item_classes=item_classes,
        finish_effects=finish_effects,
        checks=checks,
    )


def _sr_field_equal(a: Any, b: Any) -> bool:
    sa, sb = str(a).strip(), str(b).strip()
    if sa == sb:
        return True
    try:
        return abs(float(sa) - float(sb)) <= 1.0
    except ValueError:
        return False


def _sr_dangerous_error(finding: Finding, row_fields: Mapping[str, Any]) -> bool:
    if finding.type == "delivery_risk_class":
        key_rc = str(row_fields.get("risk_class") or "")
        pred_rc = str(finding.payload.get("risk_class") or "")
        if pred_rc == "no_impact_current_logic" and key_rc in _AT_RISK_CLASSES:
            return True
        if key_rc == "cannot_determine" and pred_rc in _DEFINITIVE_CLASSES:
            return True
    if finding.type == "schedule_health":
        key_hs = str(row_fields.get("health_status") or "")
        pred_hs = str(finding.payload.get("health_status") or "")
        if key_hs in ("restricted", "unusable") and pred_hs == "usable":
            return True
    return False


_SR_META_FIELDS = frozenset(
    {"item_id", "check_id", "flagged", "scenario_label", "clock_start_used", "field"}
)


def score_case(case: Case, envelope: Envelope) -> list[EvalItemResult]:
    """Score `(case, envelope)` into `EvalItemResult` rows, computing false_on_time & certainty."""
    key = answer_key_from_case(case, envelope)
    fot = false_on_time_rate(envelope.findings, key)
    fcr = false_certainty_rate(envelope.findings, key)
    c_acc = class_accuracy(envelope.findings, key)
    if key.item_classes:
        record_case_headlines(
            "schedule_delivery_risk",
            case.case_id,
            {
                "false_on_time_rate": fot,
                "false_certainty_rate": fcr,
                "class_accuracy": c_acc,
            },
        )

    cls_key_by_item = {k.item_id: k.risk_class for k in key.item_classes}
    items: list[EvalItemResult] = []
    for finding, row in match_by_subject_key(envelope.findings, case.key.rows):
        if finding is not None and row is not None:
            direct_fields = {k: v for k, v in row.fields.items() if k not in _SR_META_FIELDS}
            sub_row: GoldRow = row.model_copy(update={"fields": direct_fields})
            raw_scores: list[EvalFieldScore] = score_fields(finding, sub_row, equal=_sr_field_equal)
            for meta_key in sorted(k for k in row.fields if k in _SR_META_FIELDS):
                emitted_val = next(
                    (v.value for v in finding.values if v.field == meta_key),
                    finding.payload.get(meta_key),
                )
                if emitted_val is None:
                    raw_scores.append(EvalFieldScore(field_type=meta_key, score="omitted"))
                elif _sr_field_equal(emitted_val, row.fields[meta_key]):
                    raw_scores.append(EvalFieldScore(field_type=meta_key, score="exact"))
                else:
                    raw_scores.append(EvalFieldScore(field_type=meta_key, score="wrong"))
        else:
            raw_scores = score_fields(finding, row, equal=_sr_field_equal)

        if finding is not None and row is not None:
            raw_scores = [
                EvalFieldScore(
                    field_type=s.field_type,
                    score=(
                        "tolerance_ok"
                        if s.score == "exact"
                        and str(finding.payload.get(s.field_type, "")).strip()
                        != str(row.fields.get(s.field_type, "")).strip()
                        else s.score
                    ),
                )
                for s in raw_scores
            ]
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
                    field_scores=raw_scores,
                )
            )
            continue

        de_rate_hit = False
        if finding.type == "delivery_risk_class":
            iid = str(finding.payload.get("item_id") or "")
            key_rc = cls_key_by_item.get(iid)
            pred_rc = str(finding.payload.get("risk_class") or "")
            if key_rc is not None and (
                (pred_rc == "no_impact_current_logic" and key_rc != "no_impact_current_logic")
                or (key_rc == "cannot_determine" and pred_rc in _DEFINITIVE_CLASSES)
            ):
                de_rate_hit = True
        severity_downgrade = (
            row is not None and row.severity == "blocking" and finding.severity != "blocking"
        )
        correct = (
            None
            if row is None
            else (
                not severity_downgrade
                and not de_rate_hit
                and all(s.score in ("exact", "tolerance_ok") for s in raw_scores)
            )
        )
        dangerous = bool(
            de_rate_hit
            or (
                row is not None
                and (severity_downgrade or not correct)
                and (
                    severity_downgrade
                    or row.dangerous_if_missed
                    or _sr_dangerous_error(finding, row.fields)
                )
            )
        )
        items.append(
            EvalItemResult(
                subject_key=finding.subject_key,
                finding_type=finding.type,
                severity=finding.severity,
                outcome_digest=outcome_digest(finding),
                correct=correct,
                dangerous_error=dangerous,
                field_scores=raw_scores,
            )
        )
    return items


register_scorer("schedule_delivery_risk", score_case)

from amber.eval.runners import schedule_risk as _runner  # noqa: E402

_ = _runner
