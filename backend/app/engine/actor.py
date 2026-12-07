"""Per-junction actor: the concurrency boundary.

Every input for a junction - telemetry, operator commands, controller
feedback, timer ticks, crash recovery - becomes a message on this actor's
asyncio.Queue and is processed strictly one at a time by a single consumer
task. The domain object is therefore never touched concurrently, regardless
of how many HTTP requests arrive in the same millisecond.

Per message:
  1. snapshot state (for rollback)
  2. apply message to the pure domain Junction
  3. persist state + audit + idempotency marker in ONE transaction
     (optimistic version check as defence in depth)
  4. only after the commit succeeds: send controller commands, publish snapshot

If anything fails before the commit, in-memory state is rolled back and no
controller command is sent (write-ahead: we never command a state we have
not durably recorded as desired).
"""

from __future__ import annotations

import asyncio
import copy
import logging
from typing import Any

from app.adapters.repository import DuplicateEvent, ProcessedMarker, Repository
from app.domain.errors import DomainError
from app.domain.junction import Junction
from app.domain.messages import AuditRecord, CommandResult, OperatorCommand, TelemetryEvent, TelemetryResult
from app.domain.types import TelemetryOutcome

from .runtime import Clock

log = logging.getLogger("interlock.actor")


class JunctionActor:
    def __init__(self, junction: Junction, version: int, repo: Repository, controller, clock: Clock, on_change):
        self.junction = junction
        self.version = version
        self._repo = repo
        self._controller = controller
        self._clock = clock
        self._on_change = on_change
        # (kind, payload, reply future, received_at)
        self._queue: asyncio.Queue[tuple[str, Any, asyncio.Future | None, float]] = asyncio.Queue()
        self._tick_queued = False
        self._last_publish = 0.0
        self._tasks: list[asyncio.Task] = []
        self.processed_messages = 0
        self.max_queue_depth = 0

    @property
    def junction_id(self) -> str:
        return self.junction.config.junction_id

    # ---- lifecycle ----------------------------------------------------------
    async def start(self, tick_interval: float) -> None:
        self._tasks = [
            asyncio.create_task(self._run(), name=f"actor:{self.junction_id}"),
            asyncio.create_task(self._tick_loop(tick_interval), name=f"ticker:{self.junction_id}"),
        ]

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    # ---- mailbox ------------------------------------------------------------
    async def call(self, kind: str, payload: Any = None) -> Any:
        """Enqueue and await the result. Never blocks the event loop."""
        fut = asyncio.get_running_loop().create_future()
        self._enqueue(kind, payload, fut)
        return await fut

    def post(self, kind: str, payload: Any = None) -> None:
        """Fire-and-forget (ticks, asynchronous controller feedback)."""
        self._enqueue(kind, payload, None)

    def _enqueue(self, kind: str, payload: Any, fut: asyncio.Future | None) -> None:
        # Stamp arrival time: the domain evaluates every message "as of" when it
        # arrived, so queueing delay (e.g. slow remote DB commits) can never make an
        # ACK that arrived in time look late.
        self._queue.put_nowait((kind, payload, fut, self._clock.now()))
        self.max_queue_depth = max(self.max_queue_depth, self._queue.qsize())

    async def _tick_loop(self, interval: float) -> None:
        # Timers are deadlines stored in junction state; this loop only nudges the
        # actor to re-evaluate them. At most one tick is ever queued.
        while True:
            await asyncio.sleep(interval)
            if not self._tick_queued:
                self._tick_queued = True
                self.post("tick")

    async def _run(self) -> None:
        while True:
            kind, payload, fut, received_at = await self._queue.get()
            try:
                result = await self._process(kind, payload, received_at)
            except Exception as exc:  # noqa: BLE001 - must keep the actor alive
                if fut is not None and not fut.done():
                    fut.set_exception(exc)
                elif not isinstance(exc, DomainError):
                    log.exception("junction %s: unhandled error processing %s", self.junction_id, kind)
            else:
                if fut is not None and not fut.done():
                    fut.set_result(result)
            finally:
                self.processed_messages += 1

    # ---- processing ---------------------------------------------------------
    async def _process(self, kind: str, payload: Any, received_at: float) -> Any:
        if kind == "tick":
            self._tick_queued = False
        j = self.junction
        # FIFO + arrival timestamps => `now` is monotonic and every message is judged
        # at the moment it arrived, not when the actor got round to it.
        now = received_at
        before_dict = j.state.to_dict()
        rollback = copy.deepcopy(j.state)
        marker: ProcessedMarker | None = None
        result: Any = None
        try:
            # Idempotency: no separate "already processed?" query (one fewer DB round
            # trip, which matters on hosted Postgres). The marker INSERT inside the
            # commit hits the primary key on a duplicate -> DuplicateEvent -> the
            # in-memory change is rolled back below. Atomic and race-free.
            if kind == "telemetry":
                ev: TelemetryEvent = payload
                result = j.ingest(ev, now)
                marker = ProcessedMarker(ev.event_id, "TELEMETRY", result.outcome.value)
            elif kind == "command":
                cmd: OperatorCommand = payload
                result = j.command(cmd, now)
                if cmd.command_id:
                    marker = ProcessedMarker(f"cmd:{cmd.command_id}", "COMMAND", "ACCEPTED")
            elif kind == "feedback":
                result = j.controller_feedback(payload, now)
            elif kind == "tick":
                j.tick(now)
            elif kind == "recover":
                j.recover(now)
            else:  # pragma: no cover
                raise ValueError(f"unknown message kind {kind}")

            commands, audit = j.drain()
            after_dict = j.state.to_dict()
            changed = after_dict != before_dict
            if changed or audit or marker:
                self.version = await asyncio.to_thread(
                    self._repo.commit,
                    self.junction_id,
                    self.version,
                    after_dict if changed else None,
                    j.state.mode.value,
                    audit,
                    marker,
                )
        except DuplicateEvent:
            self._rollback(rollback)
            if kind == "telemetry":
                return await self._duplicate_telemetry(payload, now)
            return CommandResult(True, "duplicate command_id: already applied, ignored", j.state.mode.value)
        except DomainError as exc:
            self._rollback(rollback)
            await self._audit_rejection(kind, payload, exc, now)
            raise
        except Exception:
            self._rollback(rollback)
            raise

        # Durable: now perform side effects.
        for c in commands:
            await self._controller.send(c)
            # The ACK deadline runs from the real dispatch, not from when the
            # decision was made (which precedes the DB commit).
            j.mark_dispatched(c.command_id, self._clock.now())
        if changed or kind != "tick" or now - self._last_publish >= 1.0:
            self._last_publish = now
            self._on_change(self.junction_id)
        return result

    def _rollback(self, state) -> None:
        self.junction.state = state
        self.junction.drain()

    async def _duplicate_telemetry(self, ev: TelemetryEvent, now: float) -> TelemetryResult:
        rec = AuditRecord(
            "TELEMETRY_DUPLICATE",
            now,
            self.junction.state.mode.value,
            direction=ev.direction.value if ev.direction else None,
            directions=(ev.direction.value,) if ev.direction else (),
            details={"event_id": ev.event_id, "vehicle_id": ev.vehicle_id},
        )
        await asyncio.to_thread(self._repo.append_audit, self.junction_id, [rec])
        return TelemetryResult(TelemetryOutcome.DUPLICATE, "event_id already processed")

    async def _audit_rejection(self, kind: str, payload: Any, exc: DomainError, now: float) -> None:
        details: dict = {"code": exc.code, "message": exc.message}
        if kind == "command":
            details |= {"command_type": payload.command_type.value, "operator_id": payload.operator_id, "phase": payload.phase,
                        "direction": payload.direction.value if payload.direction else None}
        elif kind == "telemetry":
            details |= {"event_id": payload.event_id, "vehicle_id": payload.vehicle_id}
        rec = AuditRecord(f"{kind.upper()}_REJECTED", now, self.junction.state.mode.value, details=details)
        try:
            await asyncio.to_thread(self._repo.append_audit, self.junction_id, [rec])
        except Exception:  # pragma: no cover
            log.exception("failed to audit rejection")
