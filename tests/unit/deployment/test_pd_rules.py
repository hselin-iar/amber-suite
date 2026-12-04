"""rules/pd.py (DOC3-private_deployment §P.3.3, §P.11): one test per rule built in 12b, the
rule table ownership (L9), local services (L5) and the scanner posture (U2)."""

from __future__ import annotations

from amber.core.contract.tasks.deployment import CallIntent, DecisionReason
from amber.deployment.config import CanarySet, SecretPatternSet
from amber.deployment.egress import local_services, scanner_posture
from amber.deployment.egress_types import LocalServices, RunRecord, ScannerPosture
from amber.deployment.models import LoadedProfile
from amber.deployment.rules import pd
from tests.unit.deployment.dp_helpers import NOW
from tests.unit.deployment.egress_fakes import (
    CANARIES,
    MANIFESTS,
    PATTERNS,
    FakeClock,
    FakeHealth,
    FakeRuns,
    classification,
    external,
    fetch,
    intent,
    profile,
    rulepack,
)

RUNS = FakeRuns(RunRecord("RUN-1", "P1", True), RunRecord("RUN-OFF", "P1", False))


def _reason(hit: pd.RuleHit | pd.Resolution | None) -> DecisionReason | None:
    return hit.reason_code if isinstance(hit, pd.RuleHit) else None


def test_rule_table_lists_pd1_to_pd23_and_owners() -> None:
    table = pd.rule_table()
    assert list(table) == [f"PD-{n}" for n in range(1, 24)]
    later = {"PD-9", "PD-15", "PD-19", "PD-20", "PD-21", "PD-22", "PD-23"}
    for rule_id, meta in table.items():
        assert meta.rule_id == rule_id
        if rule_id in later:
            assert meta.built_in in ("12d", "12e")
        else:
            assert meta.built_in == "12b"
    assert table["PD-5"].function == "ChainWriter.append"
    assert table["PD-8"].function == "pd08_rate"


def test_pd01_identity() -> None:
    assert pd.pd01_identity(intent(), RUNS, MANIFESTS) is None
    assert _reason(pd.pd01_identity(intent(caller="eval"), RUNS, MANIFESTS)) == (
        DecisionReason.CALLER_UNKNOWN
    )
    assert _reason(pd.pd01_identity(intent(run_id="RUN-X"), RUNS, MANIFESTS)) == (
        DecisionReason.NO_CALL_CONTEXT
    )
    assert _reason(pd.pd01_identity(intent(project_id="P2"), RUNS, MANIFESTS)) == (
        DecisionReason.PROJECT_MISMATCH
    )
    assert _reason(pd.pd01_identity(intent(run_id="RUN-OFF"), RUNS, MANIFESTS)) == (
        DecisionReason.NO_CALL_CONTEXT
    )


def test_pd02_manifest_allowlist() -> None:
    prof = profile("hybrid")
    local = local_services(prof)
    priv = profile("private")
    priv_local = local_services(priv)

    def run(
        i: CallIntent, p: LoadedProfile = prof, loc: LocalServices = local
    ) -> pd.RuleHit | pd.Resolution:
        return pd.pd02_manifest_allowlist(i, p, MANIFESTS, local=loc, now=NOW)

    ok = run(intent(), priv, priv_local)
    assert isinstance(ok, pd.Resolution)
    assert (ok.destination_class, ok.local_service, ok.allow_entry) == ("local", "llm", None)
    assert ok.match.entry.destination_ref == "local:llm"

    ext = run(external())
    assert isinstance(ext, pd.Resolution)
    assert ext.allow_entry is not None
    assert ext.allow_entry.entry_id == "byok-primary"

    registry = run(
        fetch(call_kind="registry", destination="reg.syn.test:443", purpose="registry.live_lookup")
    )
    assert isinstance(registry, pd.Resolution)  # registry_api serves CallKind registry

    assert _reason(run(external(destination="evil.syn.test:443"))) == (
        DecisionReason.NOT_ON_ALLOWLIST
    )
    assert _reason(run(external(path="/v2/chat"))) == DecisionReason.NOT_ON_ALLOWLIST
    assert _reason(run(external(call_kind="fetch"))) == DecisionReason.NOT_ON_ALLOWLIST
    assert _reason(run(fetch(destination="old.syn.test:443", purpose="fetch.old"))) == (
        DecisionReason.ENTRY_EXPIRED
    )
    later = pd.pd02_manifest_allowlist(
        fetch(destination="soon.syn.test:443"),
        prof,
        MANIFESTS,
        local=local,
        now=NOW.replace(minute=5),
    )
    assert _reason(later) == DecisionReason.ENTRY_EXPIRED
    assert _reason(run(external(purpose="llm.vision"))) == DecisionReason.NOT_IN_MANIFEST
    assert _reason(run(external(field_paths=["secret.notes"]))) == (DecisionReason.NOT_IN_MANIFEST)
    assert _reason(run(intent(purpose="llm.vision"), priv, priv_local)) == (
        DecisionReason.NOT_IN_MANIFEST
    )


def test_pd03_class_ceiling() -> None:
    entry = profile("hybrid").effective_allowlist[0]  # byok-primary, max internal
    assert pd.pd03_class_ceiling(classification(["item.note"]), entry) is None
    assert _reason(pd.pd03_class_ceiling(classification(["bid.vendor"]), entry)) == (
        DecisionReason.CLASS_EXCEEDS_ENTRY
    )
    unclassified = classification(["nowhere.field"])
    assert _reason(pd.pd03_class_ceiling(unclassified, entry)) == (
        DecisionReason.CLASS_EXCEEDS_ENTRY
    )
    confidential = MANIFESTS.manifests["bid_leveling"].entries[0]  # local:llm, confidential
    assert pd.pd03_class_ceiling(unclassified, confidential) is None


def test_pd04_unclassified() -> None:
    assert pd.pd04_unclassified(classification(["item.qty"])) is None
    assert _reason(pd.pd04_unclassified(classification(["nowhere.field"]))) == (
        DecisionReason.UNCLASSIFIED_FIELD
    )
    assert _reason(pd.pd04_unclassified(classification([]))) == (DecisionReason.UNCLASSIFIED_FIELD)


def test_pd06_new_entity() -> None:
    local = local_services(profile("private"))
    assert pd.pd06_new_entity(intent(), local) is None
    assert pd.pd06_new_entity(intent(destination="local:parser"), local) is None
    assert pd.pd06_new_entity(external(), local) is None
    assert _reason(pd.pd06_new_entity(intent(destination="local:vectordb"), local)) == (
        DecisionReason.NEW_ENDPOINT
    )
    assert _reason(pd.pd06_new_entity(intent(destination="llm:9999"), local)) == (
        DecisionReason.NEW_ENDPOINT
    )


def test_pd08_restricted() -> None:
    assert pd.pd08_restricted(intent(), frozenset()) is None
    assert _reason(pd.pd08_restricted(intent(), frozenset({"bid_leveling"}))) == (
        DecisionReason.CALLER_RESTRICTED
    )


def test_pd08_rate_calls_per_minute_with_injected_clock() -> None:
    clock = FakeClock()
    window = pd.RateWindow(calls_per_min=2, blocked_per_run=5, clock=clock)
    assert pd.pd08_rate(intent(), window) is None
    clock.advance(30)
    assert pd.pd08_rate(intent(), window) is None
    assert _reason(pd.pd08_rate(intent(), window)) == DecisionReason.CALLER_RESTRICTED
    assert pd.pd08_rate(intent(caller="coordinator"), window) is None  # per caller
    clock.advance(61)
    assert pd.pd08_rate(intent(), window) is None  # window slid past the earlier calls


def test_pd08_rate_blocked_per_run() -> None:
    window = pd.RateWindow(calls_per_min=100, blocked_per_run=2, clock=FakeClock())
    for _ in range(2):
        window.note_block("RUN-1")
    assert pd.pd08_rate(intent(), window) is None  # 2 blocks: not above the limit
    window.note_block("RUN-1")
    assert window.blocked("RUN-1") == 3
    assert _reason(pd.pd08_rate(intent(), window)) == DecisionReason.CALLER_RESTRICTED
    assert pd.pd08_rate(intent(run_id="RUN-2"), window) is None


def test_pd10_model_swap() -> None:
    prof = profile("private")
    assert pd.pd10_model_swap(intent(), prof) is None
    assert _reason(pd.pd10_model_swap(intent(model_id="other-model"), prof)) == (
        DecisionReason.MODEL_NOT_REGISTERED
    )
    assert _reason(pd.pd10_model_swap(intent(role_alias="vlm"), prof)) == (
        DecisionReason.MODEL_NOT_REGISTERED
    )
    assert _reason(pd.pd10_model_swap(intent(role_alias=None), prof)) == (
        DecisionReason.MODEL_NOT_REGISTERED
    )
    assert pd.pd10_model_swap(fetch(), prof) is None


def test_pd13_health() -> None:
    assert pd.pd13_health(intent(), FakeHealth()) is None
    assert _reason(pd.pd13_health(intent(), FakeHealth("llm"))) == DecisionReason.MODEL_UNHEALTHY
    assert _reason(pd.pd13_health(intent(destination="local:llm"), FakeHealth("llm"))) == (
        DecisionReason.MODEL_UNHEALTHY
    )


def test_pd14_weights() -> None:
    local_entry = profile("private").file.model_registry[0]
    cloud_entry = profile("hybrid").file.model_registry[0]
    assert pd.pd14_weights(local_entry, True) is None
    assert _reason(pd.pd14_weights(local_entry, False)) == DecisionReason.WEIGHTS_HASH_MISMATCH
    assert pd.pd14_weights(cloud_entry, False) is None


def test_pd16_schema_repair_budget() -> None:
    assert pd.pd16_schema_repair_budget(rulepack()) == 1


def test_pd17_context_boundary() -> None:
    entry = profile("private").file.model_registry[0]  # ctx 16384
    fits = 16384 - 512
    assert pd.pd17_context(intent(prompt_tokens_est=fits - 100), entry, reserve_tokens=512) is None
    over = intent(prompt_tokens_est=fits - 99)
    assert _reason(pd.pd17_context(over, entry, reserve_tokens=512)) == (
        DecisionReason.CONTEXT_LIMIT
    )


def test_pd_scanner_posture() -> None:
    closed = ScannerPosture(secrets_placeholder=True, canaries_placeholder=False)
    assert pd.pd_scanner_posture(closed, "local") is None
    hit = pd.pd_scanner_posture(closed, "external")
    assert hit is not None
    assert hit.rule_id == "PD-7"
    assert hit.reason_code == DecisionReason.SECRET_IN_PAYLOAD
    canaries_only = pd.pd_scanner_posture(ScannerPosture(False, True), "external")
    assert canaries_only is not None
    assert canaries_only.rule_id == "PD-11"
    assert pd.pd_scanner_posture(ScannerPosture(False, False), "external") is None


def test_scanner_posture_from_sets() -> None:
    assert not scanner_posture(PATTERNS, CANARIES).fail_closed
    empty = SecretPatternSet(version="v", basis="synthetic", patterns=[])
    assert scanner_posture(empty, CANARIES).secrets_placeholder
    unsigned = CanarySet.model_validate(
        {**CANARIES.model_dump(), "basis": "no_public_default: pending"}
    )
    posture = scanner_posture(PATTERNS, unsigned)
    assert posture.canaries_placeholder
    assert posture.fail_closed


def test_local_services_from_registry_plus_parser() -> None:
    local = local_services(profile("private"))
    assert local.names == frozenset({"llm", "checker", "parser"})
    assert local.endpoints["llm:8080"] == "llm"
    assert local.endpoints["checker:8081"] == "checker"
    assert local.endpoints["local:parser"] == "parser"
    assert local_services(profile("hybrid")).names == frozenset({"parser"})
