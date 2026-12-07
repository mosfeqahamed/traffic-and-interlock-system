"""Persistence adapter (SQLAlchemy Core; SQLite by default, Postgres-compatible schema).

All methods are synchronous and are called from the junction actor through
``asyncio.to_thread`` so the event loop never blocks on disk I/O.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass

from sqlalchemy import (
    Column,
    Float,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    and_,
    create_engine,
    event,
    insert,
    select,
    text,
    update,
)
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from app.domain.config import JunctionConfig
from app.domain.messages import AuditRecord
from app.domain.state import JunctionState

metadata = MetaData()

junctions = Table(
    "junctions",
    metadata,
    Column("junction_id", String(32), primary_key=True),
    Column("name", String(128), nullable=False),
    Column("config_json", Text, nullable=False),
    Column("state_json", Text, nullable=False),
    Column("mode", String(16), nullable=False),
    Column("version", Integer, nullable=False),  # optimistic lock
    Column("created_at", Float, nullable=False),
    Column("updated_at", Float, nullable=False),
)

processed_events = Table(
    "processed_events",
    metadata,
    Column("event_id", String(128), primary_key=True),  # idempotency key
    Column("junction_id", String(32), nullable=False),
    Column("kind", String(16), nullable=False),
    Column("outcome", String(32), nullable=False),
    Column("processed_at", Float, nullable=False),
)

audit_log = Table(
    "audit_log",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("junction_id", String(32), nullable=False, index=True),
    Column("at", Float, nullable=False),
    Column("event_type", String(64), nullable=False, index=True),
    Column("mode", String(16), nullable=False),
    Column("direction", String(8)),
    Column("phase", String(16)),
    Column("directions", String(64), nullable=False, default=""),  # ",NORTH,SOUTH," for LIKE filtering
    Column("details_json", Text, nullable=False),
)

SQLITE_IMMUTABILITY_TRIGGERS = [
    """CREATE TRIGGER IF NOT EXISTS audit_log_no_update BEFORE UPDATE ON audit_log
       BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;""",
    """CREATE TRIGGER IF NOT EXISTS audit_log_no_delete BEFORE DELETE ON audit_log
       BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;""",
]

POSTGRES_IMMUTABILITY_TRIGGERS = [
    """CREATE OR REPLACE FUNCTION audit_log_append_only() RETURNS trigger AS $$
       BEGIN RAISE EXCEPTION 'audit_log is append-only'; END;
       $$ LANGUAGE plpgsql""",
    "DROP TRIGGER IF EXISTS audit_log_no_modify ON audit_log",
    """CREATE TRIGGER audit_log_no_modify BEFORE UPDATE OR DELETE ON audit_log
       FOR EACH ROW EXECUTE FUNCTION audit_log_append_only()""",
]


def normalize_database_url(url: str) -> str:
    """Neon/Render/Heroku hand out ``postgres://`` or ``postgresql://`` URLs;
    SQLAlchemy needs an explicit driver. We use psycopg 3."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


class ConcurrencyConflict(Exception):
    """Optimistic-lock failure: someone else wrote this junction (defence in depth)."""


class DuplicateEvent(Exception):
    """The idempotency key was already recorded (e.g. same event_id sent to two junctions)."""


@dataclass(frozen=True)
class StoredJunction:
    config: JunctionConfig
    state: JunctionState
    version: int


@dataclass(frozen=True)
class ProcessedMarker:
    event_id: str
    kind: str  # TELEMETRY | COMMAND
    outcome: str


class Repository:
    def __init__(self, url: str):
        url = normalize_database_url(url)
        self.url = url
        is_sqlite = url.startswith("sqlite")
        self.is_postgres = url.startswith("postgresql")
        if is_sqlite:
            connect_args: dict = {"check_same_thread": False, "timeout": 10}
        elif self.is_postgres:
            # prepare_threshold=None: no server-side prepared statements, so Neon's
            # PgBouncer ("-pooler") endpoint works in transaction pooling mode.
            connect_args = {"prepare_threshold": None, "connect_timeout": 15}
        else:
            connect_args = {}
        self.engine: Engine = create_engine(
            url,
            future=True,
            # Neon suspends idle computes and drops connections: test before use.
            pool_pre_ping=True,
            pool_recycle=300,
            connect_args=connect_args,
        )
        self.is_sqlite = is_sqlite
        if is_sqlite:

            @event.listens_for(self.engine, "connect")
            def _pragmas(dbapi_conn, _):  # pragma: no cover - trivial
                cur = dbapi_conn.cursor()
                cur.execute("PRAGMA journal_mode=WAL")
                cur.execute("PRAGMA synchronous=NORMAL")
                cur.execute("PRAGMA busy_timeout=10000")
                cur.close()

    # ---- schema -----------------------------------------------------------
    def init_schema(self) -> None:
        metadata.create_all(self.engine)
        ddls = SQLITE_IMMUTABILITY_TRIGGERS if self.is_sqlite else POSTGRES_IMMUTABILITY_TRIGGERS if self.is_postgres else []
        if ddls:
            with self.engine.begin() as conn:
                for ddl in ddls:
                    conn.execute(text(ddl))

    def drop_schema_for_tests(self) -> None:
        """Test helper only (never called by the application)."""
        metadata.drop_all(self.engine)

    def dispose(self) -> None:
        self.engine.dispose()

    # ---- junctions --------------------------------------------------------
    def insert_junction(self, config: JunctionConfig, state: JunctionState, audit: list[AuditRecord]) -> int:
        now = time.time()
        with self.engine.begin() as conn:
            try:
                conn.execute(
                    insert(junctions).values(
                        junction_id=config.junction_id,
                        name=config.name,
                        config_json=json.dumps(config.to_dict()),
                        state_json=json.dumps(state.to_dict()),
                        mode=state.mode.value,
                        version=1,
                        created_at=now,
                        updated_at=now,
                    )
                )
            except IntegrityError as exc:
                raise DuplicateEvent(config.junction_id) from exc
            self._append_audit(conn, config.junction_id, audit)
        return 1

    def load_all(self) -> list[StoredJunction]:
        with self.engine.connect() as conn:
            rows = conn.execute(select(junctions).order_by(junctions.c.created_at)).mappings().all()
        return [
            StoredJunction(
                JunctionConfig.from_dict(json.loads(r["config_json"])),
                JunctionState.from_dict(json.loads(r["state_json"])),
                r["version"],
            )
            for r in rows
        ]

    def commit(
        self,
        junction_id: str,
        expected_version: int,
        state: dict | None,
        mode: str,
        audit: list[AuditRecord],
        marker: ProcessedMarker | None = None,
    ) -> int:
        """Atomically: idempotency marker + state snapshot (optimistic lock) + audit rows."""
        with self.engine.begin() as conn:
            if marker is not None:
                try:
                    conn.execute(
                        insert(processed_events).values(
                            event_id=marker.event_id,
                            junction_id=junction_id,
                            kind=marker.kind,
                            outcome=marker.outcome,
                            processed_at=time.time(),
                        )
                    )
                except IntegrityError as exc:
                    raise DuplicateEvent(marker.event_id) from exc
            new_version = expected_version
            if state is not None:
                res = conn.execute(
                    update(junctions)
                    .where(and_(junctions.c.junction_id == junction_id, junctions.c.version == expected_version))
                    .values(state_json=json.dumps(state), mode=mode, version=expected_version + 1, updated_at=time.time())
                )
                if res.rowcount != 1:
                    raise ConcurrencyConflict(f"{junction_id}: expected version {expected_version}")
                new_version = expected_version + 1
            self._append_audit(conn, junction_id, audit)
        return new_version

    def append_audit(self, junction_id: str, audit: list[AuditRecord]) -> None:
        if not audit:
            return
        with self.engine.begin() as conn:
            self._append_audit(conn, junction_id, audit)

    @staticmethod
    def _append_audit(conn, junction_id: str, audit: list[AuditRecord]) -> None:
        if not audit:
            return
        conn.execute(
            insert(audit_log),
            [
                {
                    "junction_id": junction_id,
                    "at": a.at,
                    "event_type": a.event_type,
                    "mode": a.mode,
                    "direction": a.direction,
                    "phase": a.phase,
                    "directions": ("," + ",".join(a.directions) + ",") if a.directions else "",
                    "details_json": json.dumps(a.details, default=str),
                }
                for a in audit
            ],
        )

    # ---- idempotency --------------------------------------------------------
    def is_processed(self, event_id: str) -> bool:
        with self.engine.connect() as conn:
            return (
                conn.execute(select(processed_events.c.event_id).where(processed_events.c.event_id == event_id)).first()
                is not None
            )

    # ---- history ------------------------------------------------------------
    def history(
        self,
        junction_id: str,
        event_types: list[str] | None = None,
        direction: str | None = None,
        mode: str | None = None,
        since: float | None = None,
        until: float | None = None,
        before_id: int | None = None,
        limit: int = 100,
    ) -> list[dict]:
        c = audit_log.c
        conds = [c.junction_id == junction_id]
        if event_types:
            conds.append(c.event_type.in_(event_types))
        if direction:
            conds.append(c.directions.like(f"%,{direction},%"))
        if mode:
            conds.append(c.mode == mode)
        if since is not None:
            conds.append(c.at >= since)
        if until is not None:
            conds.append(c.at <= until)
        if before_id is not None:
            conds.append(c.id < before_id)
        q = select(audit_log).where(and_(*conds)).order_by(c.id.desc()).limit(limit)
        with self.engine.connect() as conn:
            rows = conn.execute(q).mappings().all()
        return [
            {
                "id": r["id"],
                "at": r["at"],
                "event_type": r["event_type"],
                "mode": r["mode"],
                "direction": r["direction"],
                "phase": r["phase"],
                "directions": [d for d in r["directions"].split(",") if d],
                "details": json.loads(r["details_json"]),
            }
            for r in rows
        ]

    def event_types(self, junction_id: str) -> list[str]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                select(audit_log.c.event_type).where(audit_log.c.junction_id == junction_id).distinct()
            ).all()
        return sorted(r[0] for r in rows)
