"""`ApiKeys.from_env`: a key's `human` grants the `human` role only for a valid name."""

from __future__ import annotations

import hashlib
import json

import pytest

from amber.servers.auth import ROLE_HUMAN, ApiKeys

KEY = "syn-console-key"
DIGEST = hashlib.sha256(KEY.encode()).hexdigest()


def _load(human: object) -> ApiKeys:
    spec = {"caller": "console", "roles": ["caller", "viewer"], "human": human}
    return ApiKeys.from_env({"AMBER_API_KEYS": json.dumps({DIGEST: spec})})


@pytest.mark.parametrize("name", ["nilesh", "a.b-c_d@site", "N1"])
def test_a_valid_human_name_gets_the_human_role(name: str) -> None:
    principal = _load(name).authenticate(KEY)
    assert principal.human == name
    assert principal.actor == f"human:{name}"
    assert ROLE_HUMAN in principal.roles


@pytest.mark.parametrize(
    "bad",
    [True, 1, {}, {"name": "x"}, ["nilesh"], " ", "", "-lead", "has space", "x" * 65, "a/b"],
)
def test_an_invalid_human_value_fails_to_load(bad: object) -> None:
    with pytest.raises(ValueError, match="human"):
        _load(bad)


def test_no_human_key_means_no_human_role() -> None:
    spec = {"caller": "console", "roles": ["caller"]}
    keys = ApiKeys.from_env({"AMBER_API_KEYS": json.dumps({DIGEST: spec})})
    principal = keys.authenticate(KEY)
    assert principal.human is None
    assert ROLE_HUMAN not in principal.roles


def test_null_human_means_no_human_role() -> None:
    principal = _load(None).authenticate(KEY)
    assert principal.human is None
    assert ROLE_HUMAN not in principal.roles
