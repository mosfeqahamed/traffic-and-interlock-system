"""Mutable junction state plus lossless (de)serialization for persistence."""

from __future__ import annotations

from dataclasses import dataclass, field

from .config import JunctionConfig
from .types import ControllerStatus, Direction, Mode, Signal, Stage, VehicleType


@dataclass
class QueuedVehicle:
    vehicle_id: str
    vehicle_type: VehicleType
    direction: Direction
    arrived_at: float


@dataclass
class PendingCommand:
    command_id: str
    stage: Stage
    phase: str | None
    signals: dict[Direction, Signal]
    sent_at: float
    deadline: float
    forced: bool = False


@dataclass
class ManualOverride:
    phase: str
    operator_id: str
    requested_at: float
    expires_at: float


@dataclass
class EmergencyRequest:
    vehicle_id: str
    direction: Direction
    phase: str
    arrived_at: float


@dataclass
class JunctionState:
    created_at: float
    # Desired stage (what the engine has commanded). ``phase`` is the released
    # phase for GREEN/YELLOW and None for ALL_RED.
    stage: Stage = Stage.ALL_RED
    phase: str | None = None
    # Set only once the controller ACKs the current desired stage. All stage
    # timers (yellow 5s, all-red 2s, min/max green) run from this instant.
    stage_confirmed_at: float | None = None
    desired: dict[Direction, Signal] = field(default_factory=dict)
    actual: dict[Direction, Signal] = field(default_factory=dict)
    pending: PendingCommand | None = None
    controller_status: ControllerStatus = ControllerStatus.UNKNOWN
    fault: Mode | None = None  # DEGRADED or FAIL_SAFE
    fault_reason: str | None = None
    mode: Mode = Mode.AUTOMATIC
    queues: dict[Direction, list[QueuedVehicle]] = field(default_factory=dict)
    vehicle_seq: dict[str, int] = field(default_factory=dict)
    phase_last_served: dict[str, float] = field(default_factory=dict)
    last_phase: str | None = None
    manual: ManualOverride | None = None
    emergencies: list[EmergencyRequest] = field(default_factory=list)
    command_counter: int = 0

    @classmethod
    def initial(cls, config: JunctionConfig, now: float) -> "JunctionState":
        approaches = config.approaches
        return cls(
            created_at=now,
            desired={d: Signal.RED for d in approaches},
            # Until the controller confirms anything we do not know what it shows.
            actual={d: Signal.UNKNOWN for d in approaches},
            queues={d: [] for d in approaches},
            phase_last_served={p: now for p in config.phase_names},
        )

    def queue_count(self, direction: Direction) -> int:
        return len(self.queues.get(direction, []))

    # ---- serialization -----------------------------------------------------
    def to_dict(self) -> dict:
        def sig(m: dict[Direction, Signal]) -> dict[str, str]:
            return {d.value: s.value for d, s in m.items()}

        return {
            "created_at": self.created_at,
            "stage": self.stage.value,
            "phase": self.phase,
            "stage_confirmed_at": self.stage_confirmed_at,
            "desired": sig(self.desired),
            "actual": sig(self.actual),
            "pending": None
            if self.pending is None
            else {
                "command_id": self.pending.command_id,
                "stage": self.pending.stage.value,
                "phase": self.pending.phase,
                "signals": sig(self.pending.signals),
                "sent_at": self.pending.sent_at,
                "deadline": self.pending.deadline,
                "forced": self.pending.forced,
            },
            "controller_status": self.controller_status.value,
            "fault": self.fault.value if self.fault else None,
            "fault_reason": self.fault_reason,
            "mode": self.mode.value,
            "queues": {
                d.value: [
                    {
                        "vehicle_id": v.vehicle_id,
                        "vehicle_type": v.vehicle_type.value,
                        "direction": v.direction.value,
                        "arrived_at": v.arrived_at,
                    }
                    for v in vs
                ]
                for d, vs in self.queues.items()
            },
            "vehicle_seq": dict(self.vehicle_seq),
            "phase_last_served": dict(self.phase_last_served),
            "last_phase": self.last_phase,
            "manual": None
            if self.manual is None
            else {
                "phase": self.manual.phase,
                "operator_id": self.manual.operator_id,
                "requested_at": self.manual.requested_at,
                "expires_at": self.manual.expires_at,
            },
            "emergencies": [
                {
                    "vehicle_id": e.vehicle_id,
                    "direction": e.direction.value,
                    "phase": e.phase,
                    "arrived_at": e.arrived_at,
                }
                for e in self.emergencies
            ],
            "command_counter": self.command_counter,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "JunctionState":
        def sig(m: dict[str, str]) -> dict[Direction, Signal]:
            return {Direction(d): Signal(s) for d, s in m.items()}

        p = data.get("pending")
        m = data.get("manual")
        return cls(
            created_at=data["created_at"],
            stage=Stage(data["stage"]),
            phase=data.get("phase"),
            stage_confirmed_at=data.get("stage_confirmed_at"),
            desired=sig(data["desired"]),
            actual=sig(data["actual"]),
            pending=None
            if p is None
            else PendingCommand(
                command_id=p["command_id"],
                stage=Stage(p["stage"]),
                phase=p.get("phase"),
                signals=sig(p["signals"]),
                sent_at=p["sent_at"],
                deadline=p["deadline"],
                forced=p.get("forced", False),
            ),
            controller_status=ControllerStatus(data["controller_status"]),
            fault=Mode(data["fault"]) if data.get("fault") else None,
            fault_reason=data.get("fault_reason"),
            mode=Mode(data["mode"]),
            queues={
                Direction(d): [
                    QueuedVehicle(
                        vehicle_id=v["vehicle_id"],
                        vehicle_type=VehicleType(v["vehicle_type"]),
                        direction=Direction(v["direction"]),
                        arrived_at=v["arrived_at"],
                    )
                    for v in vs
                ]
                for d, vs in data["queues"].items()
            },
            vehicle_seq=dict(data.get("vehicle_seq", {})),
            phase_last_served=dict(data.get("phase_last_served", {})),
            last_phase=data.get("last_phase"),
            manual=None
            if m is None
            else ManualOverride(
                phase=m["phase"],
                operator_id=m["operator_id"],
                requested_at=m["requested_at"],
                expires_at=m["expires_at"],
            ),
            emergencies=[
                EmergencyRequest(
                    vehicle_id=e["vehicle_id"],
                    direction=Direction(e["direction"]),
                    phase=e["phase"],
                    arrived_at=e["arrived_at"],
                )
                for e in data.get("emergencies", [])
            ],
            command_counter=data.get("command_counter", 0),
        )
