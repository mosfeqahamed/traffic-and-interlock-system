"""Junction aggregate: the framework-agnostic interlock state machine.

Usage contract (enforced by the engine's per-junction actor):
  * exactly one caller at a time mutates a Junction;
  * every public method takes ``now`` explicitly (no hidden clock);
  * side effects are *returned* via ``drain()`` - controller commands to send
    and audit records to persist - never executed here.
"""

from __future__ import annotations

from .config import JunctionConfig
from .errors import CommandRejected, InvalidRequest
from .invariants import assert_signals_safe, build_signals, released_phase, signal_violations
from .messages import (
    AuditRecord,
    CommandResult,
    ControllerCommand,
    ControllerFeedback,
    FeedbackOutcome,
    OperatorCommand,
    TelemetryEvent,
    TelemetryResult,
)
from .scheduler import PhaseScore, pick_next_phase, score_phases, should_switch
from .state import EmergencyRequest, JunctionState, ManualOverride, PendingCommand, QueuedVehicle
from .transitions import assert_transition_allowed
from .types import (
    CommandType,
    ControllerStatus,
    Direction,
    FeedbackResult,
    Mode,
    Signal,
    Stage,
    TelemetryOutcome,
    TelemetryType,
    VehicleType,
)

MAX_TRACKED_VEHICLE_SEQUENCES = 5000


class Junction:
    def __init__(self, config: JunctionConfig, state: JunctionState):
        self.config = config
        self.state = state
        self._commands: list[ControllerCommand] = []
        self._audit: list[AuditRecord] = []

    # ======================================================================
    # Lifecycle
    # ======================================================================
    @classmethod
    def create(cls, config: JunctionConfig, now: float) -> "Junction":
        config.validate()
        j = cls(config, JunctionState.initial(config, now))
        j._log("JUNCTION_CREATED", now, details={"config": config.to_dict()})
        # We do not know what the physical controller shows: establish ALL_RED first.
        j._send(Stage.ALL_RED, None, now, reason="INITIALISE", forced=True)
        return j

    def recover(self, now: float) -> None:
        """Called once after a restart, before any other message.

        We cannot know whether a command that was in flight when the process
        died was executed, so the junction re-establishes a confirmed ALL_RED
        (via YELLOW if anything may be moving) before scheduling resumes.
        """
        s = self.state
        self._log(
            "RECOVERY_STARTED",
            now,
            details={
                "stage": s.stage.value,
                "phase": s.phase,
                "actual": {d.value: v.value for d, v in s.actual.items()},
                "pending_command": s.pending.command_id if s.pending else None,
                "fault": s.fault.value if s.fault else None,
            },
        )
        hint: str | None = None
        if s.pending is not None:
            hint = released_phase(s.pending.signals, self.config)
            self._log("RECOVERY_IN_FLIGHT_COMMAND_UNKNOWN", now, details={"command_id": s.pending.command_id})
            # Outcome unknown: do not trust the last confirmed picture any more.
            s.actual = {d: Signal.UNKNOWN for d in self.config.approaches}
        hint = released_phase(s.actual, self.config) or hint
        s.pending = None
        s.stage_confirmed_at = None
        if s.fault == Mode.FAIL_SAFE or s.controller_status == ControllerStatus.OFFLINE:
            self._hold_fail_safe(now, "recovered into FAIL_SAFE; operator reset required")
        else:
            s.controller_status = ControllerStatus.UNKNOWN
            self._clear_to_all_red(now, reason="CRASH_RECOVERY", hint_phase=hint)
        self._step(now)

    def mark_dispatched(self, command_id: str, at: float) -> None:
        """The command physically left for the controller at ``at``: the ACK
        timeout is measured from here (persisted with the next commit)."""
        p = self.state.pending
        if p is not None and p.command_id == command_id:
            p.sent_at = at
            p.deadline = at + self.config.timing.ack_timeout_s

    def drain(self) -> tuple[list[ControllerCommand], list[AuditRecord]]:
        cmds, audit = self._commands, self._audit
        self._commands, self._audit = [], []
        return cmds, audit

    # ======================================================================
    # Inputs
    # ======================================================================
    def tick(self, now: float) -> None:
        self._step(now)

    def ingest(self, ev: TelemetryEvent, now: float) -> TelemetryResult:
        if ev.junction_id != self.config.junction_id:
            raise InvalidRequest("event routed to the wrong junction")
        if ev.event_type == TelemetryType.VEHICLE_ARRIVED:
            if ev.direction is None:
                raise InvalidRequest("direction is required for VEHICLE_ARRIVED", code="DIRECTION_REQUIRED")
            if ev.direction not in self.config.approaches:
                raise InvalidRequest(
                    f"{ev.direction} is not an approach of junction {self.config.junction_id}",
                    code="UNKNOWN_APPROACH",
                )
        s = self.state
        last = s.vehicle_seq.get(ev.vehicle_id)
        if last is not None and ev.sequence_no <= last:
            self._log(
                "TELEMETRY_STALE",
                now,
                direction=ev.direction,
                details=self._ev_details(ev) | {"last_applied_sequence_no": last},
            )
            return TelemetryResult(TelemetryOutcome.STALE, f"sequence_no {ev.sequence_no} <= last applied {last}")
        self._remember_sequence(ev.vehicle_id, ev.sequence_no)
        if ev.event_type == TelemetryType.VEHICLE_ARRIVED:
            result = self._on_arrived(ev, now)
        else:
            result = self._on_cleared(ev, now)
        self._step(now)
        return result

    def command(self, cmd: OperatorCommand, now: float) -> CommandResult:
        self._expire_manual(now)
        if cmd.command_type == CommandType.MANUAL_GREEN_REQUEST:
            message = self._manual_green(cmd, now)
        elif cmd.command_type == CommandType.RETURN_TO_AUTOMATIC:
            message = self._return_to_automatic(cmd, now)
        else:  # pragma: no cover - enum exhausted
            raise InvalidRequest(f"unsupported command {cmd.command_type}")
        self._step(now)
        return CommandResult(True, message, self.state.mode.value)

    def controller_feedback(self, fb: ControllerFeedback, now: float) -> FeedbackOutcome:
        s = self.state
        if fb.result == FeedbackResult.OFFLINE:
            dropped = s.pending.command_id if s.pending else None
            s.pending = None
            s.controller_status = ControllerStatus.OFFLINE
            s.actual = {d: Signal.UNKNOWN for d in self.config.approaches}
            self._log("CONTROLLER_OFFLINE", now, details={"dropped_command_id": dropped})
            self._enter_fault(Mode.FAIL_SAFE, "controller reported OFFLINE", now)
            self._step(now)
            return FeedbackOutcome(True, "controller OFFLINE: junction in FAIL_SAFE", dropped)

        pending = s.pending
        target = fb.command_id or (pending.command_id if pending else None)
        if pending is None or target != pending.command_id:
            self._log(
                f"CONTROLLER_{fb.result.value}_STALE",
                now,
                details={"command_id": fb.command_id, "pending_command_id": pending.command_id if pending else None},
            )
            return FeedbackOutcome(False, "no pending command with that id (late, duplicate or superseded)", fb.command_id)

        s.pending = None
        if fb.result == FeedbackResult.NACK:
            s.controller_status = ControllerStatus.NACK
            self._log("CONTROLLER_NACK", now, phase=pending.phase, details={"command_id": pending.command_id})
            self._enter_fault(Mode.DEGRADED, f"controller NACK for {pending.command_id}", now)
            self._step(now)
            return FeedbackOutcome(True, "NACK applied: junction DEGRADED", pending.command_id)

        reported = dict(pending.signals)
        if fb.reported_signals:
            reported.update({d: v for d, v in fb.reported_signals.items() if d in reported})
        s.actual = reported
        s.controller_status = ControllerStatus.ONLINE
        violations = signal_violations(reported, self.config)
        if violations:
            self._log("SAFETY_VIOLATION_REPORTED", now, details={"command_id": pending.command_id, "violations": violations})
            self._enter_fault(Mode.FAIL_SAFE, "controller reports conflicting signals", now)
        elif reported != s.desired:
            self._log(
                "STATE_MISMATCH",
                now,
                phase=pending.phase,
                details={
                    "command_id": pending.command_id,
                    "desired": {d.value: v.value for d, v in s.desired.items()},
                    "actual": {d.value: v.value for d, v in reported.items()},
                },
            )
            self._enter_fault(Mode.DEGRADED, f"actual signals diverge from desired after {pending.command_id}", now)
        else:
            s.stage_confirmed_at = now
            if s.stage in (Stage.GREEN, Stage.YELLOW) and s.phase:
                s.phase_last_served[s.phase] = now
            self._log(
                "CONTROLLER_ACK",
                now,
                phase=pending.phase,
                directions=self._released_dirs(pending.stage, pending.phase),
                details={"command_id": pending.command_id, "stage": pending.stage.value, "latency_s": round(now - pending.sent_at, 3)},
            )
        self._step(now)
        return FeedbackOutcome(True, "ACK applied", pending.command_id)

    # ======================================================================
    # Read helpers (used by views)
    # ======================================================================
    def scores(self, now: float) -> dict[str, PhaseScore]:
        return score_phases(self.config, self.state, now)

    def in_transition(self, now: float) -> bool:
        s = self.state
        if s.pending is not None or s.stage == Stage.YELLOW:
            return True
        if s.stage == Stage.ALL_RED and s.stage_confirmed_at is not None and s.fault is None:
            return now - s.stage_confirmed_at < self.config.timing.all_red_s
        return False

    # ======================================================================
    # Telemetry internals
    # ======================================================================
    def _on_arrived(self, ev: TelemetryEvent, now: float) -> TelemetryResult:
        s = self.state
        assert ev.direction is not None
        found = self._find_vehicle(ev.vehicle_id)
        if found is not None:
            if found.direction == ev.direction:
                self._log("VEHICLE_ARRIVED_REPEAT", now, direction=ev.direction, details=self._ev_details(ev))
                return TelemetryResult(TelemetryOutcome.IGNORED, "vehicle already queued on this approach")
            s.queues[found.direction].remove(found)
            found.direction = ev.direction
            s.queues[ev.direction].append(found)
            for e in s.emergencies:
                if e.vehicle_id == ev.vehicle_id:
                    e.direction = ev.direction
                    e.phase = self.config.phase_of(ev.direction) or e.phase
            self._log("VEHICLE_MOVED_APPROACH", now, direction=ev.direction, details=self._ev_details(ev))
            return TelemetryResult(TelemetryOutcome.ACCEPTED, "vehicle moved to a different approach")

        s.queues[ev.direction].append(QueuedVehicle(ev.vehicle_id, ev.vehicle_type, ev.direction, now))
        self._log(
            "VEHICLE_ARRIVED",
            now,
            direction=ev.direction,
            details=self._ev_details(ev) | {"queue_count": s.queue_count(ev.direction)},
        )
        if ev.vehicle_type == VehicleType.EMERGENCY:
            phase = self.config.phase_of(ev.direction)
            assert phase is not None
            s.emergencies.append(EmergencyRequest(ev.vehicle_id, ev.direction, phase, now))
            self._log(
                "EMERGENCY_PREEMPTION_REQUESTED",
                now,
                direction=ev.direction,
                phase=phase,
                details={"vehicle_id": ev.vehicle_id, "position_in_emergency_queue": len(s.emergencies)},
            )
        return TelemetryResult(TelemetryOutcome.ACCEPTED, "vehicle queued")

    def _on_cleared(self, ev: TelemetryEvent, now: float) -> TelemetryResult:
        s = self.state
        found = self._find_vehicle(ev.vehicle_id)
        if found is None:
            # Out-of-order (CLEARED before ARRIVED) or unknown vehicle. Queues are
            # never decremented blindly; the recorded sequence_no makes the late
            # ARRIVED (lower sequence_no) arrive as STALE, so nothing is double-counted.
            self._log("VEHICLE_CLEAR_UNMATCHED", now, direction=ev.direction, details=self._ev_details(ev))
            return TelemetryResult(TelemetryOutcome.IGNORED, "no queued vehicle with that id; queue unchanged")
        s.queues[found.direction].remove(found)
        self._log(
            "VEHICLE_CLEARED",
            now,
            direction=found.direction,
            details=self._ev_details(ev) | {"queue_count": s.queue_count(found.direction), "waited_s": round(now - found.arrived_at, 3)},
        )
        before = len(s.emergencies)
        s.emergencies = [e for e in s.emergencies if e.vehicle_id != ev.vehicle_id]
        if len(s.emergencies) != before:
            self._log("EMERGENCY_CLEARED", now, direction=found.direction, details={"vehicle_id": ev.vehicle_id})
        return TelemetryResult(TelemetryOutcome.ACCEPTED, "vehicle cleared")

    def _find_vehicle(self, vehicle_id: str) -> QueuedVehicle | None:
        for vs in self.state.queues.values():
            for v in vs:
                if v.vehicle_id == vehicle_id:
                    return v
        return None

    def _remember_sequence(self, vehicle_id: str, seq: int) -> None:
        seqs = self.state.vehicle_seq
        seqs.pop(vehicle_id, None)
        seqs[vehicle_id] = seq  # re-insert => most recently used at the end
        if len(seqs) > MAX_TRACKED_VEHICLE_SEQUENCES:
            queued = {v.vehicle_id for vs in self.state.queues.values() for v in vs}
            for vid in list(seqs):
                if len(seqs) <= MAX_TRACKED_VEHICLE_SEQUENCES:
                    break
                if vid not in queued:
                    del seqs[vid]

    @staticmethod
    def _ev_details(ev: TelemetryEvent) -> dict:
        return {
            "event_id": ev.event_id,
            "vehicle_id": ev.vehicle_id,
            "vehicle_type": ev.vehicle_type.value,
            "sequence_no": ev.sequence_no,
            "device_timestamp": ev.timestamp,
        }

    # ======================================================================
    # Operator command internals
    # ======================================================================
    def _resolve_phase(self, cmd: OperatorCommand) -> str:
        if cmd.phase:
            if cmd.phase not in self.config.phase_names:
                raise InvalidRequest(f"unknown phase {cmd.phase!r}", code="UNKNOWN_PHASE")
            return cmd.phase
        if cmd.direction:
            phase = self.config.phase_of(cmd.direction)
            if phase is None:
                raise InvalidRequest(f"{cmd.direction} is not an approach of this junction", code="UNKNOWN_APPROACH")
            return phase
        raise InvalidRequest("MANUAL_GREEN_REQUEST needs a phase or a direction", code="PHASE_REQUIRED")

    def _manual_green(self, cmd: OperatorCommand, now: float) -> str:
        s, t = self.state, self.config.timing
        phase = self._resolve_phase(cmd)
        if s.fault is not None:
            raise CommandRejected(
                f"junction is {s.fault.value}; send RETURN_TO_AUTOMATIC to reset the fault first",
                code="JUNCTION_FAULTED",
            )
        if s.emergencies:
            raise CommandRejected(
                "emergency preemption is active; manual requests are refused until the emergency vehicle clears",
                code="EMERGENCY_ACTIVE",
            )
        duration = t.manual_default_s if cmd.duration_s is None else cmd.duration_s
        if not 0 < duration <= t.manual_max_s:
            raise InvalidRequest(f"duration_s must be in (0, {t.manual_max_s}]", code="DURATION_OUT_OF_RANGE")
        prev = s.manual
        if prev is not None and prev.phase != phase and self.in_transition(now):
            raise CommandRejected(
                f"manual transition to {prev.phase} (by {prev.operator_id}) is still in progress; retry when signals settle",
                code="TRANSITION_IN_PROGRESS",
            )
        s.manual = ManualOverride(phase, cmd.operator_id, now, now + duration)
        details: dict = {"operator_id": cmd.operator_id, "duration_s": duration, "command_id": cmd.command_id}
        if prev is not None:
            details["superseded"] = {"phase": prev.phase, "operator_id": prev.operator_id}
        self._log("MANUAL_OVERRIDE_ACCEPTED", now, phase=phase, directions=self.config.directions_of(phase), details=details)
        return f"manual GREEN for {phase} for {duration:g}s"

    def _return_to_automatic(self, cmd: OperatorCommand, now: float) -> str:
        s = self.state
        if s.fault is not None:
            self._reset_fault(cmd, now)
            msg = "fault reset: re-establishing ALL_RED before automatic scheduling resumes"
        elif s.manual is not None:
            self._log("MANUAL_OVERRIDE_CANCELLED", now, phase=s.manual.phase, details={"operator_id": cmd.operator_id})
            s.manual = None
            msg = "manual override cancelled"
        else:
            self._log("RETURN_TO_AUTOMATIC_NOOP", now, details={"operator_id": cmd.operator_id})
            msg = "already automatic"
        if s.emergencies:
            msg += "; emergency preemption stays active until the vehicle clears"
        return msg

    def _reset_fault(self, cmd: OperatorCommand, now: float) -> None:
        s = self.state
        self._log(
            "FAULT_RESET",
            now,
            details={"previous_fault": s.fault.value if s.fault else None, "reason": s.fault_reason, "operator_id": cmd.operator_id},
        )
        s.fault = None
        s.fault_reason = None
        s.manual = None
        s.pending = None
        s.controller_status = ControllerStatus.UNKNOWN
        self._clear_to_all_red(now, reason="FAULT_RESET")

    def _expire_manual(self, now: float) -> None:
        m = self.state.manual
        if m is not None and now >= m.expires_at:
            self._log("MANUAL_OVERRIDE_EXPIRED", now, phase=m.phase, details={"operator_id": m.operator_id})
            self.state.manual = None

    # ======================================================================
    # Fault handling
    # ======================================================================
    def _on_timeout(self, now: float) -> None:
        s = self.state
        p = s.pending
        assert p is not None
        s.pending = None
        s.controller_status = ControllerStatus.TIMEOUT
        # The command may or may not have executed: actual state is now unknown.
        hint = released_phase(s.actual, self.config) or released_phase(p.signals, self.config)
        s.actual = {d: Signal.UNKNOWN for d in self.config.approaches}
        self._log("CONTROLLER_TIMEOUT", now, phase=p.phase, details={"command_id": p.command_id, "waited_s": round(now - p.sent_at, 3)})
        self._enter_fault(
            Mode.DEGRADED, f"no ACK for {p.command_id} within {self.config.timing.ack_timeout_s}s", now, hint_phase=hint
        )

    def _enter_fault(self, kind: Mode, reason: str, now: float, hint_phase: str | None = None) -> None:
        s = self.state
        previous = s.fault
        new = Mode.FAIL_SAFE if (kind == Mode.FAIL_SAFE or previous is not None) else Mode.DEGRADED
        s.fault = new
        s.fault_reason = reason
        self._log("FAULT_ENTERED", now, details={"fault": new.value, "reason": reason, "previous_fault": previous.value if previous else None})
        if new == Mode.DEGRADED:
            # Controller still reachable: drive to ALL_RED through the normal clearance.
            self._clear_to_all_red(now, reason="DEGRADED", hint_phase=hint_phase)
        elif s.controller_status == ControllerStatus.OFFLINE or previous == Mode.FAIL_SAFE:
            self._hold_fail_safe(now, reason)
        else:
            # Emergency stop: one forced ALL_RED attempt, then hold.
            self._send(Stage.ALL_RED, None, now, reason="FAIL_SAFE", forced=True)

    def _hold_fail_safe(self, now: float, reason: str) -> None:
        s = self.state
        s.fault = Mode.FAIL_SAFE
        s.fault_reason = s.fault_reason or reason
        s.pending = None
        s.stage, s.phase, s.stage_confirmed_at = Stage.ALL_RED, None, None
        s.desired = build_signals(self.config, Stage.ALL_RED, None)
        self._log("FAIL_SAFE_HOLD", now, details={"reason": reason, "note": "no further commands until operator reset; PLC local fail-safe assumed"})

    def _clear_to_all_red(self, now: float, reason: str, hint_phase: str | None = None) -> None:
        """Move towards ALL_RED from whatever is (possibly) physically shown."""
        phase = released_phase(self.state.actual, self.config) or hint_phase
        if phase is not None:
            self._send(Stage.YELLOW, phase, now, reason=reason, forced=True)
        else:
            self._send(Stage.ALL_RED, None, now, reason=reason, forced=True)

    # ======================================================================
    # The step function: time-driven progression of the state machine
    # ======================================================================
    def _step(self, now: float) -> None:
        s, t = self.state, self.config.timing
        self._expire_manual(now)
        if s.pending is not None and now >= s.pending.deadline:
            self._on_timeout(now)
        self._refresh_mode(now)
        if s.pending is not None or s.stage_confirmed_at is None:
            return  # waiting for the controller - timers only run on confirmed state
        elapsed = now - s.stage_confirmed_at

        if s.stage == Stage.YELLOW:
            if elapsed >= t.yellow_s:
                self._send(Stage.ALL_RED, None, now, reason="CLEARANCE")
        elif s.stage == Stage.ALL_RED:
            if elapsed >= t.all_red_s and s.fault is None:
                target, reason, scores = self._target_after_clearance(now)
                if target is not None:
                    self._send(Stage.GREEN, target, now, reason=reason, details=scores)
        elif s.stage == Stage.GREEN:
            assert s.phase is not None
            if s.fault is not None:
                self._send(Stage.YELLOW, s.phase, now, reason="FAULT")
            else:
                target, reason, scores = self._green_decision(now, elapsed)
                if target is not None:
                    self._send(Stage.YELLOW, s.phase, now, reason=f"{reason} -> {target}", details=scores)
        self._refresh_mode(now)

    def _priority_target(self) -> tuple[str, str] | None:
        s = self.state
        if s.fault is not None:
            return None
        if s.emergencies:
            return s.emergencies[0].phase, "EMERGENCY_PREEMPTION"
        if s.manual is not None:
            return s.manual.phase, "MANUAL_OVERRIDE"
        return None

    def _target_after_clearance(self, now: float) -> tuple[str | None, str, dict]:
        prio = self._priority_target()
        if prio is not None:
            return prio[0], prio[1], {}
        scores = self.scores(now)
        target = pick_next_phase(self.config, scores, self.state.last_phase)
        return target, "SCHEDULER", {"scores": {p: sc.to_dict() for p, sc in scores.items()}}

    def _green_decision(self, now: float, elapsed: float) -> tuple[str | None, str, dict]:
        s = self.state
        prio = self._priority_target()
        if prio is not None:
            # Preemption skips min-green but never the YELLOW/ALL_RED clearance.
            return (prio[0], prio[1], {}) if prio[0] != s.phase else (None, "HOLD", {})
        scores = self.scores(now)
        assert s.phase is not None
        target, reason = should_switch(self.config, scores, s.phase, elapsed)
        return target, reason, {"scores": {p: sc.to_dict() for p, sc in scores.items()}}

    def _refresh_mode(self, now: float) -> None:
        s = self.state
        if s.fault is not None:
            new = s.fault
        elif s.emergencies:
            new = Mode.EMERGENCY
        elif s.manual is not None:
            new = Mode.MANUAL
        else:
            new = Mode.AUTOMATIC
        if new != s.mode:
            old = s.mode
            s.mode = new
            self._log("MODE_CHANGED", now, details={"from": old.value, "to": new.value})

    # ======================================================================
    # The only place a controller command is produced
    # ======================================================================
    def _send(
        self,
        stage: Stage,
        phase: str | None,
        now: float,
        reason: str,
        forced: bool = False,
        details: dict | None = None,
    ) -> None:
        s = self.state
        assert_transition_allowed(self.config, s, stage, phase, now, forced=forced)
        signals = build_signals(self.config, stage, phase)
        assert_signals_safe(signals, self.config)
        s.command_counter += 1
        command_id = f"{self.config.junction_id}-{s.command_counter:06d}"
        s.stage, s.phase, s.desired = stage, phase, signals
        s.stage_confirmed_at = None
        s.pending = PendingCommand(command_id, stage, phase, dict(signals), now, now + self.config.timing.ack_timeout_s, forced)
        s.controller_status = ControllerStatus.AWAITING_ACK
        if stage == Stage.GREEN:
            s.last_phase = phase
        self._commands.append(ControllerCommand(self.config.junction_id, command_id, stage, phase, dict(signals)))
        self._log(
            "SIGNAL_COMMANDED",
            now,
            phase=phase,
            directions=self._released_dirs(stage, phase),
            details={
                "command_id": command_id,
                "stage": stage.value,
                "reason": reason,
                "forced": forced,
                "signals": {d.value: v.value for d, v in signals.items()},
                **(details or {}),
            },
        )

    # ======================================================================
    # Audit helper
    # ======================================================================
    def _released_dirs(self, stage: Stage, phase: str | None) -> tuple[Direction, ...]:
        if phase is None or stage == Stage.ALL_RED:
            return ()
        return self.config.directions_of(phase)

    def _log(
        self,
        event_type: str,
        now: float,
        direction: Direction | None = None,
        phase: str | None = None,
        directions: tuple[Direction, ...] = (),
        details: dict | None = None,
    ) -> None:
        dirs = set(directions)
        if direction is not None:
            dirs.add(direction)
        if phase is not None and not directions:
            dirs |= set(self.config.directions_of(phase))
        self._audit.append(
            AuditRecord(
                event_type=event_type,
                at=now,
                mode=self.state.mode.value,
                direction=direction.value if direction else None,
                phase=phase,
                directions=tuple(sorted(d.value for d in dirs)),
                details=details or {},
            )
        )
