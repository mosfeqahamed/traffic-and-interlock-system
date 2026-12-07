"""Hard safety invariants (spec section 2) as pure, independently testable checks."""

from __future__ import annotations

from collections.abc import Mapping

from .config import JunctionConfig
from .errors import SafetyViolation
from .types import AXIS_EW, AXIS_NS, Direction, Signal, Stage


def signal_violations(signals: Mapping[Direction, Signal], config: JunctionConfig) -> list[str]:
    """Return every invariant broken by a full signal picture (empty list == safe).

    Invariant #1: NORTH/SOUTH and EAST/WEST are never GREEN at the same time.
    Generalised: every approach that is moving (GREEN or YELLOW) must belong
    to one single configured phase.
    """
    violations: list[str] = []
    greens = {d for d, s in signals.items() if s == Signal.GREEN}
    if greens & AXIS_NS and greens & AXIS_EW:
        violations.append(
            f"conflicting greens: {sorted(d.value for d in greens)} (NS and EW released together)"
        )
    moving = {d for d, s in signals.items() if s in (Signal.GREEN, Signal.YELLOW)}
    phases = {config.phase_of(d) for d in moving}
    if None in phases:
        violations.append("signal released for an approach that belongs to no phase")
    if len(phases - {None}) > 1:
        violations.append(f"more than one phase released at once: {sorted(p for p in phases if p)}")
    return violations


def assert_signals_safe(signals: Mapping[Direction, Signal], config: JunctionConfig) -> None:
    violations = signal_violations(signals, config)
    if violations:
        raise SafetyViolation("; ".join(violations), details={"signals": {d.value: s.value for d, s in signals.items()}})


def build_signals(config: JunctionConfig, stage: Stage, phase: str | None) -> dict[Direction, Signal]:
    """The only way the engine produces a signal picture: derived from (stage, phase)."""
    released: tuple[Direction, ...] = ()
    if stage in (Stage.GREEN, Stage.YELLOW):
        if phase is None:
            raise SafetyViolation(f"{stage} requires a phase")
        released = config.directions_of(phase)
    colour = Signal.GREEN if stage == Stage.GREEN else Signal.YELLOW
    return {d: (colour if d in released else Signal.RED) for d in config.approaches}


def released_phase(signals: Mapping[Direction, Signal], config: JunctionConfig) -> str | None:
    """Phase that is currently moving (GREEN/YELLOW) in a signal picture, if any."""
    for d, s in signals.items():
        if s in (Signal.GREEN, Signal.YELLOW):
            return config.phase_of(d)
    return None
