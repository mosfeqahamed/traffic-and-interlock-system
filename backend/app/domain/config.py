"""Per-junction configuration. Junctions are data, never hardcoded."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from .errors import InvalidConfig
from .types import AXIS_EW, AXIS_NS, DIRECTION_ORDER, Direction

JUNCTION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
PHASE_NAME_RE = re.compile(r"^[A-Za-z0-9_]{1,16}$")

# Safety floors from the specification. Timings may be configured longer,
# never shorter.
MIN_YELLOW_S = 5.0
MIN_ALL_RED_S = 2.0


@dataclass(frozen=True)
class TimingConfig:
    yellow_s: float = 5.0
    all_red_s: float = 2.0
    min_green_s: float = 10.0
    max_green_s: float = 60.0
    starvation_s: float = 90.0
    ack_timeout_s: float = 3.0
    manual_default_s: float = 120.0
    manual_max_s: float = 300.0

    def validate(self) -> None:
        if self.yellow_s < MIN_YELLOW_S:
            raise InvalidConfig(f"yellow_s must be >= {MIN_YELLOW_S}")
        if self.all_red_s < MIN_ALL_RED_S:
            raise InvalidConfig(f"all_red_s must be >= {MIN_ALL_RED_S}")
        if self.min_green_s <= 0 or self.max_green_s < self.min_green_s:
            raise InvalidConfig("require 0 < min_green_s <= max_green_s")
        if self.starvation_s <= 0 or self.ack_timeout_s <= 0:
            raise InvalidConfig("starvation_s and ack_timeout_s must be > 0")
        if not (0 < self.manual_default_s <= self.manual_max_s):
            raise InvalidConfig("require 0 < manual_default_s <= manual_max_s")


@dataclass(frozen=True)
class ScoringWeights:
    """score(p) = queue*Q + priority*P + oldest_wait_s*W + starvation_boost (if starving)."""

    queue: float = 1.0
    priority: float = 2.0
    wait: float = 0.5
    starvation_boost: float = 1000.0
    switch_ratio: float = 1.2


DEFAULT_PHASES: tuple[tuple[str, tuple[Direction, ...]], ...] = (
    ("NS", (Direction.NORTH, Direction.SOUTH)),
    ("EW", (Direction.EAST, Direction.WEST)),
)


@dataclass(frozen=True)
class JunctionConfig:
    junction_id: str
    name: str
    # Ordered phases. Each phase is a set of approaches released together; the
    # order is also the deterministic tie-break order for the scheduler.
    phases: tuple[tuple[str, tuple[Direction, ...]], ...] = DEFAULT_PHASES
    timing: TimingConfig = field(default_factory=TimingConfig)
    weights: ScoringWeights = field(default_factory=ScoringWeights)

    # ---- derived lookups -------------------------------------------------
    @property
    def phase_names(self) -> tuple[str, ...]:
        return tuple(name for name, _ in self.phases)

    @property
    def approaches(self) -> tuple[Direction, ...]:
        served = {d for _, dirs in self.phases for d in dirs}
        return tuple(d for d in DIRECTION_ORDER if d in served)

    def directions_of(self, phase: str) -> tuple[Direction, ...]:
        for name, dirs in self.phases:
            if name == phase:
                return dirs
        raise KeyError(phase)

    def phase_of(self, direction: Direction) -> str | None:
        for name, dirs in self.phases:
            if direction in dirs:
                return name
        return None

    def phase_index(self, phase: str) -> int:
        return self.phase_names.index(phase)

    # ---- validation --------------------------------------------------------
    def validate(self) -> None:
        if not JUNCTION_ID_RE.match(self.junction_id):
            raise InvalidConfig("junction_id must match [A-Za-z0-9_-]{1,32}")
        if not self.name.strip():
            raise InvalidConfig("name must not be empty")
        if not self.phases:
            raise InvalidConfig("at least one phase is required")
        seen_names: set[str] = set()
        seen_dirs: set[Direction] = set()
        for name, dirs in self.phases:
            if not PHASE_NAME_RE.match(name):
                raise InvalidConfig(f"invalid phase name {name!r}")
            if name in seen_names:
                raise InvalidConfig(f"duplicate phase {name!r}")
            seen_names.add(name)
            if not dirs:
                raise InvalidConfig(f"phase {name!r} has no directions")
            dset = set(dirs)
            if len(dset) != len(dirs):
                raise InvalidConfig(f"phase {name!r} lists a direction twice")
            if dset & seen_dirs:
                raise InvalidConfig(f"direction assigned to more than one phase: {sorted(dset & seen_dirs)}")
            # Hard invariant #1: a phase may never release NS and EW together.
            if dset & AXIS_NS and dset & AXIS_EW:
                raise InvalidConfig(f"phase {name!r} mixes NORTH/SOUTH with EAST/WEST (conflicting greens)")
            seen_dirs |= dset
        self.timing.validate()

    # ---- serialization -----------------------------------------------------
    def to_dict(self) -> dict:
        return {
            "junction_id": self.junction_id,
            "name": self.name,
            "phases": [{"name": n, "directions": [d.value for d in dirs]} for n, dirs in self.phases],
            "timing": asdict(self.timing),
            "weights": asdict(self.weights),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "JunctionConfig":
        return cls(
            junction_id=data["junction_id"],
            name=data["name"],
            phases=tuple(
                (p["name"], tuple(Direction(d) for d in p["directions"])) for p in data["phases"]
            ),
            timing=TimingConfig(**data.get("timing", {})),
            weights=ScoringWeights(**data.get("weights", {})),
        )
