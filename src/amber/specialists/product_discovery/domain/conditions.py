"""Compare and extract structured product-discovery test conditions."""

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Literal

from amber.core.contract.tasks.product_discovery import PdCondition

_ISO_RATING = re.compile(r"\bISO(?:[ \t_-]*8528(?:-\d+)?)?[ \t_-]*(ESP|PRP|LTP|COP|DCP)\b", re.I)
_EGSA_RATING = re.compile(
    r"\bEGSA[ \t_-]*(emergency[ \t_-]*standby|prime|limited[ \t_-]*running|industrial)\b",
    re.I,
)
_PF_VALUE = re.compile(
    r"(?:\b(?:pf|power[ \t]*factor)[ \t:=]+([01](?:\.\d+)?)\b"
    r"|\b([01](?:\.\d+)?)[ \t]*(?:pf|power[ \t]*factor)\b)",
    re.I,
)
_LOAD_PCT = re.compile(
    r"(?:\b(\d+(?:\.\d+)?)[ \t]*%[ \t]*load\b|\bload[ \t:=]+(\d+(?:\.\d+)?)[ \t]*%)",
    re.I,
)
_AMBIENT_C = re.compile(
    r"(?:([+-]?\d+(?:\.\d+)?)[ \t]*(?:°|deg\.?)?[ \t]*C\b(?=[ \t]*(?:ambient\b|$|,|;|\)))"
    r"|\bambient(?:[ \t]+temp(?:erature)?)?[ \t:=]+([+-]?\d+(?:\.\d+)?)"
    r"[ \t]*(?:°|deg\.?)?[ \t]*C\b)",
    re.I,
)
_ALTITUDE_M = re.compile(
    r"(?:(\d+(?:\.\d+)?)[ \t]*m\b[ \t]*(?:altitude|asl|elevation)\b"
    r"|\b(?:altitude|elevation)[ \t:=]+(\d+(?:\.\d+)?)[ \t]*m\b)",
    re.I,
)
_VOLTAGE_V = re.compile(r"\b(\d+(?:\.\d+)?)[ \t]*V(?:AC|DC)?\b", re.I)
_FREQ_HZ = re.compile(r"\b(\d+(?:\.\d+)?)[ \t]*Hz\b", re.I)
_STANDARD = re.compile(
    r"\b((?:UL|NFPA|IEEE|AHRI|ASHRAE|ISO|ANSI|NEMA)[ \t-]*\d+[A-Z0-9./-]*)\b",
    re.I,
)
_RATING_REF = re.compile(
    r"\b(non[- ]standard rating conditions|standard rating conditions"
    r"|AHRI standard conditions|IPLV|NPLV)\b",
    re.I,
)
_DBA = re.compile(r"\bdB\s*(?:\(\s*A\s*\)|\{A\}|A\b)|A[- ]weighted", re.I)
_UNWEIGHTED = re.compile(r"\bunweighted\b", re.I)


def _decimal(raw: str | None) -> Decimal | None:
    if raw is None:
        return None
    try:
        return Decimal(raw)
    except InvalidOperation:
        return None


def parse_condition(text: str, *, unit_raw: str | None = None) -> PdCondition:
    """Extract structured `PdCondition` keys from condition text and raw unit tokens."""
    values: dict[str, object] = {}
    if match := _ISO_RATING.search(text):
        values["rating_class"] = f"ISO_{match.group(1).upper()}"
    elif match := _EGSA_RATING.search(text):
        slug = re.sub(r"[ \t-]+", "_", match.group(1).strip().lower())
        values["rating_class"] = f"EGSA_{slug}"

    if (match := _PF_VALUE.search(text)) and (
        pf := _decimal(match.group(1) or match.group(2))
    ) is not None:
        values["pf"] = pf
    if (match := _LOAD_PCT.search(text)) and (
        load := _decimal(match.group(1) or match.group(2))
    ) is not None:
        values["load_pct"] = load
    if (match := _AMBIENT_C.search(text)) and (
        amb := _decimal(match.group(1) or match.group(2))
    ) is not None:
        values["ambient_c"] = amb
    if (match := _ALTITUDE_M.search(text)) and (
        alt := _decimal(match.group(1) or match.group(2))
    ) is not None:
        values["altitude_m"] = alt
    if (match := _VOLTAGE_V.search(text)) and (volt := _decimal(match.group(1))) is not None:
        values["system_voltage_v"] = volt
    if (match := _FREQ_HZ.search(text)) and (freq := _decimal(match.group(1))) is not None:
        values["frequency_hz"] = freq

    combined_unit = f"{unit_raw or ''} {text}".strip()
    if _DBA.search(combined_unit):
        values["weighting"] = "A"
    elif _UNWEIGHTED.search(text):
        values["weighting"] = "none"

    for phrase, key in (
        ("free field", "free_field"),
        ("free-field", "free_field"),
        ("free_field", "free_field"),
        ("sound power", "sound_power"),
        ("sound-power", "sound_power"),
        ("sound_power", "sound_power"),
        ("sound pressure", "sound_pressure"),
        ("sound-pressure", "sound_pressure"),
        ("sound_pressure", "sound_pressure"),
        ("enclosure", "enclosure"),
    ):
        if re.search(rf"\b{re.escape(phrase)}\b", text, re.I):
            values["measurement"] = key
            break

    if match := _RATING_REF.search(text):
        values["rating_conditions_ref"] = " ".join(match.group(1).split())
    if match := _STANDARD.search(text):
        token = " ".join(match.group(1).split())
        if not token.upper().startswith("ISO 8528") or "rating_class" not in values:
            values["test_standard"] = token

    return PdCondition.model_validate(values)


@dataclass(frozen=True)
class ConditionMatch:
    verdict: Literal["MATCH", "CONFLICT", "UNSTATED"]
    keys: tuple[str, ...] = ()


def compare(required: PdCondition, offered: PdCondition) -> ConditionMatch:
    spec, observed = required.model_dump(exclude_none=True), offered.model_dump(exclude_none=True)
    conflicts = tuple(key for key in spec if key in observed and observed[key] != spec[key])
    if conflicts:
        return ConditionMatch("CONFLICT", conflicts)
    missing = tuple(key for key in spec if key not in observed)
    return ConditionMatch("UNSTATED", missing) if missing else ConditionMatch("MATCH")
