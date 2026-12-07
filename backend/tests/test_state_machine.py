import pytest

from app.domain.config import JunctionConfig
from app.domain.errors import InvalidConfig, SafetyViolation
from app.domain.invariants import build_signals, signal_violations
from app.domain.transitions import assert_transition_allowed
from app.domain.types import Direction, Mode, Signal, Stage, VehicleType

from .harness import Harness

N, S, E, W = Direction.NORTH, Direction.SOUTH, Direction.EAST, Direction.WEST


def test_initialises_to_confirmed_all_red_and_rests_without_demand():
    h = Harness()
    assert h.s.stage == Stage.ALL_RED
    assert all(v == Signal.RED for v in h.s.actual.values())
    h.advance(30)
    assert h.s.stage == Stage.ALL_RED  # no demand -> rest in ALL_RED
    assert h.s.mode == Mode.AUTOMATIC


def test_arrival_releases_phase_after_all_red_clearance():
    h = Harness()
    h.arrive("f1", VehicleType.FORKLIFT, N)
    # ALL_RED was confirmed at t0; 2s have not yet passed
    assert h.greens() == set()
    h.advance(2)
    assert h.greens() == {N, S}


def test_full_cycle_timings_green_yellow_all_red_green():
    h = Harness()
    h.arrive("f1", VehicleType.FORKLIFT, N)
    h.advance(2)
    assert h.greens() == {N, S}
    h.arrive("t1", VehicleType.TRUCK, E)
    h.clear("f1")  # NS has no demand -> gap out after min green
    h.advance(10)  # min green
    assert h.s.actual[N] == Signal.YELLOW
    h.advance(4.75)
    assert h.s.actual[N] == Signal.YELLOW  # still yellow before 5s
    h.advance(0.25)
    assert all(v == Signal.RED for v in h.s.actual.values())
    h.advance(1.75)
    assert h.greens() == set()  # still all red before 2s
    h.advance(0.25)
    assert h.greens() == {E, W}
    h.assert_clearance_respected()


def test_no_transition_runs_without_controller_ack():
    h = Harness(auto_ack=False)
    # initial ALL_RED command is pending; nothing progresses without ACK
    h.arrive("f1", VehicleType.FORKLIFT, N)
    h.advance(2.5)
    assert h.greens() == set()
    assert h.s.mode == Mode.AUTOMATIC
    h.advance(0.5)
    assert h.s.mode == Mode.DEGRADED  # ack timeout (3s) -> degraded
    assert h.greens() == set()


def test_guard_forbids_green_to_green_and_forced_green():
    h = Harness()
    h.arrive("f1", VehicleType.FORKLIFT, N)
    h.advance(2)
    assert h.s.stage == Stage.GREEN
    with pytest.raises(SafetyViolation):
        assert_transition_allowed(h.config, h.s, Stage.GREEN, "EW", h.now)
    with pytest.raises(SafetyViolation):
        assert_transition_allowed(h.config, h.s, Stage.GREEN, "EW", h.now, forced=True)
    with pytest.raises(SafetyViolation):
        assert_transition_allowed(h.config, h.s, Stage.ALL_RED, None, h.now)  # skipping yellow


def test_invariant_checker_detects_conflicting_greens():
    cfg = JunctionConfig("A", "A")
    bad = {N: Signal.GREEN, S: Signal.RED, E: Signal.GREEN, W: Signal.RED}
    assert signal_violations(bad, cfg)
    assert not signal_violations(build_signals(cfg, Stage.GREEN, "NS"), cfg)


def test_config_rejects_phase_mixing_axes_and_short_clearance():
    with pytest.raises(InvalidConfig):
        JunctionConfig("B", "B", phases=(("X", (N, E)),)).validate()
    from app.domain.config import TimingConfig

    with pytest.raises(InvalidConfig):
        JunctionConfig("B", "B", timing=TimingConfig(yellow_s=3)).validate()


def test_single_direction_corridor_layout_supported():
    cfg = JunctionConfig("C", "Corridor C", phases=(("N", (N,)), ("S", (S,)), ("E", (E,)), ("W", (W,))))
    cfg.validate()
    h = Harness(cfg)
    h.arrive("a", VehicleType.FORKLIFT, S)
    h.advance(2)
    assert h.greens() == {S}
