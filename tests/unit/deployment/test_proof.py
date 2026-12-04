"""Tests for A13 row 14 zero-egress proof parsers and dry run (DOC3 §P.3.12)."""

from __future__ import annotations

import hashlib
import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from amber.core.store import open_store, sqlite_url
from amber.core.store.repos.deployment import CaptureSummaryRepo
from amber.deployment.cli import main as cli_main
from amber.deployment.proof import (
    ProofReport,
    edge_counter_delta,
    evaluate_proof,
    summarise_pktmon_text,
    summarise_tcpdump,
    summarise_wf_log,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURES = REPO_ROOT / "tests" / "fixtures" / "deployment" / "proof"
COMPOSE_CIDRS = ["172.28.0.0/16", "172.29.0.0/16", "10.255.0.0/24"]
START = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
END = START + timedelta(minutes=5)


def test_summarise_tcpdump_with_fake_runner_and_file_hash(tmp_path: Path) -> None:
    pcap = tmp_path / "run.pcap"
    raw_bytes = b"\xd4\xc3\xb2\xa1synthetic-pcap-bytes"
    pcap.write_bytes(raw_bytes)
    expected_sha = f"sha256:{hashlib.sha256(raw_bytes).hexdigest()}"

    all_txt = (FIXTURES / "tcpdump_clean_all.txt").read_text(encoding="utf-8")
    compose_txt = (FIXTURES / "tcpdump_clean_compose.txt").read_text(encoding="utf-8")
    seen_filters: list[str | None] = []

    def fake_runner(path: Path, bpf_filter: str | None) -> str:
        assert path == pcap
        seen_filters.append(bpf_filter)
        return all_txt if bpf_filter is None else compose_txt

    summary = summarise_tcpdump(
        pcap,
        COMPOSE_CIDRS,
        capture_id="CAP-SYN-TCPDUMP-1",
        window_start=START,
        window_end=END,
        edge_drop_counter=0,
        run_tcpdump=fake_runner,
    )
    assert summary.tool == "tcpdump"
    assert summary.host_os == "Linux"
    assert summary.non_local_packets == 0
    assert summary.host_background_packets == 2
    assert summary.edge_drop_counter == 0
    assert summary.file_sha256 == expected_sha
    assert any(f is not None and "src net 172.28.0.0/16" in f for f in seen_filters)
    assert any(f is None for f in seen_filters)


def test_summarise_tcpdump_counts_compose_non_local_packets(tmp_path: Path) -> None:
    pcap = tmp_path / "leak.pcap"
    pcap.write_bytes(b"synthetic")

    def fake_runner(_path: Path, bpf_filter: str | None) -> str:
        if bpf_filter is None:
            return "line1\nline2\nline3\n"
        return "line1\n"

    summary = summarise_tcpdump(
        pcap,
        COMPOSE_CIDRS,
        capture_id="CAP-SYN-TCPDUMP-LEAK",
        window_start=START,
        window_end=END,
        run_tcpdump=fake_runner,
    )
    assert summary.non_local_packets == 1
    assert summary.host_background_packets == 2


def test_edge_counter_delta_and_journal_lines() -> None:
    before = json.loads((FIXTURES / "edge_before.json").read_text(encoding="utf-8"))
    after = json.loads((FIXTURES / "edge_after.json").read_text(encoding="utf-8"))
    journal = (FIXTURES / "journalctl_edge.log").read_text(encoding="utf-8")
    res = edge_counter_delta(before, after, journalctl_text=journal)
    assert res.before_drop == 2
    assert res.after_drop == 5
    assert res.edge_drop_counter == 3
    assert res.pd_edge_drop_lines == 3

    with pytest.raises(ValueError, match="counter"):
        edge_counter_delta(after, before)


def test_summarise_pktmon_text_clean_and_leak() -> None:
    clean = summarise_pktmon_text(
        FIXTURES / "pktmon_clean.txt",
        COMPOSE_CIDRS,
        capture_id="CAP-SYN-PKT-CLEAN",
        window_start=START,
        window_end=END,
    )
    assert clean.tool == "pktmon"
    assert clean.host_os == "Windows"
    assert clean.non_local_packets == 0
    assert clean.host_background_packets == 2
    assert clean.file_sha256.startswith("sha256:")

    leak = summarise_pktmon_text(
        FIXTURES / "pktmon_leak.txt",
        COMPOSE_CIDRS,
        capture_id="CAP-SYN-PKT-LEAK",
        window_start=START,
        window_end=END,
    )
    assert leak.non_local_packets == 1
    assert leak.host_background_packets == 2


def test_summarise_wf_log_clean_and_leak() -> None:
    clean = summarise_wf_log(
        FIXTURES / "pfirewall_clean.log",
        COMPOSE_CIDRS,
        capture_id="CAP-SYN-WF-CLEAN",
        window_start=START,
        window_end=END,
    )
    assert clean.tool == "wf_log"
    assert clean.host_os == "Windows"
    assert clean.non_local_packets == 0
    assert clean.host_background_packets == 1
    assert clean.edge_drop_counter == 1

    leak = summarise_wf_log(
        FIXTURES / "pfirewall_leak.log",
        COMPOSE_CIDRS,
        capture_id="CAP-SYN-WF-LEAK",
        window_start=START,
        window_end=END,
    )
    assert leak.non_local_packets == 1
    assert leak.host_background_packets == 1


@pytest.mark.asyncio
async def test_capture_summary_repo_put_and_evaluate_proof(tmp_path: Path) -> None:
    store = await open_store(sqlite_url(tmp_path / "amber.db"))
    try:
        repo = CaptureSummaryRepo(store)
        summary = summarise_pktmon_text(
            FIXTURES / "pktmon_clean.txt",
            COMPOSE_CIDRS,
            capture_id="CAP-SYN-STORE-1",
            window_start=START,
            window_end=END,
            edge_drop_counter=0,
        )
        await repo.put(summary)
        loaded = repo.get(f"capture:{summary.capture_id}")
        assert loaded is not None
        assert loaded == summary
        by_hash = repo.get(summary.file_sha256)
        assert by_hash == summary
    finally:
        await store.stop()
        store.close()

    report: ProofReport = evaluate_proof(
        mode="dry_run",
        host_os="Linux",
        net_off_confirmed=True,
        capture=summary,
        audit_status="complete",
        external_egress_rows=0,
        chain_intact=True,
        discrepancy_findings=[],
    )
    assert report.passed is True
    assert report.dev_mode_only is False


def test_darwin_refuses_decision_report_but_allows_dry_run(tmp_path: Path) -> None:
    def _run_cli(argv: list[str]) -> tuple[int, str, str]:
        import io

        so, se = io.StringIO(), io.StringIO()
        code = cli_main(argv, env={}, stdout=so, stderr=se)
        return code, so.getvalue(), se.getvalue()

    code_dry, so_dry, _ = _run_cli(
        [
            "proof",
            "--dry-run",
            "--tool",
            "pktmon",
            "--input",
            str(FIXTURES / "pktmon_clean.txt"),
            "--compose-cidr",
            "172.28.0.0/16",
            "--host-os",
            "Darwin",
        ]
    )
    assert code_dry == 0
    parsed = json.loads(so_dry)
    assert parsed["passed"] is True
    assert parsed["capture"]["non_local_packets"] == 0

    code_live, _, se_live = _run_cli(
        [
            "proof",
            "--tool",
            "pktmon",
            "--input",
            str(FIXTURES / "pktmon_clean.txt"),
            "--compose-cidr",
            "172.28.0.0/16",
            "--host-os",
            "Darwin",
            "--out-report",
            str(tmp_path / "proof.json"),
        ]
    )
    assert code_live != 0
    assert "DEV MODE" in se_live


def test_proof_capture_scripts_syntax_and_dry_run() -> None:
    linux_script = REPO_ROOT / "deploy" / "proof" / "capture_linux.sh"
    win_script = REPO_ROOT / "deploy" / "proof" / "capture_windows.ps1"
    assert linux_script.is_file()
    assert win_script.is_file()

    syn = subprocess.run(
        ["bash", "-n", str(linux_script)], capture_output=True, text=True, check=False
    )
    assert syn.returncode == 0, syn.stderr

    dry = subprocess.run(
        ["bash", str(linux_script), "--dry-run"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert dry.returncode == 0, dry.stderr
    assert "tcpdump" in dry.stdout
    assert "edge_rule.sh status" in dry.stdout
