from app.domain.types import Direction, TelemetryOutcome, VehicleType

from .harness import Harness

N, E = Direction.NORTH, Direction.EAST


def test_clear_before_arrival_never_goes_negative_and_late_arrival_is_stale():
    h = Harness()
    r = h.clear("v1", seq=2)
    assert r.outcome == TelemetryOutcome.IGNORED
    assert h.s.queue_count(N) == 0
    r = h.arrive("v1", VehicleType.TRUCK, N, seq=1)
    assert r.outcome == TelemetryOutcome.STALE
    assert h.s.queue_count(N) == 0


def test_stale_sequence_numbers_are_ignored():
    h = Harness()
    h.arrive("v1", VehicleType.TRUCK, N, seq=5)
    assert h.s.queue_count(N) == 1
    assert h.clear("v1", seq=4).outcome == TelemetryOutcome.STALE
    assert h.s.queue_count(N) == 1
    assert h.clear("v1", seq=6).outcome == TelemetryOutcome.ACCEPTED
    assert h.s.queue_count(N) == 0
    assert h.clear("v1", seq=7).outcome == TelemetryOutcome.IGNORED
    assert h.s.queue_count(N) == 0


def test_repeat_arrival_does_not_double_count():
    h = Harness()
    h.arrive("v1", VehicleType.TRUCK, N, seq=1)
    assert h.arrive("v1", VehicleType.TRUCK, N, seq=2).outcome == TelemetryOutcome.IGNORED
    assert h.s.queue_count(N) == 1


def test_unknown_approach_rejected():
    import pytest

    from app.domain.config import JunctionConfig
    from app.domain.errors import InvalidRequest

    t_junction = JunctionConfig("T", "T", phases=(("NS", (Direction.NORTH, Direction.SOUTH)), ("E", (Direction.EAST,))))
    h = Harness(t_junction)
    with pytest.raises(InvalidRequest):
        h.arrive("v", VehicleType.TRUCK, Direction.WEST)
