# Factory Floor Traffic & Bay Interlock System

This is an interlock controller for internal factory junctions shared by forklifts, trucks, employee vehicles and emergency vehicles. It has two parts:

- **Backend:** FastAPI, with a framework-agnostic Python domain engine.
- **Frontend:** a React operator console.

Junctions are configuration data. Junction A is created automatically, and Junctions B–D (or others) can be created from the API or the UI.

**Stack:**
- **Backend:** Python 3.12, FastAPI, SQLAlchemy, Neon PostgreSQL (SQLite for local fallback and tests).
- **Frontend:** React 19, TypeScript, TanStack Query, Vite.

## Running locally

```bash
# Backend: http://localhost:8000 (Swagger at /docs)
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
cp .env.example .env          # set DATABASE_URL to the Neon connection string
.venv/bin/uvicorn app.main:app --port 8000

# Frontend: http://localhost:5173
cd frontend
npm install
npm run dev

# Tests (use a temporary SQLite file, never the real database)
cd backend && .venv/bin/python -m pytest
```

If `DATABASE_URL` is not set, the backend uses a local SQLite file at `backend/data/interlock.db`.

## Deployment (Render)

[render.yaml](render.yaml) is a Render Blueprint that creates two services:

- **API:** a Python web service in the `ohio` region, next to the Neon database in us-east-2.
- **Console:** a static site.

To deploy, choose **New → Blueprint** in Render, select this repository, and paste the Neon connection string when Render asks for `DATABASE_URL`. The API must run as a **single instance with one worker**, because the junction actors live in memory (see section 1).

## API

Swagger UI is at `/docs`. Example requests for every endpoint are in [api/requests.http](api/requests.http).

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/api/telemetry/events` | Ingest `VEHICLE_ARRIVED` / `VEHICLE_CLEARED`. Idempotent by `event_id`. |
| `POST` | `/api/junctions` | Create and configure a junction |
| `GET` | `/api/junctions`, `/api/junctions/:id` | List junctions, or get the live state of one |
| `POST` | `/api/junctions/:id/commands` | `MANUAL_GREEN_REQUEST`, `RETURN_TO_AUTOMATIC` |
| `GET` | `/api/junctions/:id/history` | Audit log, filterable by `event_type`, `direction`, `mode`, `since`, `until` |
| `GET` | `/api/junctions/:id/stream` | Live updates (Server-Sent Events) |
| `POST` | `/api/controller/ack` | Simulate PLC feedback: `ACK`, `NACK`, `OFFLINE`, `delay_ms` |
| `PUT` | `/api/controller/:id/behavior` | Simulator mode: auto-ACK, manual, auto-NACK, silent |

Errors return `{"error": {"code", "message"}}`. The status codes are 422 for invalid input, 409 for a rejected command, and 404 for an unknown junction.

---

## 1. Architecture & Concurrency Strategy

**Layers**

- **Transport layer** (`backend/app/api`): REST endpoints and request validation only. No business logic.
- **Domain engine** (`backend/app/domain`): the state machine, scheduler and safety invariants, in pure Python. It has no FastAPI or database imports. Every input receives the current time as a parameter, and outputs (controller commands, audit records) are returned rather than executed. This makes it testable with a fake clock.
- **Persistence layer** (`backend/app/adapters/repository.py`): Neon PostgreSQL. Tables:
  - `junctions`: state and a version number.
  - `processed_events`: idempotency keys.
  - `audit_log`: append-only, enforced by a database trigger that rejects UPDATE and DELETE.
- **Controller adapter** (`backend/app/adapters/controller_sim.py`): a simulated PLC that can acknowledge (ACK), refuse (NACK), stay silent, or report OFFLINE.

**Concurrency: one actor per junction**

Every input for a junction goes into that junction's queue and is processed **one at a time** by a single worker: telemetry, operator commands, controller feedback, timer ticks and crash recovery. The state machine is therefore never modified concurrently, even when requests arrive milliseconds apart. Different junctions run in parallel.

For each message, the actor:
1. Applies the message to the domain engine.
2. Saves the new state, the audit rows and the idempotency key in **one database transaction**, with a version check as extra protection.
3. Sends controller commands **only after** that save succeeds. If anything fails, the in-memory state is rolled back and no command is sent.

Each message is evaluated at the time it **arrived**, and the ACK timeout starts when the command is actually sent. A slow database therefore cannot make an on-time ACK look late. Request handlers never call `sleep()`: timers are deadlines saved in the junction state, and a periodic tick checks them.

**How the safety invariants are enforced**

| Invariant | Enforcement |
|---|---|
| No conflicting greens | Signal states are only ever built from the current stage and phase, and a phase can never contain both an NS and an EW approach. Every commanded state, and every state the controller reports, is checked. A reported conflict triggers FAIL_SAFE. |
| GREEN → YELLOW (5s) → ALL_RED (2s) → GREEN | Every command passes through one transition guard. GREEN is only reachable from an ALL_RED that the controller has confirmed for at least 2s, and GREEN can never be forced. Clearance times can be configured longer, never shorter. |
| No direct state writes | The API only accepts intents. There is no field or endpoint that sets a signal. |
| Desired vs actual | `desired` is set when a command is sent. `actual` changes only when the matching ACK arrives. A NACK, a timeout or a mismatch puts the junction in DEGRADED. |

A property-based test runs hundreds of random event sequences and checks these invariants after every step.

## 2. Scheduling & State Machine

**Transition rules**

`GREEN(p)` → `YELLOW(p)` (5s) → `ALL_RED` (2s) → `GREEN(q)`

- Each stage's timer starts when the controller **confirms** that stage (ACK), not when the command is sent.
- When there is no demand, the junction rests in ALL_RED at startup, or stays in its current green.

**Modes**, in order of precedence: `FAIL_SAFE` > `DEGRADED` > `EMERGENCY` > `MANUAL` > `AUTOMATIC`

**Scoring formula** (used in AUTOMATIC mode)

```
score(phase) = 1.0 × queue_size
             + 2.0 × sum of vehicle priorities     (TRUCK=3, FORKLIFT=2, EMPLOYEE_VEHICLE=1)
             + 0.5 × oldest wait time in seconds
             + 1000 if the phase has waited more than 90s   (starvation protection)
```

A green phase ends after at least 10s (minimum green) when one of the following is true:
- its own queue is empty and another phase has waiting vehicles
- another phase is starving
- the green has lasted 60s (maximum green)
- another phase scores more than 1.2× the current one

Ties go to the phase listed first in the configuration, so the scheduler is deterministic. Emergency vehicles don't take part in scoring; they trigger preemption.

**Policies**

- **Emergency vehicle:** the current green immediately goes YELLOW → ALL_RED → GREEN for the emergency direction. Minimum green is skipped, but the clearance never is. The emergency green is held until the vehicle clears. Multiple emergencies are served first come, first served.
- **Emergency during MANUAL mode:** the emergency takes over. The manual override is suspended rather than cancelled, and it resumes afterwards if it hasn't expired. Manual requests during an emergency are rejected with `409 EMERGENCY_ACTIVE`.
- **Conflicting operator commands:**
  - While a manual change to one phase is still in progress, a request for a different phase is rejected with `409 TRANSITION_IN_PROGRESS`.
  - Once the signals settle, the latest request wins, and the audit log records which override it replaced.
- **Manual override expiration:** the default duration is 120s and the maximum is 300s. When an override expires, the junction returns to AUTOMATIC on its own. `RETURN_TO_AUTOMATIC` ends it early.
- **Faults:**
  - **DEGRADED:** a NACK, an ACK timeout (3s) or a desired/actual mismatch. The junction clears safely to ALL_RED.
  - **FAIL_SAFE:** a second failure, a controller reporting OFFLINE, or a controller reporting conflicting greens. The junction holds ALL_RED.
  - **Recovery:** only an operator can recover the junction, with `RETURN_TO_AUTOMATIC`.

## 3. Crash Recovery Protocol

**What is saved:** after every message, the full junction state is saved in the same transaction as its audit rows. That state includes the mode, stage, desired and actual signals, any pending controller command, queues, manual override, emergencies and fault. Commands are sent to the controller only after this save, so the database always knows about any command that may have reached the PLC.

**On restart**, each junction runs a recovery step before handling anything else:
1. It logs `RECOVERY_STARTED`.
2. If a command was in flight, nobody knows whether it executed, so the actual signals are marked `UNKNOWN`.
3. It clears safely from whatever might be showing: YELLOW for any phase that may be green, then ALL_RED. It never jumps to a new green.
4. Once the controller confirms ALL_RED and 2s have passed, normal operation resumes with the saved queues, manual override and emergencies.

If the junction was in FAIL_SAFE, it stays there until an operator resets it. A real PLC should also have its own hardware conflict monitor, and should fall back to all-red if it loses contact with this backend.

## 4. Assumptions / Questions / Requirement Issues

1. **Telemetry fields:** the spec's event fields don't include `junction_id` or `direction`, but both are needed to place a vehicle in a queue. I added them. `direction` is required for arrivals and optional for clearances.
2. **Scope of `sequence_no`:** I assumed it is per `vehicle_id`.
   - An older or equal sequence number is ignored as STALE.
   - A clearance that arrives before its arrival is ignored, and the late arrival then counts as stale.
   - Together these mean queues never go below 0.
3. **"NORTH+SOUTH and EAST+WEST":** I read this as two groups that conflict with each other. Phases are configurable per junction, for example one direction at a time for narrow corridors.
4. **Clearance timing:** clearance times are measured from the controller's ACK, so the physical yellow is always at least 5s.
5. **Emergency during a fault:** it is recorded, but the junction stays ALL_RED, because the controller can't be trusted. *To confirm with plant safety.*
6. **Fault recovery is manual, by design:** safety is preferred over availability.
7. **Wait times use the server's clock,** not the device timestamp, to avoid clock differences between sensors.
8. **Operator identity is not authenticated:** `operator_id` is self-declared. A production system needs authentication and role-based permissions, and the simulator endpoints must not be public.

## 5. Implementation Status & Next Steps

**Completed**
- Every backend requirement: telemetry ingestion (validation, duplicate detection, out-of-order handling), scheduling, emergency preemption, manual override, desired/actual tracking with DEGRADED and FAIL_SAFE, concurrency control, the controller and audit APIs, junction creation, and persistence with crash recovery.
- Every frontend requirement:
  - a live intersection view (desired vs actual signals, queues, mode, controller status), updated in real time over SSE with a polling fallback
  - simulation controls and the concurrent stress-test button
  - the filterable audit log and junction switching/creation
  - loading, disabled and error states
- 55 automated tests: domain unit tests, a property-based safety test, and end-to-end API tests including concurrency and restart persistence.

**Not done / next steps**
- MQTT transport (the bonus item)
- Authentication and authorization for operators
- Automated frontend tests
- Database migrations (Alembic) and cleanup of old idempotency keys
- Running more than one backend instance, using one owner process per junction

## 6. AI / Tool Usage

- **My role:** I studied the requirements, reviewed and approved the system design and all of the safety, scheduling and override policies, and made the key decisions on the database (Neon PostgreSQL) and deployment (Render). I directed and reviewed the implementation throughout.
- **Claude Code (Anthropic):** used to implement the backend, frontend and tests, to write the documentation, and to run the tests and end-to-end checks.
