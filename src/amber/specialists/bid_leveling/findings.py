"""Single Finding builder, per-envelope uniqueness, Value serialization, and D3 redaction."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from amber.core.contract import PRICE_FIELDS, Confidence, Finding, Severity, Value
from amber.core.contract.tasks.bid_leveling import PAYLOAD_MODELS, SUBJECT_FAMILY
from amber.specialists.bid_leveling import ids as bl_ids
from amber.specialists.bid_leveling.statements import statement_for, statement_priced_for

__all__ = ["FindingFactory", "redact_finding"]

_VALUE_KEY_NAMES: tuple[str, ...] = (
    bl_ids.VF_BASE,
    bl_ids.VF_CURRENCY,
    bl_ids.VF_STATED_ADJ,
    bl_ids.VF_EST_LOW,
    bl_ids.VF_EST_HIGH,
    bl_ids.VF_UNPRICED_N,
    bl_ids.VF_LEVELED_LOW,
    bl_ids.VF_LEVELED_HIGH,
    bl_ids.VF_RANGE_OPEN,
    bl_ids.VF_PLUG_BASIS,
    bl_ids.VF_PLUG_LOW_PCT,
    bl_ids.VF_PLUG_HIGH_PCT,
    bl_ids.VF_MAPPING,
    bl_ids.VF_CODE,
    bl_ids.VF_TAX_STATUS,
    bl_ids.VF_TREATMENT,
    bl_ids.VF_INCL_QTY,
    bl_ids.VF_REQ_QTY,
    bl_ids.VF_QTY_UNIT,
    bl_ids.VF_VALIDITY_DAYS,
    bl_ids.VF_VALIDITY_BASIS,
    bl_ids.VF_VALID_UNTIL,
    bl_ids.VF_DAYS_ASOF,
    bl_ids.VF_DAYS_AWARD,
    bl_ids.VF_ESC_NAMED,
    bl_ids.VF_ESC_SERIES,
    bl_ids.VF_ESC_BASE_MONTH,
    bl_ids.VF_ESC_CUR_RULE,
    bl_ids.VF_ESC_FIXED,
    bl_ids.VF_ESC_CAP,
    bl_ids.VF_ESC_FLOOR,
    bl_ids.VF_EXP_LOW,
    bl_ids.VF_EXP_TREND,
    bl_ids.VF_EXP_HIGH,
    bl_ids.VF_EXP_BASIS,
    bl_ids.VF_PROXY,
    bl_ids.VF_PROXY_BASKET,
    bl_ids.VF_IDX_SUSPECT,
    bl_ids.VF_HORIZON,
    bl_ids.VF_IDX_PRELIM,
    bl_ids.VF_SCREEN_ID,
    bl_ids.VF_BENCH_KIND,
    bl_ids.VF_BENCH_N,
    bl_ids.VF_DISTANCE,
    bl_ids.VF_SEP_MARGIN,
    bl_ids.VF_ROBUST,
    bl_ids.VF_ORDERING,
    bl_ids.VF_DEL_LOW,
    bl_ids.VF_DEL_HIGH,
    bl_ids.VF_DEL_CLOCK_START,
    bl_ids.VF_DEL_CLOCK_PHRASE,
    bl_ids.VF_DEL_CLOCK_END,
    bl_ids.VF_DEL_EVIDENCE,
    bl_ids.VF_CLOCK_PHRASE_EVIDENCE,
    bl_ids.VF_DEL_FIRMNESS,
    bl_ids.VF_QUANTITY,
    bl_ids.VF_COMPANY_ID,
    bl_ids.VF_ITEM_ID,
)


def _scalar(val: Any) -> Any:
    if isinstance(val, list | dict):
        return None
    if val is None or isinstance(val, str | int | float | bool):
        return val
    return str(val)


def _build_values(
    payload_dict: Mapping[str, Any],
    finding_type: str,
    evidence_ids: Sequence[str],
    value_evidence_ids: Mapping[str, Sequence[str]] | None = None,
) -> list[Value]:
    ev_list = list(evidence_ids)
    ev_for: Callable[[str], list[str]]
    if value_evidence_ids is not None:
        veid_map = value_evidence_ids
        ev_for = lambda k: list(veid_map.get(k, ()))  # noqa: E731
    else:
        ev_for = lambda _k: ev_list  # noqa: E731
    out: list[Value] = []
    for key in _VALUE_KEY_NAMES:
        if key in payload_dict and payload_dict[key] is not None:
            sc = _scalar(payload_dict[key])
            if sc is not None:
                out.append(Value(field=key, value=sc, status="ok", evidence_ids=ev_for(key)))
    # CC-06 reviewer alias beside delivery_clock_start (§P.2.3)
    if (
        finding_type == "delivery_claim"
        and bl_ids.VF_DEL_CLOCK_START in payload_dict
        and payload_dict[bl_ids.VF_DEL_CLOCK_START] is not None
    ):
        out.append(
            Value(
                field=bl_ids.VF_DEL_CLOCK_START_ALIAS,
                value=str(payload_dict[bl_ids.VF_DEL_CLOCK_START]),
                status="ok",
                evidence_ids=ev_for(bl_ids.VF_DEL_CLOCK_START_ALIAS),
            )
        )
    if "low_amount" in payload_dict and payload_dict["low_amount"] is not None:
        out.append(
            Value(
                field="adjustment_low_amount",
                value=str(payload_dict["low_amount"]),
                status="ok",
                evidence_ids=ev_for("adjustment_low_amount"),
            )
        )
    if "high_amount" in payload_dict and payload_dict["high_amount"] is not None:
        out.append(
            Value(
                field="adjustment_high_amount",
                value=str(payload_dict["high_amount"]),
                status="ok",
                evidence_ids=ev_for("adjustment_high_amount"),
            )
        )
    return out


class FindingFactory:
    """Single constructor ensuring payload, values[], statement, subject_key align."""

    def __init__(self, package_id: str) -> None:
        self.package_id = package_id
        self._seen_keys: set[tuple[str, str]] = set()

    def build(
        self,
        finding_type: str,
        payload_data: Mapping[str, Any],
        *,
        evidence_ids: Sequence[str],
        confidence: Confidence,
        severity: Severity,
        statement: str | None = None,
        value_evidence_ids: Mapping[str, Sequence[str]] | None = None,
    ) -> Finding:
        model_cls = PAYLOAD_MODELS[finding_type]
        raw_dict = {"package_id": self.package_id, **payload_data}
        if finding_type == "ordering_statement" and "statement_priced" not in raw_dict:
            sp = statement_priced_for(finding_type, raw_dict)
            if sp is not None:
                raw_dict["statement_priced"] = sp
        validated = model_cls.model_validate(raw_dict)
        dumped = validated.model_dump(mode="json")

        sids = bl_ids.subject_ids_for(finding_type, {**raw_dict, **dumped})
        family = SUBJECT_FAMILY[finding_type]
        skey = bl_ids.subject_key(family, sids)
        unique_marker = (finding_type, skey)
        if unique_marker in self._seen_keys:
            raise ValueError(f"duplicate finding for ({finding_type}, {skey}) within envelope")
        self._seen_keys.add(unique_marker)

        fid = bl_ids.finding_id(finding_type, sids, list(evidence_ids))
        stmt = statement if statement is not None else statement_for(finding_type, dumped)
        return Finding(
            finding_id=fid,
            type=finding_type,
            subject_key=skey,
            severity=severity,
            confidence=confidence,
            statement=stmt,
            values=_build_values(raw_dict, finding_type, evidence_ids, value_evidence_ids),
            payload=dumped,
            evidence_ids=list(evidence_ids),
        )


def redact_finding(finding: Finding, *, price_view: bool) -> Finding:
    """Strip price fields per PRICE_FIELDS when viewer lacks `price_view` (D3, BL-23)."""
    if price_view:
        return finding
    spec = PRICE_FIELDS[finding.type]
    new_values = [
        Value(field=v.field, value=None, status="missing") if v.field in spec.value_fields else v
        for v in finding.values
    ]
    new_payload = {k: val for k, val in finding.payload.items() if k not in spec.payload_fields}
    return finding.model_copy(update={"values": new_values, "payload": new_payload})
