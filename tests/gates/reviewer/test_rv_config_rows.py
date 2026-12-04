"""DOC3-RC §P.13 row 14 (config only; the `checker` compose service waits for A12 row 11):
licence rows (MiniCheck-Flan-T5-Large shipped, Bespoke-MiniCheck-7B rejected), the `reviewer:`
sources block and the reviewer's egress manifest (only its own purposes)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

CONFIG = Path(__file__).resolve().parents[3] / "config"


def _load(rel: str) -> Any:
    return yaml.safe_load((CONFIG / rel).read_text())


def test_rv_checker_weights_and_rejections() -> None:
    lic = _load("licences.yaml")
    shipped = [w for w in lic["weights"] if w["status"] == "shipped"]
    assert [(w["name"], w["licence"]) for w in shipped] == [("MiniCheck-Flan-T5-Large", "MIT")]
    rejected = {r["name"]: r for r in lic["rejected"]}
    assert rejected["Bespoke-MiniCheck-7B"]["licence"] == "CC-BY-NC-4.0"
    assert rejected["Bespoke-MiniCheck-7B"]["reason"]
    names = {d["name"] for d in lic["datasets"]} | {w["name"] for w in lic["weights"]}
    assert not names & set(rejected)


def test_rv_sources_block() -> None:
    block = _load("sources.yaml")["reviewer"]
    assert block["minicheck_flan_t5_large"]["licence"] == "MIT"
    assert block["minicheck_flan_t5_large"]["weights_sha256"] == "no_public_default"
    for row in block.values():
        assert {"licence", "storage_allowed", "benchmark_allowed"} <= set(row)


def test_rv_egress_manifest_lists_only_reviewer_purposes() -> None:
    manifest = _load("egress_manifests/reviewer_challenger.yaml")
    pairs = {(e["purpose"], e["destination_ref"]) for e in manifest["entries"]}
    assert pairs == {
        ("llm.chat", "local:llm"),
        ("checker.check", "local:checker"),
        ("llm.chat", "byok-reviewer"),
    }
    assert all(e["fields_sent"] == [] for e in manifest["entries"])  # unsigned
