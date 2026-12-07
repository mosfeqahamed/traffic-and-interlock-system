"""Regression: a slow (remote) database must not cause false ACK timeouts.

With Neon far away, each commit took ~1.7s. An ACK that arrived 150ms after the
command was queued behind a telemetry burst; those messages were evaluated at
*processing* time, past the 3s deadline, and pushed the junction into a fault.
Messages are now evaluated at arrival time and the deadline starts at dispatch.
"""

import asyncio
import time

from app.adapters.controller_sim import SimBehavior, SimulatedController
from app.adapters.repository import Repository
from app.domain.messages import TelemetryEvent
from app.domain.types import Direction, TelemetryType, VehicleType
from app.engine.service import InterlockService


class SlowRepository(Repository):
    def commit(self, *args, **kwargs):
        time.sleep(0.4)  # runs in a worker thread, like real network latency
        return super().commit(*args, **kwargs)


def test_slow_commits_do_not_cause_false_ack_timeouts(tmp_path):
    async def scenario():
        svc = InterlockService(
            SlowRepository(f"sqlite:///{tmp_path / 'slow.db'}"),
            SimulatedController(SimBehavior(latency_ms=50)),
            tick_interval=0.05,
        )
        await svc.start()
        try:
            await asyncio.sleep(3)  # initial ALL_RED confirmed and held >= 2s
            events = [
                TelemetryEvent(f"e{i}", TelemetryType.VEHICLE_ARRIVED, "A", f"v{i}", VehicleType.FORKLIFT, 1, "t", Direction.NORTH)
                for i in range(10)  # 10 x 0.4s = 4s of backlog > 3s ACK timeout
            ]
            await asyncio.gather(*(svc.ingest(e) for e in events))
            await asyncio.sleep(1.5)
            view = svc.view("A")
            timeouts = await svc.history("A", event_types=["CONTROLLER_TIMEOUT", "FAULT_ENTERED"])
            return view, timeouts
        finally:
            await svc.stop()

    view, faults = asyncio.run(scenario())
    assert faults == [], faults
    assert view["mode"] == "AUTOMATIC"
    assert view["actual_signals"]["NORTH"] == "GREEN"
