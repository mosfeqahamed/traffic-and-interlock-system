"""Framework-agnostic interlock domain: state machine, scheduling and safety invariants."""

from .config import JunctionConfig, ScoringWeights, TimingConfig
from .junction import Junction
from .state import JunctionState

__all__ = ["Junction", "JunctionConfig", "JunctionState", "ScoringWeights", "TimingConfig"]
