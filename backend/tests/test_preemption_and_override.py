import pytest

from app.domain.errors import CommandRejected, InvalidRequest
from app.domain.types import Direction, Mode, Signal, Stage, VehicleType

from .harness import Harness

N, S, E, W = Direction.NORTH, Direction.SOUTH, Direction.EAST, Direction.WEST


def _green_ns(h: Harness):
    h.arrive("f1", VehicleType.FORKLIFT, N)
    h.advance(2)
    assert h.greens() == {N, S}


def test_emergency_preempts_immediately_but_keeps_clearance():
    h = Harness()
    _green_ns(h)
    h.advance(1)  # well inside min-green
    h.arrive("amb", VehicleType.EMERGENCY, E)
    assert h.s.mode == Mode.EMERGENCY
    assert h.s.actual[N] == Signal.YELLOW  # min-green skipped, yellow not
    h.advance(5)
    assert h.greens() == set()
    h.advance(2)
    assert h.greens() == {E, W}
    h.assert_clearance_respected()
    # holds green for the emergency vehicle until it clears
    h.advance(120)
    assert h.greens() == {E, W}
    h.clear("amb", vtype=VehicleType.EMERGENCY)
    assert h.s.mode == Mode.AUTOMATIC


def test_emergency_already_green_is_held():
    h = Harness()
    _green_ns(h)
    h.arrive("amb", VehicleType.EMERGENCY, S)
    assert h.greens() == {N, S}
    h.arrive("t", VehicleType.TRUCK, E)
    h.advance(100)
    assert h.greens() == {N, S}


def test_manual_green_then_return_to_automatic():
    h = Harness()
    _green_ns(h)
    r = h.manual("EW", duration=60)
    assert r.accepted and h.s.mode == Mode.MANUAL
    h.advance(7)
    assert h.greens() == {E, W}
    h.arrive("t", VehicleType.TRUCK, N)
    h.advance(30)
    assert h.greens() == {E, W}  # manual holds regardless of demand
    h.auto()
    assert h.s.mode == Mode.AUTOMATIC


def test_manual_override_expires():
    h = Harness()
    h.manual("EW", duration=10)
    h.advance(2)
    assert h.greens() == {E, W}
    h.advance(9)
    assert h.s.manual is None and h.s.mode == Mode.AUTOMATIC
    assert h.events("MANUAL_OVERRIDE_EXPIRED")


def test_conflicting_manual_rejected_during_transition_then_last_writer_wins():
    h = Harness()
    _green_ns(h)
    h.manual("EW", operator="alice")
    assert h.s.stage == Stage.YELLOW
    with pytest.raises(CommandRejected) as exc:
        h.j.command(
            __import__("app.domain.messages", fromlist=["OperatorCommand"]).OperatorCommand(
                __import__("app.domain.types", fromlist=["CommandType"]).CommandType.MANUAL_GREEN_REQUEST, "bob", phase="NS"
            ),
            h.now,
        )
    assert exc.value.code == "TRANSITION_IN_PROGRESS"
    h.advance(7)
    assert h.greens() == {E, W}
    r = h.manual("NS", operator="bob")  # settled -> accepted, supersedes alice
    assert r.accepted
    assert h.events("MANUAL_OVERRIDE_ACCEPTED")[-1].details["superseded"]["operator_id"] == "alice"


def test_emergency_during_manual_suspends_and_resumes_manual():
    h = Harness()
    h.manual("NS", duration=200)
    h.advance(2)
    assert h.greens() == {N, S}
    h.arrive("amb", VehicleType.EMERGENCY, W)
    assert h.s.mode == Mode.EMERGENCY
    with pytest.raises(CommandRejected):
        h.manual("NS")
    h.advance(7)
    assert h.greens() == {E, W}
    h.clear("amb", vtype=VehicleType.EMERGENCY)
    assert h.s.mode == Mode.MANUAL  # manual not expired -> resumes
    h.advance(7)
    assert h.greens() == {N, S}


def test_manual_rejects_unknown_phase_and_bad_duration():
    h = Harness()
    with pytest.raises(InvalidRequest):
        h.manual("XX")
    with pytest.raises(InvalidRequest):
        h.manual("NS", duration=10_000)
