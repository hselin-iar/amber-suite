"""HTTP contract test against the OpenAPI snapshot, SSE over HTTP, auth (DOC3-overall §3.10).

The snapshot `fixtures/servers/openapi.json` is the demo app's schema (toy chain registered, so
the generated per-tool routes are covered). Re-record deliberately, after a reviewed change:

    uv run python -m tests.integration.servers.test_http_app
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from amber.core.contract.envelope import Envelope
from amber.servers.auth import ApiKeys, Principal
from amber.servers.http_app import create_app
from tests.integration.coordinator.demo import DEMO_KEY, DEMO_PRINCIPAL, build
from tests.integration.coordinator.harness import ChainToy, request

SNAPSHOT = Path(__file__).resolve().parents[3] / "fixtures" / "servers" / "openapi.json"
VIEWER_KEY = "viewer-key"
KEYS = {
    DEMO_KEY: DEMO_PRINCIPAL,
    VIEWER_KEY: Principal(caller="console", roles=("viewer",)),
}


def client(heartbeat_s: float = 15.0) -> TestClient:
    coord, _ = build()
    return TestClient(create_app(coord, ApiKeys.from_plain(KEYS), heartbeat_s=heartbeat_s))


def auth(key: str = DEMO_KEY) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def body(**kw: Any) -> dict[str, Any]:
    return request(**kw).model_dump(mode="json", exclude={"access"})


def openapi() -> dict[str, Any]:
    coord, _ = build()
    return create_app(coord, ApiKeys.from_plain(KEYS)).openapi()


def test_openapi_matches_the_snapshot() -> None:
    assert json.loads(SNAPSHOT.read_text()) == json.loads(json.dumps(openapi())), (
        "OpenAPI drifted from fixtures/servers/openapi.json; review, then re-record with "
        "`uv run python -m tests.integration.servers.test_http_app`"
    )


def test_routes_are_generated_from_the_registry() -> None:
    paths = set(openapi()["paths"])
    assert {
        "/v1/bid_leveling/level_bids",
        "/v1/lead_time_prediction/read_value",
        "/v1/schedule_delivery_risk/read_value",
        "/v1/suite/assess_package",
        "/v1/results/{result_id}",
        "/v1/runs/{run_id}/events",
        "/v1/runs/{run_id}/state",
        "/v1/controls",
        "/v1/profile",
        "/v1/health",
    } == paths
    # the tool route's body carries the tool's own task model
    schemas = openapi()["components"]["schemas"]
    assert "ToyTask" in json.dumps(schemas["BidLevelingLevelBidsRequest"])


def test_every_snapshot_route_answers() -> None:
    c = client()
    health = c.get("/v1/health").json()
    assert health["status"] == "ok"
    assert health["active_runs"] == 0
    assert c.get("/v1/profile", headers=auth()).json()["id"] == "cloud"
    r = c.post("/v1/bid_leveling/level_bids", json=body(), headers=auth())
    assert r.status_code == 200, r.text
    env = Envelope.model_validate(r.json())
    assert env.status == "complete"
    assert c.get(f"/v1/results/{env.result_id}", headers=auth()).json() == r.json()
    state = c.get(f"/v1/runs/{env.run.run_id}/state", headers=auth()).json()
    assert state["status"] == "complete"
    early = c.get(f"/v1/runs/{env.run.run_id}/state?at_seq=2", headers=auth()).json()
    assert early["last_seq"] == 2
    pkg = c.post("/v1/suite/assess_package", json=body(request_id="REQ-PKG"), headers=auth())
    assert pkg.status_code == 200
    # Large: the chain's handoffs wait for the operator
    assert Envelope.model_validate(pkg.json()).status == "needs_human"
    ctl = c.post(
        "/v1/controls",
        json={"command_id": "S-1", "command": "switch_profile", "args": {"profile_id": "cloud"}},
        headers=auth(),
    )
    assert ctl.json()["state"] == "applied"


def test_the_caller_cannot_set_access() -> None:
    coord, _ = build()
    c = TestClient(create_app(coord, ApiKeys.from_plain(KEYS)))
    sent = body() | {"access": {"roles": ["admin"], "price_view": True}}
    r = c.post("/v1/bid_leveling/level_bids", json=sent, headers=auth())
    assert r.status_code == 200
    bl = coord.registry["bid_leveling"]
    assert issubclass(bl, ChainToy)
    ctx = bl.contexts[-1]
    assert ctx.access.price_view is False
    assert ctx.access.roles == list(DEMO_PRINCIPAL.roles)


def test_the_caller_is_the_authenticated_principal() -> None:
    coord, _ = build()
    c = TestClient(create_app(coord, ApiKeys.from_plain(KEYS)))
    r = c.post(
        "/v1/bid_leveling/level_bids", json=body() | {"caller": "someone-else"}, headers=auth()
    )
    assert r.status_code == 200
    bl = coord.registry["bid_leveling"]
    assert issubclass(bl, ChainToy)
    assert bl.contexts[-1].request.caller == DEMO_PRINCIPAL.caller


@pytest.mark.parametrize(
    ("method", "path", "key", "status"),
    [
        ("post", "/v1/bid_leveling/level_bids", None, 401),
        ("post", "/v1/bid_leveling/level_bids", "nope", 401),
        ("post", "/v1/bid_leveling/level_bids", VIEWER_KEY, 403),
        ("get", "/v1/results/R-NONE", DEMO_KEY, 404),
        ("get", "/v1/runs/RUN-NONE/state", DEMO_KEY, 404),
        ("post", "/v1/nobody/read_value", DEMO_KEY, 404),
    ],
)
def test_errors_use_the_error_body(method: str, path: str, key: str | None, status: int) -> None:
    c = client()
    headers = auth(key) if key else {}
    r = (
        getattr(c, method)(path, json=body(), headers=headers)
        if method == "post"
        else c.get(path, headers=headers)
    )
    assert r.status_code == status
    if status != 404 or path.startswith("/v1/r"):
        assert set(r.json()) == {"code", "message", "field", "retryable"}


def test_schema_invalid_task_is_400() -> None:
    r = client().post("/v1/bid_leveling/level_bids", json=body(task={"nope": 1}), headers=auth())
    assert r.status_code == 400
    err = r.json()
    assert err["code"] == "SCHEMA_INVALID"
    assert err["field"].startswith("/task")


def test_controls_need_the_operator_role() -> None:
    r = client().post(
        "/v1/controls",
        json={"command_id": "S-9", "command": "switch_profile", "args": {"profile_id": "cloud"}},
        headers=auth(VIEWER_KEY),
    )
    assert r.json()["state"] == "rejected"


def test_chat_handoff_continuation_checks_release_and_caller() -> None:
    coord, _ = build()
    foreign = Principal(caller="another", roles=DEMO_PRINCIPAL.roles)
    keys = ApiKeys.from_plain({**KEYS, "other-key": foreign})
    with TestClient(create_app(coord, keys)) as c:
        start = c.post("/v1/bid_leveling/level_bids", json=body(size_hint="large"), headers=auth())
        assert start.status_code == 200
        first = Envelope.model_validate(start.json())
        item = next(item for item in first.open_items if "lead_time_prediction" in item.question)
        gate = item.needed.rsplit(" ", 1)[-1]
        path = f"/v1/chat/handoffs/{gate}/continue"
        assert c.post(path, headers=auth(VIEWER_KEY)).status_code == 403
        assert c.post(path, headers=auth()).status_code == 409
        released = c.post(
            "/v1/controls",
            json={
                "command_id": "RELEASE-LT",
                "command": "approve_handoff",
                "args": {"handoff_id": gate},
            },
            headers=auth(),
        )
        assert released.json()["state"] == "applied"
        assert c.post(path, headers=auth("other-key")).status_code == 403
        continued = c.post(path, headers=auth())
        assert continued.status_code == 200
        second = Envelope.model_validate(continued.json())
        assert second.request_id == first.request_id
        assert second.run.run_id != first.run.run_id


def test_sse_stream_over_http_resumes_with_last_event_id() -> None:
    c = client()
    env = Envelope.model_validate(
        c.post("/v1/bid_leveling/level_bids", json=body(), headers=auth()).json()
    )
    url = f"/v1/runs/{env.run.run_id}/events"
    with c.stream("GET", url, headers=auth()) as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        text = "".join(r.iter_text())
    ids = [int(line[4:]) for line in text.splitlines() if line.startswith("id: ")]
    assert ids == list(range(1, len(ids) + 1))
    assert "event: run.finished" in text
    with c.stream("GET", url, headers=auth() | {"Last-Event-ID": str(ids[-3])}) as r:
        again = "".join(r.iter_text())
    assert [int(line[4:]) for line in again.splitlines() if line.startswith("id: ")] == ids[-2:]
    with c.stream("GET", url + "?after_seq=1", headers=auth()) as r:
        first = next(
            line for line in "".join(r.iter_text()).splitlines() if line.startswith("id: ")
        )
    assert first == "id: 2"


if __name__ == "__main__":
    SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
    SNAPSHOT.write_text(json.dumps(openapi(), indent=1, sort_keys=True) + "\n")
    print(SNAPSHOT)
