"""Transition guard: the single gate every signal command passes through.

Allowed desired-stage transitions:

    GREEN(p)  -> YELLOW(p)   after GREEN(p) is ACK-confirmed
    YELLOW(p) -> ALL_RED     after YELLOW(p) is ACK-confirmed for >= yellow_s
    ALL_RED   -> GREEN(q)    after ALL_RED is ACK-confirmed for >= all_red_s,
                             actual signals are all RED, no fault is active

Forced (fault / recovery) transitions may only move *towards* safety:
    * -> ALL_RED
    * -> YELLOW(p)  only if p is physically released right now, or its actual
                    state is UNKNOWN (command timed out / crash mid-transition)

Nothing can ever force a GREEN, and GREEN -> GREEN is impossible because GREEN
is only reachable from ALL_RED.
"""

from __future__ import annotations

from .config import JunctionConfig
from .errors import SafetyViolation
from .invariants import released_phase
from .state import JunctionState
from .types import Signal, Stage


def assert_transition_allowed(
    config: JunctionConfig,
    state: JunctionState,
    new_stage: Stage,
    new_phase: str | None,
    now: float,
    forced: bool = False,
) -> None:
    t = config.timing
    cur = state.stage
    confirmed = state.stage_confirmed_at
    elapsed = None if confirmed is None else now - confirmed

    def deny(reason: str) -> None:
        raise SafetyViolation(
            f"transition {cur}{'(' + state.phase + ')' if state.phase else ''} -> "
            f"{new_stage}{'(' + new_phase + ')' if new_phase else ''} denied: {reason}"
        )

    if new_stage == Stage.GREEN:
        if forced:
            deny("a GREEN can never be forced")
        if new_phase not in config.phase_names:
            deny("unknown phase")
        if cur != Stage.ALL_RED:
            deny("GREEN is only reachable from ALL_RED (no GREEN->GREEN, no skipping YELLOW)")
        if state.fault is not None:
            deny(f"junction is {state.fault}")
        if state.pending is not None:
            deny("previous controller command not yet acknowledged")
        if elapsed is None or elapsed < t.all_red_s:
            deny(f"ALL_RED clearance of {t.all_red_s}s not complete")
        if any(s != Signal.RED for s in state.actual.values()):
            deny("controller does not confirm all approaches RED")
        return

    if new_stage == Stage.YELLOW:
        if forced:
            if new_phase is None or new_phase not in config.phase_names:
                deny("forced YELLOW needs a known phase")
            physically_released = new_phase == released_phase(state.actual, config)
            possibly_released = all(state.actual.get(d) == Signal.UNKNOWN for d in config.directions_of(new_phase))
            if not (physically_released or possibly_released):
                deny("forced YELLOW only allowed for a phase that is (or may be) physically released")
            return
        if cur != Stage.GREEN or new_phase != state.phase:
            deny("YELLOW must follow GREEN of the same phase")
        if state.pending is not None or elapsed is None:
            deny("GREEN not yet confirmed by controller")
        return

    if new_stage == Stage.ALL_RED:
        if new_phase is not None:
            deny("ALL_RED has no phase")
        if forced:
            return
        if cur != Stage.YELLOW:
            deny("ALL_RED must follow YELLOW (mandatory clearance sequence)")
        if state.pending is not None or elapsed is None or elapsed < t.yellow_s:
            deny(f"YELLOW of {t.yellow_s}s not complete")
        return

    deny("unknown stage")  # pragma: no cover
