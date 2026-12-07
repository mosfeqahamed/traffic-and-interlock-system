"""Read-model projection of a junction for API responses and SSE frames."""

from __future__ import annotations

from dataclasses import asdict

from app.domain.junction import Junction
from app.domain.types import Stage


def junction_view(junction: Junction, version: int, simulator: dict, now: float) -> dict:
    s, cfg = junction.state, junction.config
    t = cfg.timing
    elapsed = None if s.stage_confirmed_at is None else max(now - s.stage_confirmed_at, 0.0)
    stage_duration = {Stage.YELLOW: t.yellow_s, Stage.ALL_RED: t.all_red_s}.get(s.stage)
    remaining = None
    if elapsed is not None and stage_duration is not None and s.fault is None:
        remaining = max(stage_duration - elapsed, 0.0)
    scores = junction.scores(now)
    return {
        "junction_id": cfg.junction_id,
        "name": cfg.name,
        "version": version,
        "server_time": now,
        "mode": s.mode.value,
        "fault": None if s.fault is None else {"type": s.fault.value, "reason": s.fault_reason},
        "stage": s.stage.value,
        "phase": s.phase,
        "stage_confirmed": s.stage_confirmed_at is not None,
        "stage_elapsed_s": None if elapsed is None else round(elapsed, 2),
        "stage_remaining_s": None if remaining is None else round(remaining, 2),
        "in_transition": junction.in_transition(now),
        "approaches": [d.value for d in cfg.approaches],
        "phases": [
            {"name": name, "directions": [d.value for d in dirs], "score": scores[name].to_dict()}
            for name, dirs in cfg.phases
        ],
        "desired_signals": {d.value: v.value for d, v in s.desired.items()},
        "actual_signals": {d.value: v.value for d, v in s.actual.items()},
        "signals_in_sync": s.desired == s.actual and s.pending is None,
        "controller": {
            "status": s.controller_status.value,
            "pending_command": None
            if s.pending is None
            else {
                "command_id": s.pending.command_id,
                "stage": s.pending.stage.value,
                "phase": s.pending.phase,
                "forced": s.pending.forced,
                "sent_at": s.pending.sent_at,
                "deadline": s.pending.deadline,
                "remaining_s": round(max(s.pending.deadline - now, 0.0), 2),
            },
            "simulator": simulator,
        },
        "queues": {
            d.value: {
                "count": len(vs),
                "vehicles": [
                    {"vehicle_id": v.vehicle_id, "vehicle_type": v.vehicle_type.value, "waiting_s": round(now - v.arrived_at, 1)}
                    for v in vs
                ],
            }
            for d, vs in s.queues.items()
        },
        "manual": None
        if s.manual is None
        else {
            "phase": s.manual.phase,
            "operator_id": s.manual.operator_id,
            "expires_at": s.manual.expires_at,
            "remaining_s": round(max(s.manual.expires_at - now, 0.0), 1),
            "suspended": s.mode.value != "MANUAL",
        },
        "emergencies": [
            {"vehicle_id": e.vehicle_id, "direction": e.direction.value, "phase": e.phase, "waiting_s": round(now - e.arrived_at, 1)}
            for e in s.emergencies
        ],
        "timing": asdict(t),
        "weights": asdict(cfg.weights),
    }
