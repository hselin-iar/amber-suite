"""`amber-deploy` (DOC3-private_deployment §P.1 cli.py, §P.3.1 approve, §P.3.7 verify-switch,
§P.3.4 verify-log). Synthetic data only; a real SQLite store and a copy of the shipped config."""

from __future__ import annotations

import ast
import asyncio
import hashlib
import io
import json
import subprocess
import sys
import tempfile
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
import yaml

from amber.core.contract.decisions import HumanDecision
from amber.core.contract.registries import DecisionKind
from amber.core.contract.tasks.deployment import HardwareProfile
from amber.core.store import Store, open_store, sqlite_url
from amber.core.store.repos.deployment import HardwareProfileRepo, SmokeTestResultRepo
from amber.core.store.repos.results import DecisionRepo
from amber.core.store.repos.shared import EgressLogRepo
from amber.core.store.scope import ScopeGuard
from amber.deployment import cli
from amber.deployment.cli import CONFIRM_WORD, NOT_COMPOSED, main
from amber.deployment.config import config_hash
from amber.deployment.egress_log import ChainWriter
from amber.deployment.models import SwitchVerdict
from amber.deployment.profile import load_hash_inputs, load_profile
from amber.deployment.profile_switch import REQUEST_FILE, record_switch
from amber.deployment.runtime import DEPLOYMENT_SCOPE, StoreDecisionSource
from amber.deployment.smoke.decide import CandidateStats, SmokeDecision, VariantStats
from amber.deployment.smoke.protocol import SmokeTestResult, current_hash
from amber.deployment.smoke.report import build_report
from amber.deployment.smoke.runner import SmokeRunOutcome
from tests.unit.deployment.dp_helpers import NOW, SHA, copy_config, read, write
from tests.unit.deployment.egress_fakes import FakeClock
from tests.unit.deployment.test_egress_log import make_row, policy

SRC = Path(__file__).resolve().parents[3] / "src" / "amber"
GUARD = ScopeGuard(scope_ids=frozenset({DEPLOYMENT_SCOPE}), price_view=False)
TARGET = "cloud"

pytestmark = pytest.mark.asyncio


@dataclass
class Rig:
    root: Path
    store: Store
    db: Path
    logs: Path
    clock: FakeClock

    @property
    def env(self) -> dict[str, str]:
        return {
            "AMBER_PROFILE_PATH": str(self.root / "profiles" / "private.yaml"),
            "AMBER_DB_URL": sqlite_url(self.db),
            "AMBER_LOGS_DIR": str(self.logs),
            "AMBER_CONTROL_SOCKET": str(self.logs / "missing-control.sock"),
        }


@dataclass
class Out:
    code: int
    stdout: str
    stderr: str


def run(rig: Rig, *argv: str, env: dict[str, str] | None = None, stdin: str = "") -> Out:
    out, err = io.StringIO(), io.StringIO()
    code = main(
        list(argv),
        env=rig.env if env is None else env,
        stdin=io.StringIO(stdin),
        stdout=out,
        stderr=err,
        clock=rig.clock,
    )
    return Out(code, out.getvalue(), err.getvalue())


@pytest_asyncio.fixture
async def rig(tmp_path: Path) -> AsyncIterator[Rig]:
    db = tmp_path / "amber.db"
    store = await open_store(sqlite_url(db))
    logs = tmp_path / "logs"
    logs.mkdir()
    try:
        yield Rig(copy_config(tmp_path), store, db, logs, FakeClock(NOW))
    finally:
        await store.stop()
        store.close()


def _decision(decision_id: str, change_kind: str, subject: str, **payload: Any) -> HumanDecision:
    return HumanDecision(
        decision_id=decision_id,
        kind=DecisionKind.POLICY_CHANGE,
        subject_ref=subject,
        subject_hash=payload.get("new_profile_hash", SHA),
        decided_by="human:synthetic_owner",
        decided_at=NOW - timedelta(days=1),
        decision={
            "change_kind": change_kind,
            "subject_id": subject,
            "approve": True,
            "reason": "synthetic",
            **payload,
        },
        reasons=["synthetic"],
    )


async def _green_target(rig: Rig) -> str:
    """Make `cloud` pass its static check: every decision_ref resolves. Returns its hash."""
    path = rig.root / "profiles" / f"{TARGET}.yaml"
    data = read(path)
    repo = DecisionRepo(rig.store)
    for entry in data["allowlist"]:
        entry["decision_ref"] = f"DEC-SYN-ALLOW-{entry['entry_id']}"
        await repo.append(
            GUARD,
            DEPLOYMENT_SCOPE,
            _decision(entry["decision_ref"], "approve_endpoint", entry["entry_id"]),
        )
    for entry in data["model_registry"]:
        entry["decision_ref"] = f"DEC-SYN-MODEL-{entry['alias']}"
        await repo.append(
            GUARD,
            DEPLOYMENT_SCOPE,
            _decision(entry["decision_ref"], "approve_model", entry["alias"]),
        )
    data["decision_ref"] = "DEC-SYN-PROFILE-cloud"
    write(path, data)
    hash_ = load_profile(path, StoreDecisionSource(rig.store), now=NOW, config_dir=rig.root).hash
    await repo.append(
        GUARD,
        DEPLOYMENT_SCOPE,
        _decision("DEC-SYN-PROFILE-cloud", "approve_profile", TARGET, new_profile_hash=hash_),
    )
    return hash_


async def _switch(rig: Rig, hash_: str, *, at: Any = None) -> str:
    decision_id, refusal = await record_switch(
        SwitchVerdict(accepted=True, reason="ok", target=TARGET, profile_hash=hash_),
        actor="human:synthetic_owner",
        now=at or rig.clock.now(),
        store=rig.store,
        requests_dir=rig.root.parent / "requests",
    )
    assert refusal is None
    assert decision_id is not None
    return decision_id


def _request(rig: Rig) -> Path:
    return rig.root.parent / "requests" / REQUEST_FILE


async def arun(rig: Rig, *argv: str, stdin: str = "") -> Out:
    """`approve` runs its own event loop (asyncio.run): off the test's loop."""
    return await asyncio.to_thread(run, rig, *argv, stdin=stdin)


# --- not built / not composed ---------------------------------------------------------------------


def _write_smoke_fixtures(
    root: Path, *, placeholder: bool = False, write_lock: bool = True
) -> tuple[Path, Path, Path]:
    case_path = root / "SMK-01.json"
    case_obj = {
        "case_id": "SMK-01",
        "domain": "compliance",
        "answerable": True,
        "doc_id": "DOC-SMK-01",
        "doc_type": "spec",
        "pages": [{"page": 1, "text": "Ambient rating 40 C."}],
        "fields": [
            {
                "field": "ambient_c",
                "description": "Ambient rating",
                "comparator": "eq",
                "tolerance": "0",
                "expected": {
                    "found": True,
                    "value_text": "40",
                    "unit": "Cel",
                    "page": 1,
                    "quote": "Ambient rating 40 C.",
                    "numeric_value": "40",
                },
            }
        ],
    }
    case_bytes = json.dumps(case_obj, indent=2).encode("utf-8")
    case_path.write_bytes(case_bytes)
    case_sha = "sha256:" + hashlib.sha256(case_bytes).hexdigest()

    proto_path = root / "protocol.yaml"
    proto_obj = {
        "version": 1,
        "basis": "no_public_default" if placeholder else "synthetic smoke fixture",
        "server_image_digest": "no_public_default" if placeholder else "ghcr.io/ggml/llama:sha256",
        "server_flags": ["-c", "16384", "--offline"],
        "ladder": {
            "start_ctx": 8192,
            "steps": [8192, 16384],
            "vram_reserve_mb": 512,
            "prompt_fill_ratio": 0.75,
        },
        "variants": ["one_step"],
        "repeats": 1,
        "tool_selection_prompts": 1,
        "cases": [
            {
                "case_id": "SMK-01",
                "domain": "compliance",
                "path": "SMK-01.json",
                "sha256": case_sha,
            }
        ],
        "decision_rule": {
            "max_dangerous_errors": 0,
            "min_json_valid_after_repair": 1,
            "min_max_stable_ctx": 8192,
            "max_latency_p95_ms": 15000,
            "verifier_pass_tie_numerator": 9,
            "verifier_pass_tie_denominator": 10,
            "allowed_licences": ["Apache-2.0"],
            "fallback_status": "t1_extraction_only",
            "basis": "synthetic smoke fixture",
        },
    }
    proto_path.write_text(yaml.safe_dump(proto_obj, sort_keys=False), encoding="utf-8")
    lock_path = root / "protocol.lock"
    if write_lock:
        lock_path.write_text(current_hash(proto_path) + "\n", encoding="utf-8")

    cand_path = root / "smoke_candidates.yaml"
    rev = "tbd" if placeholder else "a" * 40
    basis = "no_public_default" if placeholder else "synthetic fixture candidate"
    cands_obj = {
        "version": 1,
        "basis": basis,
        "candidates": [
            {
                "id": "C1-8gb",
                "family": "qwen3",
                "repo": "syn/cand-repo",
                "file": "cand.gguf",
                "quant": "Q4_K_M",
                "size_gb": 4.2,
                "vram_tiers": [8],
                "revision": rev,
                "licence": "Apache-2.0",
                "sha256": "sha256:" + "1" * 64,
                "is_stretch": False,
                "basis": basis,
            }
        ],
    }
    cand_path.write_text(yaml.safe_dump(cands_obj, sort_keys=False), encoding="utf-8")
    return proto_path, lock_path, cand_path


async def test_smoke_dry_run_no_lock_exits_0_and_prints_shortlist(
    rig: Rig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proto, lock, cands = _write_smoke_fixtures(tmp_path, placeholder=True, write_lock=False)
    monkeypatch.setattr(
        cli,
        "probe_hardware_profile",
        lambda: HardwareProfile(
            hw_id="hw-syn-6gb",
            os="Linux",
            cpu="x86_64",
            ram_gb=16,
            runtime="docker_linux_nvidia_ctk",
            gpu_name="SYN GPU",
            vram_total_mb=6141,
        ),
    )
    out = run(
        rig,
        "smoke",
        "--dry-run",
        "--no-require-lock",
        "--protocol",
        str(proto),
        "--lock",
        str(lock),
        "--candidates",
        str(cands),
    )
    assert out.code == 0, out.stderr
    assert "DRY RUN" in out.stderr
    data = json.loads(out.stdout)
    assert data["dry_run"] is True
    assert data["lock_verified"] is False
    assert data["shortlist_ids"] == ["C1-8gb"]
    assert data["cases_count"] == 1


async def test_smoke_refusals_and_darwin_live_gate(
    rig: Rig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli.platform, "system", lambda: "Linux")
    proto, lock, cands = _write_smoke_fixtures(tmp_path, placeholder=True, write_lock=False)
    # Missing protocol.lock refused
    no_lock = run(
        rig,
        "smoke",
        "--protocol",
        str(proto),
        "--lock",
        str(lock),
        "--candidates",
        str(cands),
    )
    assert no_lock.code == 1
    assert "missing" in no_lock.stderr

    # Placeholder revisions refused even when lock matches
    lock.write_text(current_hash(proto) + "\n", encoding="utf-8")
    ph = run(
        rig,
        "smoke",
        "--protocol",
        str(proto),
        "--lock",
        str(lock),
        "--candidates",
        str(cands),
    )
    assert ph.code == 1
    assert "placeholder" in ph.stderr

    # --dry-run + --register refused
    reg_dry = run(rig, "smoke", "--dry-run", "--register")
    assert reg_dry.code == 1

    # Darwin refuses live run (both via --host-os and real Darwin detection)
    darwin = run(rig, "smoke", "--host-os", "Darwin")
    assert darwin.code == 2
    assert "DEV MODE" in darwin.stderr

    monkeypatch.setattr(cli.platform, "system", lambda: "Darwin")
    real_darwin = run(rig, "smoke")
    assert real_darwin.code == 2
    assert "DEV MODE" in real_darwin.stderr


async def test_smoke_live_writes_report_and_registers_store(
    rig: Rig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli.platform, "system", lambda: "Linux")
    proto, lock, cands = _write_smoke_fixtures(tmp_path, placeholder=False, write_lock=True)
    proto_hash = current_hash(proto)
    hw = HardwareProfile(
        hw_id="hw-syn-live",
        os="Linux",
        cpu="x86_64",
        ram_gb=16,
        runtime="docker_linux_nvidia_ctk",
        gpu_name="SYN GPU",
        vram_total_mb=8192,
    )
    monkeypatch.setattr(cli, "probe_hardware_profile", lambda: hw)

    class _DummyServer:
        def __init__(self, **_kwargs: Any) -> None:
            pass

        async def stop(self) -> None:
            return None

    async def _fake_run_smoke(*_args: Any, **_kwargs: Any) -> SmokeRunOutcome:
        row = SmokeTestResult(
            result_id="SMKR-C1-8gb-one_step-r1-SMK-01",
            protocol_hash=proto_hash,
            candidate_id="C1-8gb",
            variant="one_step",
            repeat=1,
            hw_id=hw.hw_id,
            case_id="SMK-01",
            case_answerable=True,
            field_scores={"ambient_c": "exact"},
            json_valid_first=True,
            json_valid_after_repair=True,
            verifier_pass_claims=1,
            claims_total=1,
            abstained=False,
            dangerous_error=False,
            latency_ms_step1=120,
            prompt_tokens=200,
            completion_tokens=40,
            tokens_per_s=45.0,
            vram_peak_mb=4200,
            ctx_tokens=8192,
            chat_format="llama3",
        )
        vstats = VariantStats(
            candidate_id="C1-8gb",
            variant="one_step",
            runs_count=1,
            field_accuracy_points=2,
            field_accuracy_rate=1.0,
            verifier_pass_claims=1,
            claims_total=1,
            verifier_pass_rate=1.0,
            json_valid_first=1,
            json_valid_after_repair=1,
            wrong_valid_schema_count=0,
            wrong_valid_schema_rate=0.0,
            abstained_answerable=0,
            answerable_runs=1,
            abstained_unanswerable=0,
            unanswerable_runs=0,
            dangerous_errors=0,
            latency_p50_ms=120,
            latency_p95_ms=120,
            step1_p50_ms=120,
            step1_p95_ms=120,
            tokens_per_s_mean=45.0,
            vram_peak_mb=4200,
            max_stable_ctx=8192,
            tool_call_parse_rate=1.0,
            chat_formats=["llama3"],
            licence_ok=True,
            eligible=True,
            failed_criteria=[],
            result_ids=[row.result_id],
        )
        decision = SmokeDecision(
            outcome="selected",
            selected_candidate_id="C1-8gb",
            selected_variant="one_step",
            used_stretch=False,
            candidates=[
                CandidateStats(
                    candidate_id="C1-8gb",
                    is_stretch=False,
                    chosen_variant="one_step",
                    better=vstats,
                    variants={"one_step": vstats},
                    eligible=True,
                    failed_criteria=[],
                )
            ],
            reason="selected primary candidate",
        )
        report = build_report(
            decision,
            hardware=hw,
            protocol_hash=proto_hash,
            server_digest="sha256:" + "9" * 64,
            created_at=NOW,
            prompt_versions={"smoke_step1_extract": "smoke_step1_extract@v1"},
            tool_call_parse_rates={"C1-8gb": 1.0},
        )
        return SmokeRunOutcome(decision=decision, report=report, results=[row])

    monkeypatch.setattr(cli, "ManagedLlmServer", _DummyServer)
    monkeypatch.setattr(cli, "run_smoke", _fake_run_smoke)

    out_dir = tmp_path / "reports"
    out = await arun(
        rig,
        "smoke",
        "--protocol",
        str(proto),
        "--lock",
        str(lock),
        "--candidates",
        str(cands),
        "--out-dir",
        str(out_dir),
        "--register",
    )
    assert out.code == 0, out.stderr
    payload = json.loads(out.stdout)
    assert payload["decision"]["selected_candidate_id"] == "C1-8gb"
    assert (out_dir / "smoke_2026-12-04.json").is_file()
    assert (out_dir / "smoke_2026-12-04.md").is_file()
    assert HardwareProfileRepo(rig.store).get(hw.hw_id) is not None
    rows = SmokeTestResultRepo(rig.store).by_protocol(proto_hash, candidate_id="C1-8gb")
    assert len(rows) == 1
    assert rows[0]["result_id"] == "SMKR-C1-8gb-one_step-r1-SMK-01"


@pytest.mark.parametrize(
    ("argv", "key"),
    [
        (["check"], "check"),
        (["audit", "--correlation-id", "COR-SYN-1", "--scope", "SC-1"], "audit"),
    ],
)
async def test_check_and_audit_exit_2_with_the_missing_composition(
    rig: Rig, argv: list[str], key: str
) -> None:
    out = run(rig, *argv)
    assert out.code == 2
    assert NOT_COMPOSED[key] in out.stderr


async def test_usage_error_exits_2(rig: Rig) -> None:
    assert run(rig, "verify-switch").code == 2
    assert run(rig, "no-such-command").code == 2


@pytest.mark.filterwarnings("ignore")
def test_python_dash_m_runs() -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "amber.deployment.cli", "smoke", "--dry-run"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 1
    assert "protocol.lock is missing" in proc.stderr


def test_cli_is_imported_by_no_other_module() -> None:
    """The approval path is never reachable from an MCP tool, a route or core (PD-9)."""
    importers: list[str] = []
    for path in SRC.rglob("*.py"):
        if path == SRC / "deployment" / "cli.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names: list[str] = []
            if isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module, *(f"{node.module}.{a.name}" for a in node.names)]
            elif isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            if any(n == "amber.deployment.cli" for n in names):
                importers.append(str(path))
    assert importers == []


# --- verify-log -----------------------------------------------------------------------------------


async def _chain(rig: Rig, n: int) -> Path:
    path = rig.logs / "egress.jsonl"
    writer = ChainWriter(
        jsonl_path=path, policy=policy(), clock=rig.clock, repo=EgressLogRepo(rig.store)
    )
    for i in range(n):
        writer.append(make_row(i), durable="every_row")
    await writer.flush()
    writer.close()
    return path


async def test_verify_log_intact_exits_0(rig: Rig) -> None:
    await _chain(rig, 3)
    out = run(rig, "verify-log")
    assert (out.code, out.stdout) == (0, "chain intact: 3 rows\n")


async def test_verify_log_empty_chain_is_intact(rig: Rig) -> None:
    assert run(rig, "verify-log").code == 0


async def test_verify_log_tampered_mirror_exits_1(rig: Rig) -> None:
    path = await _chain(rig, 3)
    lines = path.read_text().splitlines()
    row = json.loads(lines[1])
    row["reason_code"] = "SYN-EDITED"
    lines[1] = json.dumps(row, sort_keys=True, separators=(",", ":"))
    path.write_text("\n".join(lines) + "\n")
    out = run(rig, "verify-log")
    assert out.code == 1
    assert "seq 2: mirror_mismatch" in out.stderr


async def test_verify_log_torn_tail_after_the_db_exits_1(rig: Rig) -> None:
    path = await _chain(rig, 2)
    with path.open("ab") as f:
        f.write(b'{"seq": 3, "torn')
    out = run(rig, "verify-log")
    assert out.code == 1
    assert "seq 3: mirror_mismatch" in out.stderr


async def test_verify_log_takes_no_lock(rig: Rig) -> None:
    """A serving writer holds the mirror; verify-log still reads it and leaves it held."""
    path = await _chain(rig, 1)
    writer = ChainWriter(
        jsonl_path=path, policy=policy(), clock=rig.clock, repo=EgressLogRepo(rig.store)
    )
    try:
        assert not writer.chain_broken
        assert run(rig, "verify-log").code == 0
        writer.append(make_row(9), durable="every_row")
        await writer.flush()
    finally:
        writer.close()


async def test_verify_log_without_store_or_logs_exits_2(rig: Rig, tmp_path: Path) -> None:
    out = run(rig, "verify-log", env={**rig.env, "AMBER_DB_URL": sqlite_url(tmp_path / "no.db")})
    assert out.code == 2
    assert not (tmp_path / "no.db").exists()
    assert run(rig, "verify-log", env={**rig.env, "AMBER_LOGS_DIR": str(tmp_path / "x")}).code == 2


# --- verify-switch --------------------------------------------------------------------------------


async def test_verify_switch_allows_a_fresh_matching_decision(rig: Rig) -> None:
    hash_ = await _green_target(rig)
    await _switch(rig, hash_, at=rig.clock.now() - timedelta(minutes=5))
    out = run(rig, "verify-switch", "--request", str(_request(rig)))
    assert (out.code, out.stdout, out.stderr) == (0, f"{TARGET}\n", "")


async def test_verify_switch_refuses_a_missing_or_malformed_request(rig: Rig) -> None:
    missing = run(rig, "verify-switch", "--request", str(_request(rig)))
    assert (missing.code, missing.stdout) == (1, "")
    assert "not readable" in missing.stderr
    _request(rig).parent.mkdir(parents=True)
    for text in (
        "not json",
        json.dumps({"decision_id": "DEC-1", "target_profile_id": TARGET}),
        json.dumps(
            {"decision_id": "DEC-1", "target_profile_id": TARGET, "new_profile_hash": SHA, "x": 1}
        ),
    ):
        _request(rig).write_text(text)
        out = run(rig, "verify-switch", "--request", str(_request(rig)))
        assert (out.code, out.stdout) == (1, "")
        assert "malformed" in out.stderr


async def test_verify_switch_refuses_an_unknown_decision(rig: Rig) -> None:
    _request(rig).parent.mkdir(parents=True)
    _request(rig).write_text(
        json.dumps(
            {"decision_id": "DEC-NONE", "target_profile_id": TARGET, "new_profile_hash": SHA}
        )
    )
    out = run(rig, "verify-switch", "--request", str(_request(rig)))
    assert out.code == 1
    assert "not found" in out.stderr


async def test_verify_switch_refuses_a_decision_in_another_scope(rig: Rig) -> None:
    hash_ = await _green_target(rig)
    decision = _decision(
        "DEC-SYN-OTHER",
        "switch_profile",
        TARGET,
        target_profile_id=TARGET,
        new_profile_hash=hash_,
    ).model_copy(update={"decided_at": NOW})
    await DecisionRepo(rig.store).append(
        ScopeGuard(scope_ids=frozenset({"SC-SYN-1"}), price_view=False), "SC-SYN-1", decision
    )
    _request(rig).parent.mkdir(parents=True)
    _request(rig).write_text(
        json.dumps(
            {"decision_id": "DEC-SYN-OTHER", "target_profile_id": TARGET, "new_profile_hash": hash_}
        )
    )
    out = run(rig, "verify-switch", "--request", str(_request(rig)))
    assert out.code == 1
    assert "not found" in out.stderr


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"decided_by": "agent:coordinator"}, "named human"),
        ({"decided_by": "human: "}, "named human"),
        ({"kind": DecisionKind.AWARD_NOTE}, "not a policy_change"),
        ({"payload": {"change_kind": "approve_profile"}}, "not an affirmed switch_profile"),
        ({"payload": {"approve": False}}, "not an affirmed switch_profile"),
        ({"payload": {"target_profile_id": "hybrid"}}, "another target"),
        ({"subject_hash": "sha256:" + "b" * 64}, "another profile hash"),
        ({"decided_at": NOW + timedelta(minutes=1)}, "in the future"),
        ({"decided_at": NOW - timedelta(minutes=15, seconds=1)}, "older than 900 s"),
    ],
)
async def test_verify_switch_refuses_a_decision_that_does_not_match(
    rig: Rig, change: dict[str, Any], reason: str
) -> None:
    hash_ = await _green_target(rig)
    payload = {
        "change_kind": "switch_profile",
        "subject_id": TARGET,
        "approve": True,
        "reason": "synthetic",
        "target_profile_id": TARGET,
        "new_profile_hash": hash_,
        **change.pop("payload", {}),
    }
    raw: dict[str, Any] = {
        "decision_id": "DEC-SYN-SW",
        "kind": DecisionKind.POLICY_CHANGE,
        "subject_ref": TARGET,
        "subject_hash": hash_,
        "decided_by": "human:synthetic_owner",
        "decided_at": NOW - timedelta(minutes=1),
        "decision": payload,
        "reasons": [],
        **change,
    }
    if raw["kind"] != DecisionKind.POLICY_CHANGE:
        raw["decision"] = {"note": "synthetic"}
    decision = HumanDecision.model_validate(raw)
    await DecisionRepo(rig.store).append(GUARD, DEPLOYMENT_SCOPE, decision)
    _request(rig).parent.mkdir(parents=True)
    _request(rig).write_text(
        json.dumps(
            {"decision_id": "DEC-SYN-SW", "target_profile_id": TARGET, "new_profile_hash": hash_}
        )
    )
    out = run(rig, "verify-switch", "--request", str(_request(rig)))
    assert (out.code, out.stdout) == (1, ""), out.stderr
    assert reason in out.stderr


async def test_verify_switch_at_exactly_the_age_limit_is_allowed(rig: Rig) -> None:
    hash_ = await _green_target(rig)
    await _switch(rig, hash_, at=rig.clock.now() - timedelta(minutes=15))
    assert run(rig, "verify-switch", "--request", str(_request(rig))).code == 0


async def test_verify_switch_refuses_a_request_superseded_by_a_newer_switch(rig: Rig) -> None:
    """Replay: an earlier request file, re-presented after a newer switch, is refused."""
    hash_ = await _green_target(rig)
    await _switch(rig, hash_, at=rig.clock.now() - timedelta(minutes=10))
    old = _request(rig).read_text()
    newer = await _switch(rig, hash_, at=rig.clock.now() - timedelta(minutes=2))
    _request(rig).write_text(old)
    out = run(rig, "verify-switch", "--request", str(_request(rig)))
    assert out.code == 1
    assert f"superseded by {newer}" in out.stderr


async def test_verify_switch_refuses_when_the_target_changed_since_the_decision(rig: Rig) -> None:
    hash_ = await _green_target(rig)
    await _switch(rig, hash_, at=rig.clock.now() - timedelta(minutes=1))
    path = rig.root / "profiles" / f"{TARGET}.yaml"
    data = read(path)
    data["version"] = int(data["version"]) + 1
    write(path, data)
    out = run(rig, "verify-switch", "--request", str(_request(rig)))
    assert out.code == 1
    assert "differs from the decided hash" in out.stderr


async def test_verify_switch_refuses_a_target_that_is_not_green(rig: Rig) -> None:
    """The decision's hash still matches, but an approval it relied on no longer resolves."""
    hash_ = await _green_target(rig)
    await _switch(rig, hash_, at=rig.clock.now() - timedelta(minutes=1))
    path = rig.root / "profiles" / f"{TARGET}.yaml"
    data = read(path)
    data["decision_ref"] = "DEC-SYN-GONE"  # an approval field: not hashed
    write(path, data)
    out = run(rig, "verify-switch", "--request", str(_request(rig)))
    assert out.code == 1
    assert "not green" in out.stderr


async def test_verify_switch_cannot_run_without_config_store_or_age_key(
    rig: Rig, tmp_path: Path
) -> None:
    req = ["verify-switch", "--request", str(_request(rig))]
    env = {k: v for k, v in rig.env.items() if k != "AMBER_PROFILE_PATH"}
    assert run(rig, *req, env=env).code == 2
    hash_ = await _green_target(rig)
    await _switch(rig, hash_)
    out = run(rig, *req, env={**rig.env, "AMBER_DB_URL": sqlite_url(tmp_path / "none.db")})
    assert out.code == 2
    pack = rig.root / "rulepacks" / "deployment.yaml"
    pack.write_text(
        "\n".join(
            line
            for line in pack.read_text().splitlines()
            if "switch_decision_max_age_s" not in line
        )
        + "\n"
    )
    out = run(rig, *req)
    assert out.code == 2
    assert "limits.switch_decision_max_age_s" in out.stderr


# --- approve --------------------------------------------------------------------------------------


async def test_approve_profile_records_a_decision_that_resolves_rt01(rig: Rig) -> None:
    out = await arun(
        rig,
        "approve",
        "--profile",
        "private",
        "--by",
        "synthetic_owner",
        "--reason",
        "synthetic",
        stdin=CONFIRM_WORD + "\n",
    )
    assert out.code == 0, out.stderr
    decision_id = out.stdout.strip().splitlines()[-1]
    path = rig.root / "profiles" / "private.yaml"
    loaded = load_profile(path, StoreDecisionSource(rig.store), now=NOW, config_dir=rig.root)
    assert f"profile_hash {loaded.hash}" in out.stdout
    assert "manifests/coordinator sha256:" in out.stdout
    assert "no earlier approval of this profile" in out.stdout
    decision = StoreDecisionSource(rig.store).get(decision_id)
    assert decision is not None
    assert decision.decided_by == "human:synthetic_owner"
    assert decision.subject_ref == "profile:private"
    data = read(path)
    data["decision_ref"] = decision_id
    write(path, data)
    reloaded = load_profile(path, StoreDecisionSource(rig.store), now=NOW, config_dir=rig.root)
    profile_ref = next(r for r in reloaded.decision_refs if r.owner == "profile:private")
    assert profile_ref.issue is None
    again = await arun(
        rig,
        "approve",
        "--profile",
        "private",
        "--by",
        "synthetic_owner",
        "--reason",
        "again",
        stdin=CONFIRM_WORD + "\n",
    )
    assert again.code == 0, again.stderr
    assert f"last approval {decision_id} hash {loaded.hash}: unchanged" in again.stdout
    same_reason = await arun(
        rig,
        "approve",
        "--profile",
        "private",
        "--by",
        "synthetic_owner",
        "--reason",
        "again",
        stdin=CONFIRM_WORD + "\n",
    )
    assert same_reason.code == 0, same_reason.stderr


async def test_approve_without_schema_exits_2(rig: Rig, tmp_path: Path) -> None:
    empty_db = tmp_path / "empty.db"
    empty_db.touch()
    out = await asyncio.to_thread(
        run,
        rig,
        "approve",
        "--profile",
        "private",
        "--by",
        "synthetic_owner",
        "--reason",
        "synthetic",
        env={**rig.env, "AMBER_DB_URL": sqlite_url(empty_db)},
        stdin=CONFIRM_WORD + "\n",
    )
    assert out.code == 2
    assert "not readable" in out.stderr


@pytest.mark.parametrize("typed", ["", "approve\n", "APPROVE please\n", "yes\n"])
async def test_approve_without_the_typed_word_records_nothing(rig: Rig, typed: str) -> None:
    out = await arun(
        rig,
        "approve",
        "--profile",
        "private",
        "--by",
        "synthetic_owner",
        "--reason",
        "synthetic",
        stdin=typed,
    )
    assert out.code == 1
    assert "nothing recorded" in out.stderr
    assert DecisionRepo(rig.store).for_subject(GUARD, "profile:private") == []


@pytest.mark.parametrize(
    "argv",
    [
        ["--profile", "private", "--by", "", "--reason", "r"],
        ["--profile", "private", "--by", "agent:x", "--reason", "r"],
        ["--profile", "private", "--by", "a b", "--reason", "r"],
        ["--profile", "private", "--by", "owner", "--reason", " "],
        ["--profile", "nosuch", "--by", "owner", "--reason", "r"],
        ["--profile", "../profiles/private", "--by", "owner", "--reason", "r"],
        ["--profile", "private", "--alias", "small", "--by", "owner", "--reason", "r"],
    ],
)
async def test_approve_refuses_bad_arguments(rig: Rig, argv: list[str]) -> None:
    out = await arun(rig, "approve", *argv, stdin=CONFIRM_WORD + "\n")
    assert out.code == 1
    assert out.stdout == ""


def _selection(tmp: Path, **changes: Any) -> Path:
    record = {
        "candidate_id": "SYN-CAND-1",
        "alias_scope": ["small", "mid"],
        "model_id": "syn-model",
        "weights_sha256": "sha256:" + "c" * 64,
        "source_repo": "syn/repo",
        "source_revision": "0" * 40,
        "quant": "Q4_K_M",
        "server_version": "b0",
        "protocol_hash": "sha256:" + "d" * 64,
        "smoke_report_sha256": "sha256:" + "e" * 64,
        "variant": "one_step",
        "hw_id": "SYN-HW-1",
        **changes,
    }
    path = tmp / "selection.json"
    path.write_text(json.dumps(record))
    return path


async def test_approve_model_selection_backs_the_alias_model_ref(rig: Rig, tmp_path: Path) -> None:
    out = await arun(
        rig,
        "approve",
        "--model-selection",
        str(_selection(tmp_path)),
        "--alias",
        "small",
        "--by",
        "synthetic_owner",
        "--reason",
        "smoke decision rule output",
        stdin=CONFIRM_WORD + "\n",
    )
    assert out.code == 0, out.stderr
    decision = StoreDecisionSource(rig.store).get(out.stdout.strip().splitlines()[-1])
    assert decision is not None
    assert decision.subject_ref == "model:small"
    assert decision.subject_hash == "sha256:" + "c" * 64
    assert decision.decision["change_kind"] == "record_model_selection"
    assert decision.decision["model_selection"]["candidate_id"] == "SYN-CAND-1"


@pytest.mark.parametrize(
    ("alias", "changes"),
    [(None, {}), ("checker", {}), ("nosuch", {}), ("small", {"variant": "three_step"})],
)
async def test_approve_model_selection_refuses_bad_input(
    rig: Rig, tmp_path: Path, alias: str | None, changes: dict[str, Any]
) -> None:
    argv = ["approve", "--model-selection", str(_selection(tmp_path, **changes))]
    if alias is not None:
        argv += ["--alias", alias]
    out = await arun(rig, *argv, "--by", "owner", "--reason", "r", stdin=CONFIRM_WORD + "\n")
    assert out.code == 1
    assert out.stdout == ""


@pytest.mark.parametrize("profile_id", ["cloud", "hybrid", "private"])
async def test_printed_hash_inputs_are_what_the_profile_hash_covers(
    rig: Rig, profile_id: str
) -> None:
    path = rig.root / "profiles" / f"{profile_id}.yaml"
    loaded = load_profile(path, StoreDecisionSource(rig.store), now=NOW, config_dir=rig.root)
    assert config_hash(load_hash_inputs(path, rig.root)) == loaded.hash


@pytest.mark.asyncio
async def test_control_client_gives_up_on_a_silent_server(monkeypatch: pytest.MonkeyPatch) -> None:
    async def silent(_reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await asyncio.sleep(5)
        writer.close()

    monkeypatch.setattr(cli, "CONTROL_CLIENT_TIMEOUT_S", 0.1)
    with tempfile.TemporaryDirectory(dir="/tmp") as short:  # AF_UNIX paths are length-limited
        sock = Path(short) / "s"
        server = await asyncio.start_unix_server(silent, path=str(sock))
        try:
            started = asyncio.get_running_loop().time()
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(cli._ipc_call(sock, {"cmd": "check"}), timeout=3)  # pyright: ignore[reportPrivateUsage]
            # The client's own limit fired, not the 3 s guard around it.
            assert asyncio.get_running_loop().time() - started < 2
        finally:
            server.close()
