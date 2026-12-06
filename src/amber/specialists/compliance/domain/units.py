from decimal import Decimal
from pathlib import Path


class QuantityKindMismatch(ValueError):
    pass


_UNIT_KIND = {
    "mw": "power",
    "kw": "power",
    "w": "power",
    "mva": "apparent_power",
    "kva": "apparent_power",
    "va": "apparent_power",
    "v": "voltage",
    "kv": "voltage",
    "a": "current",
    "hz": "frequency",
    "khz": "frequency",
    "m": "length",
    "mm": "length",
    "cm": "length",
    "ft": "length",
    "in": "length",
    "c": "temperature",
    "°c": "temperature",
    "f": "temperature",
    "°f": "temperature",
    "db": "sound_level",
    "dba": "sound_level",
    "%": "ratio",
    "rpm": "rotation_rate",
}
_TO_BASE = {
    "mw": Decimal("1000000"),
    "kw": Decimal("1000"),
    "w": Decimal("1"),
    "mva": Decimal("1000000"),
    "kva": Decimal("1000"),
    "va": Decimal("1"),
    "v": Decimal("1"),
    "kv": Decimal("1000"),
    "a": Decimal("1"),
    "hz": Decimal("1"),
    "khz": Decimal("1000"),
    "m": Decimal("1"),
    "mm": Decimal("0.001"),
    "cm": Decimal("0.01"),
    "ft": Decimal("0.3048"),
    "in": Decimal("0.0254"),
    "c": Decimal("1"),
    "°c": Decimal("1"),
    "f": Decimal("1"),
    "°f": Decimal("1"),
    "%": Decimal("0.01"),
    "rpm": Decimal("1"),
}
_ALIASES = {"° c": "°c", "degc": "°c", "degf": "°f"}


def _unit_key(unit: str) -> str:
    key = " ".join(unit.strip().casefold().split())
    return _ALIASES.get(key, key)


def quantity_kind(unit: str) -> str:
    key = _unit_key(unit)
    try:
        return _UNIT_KIND[key]
    except KeyError as exc:
        raise ValueError(f"unsupported compliance unit: {unit!r}") from exc


def load_registry(path: str | Path) -> dict[str, tuple[str, Decimal]]:
    registry: dict[str, tuple[str, Decimal]] = {}
    for line_number, raw_line in enumerate(
        Path(path).read_text(encoding="utf-8").splitlines(), start=1
    ):
        line = raw_line.strip()
        if not line:
            continue
        parts = [part.strip() for part in line.split(",")]
        if len(parts) != 3:
            raise ValueError(f"invalid unit registry row {line_number}")
        unit, kind, factor_text = parts
        key = _unit_key(unit)
        if key in registry:
            raise ValueError(f"duplicate unit registry entry {unit!r}")
        factor = Decimal(factor_text)
        if factor <= 0:
            raise ValueError(f"unit factor must be positive at row {line_number}")
        registry[key] = (kind, factor)
    return registry


def normalize(value: Decimal, unit: str, canonical: str, qty_kind: str) -> Decimal:
    source_key = _unit_key(unit)
    target_key = _unit_key(canonical)
    source_kind = quantity_kind(source_key)
    target_kind = quantity_kind(target_key)
    if source_kind != target_kind or source_kind != qty_kind:
        raise QuantityKindMismatch(
            f"cannot convert {unit!r} ({source_kind}) to {canonical!r} ({target_kind}) "
            f"for {qty_kind!r}"
        )
    if source_kind == "temperature":
        celsius = (
            (value - Decimal(32)) * Decimal(5) / Decimal(9) if source_key in ("f", "°f") else value
        )
        return (
            celsius * Decimal(9) / Decimal(5) + Decimal(32)
            if target_key in ("f", "°f")
            else celsius
        )
    if source_kind == "sound_level" and source_key != target_key:
        raise QuantityKindMismatch(
            f"condition-dependent conversion required for {unit!r} to {canonical!r}"
        )
    return value * _TO_BASE[source_key] / _TO_BASE[target_key]
