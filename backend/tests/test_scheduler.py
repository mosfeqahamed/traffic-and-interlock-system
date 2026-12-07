from app.domain.config import JunctionConfig
from app.domain.scheduler import pick_next_phase, score_phases, should_switch
from app.domain.state import JunctionState, QueuedVehicle
from app.domain.types import Direction, Stage, VehicleType

N, S, E, W = Direction.NORTH, Direction.SOUTH, Direction.EAST, Direction.WEST
CFG = JunctionConfig("A", "A")


def _state(now=0.0):
    return JunctionState.initial(CFG, now)


def _q(st, vid, vtype, d, at):
    st.queues[d].append(QueuedVehicle(vid, vtype, d, at))


def test_score_formula():
    st = _state(0)
    _q(st, "t", VehicleType.TRUCK, N, at=0)
    _q(st, "f", VehicleType.FORKLIFT, S, at=10)
    sc = score_phases(CFG, st, now=20)["NS"]
    # queue 2*1.0 + priority (3+2)*2.0 + oldest wait 20*0.5 = 2 + 10 + 10
    assert sc.queue == 2 and sc.priority == 5 and sc.oldest_wait_s == 20
    assert sc.total == 22


def test_starvation_boost_applies_after_threshold():
    st = _state(0)
    _q(st, "e", VehicleType.EMPLOYEE_VEHICLE, E, at=0)
    st.stage, st.phase = Stage.GREEN, "NS"
    assert not score_phases(CFG, st, now=80)["EW"].starving
    assert score_phases(CFG, st, now=91)["EW"].starving


def test_tie_break_is_deterministic_by_phase_order():
    st = _state(0)
    _q(st, "a", VehicleType.FORKLIFT, N, at=0)
    _q(st, "b", VehicleType.FORKLIFT, E, at=0)
    scores = score_phases(CFG, st, now=5)
    assert pick_next_phase(CFG, scores, just_served=None) == "NS"


def test_should_switch_rules():
    st = _state(0)
    st.stage, st.phase = Stage.GREEN, "NS"
    _q(st, "a", VehicleType.EMPLOYEE_VEHICLE, N, at=0)
    _q(st, "b", VehicleType.TRUCK, E, at=0)
    _q(st, "c", VehicleType.TRUCK, W, at=0)
    scores = score_phases(CFG, st, now=5)
    assert should_switch(CFG, scores, "NS", 5) == (None, "MIN_GREEN")
    assert should_switch(CFG, scores, "NS", 12)[1] == "HIGHER_SCORE"
    assert should_switch(CFG, scores, "NS", 61)[0] == "EW"


def test_just_served_phase_excluded_when_others_wait():
    st = _state(0)
    for i in range(5):
        _q(st, f"n{i}", VehicleType.TRUCK, N, at=0)
    _q(st, "e", VehicleType.EMPLOYEE_VEHICLE, E, at=0)
    scores = score_phases(CFG, st, now=70)
    assert pick_next_phase(CFG, scores, just_served="NS") == "EW"
