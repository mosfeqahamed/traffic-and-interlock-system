"""Application service: owns the actor registry, startup recovery and routing.

The transport layer (REST today, MQTT tomorrow) only ever calls this class.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from app.adapters.controller_sim import SimBehavior, SimulatedController
from app.adapters.repository import DuplicateEvent, Repository
from app.domain.config import JunctionConfig
from app.domain.errors import JunctionExists, JunctionNotFound
from app.domain.junction import Junction
from app.domain.messages import ControllerFeedback, OperatorCommand, TelemetryEvent

from .actor import JunctionActor
from .runtime import Clock, SnapshotBus, SystemClock
from .views import junction_view

log = logging.getLogger("interlock.service")


class InterlockService:
    def __init__(
        self,
        repo: Repository,
        controller: SimulatedController,
        clock: Clock | None = None,
        tick_interval: float = 0.25,
        seed_default_junction: bool = True,
    ):
        self.repo = repo
        self.controller = controller
        self.clock = clock or SystemClock()
        self.tick_interval = tick_interval
        self.seed_default_junction = seed_default_junction
        self.bus = SnapshotBus()
        self.actors: dict[str, JunctionActor] = {}
        self._create_lock: asyncio.Lock | None = None
        controller.bind(self._on_controller_feedback)

    # ---- lifecycle -----------------------------------------------------------
    async def start(self) -> None:
        self._create_lock = asyncio.Lock()
        if self.repo.is_sqlite and ":memory:" not in self.repo.url:
            db_path = self.repo.url.split("///", 1)[-1]
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(self.repo.init_schema)
        stored = await asyncio.to_thread(self.repo.load_all)
        for sj in stored:
            actor = self._make_actor(Junction(sj.config, sj.state), sj.version)
            await actor.start(self.tick_interval)
            # Crash recovery runs through the actor like any other message.
            await actor.call("recover")
            log.info("recovered junction %s (mode=%s)", sj.config.junction_id, actor.junction.state.mode)
        if not stored and self.seed_default_junction:
            await self.create_junction(JunctionConfig("A", "Junction A"))

    async def stop(self) -> None:
        for actor in self.actors.values():
            await actor.stop()
        self.actors.clear()
        await asyncio.to_thread(self.repo.dispose)

    def _make_actor(self, junction: Junction, version: int) -> JunctionActor:
        actor = JunctionActor(junction, version, self.repo, self.controller, self.clock, self._publish)
        self.actors[junction.config.junction_id] = actor
        return actor

    # ---- junction management ------------------------------------------------
    async def create_junction(self, config: JunctionConfig) -> dict:
        assert self._create_lock is not None, "service not started"
        async with self._create_lock:
            if config.junction_id in self.actors:
                raise JunctionExists(f"junction {config.junction_id} already exists")
            junction = Junction.create(config, self.clock.now())  # validates config
            commands, audit = junction.drain()
            try:
                version = await asyncio.to_thread(self.repo.insert_junction, config, junction.state, audit)
            except DuplicateEvent as exc:
                raise JunctionExists(f"junction {config.junction_id} already exists") from exc
            actor = self._make_actor(junction, version)
            await actor.start(self.tick_interval)
            for c in commands:
                await self.controller.send(c)
        return self.view(config.junction_id)

    def actor(self, junction_id: str) -> JunctionActor:
        actor = self.actors.get(junction_id)
        if actor is None:
            raise JunctionNotFound(f"junction {junction_id} not found")
        return actor

    def view(self, junction_id: str) -> dict:
        actor = self.actor(junction_id)
        return junction_view(
            actor.junction, actor.version, self.controller.behavior(junction_id).to_dict(), self.clock.now()
        )

    def list_junctions(self) -> list[dict]:
        return [
            {
                "junction_id": a.junction_id,
                "name": a.junction.config.name,
                "mode": a.junction.state.mode.value,
                "approaches": [d.value for d in a.junction.config.approaches],
            }
            for a in self.actors.values()
        ]

    # ---- inputs (all serialized through the junction's actor) ---------------
    async def ingest(self, event: TelemetryEvent):
        return await self.actor(event.junction_id).call("telemetry", event)

    async def command(self, junction_id: str, cmd: OperatorCommand):
        return await self.actor(junction_id).call("command", cmd)

    async def controller_feedback(self, junction_id: str, fb: ControllerFeedback, delay_ms: int = 0):
        actor = self.actor(junction_id)
        if delay_ms > 0:
            # Delayed ACK simulation: delivered later on the event loop, never via sleep().
            self.controller.schedule(junction_id, fb, delay_ms)
            return None
        return await actor.call("feedback", fb)

    def set_simulator(self, junction_id: str, behavior: SimBehavior) -> dict:
        self.actor(junction_id)
        self.controller.set_behavior(junction_id, behavior)
        self._publish(junction_id)
        return behavior.to_dict()

    async def history(self, junction_id: str, **filters) -> list[dict]:
        self.actor(junction_id)
        return await asyncio.to_thread(self.repo.history, junction_id, **filters)

    async def event_types(self, junction_id: str) -> list[str]:
        self.actor(junction_id)
        return await asyncio.to_thread(self.repo.event_types, junction_id)

    # ---- callbacks ------------------------------------------------------------
    def _on_controller_feedback(self, junction_id: str, fb: ControllerFeedback) -> None:
        actor = self.actors.get(junction_id)
        if actor is not None:
            actor.post("feedback", fb)

    def _publish(self, junction_id: str) -> None:
        if self.bus.subscriber_count(junction_id):
            self.bus.publish(junction_id, self.view(junction_id))
