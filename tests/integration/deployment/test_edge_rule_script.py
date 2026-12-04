"""deploy/egress/edge_rule.sh (DOC3-private_deployment §P.3.10; RT-10) on fake iptables/nft.

The dry run prints the commands and runs none; real runs go to the fakes only. `status` output
is fed to the posture readers (`read_hostfact`, RT-10)."""

from __future__ import annotations

import json
import subprocess
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from amber.deployment.posture import rt10_edge_drop
from amber.deployment.posture.hostfacts import EDGE_RULE, read_hostfact
from tests.integration.deployment.host_fakes import BASH, DEPLOY, REPO_ROOT, SUBNET, Host
from tests.unit.deployment.posture_rig import HOSTFACTS_MAX, inputs

EDGE = DEPLOY / "egress" / "edge_rule.sh"
MATCH = f"-s {SUBNET} -m conntrack ! --ctstate ESTABLISHED,RELATED"
DROP = f"{MATCH} -j DROP"
LOG = f"{MATCH} -m limit --limit 5/min -j LOG --log-prefix PD_EDGE_DROP "


@pytest.fixture
def host(tmp_path: Path) -> Host:
    return Host(tmp_path)


def _edge_rule(host: Host) -> dict[str, object]:
    data: dict[str, object] = json.loads((host.home / "hostfacts" / "edge_rule.json").read_text())
    return data


def _rt10(host: Host) -> tuple[str, str]:
    """RT-10 over the written facts (runtime from a fresh runtime.json the test writes)."""
    now = datetime.now(UTC)
    (host.home / "hostfacts" / "runtime.json").write_text(
        json.dumps(
            {"ts": now.isoformat().replace("+00:00", "Z"), "runtime": "docker_linux_nvidia_ctk"}
        )
    )
    base = inputs(host.home)
    result = rt10_edge_drop.check(replace(base, now=now, hostfacts_dir=host.home / "hostfacts"))
    return result.result, result.detail


def test_scripts_parse_and_are_executable() -> None:
    scripts = [
        *sorted((DEPLOY / "egress").glob("*.sh")),
        *sorted((DEPLOY / "host").glob("*.sh")),
        DEPLOY / "images" / "probe.sh",
    ]
    for script in scripts:
        proc = subprocess.run(
            [BASH, "-n", str(script)], capture_output=True, text=True, check=False
        )
        assert proc.returncode == 0, (script.name, proc.stderr)
        if script.name != "lib.sh":
            assert script.stat().st_mode & 0o100, f"{script.name} is not executable"


def test_iptables_install_dry_run_prints_the_commands_and_runs_none(host: Host) -> None:
    proc = host.run(EDGE, "install", "--dry-run", AMBER_FW_BACKEND="iptables")
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.splitlines() == [
        f"+ iptables -I DOCKER-USER -s {SUBNET} -m conntrack '!' --ctstate ESTABLISHED,RELATED"
        " -j DROP",
        f"+ iptables -I DOCKER-USER -s {SUBNET} -m conntrack '!' --ctstate ESTABLISHED,RELATED"
        " -m limit --limit 5/min -j LOG --log-prefix 'PD_EDGE_DROP '",
    ]
    assert host.calls("iptables") == []


def test_dry_run_works_off_linux_and_writes_nothing(host: Host) -> None:
    proc = host.run(EDGE, "status", "--dry-run", AMBER_FW_BACKEND="iptables", FAKE_OS="Darwin")
    assert proc.returncode == 0, proc.stderr
    assert "+ iptables -L DOCKER-USER -v -n -x" in proc.stdout
    assert not (host.home / "hostfacts" / "edge_rule.json").exists()
    assert host.calls("iptables") == []


def test_nft_install_dry_run_prints_the_rendered_table(host: Host) -> None:
    proc = host.run(EDGE, "install", "--dry-run", AMBER_FW_BACKEND="nftables")
    assert proc.returncode == 0, proc.stderr
    out = proc.stdout
    assert "+ nft list ruleset" in out
    assert f"ip saddr {SUBNET} ct state != {{ established, related }}" in out
    assert "@AMBER_EDGE_SUBNET@" not in out
    assert "+ nft -c -f " in out
    assert "\n+ nft -f " in out
    assert host.calls("nft") == []


def test_iptables_install_inserts_drop_then_log_once(host: Host) -> None:
    assert host.run(EDGE, "install").returncode == 0
    assert host.calls("iptables") == [
        "iptables -S DOCKER-USER",
        f"iptables -C DOCKER-USER {DROP}",
        f"iptables -I DOCKER-USER {DROP}",
        f"iptables -C DOCKER-USER {LOG}",
        f"iptables -I DOCKER-USER {LOG}",
    ]
    rules = (host.dir / "iptables.rules").read_text().splitlines()
    assert rules == [LOG, DROP]  # LOG sits first and logs before the DROP
    assert host.run(EDGE, "install").returncode == 0
    assert (host.dir / "iptables.rules").read_text().splitlines() == [LOG, DROP]


def test_iptables_status_feeds_rt10(host: Host) -> None:
    assert host.run(EDGE, "install", AMBER_FW_BACKEND="iptables").returncode == 0
    proc = host.run(EDGE, "status", AMBER_FW_BACKEND="iptables")
    assert proc.returncode == 0, proc.stderr
    rec = _edge_rule(host)
    assert {k: v for k, v in rec.items() if k != "ts"} == {
        "backend": "iptables",
        "rule_present": True,
        "subnet": SUBNET,
        "drop_packets": 12,
        "log_packets": 3,
        "docker_version": "29.1.0",
    }
    fact = read_hostfact(
        host.home / "hostfacts", EDGE_RULE, now=datetime.now(UTC), max_age_s=HOSTFACTS_MAX
    )
    assert fact.state == "fresh"
    assert _rt10(host) == ("pass", "edge_rule_present")


def test_remove_then_status_reports_absent_and_rt10_fails(host: Host) -> None:
    assert host.run(EDGE, "install", AMBER_FW_BACKEND="iptables").returncode == 0
    assert host.run(EDGE, "remove", AMBER_FW_BACKEND="iptables").returncode == 0
    assert (host.dir / "iptables.rules").read_text() == ""
    assert host.run(EDGE, "status", AMBER_FW_BACKEND="iptables").returncode == 0
    rec = _edge_rule(host)
    assert rec["rule_present"] is False
    assert rec["drop_packets"] == 0
    assert _rt10(host) == ("fail", "edge_rule_absent")


def test_nft_backend_detected_installs_and_reports(host: Host) -> None:
    proc = host.run(EDGE, "install", FAKE_IPTABLES_S_RC="1")
    assert proc.returncode == 0, proc.stderr
    nft = host.calls("nft")
    assert nft[0] == "nft list ruleset"
    assert nft[1].startswith("nft -c -f ")
    assert nft[2].startswith("nft -f ")
    loaded = (host.dir / "nft.loaded").read_text()
    assert f"ip saddr {SUBNET} " in loaded
    assert "@AMBER" not in loaded
    assert host.run(EDGE, "status", FAKE_IPTABLES_S_RC="1").returncode == 0
    rec = _edge_rule(host)
    assert (rec["backend"], rec["rule_present"], rec["drop_packets"], rec["log_packets"]) == (
        "nftables",
        True,
        9,
        2,
    )
    assert _rt10(host) == ("pass", "edge_rule_present")
    assert host.run(EDGE, "remove", AMBER_FW_BACKEND="nftables").returncode == 0
    assert not (host.dir / "nft.loaded").exists()


def test_nft_check_failure_loads_nothing(host: Host) -> None:
    proc = host.run(EDGE, "install", AMBER_FW_BACKEND="nftables", FAKE_NFT_CHECK_RC="1")
    assert proc.returncode == 1
    assert not any(c.startswith("nft -f ") for c in host.calls("nft"))


def test_template_has_one_placeholder_per_rule() -> None:
    text = (DEPLOY / "egress" / "edge_drop.nft").read_text()
    assert text.count("ip saddr @AMBER_EDGE_SUBNET@") == 2
    assert 'log prefix "PD_EDGE_DROP "' in text


@pytest.mark.parametrize(
    ("args", "env", "code"),
    [
        ((), {}, 2),
        (("open",), {}, 2),
        (("install", "remove"), {}, 2),
        (("install",), {"AMBER_EDGE_SUBNET": "172.30.10.0/33"}, 2),
        (("install",), {"AMBER_EDGE_SUBNET": "<cidr>"}, 2),
        (("install",), {"AMBER_FW_BACKEND": "pf"}, 2),
        (("install",), {"FAKE_OS": "Darwin"}, 4),
    ],
)
def test_usage_settings_and_os_errors(
    host: Host, args: tuple[str, ...], env: dict[str, str], code: int
) -> None:
    proc = host.run(EDGE, *args, **env)
    assert proc.returncode == code, proc.stderr
    assert host.calls("iptables") == []


def test_make_target_dry_run(host: Host) -> None:
    proc = subprocess.run(
        ["make", "-s", "private-egress-rule", "ACTION=install", "DRY_RUN=1"],
        cwd=REPO_ROOT,
        env={**host.env, "AMBER_FW_BACKEND": "iptables"},
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.count("+ iptables -I DOCKER-USER") == 2
    bad = subprocess.run(
        ["make", "-s", "private-egress-rule", "ACTION=flush"],
        cwd=REPO_ROOT,
        env=host.env,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert bad.returncode != 0
    assert host.calls("sudo") == []


def test_backend_can_be_configured_in_env_file(host: Host) -> None:
    host.env_file.write_text(host.env_file.read_text() + "AMBER_FW_BACKEND=nftables\n")
    proc = host.run(EDGE, "install", "--dry-run")
    assert proc.returncode == 0, proc.stderr
    assert "+ nft -c -f " in proc.stdout
