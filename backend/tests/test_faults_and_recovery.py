from app.domain.junction import Junction
from app.domain.state import JunctionState
from app.domain.types import ControllerStatus, Direction, FeedbackResult, Mode, Signal, Stage, VehicleType

from .harness import Harness

N, S, E, W = Direction.NORTH, Direction.SOUTH, Direction.EAST, Direction.WEST


def _green_ns(h: Harness):
    h.arrive("f1", VehicleType.FORKLIFT, N)
    h.advance(2)
    assert h.greens() == {N, S}


def test_nack_enters_degraded_and_clears_via_yellow():
    h = Harness()
    _green_ns(h)
    h.auto_ack = False
    h.arrive("t", VehicleType.TRUCK, E)
    h.clear("f1")
    h.advance(10)  # min green -> YELLOW command sent, waiting for ack
    assert h.s.pending is not None and h.s.stage == Stage.YELLOW
    h.feedback(FeedbackResult.NACK)
    assert h.s.mode == Mode.DEGRADED
    # junction re-commands YELLOW for the still-green phase (forced, towards safety)
    assert h.s.pending.stage == Stage.YELLOW and h.s.pending.forced
    h.auto_ack = True
    h.feedback(FeedbackResult.ACK)
    h.advance(10)
    assert all(v == Signal.RED for v in h.s.actual.values())
    assert h.s.mode == Mode.DEGRADED  # holds ALL_RED until operator reset
    h.advance(60)
    assert h.greens() == set()
    h.auto()  # operator reset
    h.advance(3)
    assert h.s.mode == Mode.AUTOMATIC
    assert h.greens() == {E, W}


def test_ack_timeout_degrades_and_marks_actual_unknown():
    h = Harness()
    _green_ns(h)
    h.auto_ack = False
    h.manual("EW")
    h.advance(3)
    assert h.s.mode == Mode.DEGRADED
    assert h.s.controller_status in (ControllerStatus.TIMEOUT, ControllerStatus.AWAITING_ACK)
    assert h.s.manual is not None  # suspended by fault, not silently cancelled
    assert h.events("CONTROLLER_TIMEOUT")


def test_second_failure_escalates_to_fail_safe():
    h = Harness()
    _green_ns(h)
    h.auto_ack = False
    h.manual("EW")
    h.advance(3)  # timeout #1 -> DEGRADED, forced yellow sent
    h.advance(3)  # timeout #2 -> FAIL_SAFE
    assert h.s.mode == Mode.FAIL_SAFE
    assert h.s.desired == {d: Signal.RED for d in h.config.approaches}


def test_offline_goes_fail_safe_and_late_ack_is_stale():
    h = Harness()
    _green_ns(h)
    h.auto_ack = False
    h.manual("EW")
    cmd = h.s.pending.command_id
    h.feedback(FeedbackResult.OFFLINE)
    assert h.s.mode == Mode.FAIL_SAFE
    assert all(v == Signal.UNKNOWN for v in h.s.actual.values())
    out = h.feedback(FeedbackResult.ACK, command_id=cmd)
    assert not out.applied


def test_reported_mismatch_enters_degraded():
    h = Harness()
    _green_ns(h)
    h.auto_ack = False
    h.manual("EW")  # YELLOW NS pending
    h.feedback(FeedbackResult.ACK, reported={N: Signal.GREEN, S: Signal.YELLOW})
    assert h.s.mode == Mode.DEGRADED
    assert h.events("STATE_MISMATCH")


def test_reported_conflicting_greens_goes_fail_safe():
    h = Harness()
    _green_ns(h)
    h.auto_ack = False
    h.manual("EW")
    # controller claims E is green while N is green: physical conflict
    h.j.controller_feedback(
        __import__("app.domain.messages", fromlist=["ControllerFeedback"]).ControllerFeedback(
            FeedbackResult.ACK, None, {N: Signal.GREEN, E: Signal.GREEN}
        ),
        h.now,
    )
    h.j.drain()
    assert h.s.mode == Mode.FAIL_SAFE


def test_crash_recovery_mid_green_clears_via_yellow():
    h = Harness()
    _green_ns(h)
    persisted = h.s.to_dict()
    # "restart": rebuild from persisted JSON
    j = Junction(h.config, JunctionState.from_dict(persisted))
    j.recover(h.now)
    cmds, audit = j.drain()
    assert cmds[0].stage == Stage.YELLOW and cmds[0].phase == "NS"
    assert any(a.event_type == "RECOVERY_STARTED" for a in audit)


def test_crash_recovery_with_in_flight_green_command():
    h = Harness()
    h.auto_ack = False
    h.feedback(FeedbackResult.ACK)  # nothing pending: stale, fine
    h.arrive("f1", VehicleType.FORKLIFT, N)
    h.advance(2)
    assert h.s.pending is not None and h.s.pending.stage == Stage.GREEN
    j = Junction(h.config, JunctionState.from_dict(h.s.to_dict()))
    j.recover(h.now)
    cmds, _ = j.drain()
    # GREEN may or may not have executed -> clear through YELLOW for that phase
    assert cmds[0].stage == Stage.YELLOW and cmds[0].phase == "NS"
    assert all(v == Signal.UNKNOWN for v in j.state.actual.values())
