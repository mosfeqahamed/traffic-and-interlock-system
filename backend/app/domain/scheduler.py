"""Deterministic phase scoring.

    score(p) = Wq * queue(p)
             + Wp * sum(priority_weight(v) for v in queue(p))
             + Ww * oldest_wait_seconds(p)
             + starvation_boost   if queue(p) > 0 and red_for(p) > starvation_s

Defaults: Wq=1.0, Wp=2.0, Ww=0.5, starvation_boost=1000, switch_ratio=1.2.
Priority weights: TRUCK=3, FORKLIFT=2, EMPLOYEE_VEHICLE=1 (EMERGENCY preempts).
Ties are broken by configured phase order, so equal inputs always give equal
outputs (no randomness, no dict-ordering surprises).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from .config import JunctionConfig
from .state import JunctionState
from .types import PRIORITY_WEIGHT


@dataclass(frozen=True)
class PhaseScore:
    phase: str
    queue: int
    priority: int
    oldest_wait_s: float
    red_for_s: float
    starving: bool
    total: float

    def to_dict(self) -> dict:
        return asdict(self)


def score_phases(config: JunctionConfig, state: JunctionState, now: float) -> dict[str, PhaseScore]:
    w = config.weights
    scores: dict[str, PhaseScore] = {}
    for phase, dirs in config.phases:
        vehicles = [v for d in dirs for v in state.queues.get(d, [])]
        queue = len(vehicles)
        priority = sum(PRIORITY_WEIGHT[v.vehicle_type] for v in vehicles)
        oldest_wait = max((now - v.arrived_at for v in vehicles), default=0.0)
        oldest_wait = max(oldest_wait, 0.0)
        serving = state.phase == phase and state.stage.value == "GREEN"
        red_for = 0.0 if serving else max(now - state.phase_last_served.get(phase, state.created_at), 0.0)
        starving = queue > 0 and not serving and red_for > config.timing.starvation_s
        total = w.queue * queue + w.priority * priority + w.wait * oldest_wait
        if starving:
            total += w.starvation_boost
        scores[phase] = PhaseScore(phase, queue, priority, round(oldest_wait, 3), round(red_for, 3), starving, round(total, 3))
    return scores


def _best(config: JunctionConfig, candidates: list[PhaseScore]) -> PhaseScore | None:
    if not candidates:
        return None
    # Highest total wins; earlier configured phase wins ties.
    return max(candidates, key=lambda s: (s.total, -config.phase_index(s.phase)))


def pick_next_phase(config: JunctionConfig, scores: dict[str, PhaseScore], just_served: str | None) -> str | None:
    """Phase to release after an ALL_RED clearance in AUTOMATIC mode.

    The phase that just ended is excluded when any other phase has demand, so
    a max-green or starvation switch cannot bounce straight back.
    """
    demand = [s for s in scores.values() if s.queue > 0]
    others = [s for s in demand if s.phase != just_served]
    best = _best(config, others or demand)
    return best.phase if best else None


def should_switch(
    config: JunctionConfig,
    scores: dict[str, PhaseScore],
    current: str,
    green_elapsed_s: float,
) -> tuple[str | None, str]:
    """Decide whether the current GREEN phase should end. Returns (target, reason)."""
    t = config.timing
    if green_elapsed_s < t.min_green_s:
        return None, "MIN_GREEN"
    others = [s for s in scores.values() if s.phase != current and s.queue > 0]
    best = _best(config, others)
    if best is None:
        return None, "NO_COMPETING_DEMAND"
    cur = scores[current]
    if cur.queue == 0:
        return best.phase, "GAP_OUT"
    if best.starving:
        return best.phase, "STARVATION"
    if green_elapsed_s >= t.max_green_s:
        return best.phase, "MAX_GREEN"
    if best.total > cur.total * config.weights.switch_ratio:
        return best.phase, "HIGHER_SCORE"
    return None, "HOLD"
