"""Inputs to and outputs from the domain engine (plain data, no I/O)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .types import (
    CommandType,
    Direction,
    FeedbackResult,
    Signal,
    Stage,
    TelemetryOutcome,
    TelemetryType,
    VehicleType,
)

# ---- inputs -----------------------------------------------------------------


@dataclass(frozen=True)
class TelemetryEvent:
    event_id: str
    event_type: TelemetryType
    junction_id: str
    vehicle_id: str
    vehicle_type: VehicleType
    sequence_no: int
    timestamp: str  # device timestamp, kept for audit only (server time drives timers)
    direction: Direction | None = None


@dataclass(frozen=True)
class OperatorCommand:
    command_type: CommandType
    operator_id: str
    phase: str | None = None
    direction: Direction | None = None
    duration_s: float | None = None
    command_id: str | None = None  # optional client idempotency key


@dataclass(frozen=True)
class ControllerFeedback:
    result: FeedbackResult
    command_id: str | None = None  # None => applies to the currently pending command
    reported_signals: dict[Direction, Signal] | None = None


# ---- outputs ----------------------------------------------------------------


@dataclass(frozen=True)
class ControllerCommand:
    """Effect: ask the (simulated) PLC to display a signal picture."""

    junction_id: str
    command_id: str
    stage: Stage
    phase: str | None
    signals: dict[Direction, Signal]


@dataclass(frozen=True)
class AuditRecord:
    event_type: str
    at: float
    mode: str
    direction: str | None = None
    phase: str | None = None
    directions: tuple[str, ...] = ()
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class TelemetryResult:
    outcome: TelemetryOutcome
    message: str


@dataclass(frozen=True)
class CommandResult:
    accepted: bool
    message: str
    mode: str


@dataclass(frozen=True)
class FeedbackOutcome:
    applied: bool
    message: str
    command_id: str | None = None
