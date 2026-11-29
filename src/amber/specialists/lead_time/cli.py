"""Offline CLI for freezing a pool-method decision from development cases."""

import argparse
import json
from collections.abc import Sequence
from dataclasses import asdict
from datetime import date
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import cast

from pydantic import TypeAdapter

from amber.specialists.lead_time.config import load_config
from amber.specialists.lead_time.domain.selection import (
    DevCaseResult,
    SelectionCfg,
    select_pool_method,
)


def _canonical(data: object) -> bytes:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    select = subs.add_parser("select-pool")
    select.add_argument("--split", choices=("dev",), required=True)
    select.add_argument("--input", type=Path, required=True)
    select.add_argument("--output", type=Path)
    select.add_argument("--config-root", type=Path, default=Path("config"))
    select.add_argument("--decided-at", type=date.fromisoformat, required=True)
    select.add_argument("--seed", type=int, required=True)
    args = parser.parse_args(argv)

    source = cast("Path", args.input)
    config_root = cast("Path", args.config_root)
    config = load_config(config_root)
    selection_settings = {
        key.removeprefix("selection_"): setting.value
        for key, setting in config.rule_pack.items()
        if key.startswith("selection_")
    }
    cfg = TypeAdapter(SelectionCfg).validate_python(selection_settings, strict=False)
    raw = source.read_bytes()
    cases = TypeAdapter(list[DevCaseResult]).validate_json(raw)
    if not cases:
        parser.error("Development cases are required to select a pool method")
    decision = select_pool_method(cases, cfg, cast("int", args.seed))
    data = {
        **asdict(decision),
        "basis": "DOC2-LT S.4 LT-15 development selection",
        "decided_at": cast("date", args.decided_at).isoformat(),
        "dev_split_hash": sha256(raw).hexdigest(),
    }
    data["sha256"] = sha256(_canonical(data)).hexdigest()
    output = cast("Path | None", args.output) or config_root / "lead_time" / "pool_method.yaml"
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=output.parent, delete=False) as pending:
        temp = Path(pending.name)
    try:
        temp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        temp.replace(output)
    finally:
        temp.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
