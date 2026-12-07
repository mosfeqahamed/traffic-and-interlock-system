"""Core enumerations and constants of the interlock domain.

This package is framework-agnostic: nothing under ``app.domain`` may import
FastAPI, SQLAlchemy, asyncio or any I/O library.
"""

from __future__ import annotations

from enum import StrEnum


class Direction(StrEnum):
    NORTH = "NORTH"
    SOUTH = "SOUTH"
    EAST = "EAST"
    WEST = "WEST"


DIRECTION_ORDER: tuple[Direction, ...] = (
    Direction.NORTH,
    Direction.SOUTH,
    Direction.EAST,
    Direction.WEST,
)

# Hard invariant #1 is expressed on these two axes.
AXIS_NS = frozenset({Direction.NORTH, Direction.SOUTH})
AXIS_EW = frozenset({Direction.EAST, Direction.WEST})


class VehicleType(StrEnum):
    EMERGENCY = "EMERGENCY"
    TRUCK = "TRUCK"
    FORKLIFT = "FORKLIFT"
    EMPLOYEE_VEHICLE = "EMPLOYEE_VEHICLE"


# EMERGENCY > TRUCK > FORKLIFT > EMPLOYEE_VEHICLE.
# Emergency vehicles bypass scoring (they trigger preemption) but still carry
# the highest weight so the score breakdown shown to operators stays honest.
PRIORITY_WEIGHT: dict[VehicleType, int] = {
    VehicleType.EMERGENCY: 10,
    VehicleType.TRUCK: 3,
    VehicleType.FORKLIFT: 2,
    VehicleType.EMPLOYEE_VEHICLE: 1,
}


class Signal(StrEnum):
    GREEN = "GREEN"
    YELLOW = "YELLOW"
    RED = "RED"
    UNKNOWN = "UNKNOWN"  # actual state only: controller unreachable


class Stage(StrEnum):
    """Junction-wide signal stage. Only one phase may be released at a time."""

    GREEN = "GREEN"
    YELLOW = "YELLOW"
    ALL_RED = "ALL_RED"


class Mode(StrEnum):
    AUTOMATIC = "AUTOMATIC"
    MANUAL = "MANUAL"
    EMERGENCY = "EMERGENCY"
    DEGRADED = "DEGRADED"
    FAIL_SAFE = "FAIL_SAFE"


class ControllerStatus(StrEnum):
    UNKNOWN = "UNKNOWN"
    ONLINE = "ONLINE"
    AWAITING_ACK = "AWAITING_ACK"
    NACK = "NACK"
    TIMEOUT = "TIMEOUT"
    OFFLINE = "OFFLINE"


class TelemetryType(StrEnum):
    VEHICLE_ARRIVED = "VEHICLE_ARRIVED"
    VEHICLE_CLEARED = "VEHICLE_CLEARED"


class CommandType(StrEnum):
    MANUAL_GREEN_REQUEST = "MANUAL_GREEN_REQUEST"
    RETURN_TO_AUTOMATIC = "RETURN_TO_AUTOMATIC"


class FeedbackResult(StrEnum):
    ACK = "ACK"
    NACK = "NACK"
    OFFLINE = "OFFLINE"


class TelemetryOutcome(StrEnum):
    ACCEPTED = "ACCEPTED"      # state changed
    DUPLICATE = "DUPLICATE"    # event_id already processed
    STALE = "STALE"            # sequence_no not newer than last applied for vehicle
    IGNORED = "IGNORED"        # valid but no effect (e.g. clear of unknown vehicle)
