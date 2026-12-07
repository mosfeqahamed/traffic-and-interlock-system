"""Small runtime utilities: clock and snapshot pub/sub for live updates."""

from __future__ import annotations

import asyncio
import time
from collections import defaultdict
from typing import Protocol


class Clock(Protocol):
    def now(self) -> float: ...


class SystemClock:
    """Wall-clock seconds. Wall clock (not monotonic) so persisted deadlines survive restarts."""

    def now(self) -> float:
        return time.time()


class SnapshotBus:
    """Fan-out of junction snapshots to SSE subscribers. Slow consumers drop old frames."""

    def __init__(self) -> None:
        self._subs: dict[str, set[asyncio.Queue]] = defaultdict(set)

    def subscribe(self, junction_id: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=4)
        self._subs[junction_id].add(q)
        return q

    def unsubscribe(self, junction_id: str, q: asyncio.Queue) -> None:
        self._subs[junction_id].discard(q)

    def publish(self, junction_id: str, payload: dict) -> None:
        for q in list(self._subs.get(junction_id, ())):
            if q.full():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:  # pragma: no cover
                    pass
            q.put_nowait(payload)

    def subscriber_count(self, junction_id: str) -> int:
        return len(self._subs.get(junction_id, ()))
