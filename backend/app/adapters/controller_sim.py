"""Simulated PLC / signal controller adapter.

The engine talks to controllers only through ``ControllerPort.send``. A real
deployment would replace this class with a Modbus/OPC-UA/MQTT adapter; the
domain and engine would not change.

Behaviour modes (per junction, switchable at runtime for demos):
  AUTO_ACK    ACK every command after ``latency_ms``
  MANUAL_ACK  never answer; an operator answers via POST /api/controller/ack
  AUTO_NACK   NACK every command after ``latency_ms``
  OFFLINE     silently drop commands (engine detects the ACK timeout)
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from app.domain.messages import ControllerCommand, ControllerFeedback
from app.domain.types import FeedbackResult


class SimMode(StrEnum):
    AUTO_ACK = "AUTO_ACK"
    MANUAL_ACK = "MANUAL_ACK"
    AUTO_NACK = "AUTO_NACK"
    OFFLINE = "OFFLINE"


@dataclass
class SimBehavior:
    mode: SimMode = SimMode.AUTO_ACK
    latency_ms: int = 150

    def to_dict(self) -> dict:
        return {"mode": self.mode.value, "latency_ms": self.latency_ms}


FeedbackSink = Callable[[str, ControllerFeedback], None]


class SimulatedController:
    def __init__(self, default: SimBehavior | None = None):
        self._default = default or SimBehavior()
        self._behaviors: dict[str, SimBehavior] = {}
        self._last_command: dict[str, ControllerCommand] = {}
        self._sink: FeedbackSink | None = None

    def bind(self, sink: FeedbackSink) -> None:
        self._sink = sink

    def behavior(self, junction_id: str) -> SimBehavior:
        return self._behaviors.setdefault(junction_id, SimBehavior(self._default.mode, self._default.latency_ms))

    def set_behavior(self, junction_id: str, behavior: SimBehavior) -> None:
        self._behaviors[junction_id] = behavior

    def last_command(self, junction_id: str) -> ControllerCommand | None:
        return self._last_command.get(junction_id)

    async def send(self, cmd: ControllerCommand) -> None:
        """Non-blocking: replies are scheduled on the loop, never awaited inline."""
        self._last_command[cmd.junction_id] = cmd
        b = self.behavior(cmd.junction_id)
        if b.mode == SimMode.AUTO_ACK:
            self.schedule(cmd.junction_id, ControllerFeedback(FeedbackResult.ACK, cmd.command_id), b.latency_ms)
        elif b.mode == SimMode.AUTO_NACK:
            self.schedule(cmd.junction_id, ControllerFeedback(FeedbackResult.NACK, cmd.command_id), b.latency_ms)
        # MANUAL_ACK / OFFLINE: no automatic reply.

    def schedule(self, junction_id: str, fb: ControllerFeedback, delay_ms: int) -> None:
        loop = asyncio.get_running_loop()
        loop.call_later(max(delay_ms, 0) / 1000.0, self._deliver, junction_id, fb)

    def _deliver(self, junction_id: str, fb: ControllerFeedback) -> None:
        if self._sink is not None:
            self._sink(junction_id, fb)
