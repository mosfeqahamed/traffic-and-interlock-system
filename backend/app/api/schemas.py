"""HTTP request/response schemas (transport layer only)."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator

from app.adapters.controller_sim import SimMode
from app.domain.config import JunctionConfig, TimingConfig
from app.domain.messages import ControllerFeedback, OperatorCommand, TelemetryEvent
from app.domain.types import CommandType, Direction, FeedbackResult, Signal, TelemetryType, VehicleType

ID_PATTERN = r"^[A-Za-z0-9_-]{1,32}$"


class TelemetryEventIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(min_length=1, max_length=128)
    event_type: TelemetryType
    junction_id: str = Field(pattern=ID_PATTERN)
    vehicle_id: str = Field(min_length=1, max_length=64)
    vehicle_type: VehicleType
    direction: Direction | None = Field(None, description="Required for VEHICLE_ARRIVED")
    sequence_no: StrictInt = Field(ge=0, description="Monotonic per vehicle_id")
    timestamp: datetime

    @model_validator(mode="after")
    def _direction_for_arrival(self):
        if self.event_type == TelemetryType.VEHICLE_ARRIVED and self.direction is None:
            raise ValueError("direction is required for VEHICLE_ARRIVED")
        return self

    def to_domain(self) -> TelemetryEvent:
        return TelemetryEvent(
            event_id=self.event_id,
            event_type=self.event_type,
            junction_id=self.junction_id,
            vehicle_id=self.vehicle_id,
            vehicle_type=self.vehicle_type,
            sequence_no=self.sequence_no,
            timestamp=self.timestamp.isoformat(),
            direction=self.direction,
        )


class TelemetryResultOut(BaseModel):
    event_id: str
    outcome: str
    message: str


class CommandIn(BaseModel):
    """Clients submit intents, never raw signal states."""

    model_config = ConfigDict(extra="forbid")

    command_type: CommandType
    operator_id: str = Field(min_length=1, max_length=64)
    phase: str | None = Field(None, max_length=16)
    direction: Direction | None = None
    duration_s: float | None = Field(None, gt=0, le=3600)
    command_id: str | None = Field(None, min_length=1, max_length=128, description="Optional idempotency key")

    def to_domain(self) -> OperatorCommand:
        return OperatorCommand(
            command_type=self.command_type,
            operator_id=self.operator_id,
            phase=self.phase,
            direction=self.direction,
            duration_s=self.duration_s,
            command_id=self.command_id,
        )


class CommandResultOut(BaseModel):
    accepted: bool
    message: str
    mode: str


class PhaseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=16)
    directions: list[Direction] = Field(min_length=1, max_length=4)


class TimingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    yellow_s: float | None = None
    all_red_s: float | None = None
    min_green_s: float | None = None
    max_green_s: float | None = None
    starvation_s: float | None = None
    ack_timeout_s: float | None = None
    manual_default_s: float | None = None
    manual_max_s: float | None = None


class JunctionCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    junction_id: str = Field(pattern=ID_PATTERN)
    name: str = Field(min_length=1, max_length=128)
    phases: list[PhaseIn] | None = Field(None, description="Defaults to NS + EW two-phase layout")
    timing: TimingIn | None = None

    def to_domain(self) -> JunctionConfig:
        kwargs: dict = {"junction_id": self.junction_id, "name": self.name}
        if self.phases:
            kwargs["phases"] = tuple((p.name, tuple(p.directions)) for p in self.phases)
        if self.timing:
            kwargs["timing"] = TimingConfig(**self.timing.model_dump(exclude_none=True))
        return JunctionConfig(**kwargs)


class ControllerAckIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    junction_id: str = Field(pattern=ID_PATTERN)
    result: FeedbackResult
    command_id: str | None = Field(None, description="Defaults to the junction's pending command")
    delay_ms: int = Field(0, ge=0, le=60_000, description="Deliver the feedback later (delayed ACK)")
    reported_signals: dict[Direction, Signal] | None = Field(
        None, description="What the controller claims it displays; differs from desired => DEGRADED"
    )

    def to_domain(self) -> ControllerFeedback:
        return ControllerFeedback(self.result, self.command_id, self.reported_signals)


class ControllerAckOut(BaseModel):
    junction_id: str
    scheduled: bool
    applied: bool | None = None
    command_id: str | None = None
    message: str


class SimBehaviorIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: SimMode
    latency_ms: int = Field(150, ge=0, le=10_000)
