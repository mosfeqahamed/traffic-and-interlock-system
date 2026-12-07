"""REST + SSE endpoints. Handlers validate, delegate to the service and await
the junction actor's result - no business logic and no blocking calls here."""

from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Query, Request
from fastapi.responses import StreamingResponse

from app.adapters.controller_sim import SimBehavior
from app.domain.types import Direction, Mode
from app.engine.service import InterlockService

from .schemas import (
    CommandIn,
    CommandResultOut,
    ControllerAckIn,
    ControllerAckOut,
    JunctionCreateIn,
    SimBehaviorIn,
    TelemetryEventIn,
    TelemetryResultOut,
)

router = APIRouter(prefix="/api")


def svc(request: Request) -> InterlockService:
    return request.app.state.service


@router.get("/health", tags=["system"])
async def health(request: Request):
    s = svc(request)
    return {
        "status": "ok",
        "database": s.repo.engine.dialect.name,  # "postgresql" (Neon) or "sqlite"
        "junctions": len(s.actors),
        "actors": {
            jid: {"processed_messages": a.processed_messages, "max_queue_depth": a.max_queue_depth}
            for jid, a in s.actors.items()
        },
    }


# ---- telemetry --------------------------------------------------------------
@router.post("/telemetry/events", response_model=TelemetryResultOut, tags=["telemetry"])
async def ingest_event(body: TelemetryEventIn, request: Request):
    """Idempotent by event_id. Outcome: ACCEPTED | DUPLICATE | STALE | IGNORED."""
    result = await svc(request).ingest(body.to_domain())
    return TelemetryResultOut(event_id=body.event_id, outcome=result.outcome.value, message=result.message)


# ---- junctions --------------------------------------------------------------
@router.get("/junctions", tags=["junctions"])
async def list_junctions(request: Request):
    return svc(request).list_junctions()


@router.post("/junctions", status_code=201, tags=["junctions"])
async def create_junction(body: JunctionCreateIn, request: Request):
    return await svc(request).create_junction(body.to_domain())


@router.get("/junctions/{junction_id}", tags=["junctions"])
async def get_junction(junction_id: str, request: Request):
    return svc(request).view(junction_id)


@router.post("/junctions/{junction_id}/commands", response_model=CommandResultOut, tags=["junctions"])
async def submit_command(junction_id: str, body: CommandIn, request: Request):
    """Operator intents: MANUAL_GREEN_REQUEST, RETURN_TO_AUTOMATIC (also resets faults)."""
    result = await svc(request).command(junction_id, body.to_domain())
    return CommandResultOut(accepted=result.accepted, message=result.message, mode=result.mode)


@router.get("/junctions/{junction_id}/history", tags=["audit"])
async def history(
    junction_id: str,
    request: Request,
    event_type: str | None = Query(None, description="Comma-separated event types"),
    direction: Direction | None = None,
    mode: Mode | None = None,
    since: float | None = Query(None, description="Unix seconds"),
    until: float | None = Query(None, description="Unix seconds"),
    before_id: int | None = Query(None, description="Pagination cursor (id of last row seen)"),
    limit: int = Query(100, ge=1, le=500),
):
    types = [t.strip() for t in event_type.split(",") if t.strip()] if event_type else None
    items = await svc(request).history(
        junction_id,
        event_types=types,
        direction=direction.value if direction else None,
        mode=mode.value if mode else None,
        since=since,
        until=until,
        before_id=before_id,
        limit=limit,
    )
    return {"items": items, "next_before_id": items[-1]["id"] if len(items) == limit else None}


@router.get("/junctions/{junction_id}/history/event-types", tags=["audit"])
async def history_event_types(junction_id: str, request: Request):
    return await svc(request).event_types(junction_id)


@router.get("/junctions/{junction_id}/stream", tags=["junctions"])
async def stream(junction_id: str, request: Request):
    """Server-Sent Events: a `snapshot` frame on every state change (and at least every second)."""
    s = svc(request)
    first = s.view(junction_id)  # raises 404 before the stream starts
    queue = s.bus.subscribe(junction_id)

    async def frames():
        try:
            yield f"event: snapshot\ndata: {json.dumps(first)}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    payload = await asyncio.wait_for(queue.get(), timeout=15)
                    yield f"event: snapshot\ndata: {json.dumps(payload)}\n\n"
                except TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            s.bus.unsubscribe(junction_id, queue)

    return StreamingResponse(
        frames(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ---- controller simulation ----------------------------------------------------
@router.post("/controller/ack", response_model=ControllerAckOut, tags=["controller"])
async def controller_ack(body: ControllerAckIn, request: Request):
    """Simulate PLC feedback: ACK, NACK, OFFLINE; `delay_ms` > 0 delivers it later."""
    out = await svc(request).controller_feedback(body.junction_id, body.to_domain(), body.delay_ms)
    if out is None:
        return ControllerAckOut(
            junction_id=body.junction_id, scheduled=True, message=f"{body.result.value} scheduled in {body.delay_ms}ms"
        )
    return ControllerAckOut(
        junction_id=body.junction_id, scheduled=False, applied=out.applied, command_id=out.command_id, message=out.message
    )


@router.get("/controller/{junction_id}/behavior", tags=["controller"])
async def get_sim_behavior(junction_id: str, request: Request):
    s = svc(request)
    s.actor(junction_id)
    return s.controller.behavior(junction_id).to_dict()


@router.put("/controller/{junction_id}/behavior", tags=["controller"])
async def set_sim_behavior(junction_id: str, body: SimBehaviorIn, request: Request):
    return svc(request).set_simulator(junction_id, SimBehavior(body.mode, body.latency_ms))
