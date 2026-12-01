import json
from pathlib import Path

from amber.specialists.lead_time.cli import main

ROOT = Path(__file__).resolve().parents[3] / "config"


def test_select_pool_cli_writes_frozen_dev_decision(tmp_path: Path) -> None:
    data = tmp_path / "dev.json"
    output = tmp_path / "pool_method.yaml"
    data.write_text(
        json.dumps(
            [
                {
                    "case_id": str(i),
                    "family": "electrical",
                    "observed_days": 30,
                    "long_lead": True,
                    "linear_pool": {"p10": 10, "p80": 30, "p90": 45},
                    "quantile_average": {"p10": 20, "p80": 32, "p90": 40},
                }
                for i in range(16)
            ]
        ),
        encoding="utf-8",
    )
    assert (
        main(
            [
                "select-pool",
                "--split",
                "dev",
                "--input",
                str(data),
                "--output",
                str(output),
                "--config-root",
                str(ROOT),
                "--decided-at",
                "2026-11-29",
                "--seed",
                "7",
            ]
        )
        == 0
    )
    frozen = json.loads(output.read_bytes())
    assert frozen["default"] == "quantile_average"
    assert frozen["decided_at"] == "2026-11-29"
    assert len(frozen["sha256"]) == len(frozen["dev_split_hash"]) == 64
