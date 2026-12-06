"""Tests for A13 row 14 zero-egress proof parsers and dry run (DOC3 §P.3.12)."""

from __future__ import annotations

import hashlib
import json
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from amber.core.contract.tasks.deployment import CaptureSummary
from amber.core.store import open_store, sqlite_url
from amber.core.store.repos.deployment import CaptureSummaryRepo
from amber.deployment.cli import main as cli_main
from amber.deployment.proof import (
    ProofReport,
    edge_counter_delta,
    evaluate_proof,
    render_proof_markdown,
    summarise_pktmon_text,
    summarise_tcpdump,
    summarise_wf_log,
    write_proof_report,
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
        leak = "1796472001.000001 IP 172.28.0.10.50000 > 93.184.216.34.443: tcp 0\n"
        if bpf_filter is None:
            return (
                leak
                + "1796472001.000002 IP 192.168.1.50.51820 > 1.1.1.1.53: 0\n"
                + "1796472001.000003 IP 192.168.1.50.54100 > 140.82.121.4.443: tcp 0\n"
            )
        return leak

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
        local_tz=UTC,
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
        local_tz=UTC,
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
            "--capture-id",
            "CAP-SYN-DRYRUN",
            "--audit-envelope",
            str(FIXTURES / "audit_run_clean.envelope.json"),
            "--net-off-confirmed",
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


# --- review fixes: inputs that cannot prove anything fail closed ---------------------------------

AUDIT_CLEAN = FIXTURES / "audit_run_clean.envelope.json"
PKTMON_CLEAN = FIXTURES / "pktmon_clean.txt"
DRYRUN_ID = "CAP-SYN-DRYRUN"


def _cli(argv: list[str], env: dict[str, str] | None = None) -> tuple[int, str, str]:
    import io

    so, se = io.StringIO(), io.StringIO()
    code = cli_main(argv, env=env or {}, stdout=so, stderr=se)
    return code, so.getvalue(), se.getvalue()


def _pktmon(path: Path | str, cidrs: list[str] | None = None) -> CaptureSummary:
    return summarise_pktmon_text(
        path,
        COMPOSE_CIDRS if cidrs is None else cidrs,
        capture_id="CAP-SYN-T",
        window_start=START,
        window_end=END,
    )


def _wf(path: Path | str, cidrs: list[str] | None = None) -> CaptureSummary:
    return summarise_wf_log(
        path,
        COMPOSE_CIDRS if cidrs is None else cidrs,
        capture_id="CAP-SYN-T",
        window_start=START,
        window_end=END,
    )


def _tcpdump(tmp_path: Path, all_txt: str, compose_txt: str, cidrs: list[str]) -> CaptureSummary:
    pcap = tmp_path / "run.pcap"
    pcap.write_bytes(b"synthetic")
    return summarise_tcpdump(
        pcap,
        cidrs,
        capture_id="CAP-SYN-T",
        window_start=START,
        window_end=END,
        run_tcpdump=lambda _p, f: all_txt if f is None else compose_txt,
    )


@pytest.fixture
def linux_host(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("amber.deployment.cli.platform.system", lambda: "Linux")


def _window_file(tmp_path: Path, body: str | None = None) -> Path:
    path = tmp_path / "capture_window.env"
    path.write_text(
        body
        if body is not None
        else "WINDOW_START=2026-12-05T12:00:00Z\nWINDOW_END=2026-12-05T12:05:00Z\n",
        encoding="utf-8",
    )
    return path


def _live_args(tmp_path: Path, *extra: str) -> list[str]:
    return [
        "proof",
        "--tool",
        "pktmon",
        "--input",
        str(PKTMON_CLEAN),
        "--compose-cidr",
        "172.28.0.0/16",
        "--capture-id",
        DRYRUN_ID,
        "--window-file",
        str(_window_file(tmp_path)),
        *extra,
    ]


def _audit_file(tmp_path: Path, edit: Callable[[dict[str, Any]], None]) -> Path:
    data: dict[str, Any] = json.loads(AUDIT_CLEAN.read_text(encoding="utf-8"))
    edit(data)
    path = tmp_path / "audit.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _store_env(tmp_path: Path, *envelopes: Path) -> dict[str, str]:
    """A result store holding these audit envelopes, as `audit_run` stored them (B1a)."""
    import asyncio

    from amber.core.contract.envelope import Envelope
    from amber.core.store.repos.results import ResultRepo
    from amber.core.store.scope import ScopeGuard

    db = tmp_path / "amber.db"

    async def _init() -> None:
        store = await open_store(sqlite_url(db))
        try:
            guard = ScopeGuard(scope_ids=frozenset({"SYS-deployment"}), price_view=True)
            for path in envelopes:
                env = Envelope.model_validate_json(path.read_text(encoding="utf-8"))
                await ResultRepo(store).save(guard, "SYS-deployment", env)
        finally:
            await store.stop()
            store.close()

    asyncio.run(_init())
    return {"AMBER_DB_URL": sqlite_url(db)}


# B1


def test_live_proof_passes_only_with_net_off_and_cross_checked_audit(
    tmp_path: Path, linux_host: None
) -> None:
    out = tmp_path / "proof.json"
    code, so, se = _cli(
        _live_args(
            tmp_path,
            "--audit-envelope",
            str(AUDIT_CLEAN),
            "--net-off-confirmed",
            "--out-report",
            str(out),
        ),
        env=_store_env(tmp_path, AUDIT_CLEAN),
    )
    assert code == 0, se
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["passed"] is True
    assert report["mode"] == "live"
    assert report["not_a_proof"] is False
    assert report["audit_status"] == "complete"
    assert json.loads(so)["passed"] is True


@pytest.mark.parametrize(
    "drop",
    ["--audit-envelope", "--net-off-confirmed", "--window-file", "--capture-id"],
)
def test_live_proof_without_a_or_c_writes_nothing(
    tmp_path: Path, linux_host: None, drop: str
) -> None:
    args = _live_args(
        tmp_path,
        "--audit-envelope",
        str(AUDIT_CLEAN),
        "--net-off-confirmed",
        "--out-report",
        str(tmp_path / "proof.json"),
    )
    i = args.index(drop)
    del args[i : i + (1 if drop == "--net-off-confirmed" else 2)]
    code, so, se = _cli(args, env=_store_env(tmp_path, AUDIT_CLEAN))
    assert code == 2
    assert so == ""
    assert drop in se
    assert not (tmp_path / "proof.json").exists()


def _set_capture_hash(data: dict[str, Any]) -> None:
    for dep in data["depends_on"]:
        if dep["ref_id"].startswith("capture:"):
            dep["content_hash"] = "sha256:" + "d" * 64


def _drop_capture_dep(data: dict[str, Any]) -> None:
    data["depends_on"] = [d for d in data["depends_on"] if not d["ref_id"].startswith("capture:")]


def _status_partial(data: dict[str, Any]) -> None:
    data["status"] = "partial"


def _chain_broken(data: dict[str, Any]) -> None:
    data["checks_run"] = [
        {**c, "result": "fail", "message": "seq_gap"} if c["check_id"] == "PD-5" else c
        for c in data["checks_run"]
    ]


def _no_chain_check(data: dict[str, Any]) -> None:
    data["checks_run"] = [c for c in data["checks_run"] if c["check_id"] != "PD-5"]


def _rt10_skipped(data: dict[str, Any]) -> None:
    data["checks_run"] = [
        {**c, "result": "skipped", "message": "no capture_ref given"}
        if c["check_id"] == "RT-10"
        else c
        for c in data["checks_run"]
    ]


def _external_allowed(data: dict[str, Any]) -> None:
    finding = dict(data["findings"][0])
    finding["finding_id"] = "F-SYN-EXT-1"
    finding["type"] = "egress_allowed"
    finding["payload"] = {"calls_allowed_external": 2}
    data["findings"].append(finding)


def _capture_discrepancy(data: dict[str, Any]) -> None:
    finding = dict(data["findings"][0])
    finding["finding_id"] = "F-SYN-CAP-1"
    finding["type"] = "capture_discrepancy"
    data["findings"].append(finding)


def _wrong_specialist(data: dict[str, Any]) -> None:
    data["specialist"] = {"id": "reviewer_challenger", "version": "1.0.0"}


@pytest.mark.parametrize(
    "edit",
    [
        _set_capture_hash,
        _drop_capture_dep,
        _status_partial,
        _chain_broken,
        _no_chain_check,
        _rt10_skipped,
        _external_allowed,
        _capture_discrepancy,
    ],
)
def test_live_proof_fails_when_audit_does_not_clear_this_capture(
    tmp_path: Path, linux_host: None, edit: Callable[[dict[str, Any]], None]
) -> None:
    audit = _audit_file(tmp_path, edit)
    code, so, _ = _cli(
        _live_args(tmp_path, "--audit-envelope", str(audit), "--net-off-confirmed"),
        env=_store_env(tmp_path, audit),
    )
    assert code == 1
    assert json.loads(so)["passed"] is False


def test_live_proof_refuses_an_envelope_that_is_not_an_audit(
    tmp_path: Path, linux_host: None
) -> None:
    audit = _audit_file(tmp_path, _wrong_specialist)
    code, so, se = _cli(
        _live_args(tmp_path, "--audit-envelope", str(audit), "--net-off-confirmed"),
        env=_store_env(tmp_path, audit),
    )
    assert code == 2
    assert so == ""
    assert "audit_run" in se


def test_dry_run_without_a_and_c_is_not_a_proof() -> None:
    code, so, se = _cli(
        [
            "proof",
            "--dry-run",
            "--tool",
            "pktmon",
            "--input",
            str(PKTMON_CLEAN),
            "--compose-cidr",
            "172.28.0.0/16",
        ]
    )
    assert code == 1
    parsed = json.loads(so)
    assert parsed["passed"] is False
    assert parsed["not_a_proof"] is True
    assert parsed["audit_status"] is None
    assert "not a proof" in se


def test_write_proof_report_refuses_dry_run(tmp_path: Path) -> None:
    report = evaluate_proof(
        mode="dry_run",
        host_os="Linux",
        net_off_confirmed=True,
        capture=_pktmon(PKTMON_CLEAN),
        audit_status="complete",
        external_egress_rows=0,
        chain_intact=True,
    )
    assert report.not_a_proof is True
    assert "NOT A PROOF" in render_proof_markdown(report)
    with pytest.raises(ValueError, match="dry run"):
        write_proof_report(report, tmp_path / "proof.json")


def test_live_register_only_records_the_capture_and_writes_no_report(
    tmp_path: Path, linux_host: None
) -> None:
    import asyncio

    db = tmp_path / "amber.db"

    async def _init() -> None:
        store = await open_store(sqlite_url(db))
        await store.stop()
        store.close()

    asyncio.run(_init())
    code, so, se = _cli(_live_args(tmp_path, "--register"), env={"AMBER_DB_URL": sqlite_url(db)})
    assert code == 0, se
    parsed = json.loads(so)
    assert "passed" not in parsed
    assert parsed["capture_id"] == DRYRUN_ID
    assert "not evaluated" in se


# B2


def test_parsers_refuse_an_empty_cidr_list(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="compose CIDR"):
        _pktmon(PKTMON_CLEAN, [])
    with pytest.raises(ValueError, match="compose CIDR"):
        _wf(FIXTURES / "pfirewall_clean.log", [])
    with pytest.raises(ValueError, match="compose CIDR"):
        _tcpdump(tmp_path, "", "", [])


def test_cli_requires_a_compose_cidr() -> None:
    code, so, se = _cli(["proof", "--dry-run", "--tool", "pktmon", "--input", str(PKTMON_CLEAN)])
    assert code == 2
    assert so == ""
    assert "compose CIDR" in se


def test_cli_reads_compose_cidrs_file(tmp_path: Path) -> None:
    cidrs = tmp_path / "compose_cidrs.txt"
    cidrs.write_text("172.17.0.0/16 \n172.28.0.0/16 fd00:28::/64 \n\n", encoding="utf-8")
    code, so, se = _cli(
        [
            "proof",
            "--dry-run",
            "--tool",
            "pktmon",
            "--input",
            str(FIXTURES / "pktmon_leak.txt"),
            "--compose-cidrs-file",
            str(cidrs),
        ]
    )
    parsed = json.loads(so)
    assert parsed["capture"]["compose_cidrs"] == ["172.17.0.0/16", "172.28.0.0/16", "fd00:28::/64"]
    assert parsed["capture"]["non_local_packets"] == 1
    assert code == 1, se


def test_cli_refuses_an_empty_compose_cidrs_file(tmp_path: Path) -> None:
    cidrs = tmp_path / "compose_cidrs.txt"
    cidrs.write_text(" \n", encoding="utf-8")
    code, _, se = _cli(
        [
            "proof",
            "--dry-run",
            "--tool",
            "pktmon",
            "--input",
            str(PKTMON_CLEAN),
            "--compose-cidrs-file",
            str(cidrs),
        ]
    )
    assert code == 2
    assert "compose CIDR" in se


# B3


def test_cli_requires_tool() -> None:
    code, _, _ = _cli(
        ["proof", "--dry-run", "--input", str(PKTMON_CLEAN), "--compose-cidr", "172.28.0.0/16"]
    )
    assert code == 2


@pytest.mark.parametrize(
    "content",
    [
        "",
        "Packet Monitor ETL to TXT\n",
        "\x00\x01\x02binary\xff\n",
        "12:00:01.100000 ARP, Request who-has 172.28.0.1 tell 172.28.0.10\n",
        "12:00:01.100000 IP 172.28.0.10.50000 > \n",
        "12:00:01.100000 IP 172.28.0.10.50000 > not-an-ip.443: tcp 0\n",
    ],
)
def test_pktmon_refuses_empty_or_unrecognised_capture(content: str) -> None:
    with pytest.raises(ValueError, match="pktmon"):
        _pktmon(content)


@pytest.mark.parametrize(
    "content",
    [
        "",
        "\x00\x01binary\n",
        "2026-12-05 12:00:01 ALLOW TCP 172.28.0.10 93.184.216.34 50005 443\n",
        "#Fields: date time action protocol src-ip dst-ip src-port dst-port path\n"
        "2026-12-05 12:00:01 ALLOW TCP 172.28.0.10\n",
        "#Fields: date time action protocol src-ip dst-ip src-port dst-port path\n"
        "2026-12-05 12:00:01 ALLOW TCP 172.28.0.10 bogus 50005 443 SEND\n",
        "#Fields: date time action protocol src-ip dst-ip src-port dst-port path\n"
        "2026-12-05 12:00:01 INFO-EVENTS-LOST - - - - - - -\n",
    ],
)
def test_wf_log_refuses_empty_truncated_or_unrecognised_capture(content: str) -> None:
    with pytest.raises(ValueError, match="wf_log"):
        _wf(content)


def test_wf_log_header_only_cannot_show_it_covers_the_window() -> None:
    # B3b: with no entry the log cannot show it was running at the window start
    with pytest.raises(ValueError, match="wf_log: no entry"):
        summarise_wf_log(
            (FIXTURES / "pfirewall_clean.log").read_text(encoding="utf-8").split("\n\n")[0],
            COMPOSE_CIDRS,
            capture_id="CAP-SYN-T",
            window_start=START,
            window_end=END,
            local_tz=UTC,
        )


def test_tcpdump_refuses_unrecognised_lines(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="tcpdump"):
        _tcpdump(tmp_path, "garbage line\n", "", COMPOSE_CIDRS)
    with pytest.raises(ValueError, match="tcpdump"):
        _tcpdump(
            tmp_path,
            "1796472001.000001 IP 192.168.1.50.51820 > 1.1.1.1.53: 0\n",
            "1796472001.000001 IP 172.28.0.10.1 > 1.1.1.1.53: 0\n" * 2,
            COMPOSE_CIDRS,
        )


def test_tcpdump_no_matching_packets_with_exit_zero_is_valid(tmp_path: Path) -> None:
    summary = _tcpdump(tmp_path, "", "", COMPOSE_CIDRS)
    assert summary.non_local_packets == 0
    assert summary.host_background_packets == 0


def test_tcpdump_nonzero_exit_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = tmp_path / "bin" / "tcpdump"
    fake.parent.mkdir()
    fake.write_text("#!/bin/sh\necho 'truncated dump file' >&2\nexit 1\n", encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake.parent}:/usr/bin:/bin")
    pcap = tmp_path / "run.pcap"
    pcap.write_bytes(b"")
    with pytest.raises(RuntimeError, match="tcpdump read failed"):
        summarise_tcpdump(
            pcap, COMPOSE_CIDRS, capture_id="CAP-SYN-T", window_start=START, window_end=END
        )


# B4


def test_pktmon_counts_global_ipv6_egress_from_compose_source() -> None:
    text = (
        "12:00:01.100000 IP6 fd00:28::10.50000 > 2606:4700:4700::1111.443: tcp 0\n"
        "12:00:01.200000 IP6 fd00:28::10.50001 > fe80::1.5353: UDP, length 42\n"
    )
    summary = _pktmon(text, ["fd00:28::/64"])
    assert summary.non_local_packets == 1
    assert summary.host_background_packets == 0


# S1, S2, S3, out-report


def test_host_os_override_cannot_unlock_live_mode_on_macos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("amber.deployment.cli.platform.system", lambda: "Darwin")
    out = tmp_path / "proof.json"
    code, so, se = _cli(
        _live_args(
            tmp_path,
            "--audit-envelope",
            str(AUDIT_CLEAN),
            "--net-off-confirmed",
            "--host-os",
            "Linux",
            "--out-report",
            str(out),
        )
    )
    assert code != 0
    assert so == ""
    assert "--host-os" in se
    assert not out.exists()


def test_host_os_override_refused_in_live_mode_off_macos(tmp_path: Path, linux_host: None) -> None:
    code, so, se = _cli(
        _live_args(
            tmp_path,
            "--audit-envelope",
            str(AUDIT_CLEAN),
            "--net-off-confirmed",
            "--host-os",
            "Windows",
        )
    )
    assert code == 1
    assert so == ""
    assert "--host-os" in se


@pytest.mark.parametrize("flag", ["--register", "--out-report"])
def test_dry_run_refuses_register_and_out_report(tmp_path: Path, flag: str) -> None:
    extra = [flag] if flag == "--register" else [flag, str(tmp_path / "proof.json")]
    code, so, se = _cli(
        [
            "proof",
            "--dry-run",
            "--tool",
            "pktmon",
            "--input",
            str(PKTMON_CLEAN),
            "--compose-cidr",
            "172.28.0.0/16",
            *extra,
        ]
    )
    assert code == 1
    assert so == ""
    assert flag in se
    assert not (tmp_path / "proof.json").exists()


# B3: packet lines without a time prefix; firewall log entry times


def test_pktmon_counts_a_packet_line_whatever_its_prefix() -> None:
    text = (
        "Packet Monitor ETL to TXT\n"
        "12:00:01.100000 IP 192.168.1.50.52000 > 8.8.8.8.53: UDP, length 32\n"
        "[00]0000.0000::2026-12-05 12:00:01.400 IP 172.28.0.10.50002 > 104.16.132.229.443: tcp 0\n"
        "IP 172.28.0.10.50003 > 104.16.132.229.443: tcp 0\n"
    )
    summary = _pktmon(text)
    assert summary.non_local_packets == 2
    assert summary.host_background_packets == 1


_WF_HEAD = (
    "#Version: 1.5\n#Software: Microsoft Windows Firewall\n#Time Format: Local\n"
    "#Fields: date time action protocol src-ip dst-ip src-port dst-port path\n"
)
_WF_LEAK = "ALLOW TCP 172.28.0.10 93.184.216.34 50005 443 SEND\n"
_WF_BG = "ALLOW UDP 192.168.1.50 1.1.1.1 51234 53 SEND\n"


def _wf_utc(text: str) -> CaptureSummary:
    return summarise_wf_log(
        text,
        COMPOSE_CIDRS,
        capture_id="CAP-SYN-T",
        window_start=START,
        window_end=END,
        local_tz=UTC,
    )


def test_wf_log_starting_after_the_window_start_is_refused() -> None:
    with pytest.raises(ValueError, match="wf_log"):
        _wf_utc(_WF_HEAD + "2026-12-05 12:00:30 " + _WF_BG)


def test_wf_log_that_ended_before_the_window_is_refused() -> None:
    with pytest.raises(ValueError, match="wf_log"):
        _wf_utc(_WF_HEAD + "2026-12-04 09:00:00 " + _WF_BG + "2026-12-04 09:10:00 " + _WF_LEAK)


def test_wf_log_counts_only_entries_inside_the_window() -> None:
    summary = _wf_utc(
        _WF_HEAD
        + "2026-12-05 11:59:00 "
        + _WF_LEAK
        + "2026-12-05 12:01:00 "
        + _WF_BG
        + "2026-12-05 12:06:00 "
        + _WF_LEAK
    )
    assert summary.non_local_packets == 0
    assert summary.host_background_packets == 1


def test_wf_log_local_time_is_read_in_the_given_zone() -> None:
    plus_one = timezone(timedelta(hours=1))
    text = _WF_HEAD + "2026-12-05 12:59:00 " + _WF_BG + "2026-12-05 13:02:00 " + _WF_LEAK
    summary = summarise_wf_log(
        text,
        COMPOSE_CIDRS,
        capture_id="CAP-SYN-T",
        window_start=START,
        window_end=END,
        local_tz=plus_one,
    )
    assert summary.non_local_packets == 1
    assert summary.host_background_packets == 0  # 12:59 at +01:00 is before the window


@pytest.mark.parametrize(
    "head",
    [
        _WF_HEAD.replace("#Time Format: Local\n", ""),
        _WF_HEAD.replace("Local", "Sidereal"),
        _WF_HEAD.replace("date time ", ""),
    ],
)
def test_wf_log_without_a_known_time_format_or_time_fields_is_refused(head: str) -> None:
    with pytest.raises(ValueError, match="wf_log"):
        _wf_utc(head + "2026-12-05 11:59:00 " + _WF_BG)


def test_wf_log_local_time_without_a_zone_is_refused() -> None:
    with pytest.raises(ValueError, match="wf_log"):
        _wf(_WF_HEAD + "2026-12-05 11:59:00 " + _WF_BG)


# B1: the audit envelope must be the stored one; the window comes from capture_window.env


def test_live_proof_refuses_an_audit_file_that_differs_from_the_store(
    tmp_path: Path, linux_host: None
) -> None:
    env = _store_env(tmp_path, _audit_file(tmp_path, _status_partial))
    edited = tmp_path / "edited.json"
    edited.write_text(AUDIT_CLEAN.read_text(encoding="utf-8"), encoding="utf-8")
    out = tmp_path / "proof.json"
    args = _live_args(
        tmp_path, "--audit-envelope", str(edited), "--net-off-confirmed", "--out-report", str(out)
    )
    code, so, se = _cli(args, env=env)
    assert code == 1
    assert so == ""
    assert "result store" in se
    assert not out.exists()


def test_live_proof_refuses_an_audit_the_store_does_not_hold(
    tmp_path: Path, linux_host: None
) -> None:
    out = tmp_path / "proof.json"
    args = _live_args(
        tmp_path,
        "--audit-envelope",
        str(AUDIT_CLEAN),
        "--net-off-confirmed",
        "--out-report",
        str(out),
    )
    for env in ({}, _store_env(tmp_path)):
        code, so, se = _cli(args, env=env)
        assert code == 2, se
        assert so == ""
        assert not out.exists()


@pytest.mark.parametrize("flag", ["--window-start", "--window-end"])
def test_live_proof_refuses_a_hand_typed_window(
    tmp_path: Path, linux_host: None, flag: str
) -> None:
    args = _live_args(
        tmp_path,
        "--audit-envelope",
        str(AUDIT_CLEAN),
        "--net-off-confirmed",
        flag,
        "2026-12-05T12:00:00Z",
    )
    code, so, se = _cli(args, env=_store_env(tmp_path, AUDIT_CLEAN))
    assert code == 1
    assert so == ""
    assert "--window-file" in se


@pytest.mark.parametrize(
    "body",
    [
        "",
        "WINDOW_START=2026-12-05T12:00:00Z\n",
        "WINDOW_START=2026-12-05T12:00:00\nWINDOW_END=2026-12-05T12:05:00\n",
        "WINDOW_START=2026-12-05T12:05:00Z\nWINDOW_END=2026-12-05T12:00:00Z\n",
        "WINDOW_START=yesterday\nWINDOW_END=2026-12-05T12:05:00Z\n",
        "WINDOW_START=2026-12-05T12:00:00Z\nWINDOW_START=2026-12-05T11:00:00Z\n"
        "WINDOW_END=2026-12-05T12:05:00Z\n",
    ],
)
def test_live_proof_refuses_an_unusable_window_file(
    tmp_path: Path, linux_host: None, body: str
) -> None:
    args = _live_args(tmp_path, "--audit-envelope", str(AUDIT_CLEAN), "--net-off-confirmed")
    args[args.index("--window-file") + 1] = str(_window_file(tmp_path, body))
    code, so, _ = _cli(args, env=_store_env(tmp_path, AUDIT_CLEAN))
    assert code == 2
    assert so == ""


def test_window_file_sets_the_capture_window_and_firewall_offset(
    tmp_path: Path, linux_host: None
) -> None:
    window = _window_file(
        tmp_path,
        "WINDOW_START=2026-12-05T11:00:00Z\nWINDOW_END=2026-12-05T11:05:00Z\nWF_UTC_OFFSET=+01:00\n",
    )
    code, so, se = _cli(
        [
            "proof",
            "--dry-run",
            "--tool",
            "wf_log",
            "--input",
            str(FIXTURES / "pfirewall_leak.log"),
            "--compose-cidr",
            "172.28.0.0/16",
            "--window-file",
            str(window),
        ]
    )
    assert code == 1, se
    capture = json.loads(so)["capture"]
    assert capture["window_start"].startswith("2026-12-05T11:00:00")
    assert capture["non_local_packets"] == 1


# B1b: tcpdump packets must fall inside the recorded window (`tcpdump -tt` epoch stamps)


@pytest.mark.parametrize(
    "line",
    [
        "1796471990.000001 IP 192.168.1.50.51820 > 1.1.1.1.53: 0\n",  # before the window
        "1796472302.000001 IP 192.168.1.50.51820 > 1.1.1.1.53: 0\n",  # after the window
        "12:00:01.000001 IP 192.168.1.50.51820 > 1.1.1.1.53: 0\n",  # no checkable stamp
    ],
)
def test_tcpdump_refuses_packets_outside_the_window(tmp_path: Path, line: str) -> None:
    with pytest.raises(ValueError, match="tcpdump"):
        _tcpdump(tmp_path, line, "", COMPOSE_CIDRS)


def test_tcpdump_window_end_allows_the_truncated_last_second(tmp_path: Path) -> None:
    line = "1796472300.900000 IP 192.168.1.50.51820 > 1.1.1.1.53: 0\n"
    assert _tcpdump(tmp_path, line, "", COMPOSE_CIDRS).host_background_packets == 1


def test_tcpdump_reader_asks_for_epoch_stamps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = tmp_path / "bin" / "tcpdump"
    fake.parent.mkdir()
    log = tmp_path / "argv.txt"
    fake.write_text(f'#!/bin/sh\necho "$@" >> {log}\nexit 0\n', encoding="utf-8")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake.parent}:/usr/bin:/bin")
    pcap = tmp_path / "run.pcap"
    pcap.write_bytes(b"synthetic")
    summarise_tcpdump(
        pcap, COMPOSE_CIDRS, capture_id="CAP-SYN-T", window_start=START, window_end=END
    )
    assert all(" -tt " in f" {argv} " for argv in log.read_text().splitlines())
