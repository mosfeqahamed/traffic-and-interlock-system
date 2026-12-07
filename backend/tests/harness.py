"""Deterministic test harness for the pure domain engine (no HTTP, no DB, fake clock)."""

from __future__ import annotations

import itertools

from app.domain.config import JunctionConfig
from app.domain.invariants import signal_violations
from app.domain.junction import Junction
from app.domain.messages import ControllerFeedback, OperatorCommand, TelemetryEvent
from app.domain.types import (
    CommandType,
    Direction,
    FeedbackResult,
    Signal,
    TelemetryType,
    VehicleType,
)

_ids = itertools.count(1)


class Harness:
    def __init__(self, config: JunctionConfig | None = None, auto_ack: bool = True, start: float = 1_000.0):
        self.now = start
        self.config = config or JunctionConfig("A", "Junction A")
        self.auto_ack = auto_ack
        self.audit: list = []
        self.sent: list = []
        # (time, picture) every time the *actual* signal picture changes
        self.actual_history: list[tuple[float, dict]] = []
        self.j = Junction.create(self.config, self.now)
        self.flush()

    # ---- plumbing -------------------------------------------------------
    @property
    def s(self):
        return self.j.state

    def flush(self) -> None:
        while True:
            cmds, audit = self.j.drain()
            self.audit += audit
            self._check()
            if not cmds:
                return
            self.sent += cmds
            if not self.auto_ack:
                return
            for c in cmds:
                self.j.controller_feedback(ControllerFeedback(FeedbackResult.ACK, c.command_id), self.now)

    def _check(self) -> None:
        assert not signal_violations(self.s.desired, self.config), self.s.desired
        assert not signal_violations(self.s.actual, self.config), self.s.actual
        pic = dict(self.s.actual)
        if not self.actual_history or self.actual_history[-1][1] != pic:
            self.actual_history.append((self.now, pic))

    def advance(self, seconds: float, step: float = 0.25) -> None:
        end = self.now + seconds
        while self.now < end - 1e-9:
            self.now = min(self.now + step, end)
            self.j.tick(self.now)
            self.flush()

    # ---- inputs ---------------------------------------------------------
    def arrive(self, vid: str, vtype: VehicleType, direction: Direction, seq: int = 1, event_id: str | None = None):
        r = self.j.ingest(
            TelemetryEvent(event_id or f"e{next(_ids)}", TelemetryType.VEHICLE_ARRIVED, self.config.junction_id, vid, vtype, seq, "t", direction),
            self.now,
        )
        self.flush()
        return r

    def clear(self, vid: str, seq: int = 2, vtype: VehicleType = VehicleType.FORKLIFT):
        r = self.j.ingest(
            TelemetryEvent(f"e{next(_ids)}", TelemetryType.VEHICLE_CLEARED, self.config.junction_id, vid, vtype, seq, "t", None),
            self.now,
        )
        self.flush()
        return r

    def manual(self, phase: str, operator: str = "op1", duration: float | None = None):
        r = self.j.command(OperatorCommand(CommandType.MANUAL_GREEN_REQUEST, operator, phase=phase, duration_s=duration), self.now)
        self.flush()
        return r

    def auto(self, operator: str = "op1"):
        r = self.j.command(OperatorCommand(CommandType.RETURN_TO_AUTOMATIC, operator), self.now)
        self.flush()
        return r

    def feedback(self, result: FeedbackResult, command_id: str | None = None, reported=None):
        r = self.j.controller_feedback(ControllerFeedback(result, command_id, reported), self.now)
        self.flush()
        return r

    # ---- assertions -----------------------------------------------------
    def greens(self) -> set[Direction]:
        return {d for d, v in self.s.actual.items() if v == Signal.GREEN}

    def events(self, event_type: str) -> list:
        return [a for a in self.audit if a.event_type == event_type]

    def assert_clearance_respected(self) -> None:
        """Every new GREEN in actual history was preceded by YELLOW>=5s then ALL_RED>=2s."""
        h = self.actual_history
        for i in range(1, len(h)):
            t, pic = h[i]
            if not any(v == Signal.GREEN for v in pic.values()):
                continue
            prev_t, prev = h[i - 1]
            if prev == pic:
                continue
            assert all(v == Signal.RED for v in prev.values()), f"GREEN not entered from ALL_RED: {prev} -> {pic}"
            assert t - prev_t >= self.config.timing.all_red_s - 1e-9, f"ALL_RED too short: {t - prev_t}"
            # find the YELLOW before that ALL_RED (if any green existed before)
            if i >= 2:
                yt, ypic = h[i - 2]
                if any(v == Signal.YELLOW for v in ypic.values()):
                    assert prev_t - yt >= self.config.timing.yellow_s - 1e-9, f"YELLOW too short: {prev_t - yt}"
