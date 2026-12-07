"""End-to-end tests through HTTP, the actor, SQLite and the simulated controller."""

from __future__ import annotations

import os
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.adapters.repository import Repository
from app.main import create_app


def _wait(pred, timeout=5.0, step=0.05):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(step)
    return False


@pytest.fixture
def db_url(tmp_path):
    """SQLite by default. Set TEST_DATABASE_URL (a *disposable* Postgres) to run the
    same suite against Postgres; tables are dropped before every test. DATABASE_URL
    is deliberately never used here so tests cannot wipe a real database."""
    pg = os.getenv("TEST_DATABASE_URL")
    if pg:
        repo = Repository(pg)
        repo.drop_schema_for_tests()
        repo.dispose()
        return pg
    return f"sqlite:///{tmp_path / 'test.db'}"


@pytest.fixture
def client(db_url):
    app = create_app(database_url=db_url, tick_interval=0.05, sim_latency_ms=10)
    with TestClient(app) as c:
        yield c


def ev(vid, direction="NORTH", etype="VEHICLE_ARRIVED", vtype="FORKLIFT", seq=1, event_id=None, junction="A"):
    body = {
        "event_id": event_id or str(uuid.uuid4()),
        "event_type": etype,
        "junction_id": junction,
        "vehicle_id": vid,
        "vehicle_type": vtype,
        "sequence_no": seq,
        "timestamp": "2026-12-07T10:00:00Z",
    }
    if direction:
        body["direction"] = direction
    return body


def queue(client, d, junction="A"):
    return client.get(f"/api/junctions/{junction}").json()["queues"][d]["count"]


# ---- validation --------------------------------------------------------------
@pytest.mark.parametrize(
    "mutate",
    [
        lambda b: b.pop("event_id"),
        lambda b: b.update(vehicle_type="SPACESHIP"),
        lambda b: b.update(sequence_no="7"),
        lambda b: b.update(sequence_no=-1),
        lambda b: b.update(timestamp="yesterday"),
        lambda b: b.update(extra_field=1),
        lambda b: b.pop("direction"),  # ARRIVED needs a direction
        lambda b: b.update(junction_id="bad id!"),
    ],
)
def test_malformed_telemetry_rejected(client, mutate):
    body = ev("v1")
    mutate(body)
    r = client.post("/api/telemetry/events", json=body)
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"
    assert queue(client, "NORTH") == 0


def test_unknown_junction_404(client):
    r = client.post("/api/telemetry/events", json=ev("v1", junction="ZZ"))
    assert r.status_code == 404


# ---- idempotency / ordering ----------------------------------------------------
def test_duplicate_event_id_is_idempotent(client):
    body = ev("v1")
    assert client.post("/api/telemetry/events", json=body).json()["outcome"] == "ACCEPTED"
    assert client.post("/api/telemetry/events", json=body).json()["outcome"] == "DUPLICATE"
    assert queue(client, "NORTH") == 1


def test_out_of_order_clear_then_arrive(client):
    r1 = client.post("/api/telemetry/events", json=ev("v9", direction=None, etype="VEHICLE_CLEARED", seq=2))
    r2 = client.post("/api/telemetry/events", json=ev("v9", seq=1))
    assert (r1.json()["outcome"], r2.json()["outcome"]) == ("IGNORED", "STALE")
    assert queue(client, "NORTH") == 0


# ---- concurrency ---------------------------------------------------------------
def test_concurrent_burst_is_serialized(client):
    bodies = [ev(f"v{i}", direction=["NORTH", "SOUTH", "EAST", "WEST"][i % 4]) for i in range(40)]
    dup = ev("dup", direction="EAST")
    bodies += [dup] * 10  # same event_id fired 10x concurrently
    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(lambda b: client.post("/api/telemetry/events", json=b), bodies))
    assert all(r.status_code == 200 for r in results)
    outcomes = [r.json()["outcome"] for r in results[40:]]
    assert outcomes.count("ACCEPTED") == 1 and outcomes.count("DUPLICATE") == 9
    snap = client.get("/api/junctions/A").json()
    assert sum(q["count"] for q in snap["queues"].values()) == 41


def test_stress_mix_keeps_invariants(client):
    reqs = [
        ("POST", "/api/telemetry/events", ev("truck", direction="EAST", vtype="TRUCK")),
        ("POST", "/api/telemetry/events", ev("amb", direction="NORTH", vtype="EMERGENCY")),
        ("POST", "/api/junctions/A/commands", {"command_type": "MANUAL_GREEN_REQUEST", "phase": "EW", "operator_id": "op"}),
        ("POST", "/api/telemetry/events", ev("fork", direction="WEST")),
        ("POST", "/api/junctions/A/commands", {"command_type": "MANUAL_GREEN_REQUEST", "phase": "NS", "operator_id": "op2"}),
    ]
    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(lambda r: client.request(r[0], r[1], json=r[2]), reqs))
    assert all(r.status_code in (200, 409) for r in results), [r.text for r in results]
    assert _wait(lambda: client.get("/api/junctions/A").json()["mode"] == "EMERGENCY")
    snap = client.get("/api/junctions/A").json()
    greens = {d for d, s in snap["actual_signals"].items() if s == "GREEN"}
    assert not ({"NORTH", "SOUTH"} & greens and {"EAST", "WEST"} & greens)


# ---- commands --------------------------------------------------------------------
def test_manual_rejected_during_emergency_and_audited(client):
    client.post("/api/telemetry/events", json=ev("amb", vtype="EMERGENCY"))
    r = client.post("/api/junctions/A/commands", json={"command_type": "MANUAL_GREEN_REQUEST", "phase": "EW", "operator_id": "op"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "EMERGENCY_ACTIVE"
    h = client.get("/api/junctions/A/history", params={"event_type": "COMMAND_REJECTED"}).json()
    assert h["items"] and h["items"][0]["details"]["code"] == "EMERGENCY_ACTIVE"


def test_command_idempotency_key(client):
    body = {"command_type": "MANUAL_GREEN_REQUEST", "phase": "EW", "operator_id": "op", "command_id": "c-1"}
    assert client.post("/api/junctions/A/commands", json=body).status_code == 200
    r = client.post("/api/junctions/A/commands", json=body)
    assert "duplicate" in r.json()["message"]


def test_raw_signal_write_is_not_possible(client):
    r = client.post("/api/junctions/A/commands", json={"command_type": "SET_SIGNAL", "operator_id": "x", "signals": {"NORTH": "GREEN"}})
    assert r.status_code == 422


# ---- junction management -------------------------------------------------------
def test_create_junction_and_conflicts(client):
    body = {"junction_id": "B", "name": "Junction B", "phases": [{"name": "NS", "directions": ["NORTH", "SOUTH"]}, {"name": "E", "directions": ["EAST"]}]}
    r = client.post("/api/junctions", json=body)
    assert r.status_code == 201 and r.json()["approaches"] == ["NORTH", "SOUTH", "EAST"]
    assert client.post("/api/junctions", json=body).status_code == 409
    bad = {"junction_id": "C", "name": "C", "phases": [{"name": "X", "directions": ["NORTH", "EAST"]}]}
    assert client.post("/api/junctions", json=bad).status_code == 422
    assert client.post("/api/junctions", json={"junction_id": "D", "name": "D", "timing": {"yellow_s": 2}}).status_code == 422
    assert {j["junction_id"] for j in client.get("/api/junctions").json()} == {"A", "B"}


# ---- controller -------------------------------------------------------------------
def test_controller_nack_degrades_and_reset_recovers(client):
    assert _wait(lambda: client.get("/api/junctions/A").json()["controller"]["status"] == "ONLINE")
    client.put("/api/controller/A/behavior", json={"mode": "MANUAL_ACK"})
    client.post("/api/telemetry/events", json=ev("f1"))
    assert _wait(lambda: client.get("/api/junctions/A").json()["controller"]["pending_command"] is not None, timeout=4)
    r = client.post("/api/controller/ack", json={"junction_id": "A", "result": "NACK"})
    assert r.json()["applied"] is True
    assert client.get("/api/junctions/A").json()["mode"] == "DEGRADED"
    # manual-ack the clearance, then operator reset
    client.put("/api/controller/A/behavior", json={"mode": "AUTO_ACK", "latency_ms": 10})
    client.post("/api/controller/ack", json={"junction_id": "A", "result": "ACK"})
    client.post("/api/junctions/A/commands", json={"command_type": "RETURN_TO_AUTOMATIC", "operator_id": "op"})
    assert _wait(lambda: client.get("/api/junctions/A").json()["mode"] == "AUTOMATIC")


def test_delayed_ack_and_offline(client):
    client.put("/api/controller/A/behavior", json={"mode": "MANUAL_ACK"})
    client.post("/api/telemetry/events", json=ev("f1"))
    r = client.post("/api/controller/ack", json={"junction_id": "A", "result": "ACK", "delay_ms": 100})
    assert r.json()["scheduled"] is True
    r = client.post("/api/controller/ack", json={"junction_id": "A", "result": "OFFLINE"})
    assert client.get("/api/junctions/A").json()["mode"] == "FAIL_SAFE"


# ---- persistence & audit -------------------------------------------------------------
def test_state_and_audit_survive_restart(db_url):
    app1 = create_app(database_url=db_url, tick_interval=0.05, sim_latency_ms=10)
    with TestClient(app1) as c:
        c.post("/api/telemetry/events", json=ev("t1", direction="EAST", vtype="TRUCK"))
        c.post("/api/junctions/A/commands", json={"command_type": "MANUAL_GREEN_REQUEST", "phase": "EW", "operator_id": "op", "duration_s": 300})
        _wait(lambda: c.get("/api/junctions/A").json()["actual_signals"]["EAST"] == "GREEN")
    app2 = create_app(database_url=db_url, tick_interval=0.05, sim_latency_ms=10)
    with TestClient(app2) as c:
        snap = c.get("/api/junctions/A").json()
        assert snap["queues"]["EAST"]["count"] == 1
        assert snap["mode"] == "MANUAL"
        hist = c.get("/api/junctions/A/history", params={"event_type": "RECOVERY_STARTED"}).json()["items"]
        assert len(hist) == 1
        # recovery clears through YELLOW, then manual override puts EW back to GREEN
        assert _wait(lambda: c.get("/api/junctions/A").json()["actual_signals"]["EAST"] == "GREEN", timeout=10)


def test_history_filters_and_immutability(client):
    client.post("/api/telemetry/events", json=ev("w1", direction="WEST"))
    client.post("/api/telemetry/events", json=ev("n1", direction="NORTH"))
    west = client.get("/api/junctions/A/history", params={"direction": "WEST", "event_type": "VEHICLE_ARRIVED"}).json()["items"]
    assert [i["details"]["vehicle_id"] for i in west] == ["w1"]
    auto = client.get("/api/junctions/A/history", params={"mode": "AUTOMATIC"}).json()["items"]
    assert auto and all(i["mode"] == "AUTOMATIC" for i in auto)
    repo = client.app.state.service.repo
    with pytest.raises(Exception, match="append-only"):
        with repo.engine.begin() as conn:
            conn.execute(text("UPDATE audit_log SET event_type='X'"))
    with pytest.raises(Exception, match="append-only"):
        with repo.engine.begin() as conn:
            conn.execute(text("DELETE FROM audit_log"))
