"""INV-1..INV-8 static checks over a `ProfileFile` (DOC3-private_deployment §P.3.1; DOC2 §S.4).

Each check returns a list of `InvariantViolation` (empty = holds). `ProfileFile` runs INV-1, INV-4
and INV-7 at load; `check_profile_file` runs every static check and the loader refuses a profile
with any violation. INV-2, INV-3 and INV-5 are enforced by mechanism (single client factory,
no retry on EGRESS_DENIED, log before act): INV-2 and INV-5 have a profile-level part checked
here; INV-3 has none (12b tests it on the guard). INV-8 is a runtime property: `inv_8` compares
the profile a run started with to the one it sees now.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from pydantic import BaseModel

from amber.deployment.models import InvariantViolation

if TYPE_CHECKING:
    from amber.deployment.config import DeploymentRulePack, ProfileFile

PRIVATE_REQUIRED_ALIASES: tuple[str, ...] = ("small", "mid", "strong", "reviewer", "checker")
"""INV-4: these resolve in `private`; `vlm` may be absent."""
LOCAL_MODEL_HOSTS = frozenset({"llm", "checker", "localhost", "127.0.0.1"})
LOG_POLICY_FIELDS = frozenset({"jsonl_path", "local_fsync_interval_ms", "external_fsync"})
"""INV-6: the enumerated, content-free LogPolicy fields."""
CTX_HEADROOM_TOKENS = 1024
"""§P.3.1 ModelEntry row: `ctx_tokens` >= the PD-17 reserve + 1024."""
SCANNER_TOKEN_LENGTH_KEY = "limits.scanner_token_length"
CTX_RESERVE_KEY = "limits.ctx_reserve_tokens"


def inv_1(profile: ProfileFile) -> list[InvariantViolation]:
    """`private` => the allowlist is empty."""
    if profile.kind == "private" and profile.allowlist:
        return [InvariantViolation("INV-1", "private_allowlist_not_empty", "/allowlist")]
    return []


def inv_2(profile: ProfileFile, *, ctx_reserve_tokens: int) -> list[InvariantViolation]:
    """Every model route is decidable by the gateway (DOC3's ModelEntry row, code `SCHEMA`):
    a LOCAL `base_url` host is a local service; a BYOK `base_url` host:port is an AllowEntry of
    kind `model`; `ctx_tokens` leaves the PD-17 reserve plus 1024 tokens."""
    allowed = {(e.host, e.port) for e in profile.allowlist if e.kind == "model"}
    out: list[InvariantViolation] = []
    for i, entry in enumerate(profile.model_registry):
        parts = urlsplit(entry.base_url)
        host = parts.hostname or ""
        if entry.location == "LOCAL":
            routed = host in LOCAL_MODEL_HOSTS
        else:
            port = parts.port or (443 if parts.scheme == "https" else 80)
            routed = (host, port) in allowed
        if not routed:
            out.append(
                InvariantViolation(
                    "SCHEMA", "model_base_url_not_allowlisted", f"/model_registry/{i}/base_url"
                )
            )
        if entry.ctx_tokens < ctx_reserve_tokens + CTX_HEADROOM_TOKENS:
            out.append(
                InvariantViolation(
                    "SCHEMA", "ctx_tokens_below_reserve", f"/model_registry/{i}/ctx_tokens"
                )
            )
    return out


def unique_aliases(profile: ProfileFile) -> list[InvariantViolation]:
    """One registry entry per alias (code `SCHEMA`), so PD-10 has a single model per alias.
    INV-3 ("a block is final") is a runtime property of the guard, tested in 12b
    (`test_no_retry_attached_to_block`)."""
    seen: set[str] = set()
    out: list[InvariantViolation] = []
    for i, entry in enumerate(profile.model_registry):
        if entry.alias in seen:
            out.append(
                InvariantViolation("SCHEMA", "alias_registered_twice", f"/model_registry/{i}/alias")
            )
        seen.add(entry.alias)
    return out


def inv_4(profile: ProfileFile) -> list[InvariantViolation]:
    """`private` => every model entry is LOCAL and every required alias resolves."""
    if profile.kind != "private":
        return []
    out = [
        InvariantViolation("INV-4", "private_cloud_model", f"/model_registry/{i}/location")
        for i, entry in enumerate(profile.model_registry)
        if entry.location != "LOCAL"
    ]
    aliases = {entry.alias for entry in profile.model_registry}
    out.extend(
        InvariantViolation("INV-4", "alias_unresolved", "/model_registry")
        for alias in PRIVATE_REQUIRED_ALIASES
        if alias not in aliases
    )
    return out


def inv_5(profile: ProfileFile) -> list[InvariantViolation]:
    """Log before act: external rows are fsynced one by one."""
    if profile.log.external_fsync != "every_row":
        return [InvariantViolation("INV-5", "external_fsync_not_every_row", "/log/external_fsync")]
    return []


def inv_6(
    rulepack: DeploymentRulePack, log_model: type[BaseModel] | None = None
) -> list[InvariantViolation]:
    """The log policy has no free-text field and the scanner token limit is configured."""
    if log_model is None:
        from amber.deployment.config import LogPolicy

        log_model = LogPolicy
    out: list[InvariantViolation] = []
    if set(log_model.model_fields) - LOG_POLICY_FIELDS:
        out.append(InvariantViolation("INV-6", "log_has_content_field", "/log"))
    token_length = rulepack.values.get(SCANNER_TOKEN_LENGTH_KEY)
    if not isinstance(token_length, int) or isinstance(token_length, bool) or token_length < 1:
        out.append(InvariantViolation("INV-6", "scanner_token_length_missing", None))
    return out


def inv_7(profile: ProfileFile) -> list[InvariantViolation]:
    """`private` => no telemetry exporter endpoint and no trace sink."""
    if profile.kind == "private" and (
        profile.telemetry.otel_endpoint is not None or profile.telemetry.sinks
    ):
        return [InvariantViolation("INV-7", "private_exporter_set", "/telemetry")]
    return []


def inv_8(
    run_profile: tuple[str, str], current_profile: tuple[str, str]
) -> list[InvariantViolation]:
    """An in-flight run keeps the profile it started with: `(profile_id, profile_hash)` at run
    start must equal what the run sees now (PD-22: a switch applies to new runs only)."""
    if run_profile != current_profile:
        return [InvariantViolation("INV-8", "profile_changed_in_flight", None)]
    return []


def private_web_mode(profile: ProfileFile) -> list[InvariantViolation]:
    """§P.3.1: `private` requires `OFFLINE_SNAPSHOT_ONLY`."""
    if profile.kind == "private" and profile.web_mode != "OFFLINE_SNAPSHOT_ONLY":
        return [InvariantViolation("SCHEMA", "private_web_mode_not_offline_only", "/web_mode")]
    return []


def check_profile_file(
    profile: ProfileFile, rulepack: DeploymentRulePack
) -> list[InvariantViolation]:
    """Every static check (INV-1, 2, 4-7, alias uniqueness, private web mode), in INV order."""
    reserve = rulepack.values.get(CTX_RESERVE_KEY)
    if not isinstance(reserve, int) or isinstance(reserve, bool):
        raise ValueError(f"rule pack: {CTX_RESERVE_KEY} must be an integer")
    return [
        *inv_1(profile),
        *inv_2(profile, ctx_reserve_tokens=reserve),
        *unique_aliases(profile),
        *inv_4(profile),
        *inv_5(profile),
        *inv_6(rulepack),
        *inv_7(profile),
        *private_web_mode(profile),
    ]
