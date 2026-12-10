"""Database access: connection pool, schema and queries."""

import logging
import threading
from dataclasses import dataclass
from datetime import datetime

import psycopg
from psycopg import errors
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool, PoolTimeout

from bix_app.config import Settings

log = logging.getLogger(__name__)

# Arbitrary constant, so app servers starting together do not race to create
# the schema.
_SCHEMA_LOCK_ID = 0x0B1C

SCHEMA_SQL = (
    """
CREATE TABLE IF NOT EXISTS bookings (
    id          bigserial   PRIMARY KEY,
    client_id   text        NOT NULL,
    seq         bigint      NOT NULL,
    payload     text,
    region      text        NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT bookings_client_seq_key UNIQUE (client_id, seq)
)
""",
    # One row per app server. RDS reports replica lag as the time since the
    # replica last replayed a transaction, so without writes it climbs
    # until RDS's own five-minute write (ADR 0021).
    """
CREATE TABLE IF NOT EXISTS heartbeat (
    instance_id text        PRIMARY KEY,
    region      text        NOT NULL,
    beat_at     timestamptz NOT NULL
)
""",
)

_HEARTBEAT = """
INSERT INTO heartbeat (instance_id, region, beat_at) VALUES (%s, %s, now())
ON CONFLICT (instance_id)
DO UPDATE SET region = EXCLUDED.region, beat_at = EXCLUDED.beat_at
"""

_INSERT_BOOKING = """
INSERT INTO bookings (client_id, seq, payload, region)
VALUES (%s, %s, %s, %s)
ON CONFLICT (client_id, seq) DO NOTHING
RETURNING id, client_id, seq, payload, region, created_at
"""

_SELECT_BOOKING = """
SELECT id, client_id, seq, payload, region, created_at
FROM bookings WHERE client_id = %s AND seq = %s
"""

_LIST_SEQS = """
SELECT seq FROM bookings WHERE client_id = %s AND seq > %s ORDER BY seq LIMIT %s
"""

# WAL position after a booking commits, on the same connection. The insert
# position is past the end of every record already inserted, including the
# booking's commit record, even when commits are asynchronous (ADR 0024).
_WAL_INSERT_LSN = "SELECT pg_current_wal_insert_lsn()::text"

# What each replica has confirmed it received (written, flushed) and
# replayed, as the primary sees it. Without pg_monitor or superuser, the
# positions are NULL.
_REPLICAS = """
SELECT application_name, state, sent_lsn::text, write_lsn::text,
       flush_lsn::text, replay_lsn::text
FROM pg_stat_replication ORDER BY pid
"""

# Errors that mean "the database cannot be reached right now".
_UNAVAILABLE = (PoolTimeout, psycopg.OperationalError)


class DatabaseUnavailable(Exception):
    """The database could not be reached in time."""


class DatabaseReadOnly(Exception):
    """The database accepts reads but not writes, for example a replica."""


@dataclass(frozen=True)
class ReplicaPosition:
    """One streaming replica, as the primary's pg_stat_replication shows it.

    Positions are LSNs in PostgreSQL's text form, for example "0/3000148".
    """

    application_name: str | None
    state: str | None
    sent_lsn: str | None
    write_lsn: str | None
    flush_lsn: str | None
    replay_lsn: str | None


@dataclass(frozen=True)
class DbState:
    reachable: bool
    in_recovery: bool | None = None
    read_only: bool | None = None
    # Last transaction replayed from the primary. Only set on a replica.
    last_replay_at: datetime | None = None
    # Only filled by state(replication=True), and only on a primary: its
    # current WAL write position, and where each replica is.
    wal_lsn: str | None = None
    replicas: tuple[ReplicaPosition, ...] | None = None

    @property
    def writable(self) -> bool:
        return self.reachable and not self.in_recovery and not self.read_only


@dataclass(frozen=True)
class Booking:
    id: int
    client_id: str
    seq: int
    payload: str | None
    region: str
    created_at: datetime
    # WAL position on the storing database just after this request's
    # transaction committed: at or past the booking's commit record. None
    # when the booking was read, not written, by the request.
    commit_lsn: str | None = None


class Database:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._pool = ConnectionPool(
            kwargs=settings.conninfo_kwargs(),
            min_size=1,
            max_size=10,
            timeout=settings.db_timeout,
            check=ConnectionPool.check_connection,
            open=False,
            name="bix",
        )
        self._schema_ready = False
        self._schema_lock = threading.Lock()

    def open(self) -> None:
        # wait=False: the app must start, and answer /healthz, even when the
        # database is down.
        self._pool.open(wait=False)

    def close(self) -> None:
        self._pool.close()

    def state(self, *, replication: bool = False) -> DbState:
        """The database's role. With `replication`, a primary also reports
        its WAL position and its replicas' positions (ADR 0024)."""
        wal_lsn = None
        replicas = None
        try:
            with self._pool.connection() as conn:
                row = conn.execute(
                    "SELECT pg_is_in_recovery(), "
                    "current_setting('transaction_read_only') = 'on', "
                    "pg_last_xact_replay_timestamp()"
                ).fetchone()
                if row is None:
                    raise RuntimeError("state query returned no row")
                if replication and not row[0]:
                    # Replicas first, so the primary's position, read after
                    # theirs, is never behind them.
                    replicas = tuple(
                        ReplicaPosition(*r) for r in conn.execute(_REPLICAS).fetchall()
                    )
                    lsn = conn.execute("SELECT pg_current_wal_lsn()::text").fetchone()
                    wal_lsn = lsn[0] if lsn else None
        except _UNAVAILABLE:
            return DbState(reachable=False)
        return DbState(
            reachable=True,
            in_recovery=row[0],
            read_only=row[1],
            last_replay_at=row[2],
            wal_lsn=wal_lsn,
            replicas=replicas,
        )

    def ensure_schema(self) -> bool:
        """Create the schema if the database is writable. Returns readiness.

        A replica gets the schema through replication, so on a replica this
        does nothing and returns False.
        """
        if self._schema_ready:
            return True
        with self._schema_lock:
            if self._schema_ready:
                return True
            if not self.state().writable:
                return False
            try:
                with self._pool.connection() as conn, conn.transaction():
                    conn.execute("SELECT pg_advisory_xact_lock(%s)", (_SCHEMA_LOCK_ID,))
                    for statement in SCHEMA_SQL:
                        conn.execute(statement)
            except (*_UNAVAILABLE, errors.ReadOnlySqlTransaction) as exc:
                log.warning("schema not created yet: %s", exc)
                return False
            self._schema_ready = True
            log.info("schema ready")
            return True

    def beat(self) -> bool:
        """Write this server's heartbeat row. Returns False if it could not.

        Skipped while the database is not writable, as on a replica.
        """
        if not self.ensure_schema():
            return False
        try:
            with self._pool.connection() as conn:
                conn.execute(
                    _HEARTBEAT, (self._settings.instance_id, self._settings.region)
                )
        except (*_UNAVAILABLE, errors.ReadOnlySqlTransaction) as exc:
            log.debug("heartbeat skipped: %s", exc)
            return False
        return True

    def create_booking(
        self, client_id: str, seq: int, payload: str | None
    ) -> tuple[Booking, bool]:
        """Insert a booking. Returns the booking and whether it is new.

        Retrying the same (client_id, seq) returns the stored booking, so a
        client that lost the response can retry safely.

        The booking carries the WAL position read after the commit. If that
        read fails, the booking is stored but the request still fails, so a
        client never gets a confirmation without a position.
        """
        self.ensure_schema()
        try:
            with self._pool.connection() as conn:
                with conn.transaction():
                    cur = conn.cursor(row_factory=dict_row)
                    row = cur.execute(
                        _INSERT_BOOKING,
                        (client_id, seq, payload, self._settings.region),
                    ).fetchone()
                    created = row is not None
                    if row is None:
                        row = cur.execute(_SELECT_BOOKING, (client_id, seq)).fetchone()
                # After the commit, so the position covers the commit record.
                lsn = conn.execute(_WAL_INSERT_LSN).fetchone()
        except errors.ReadOnlySqlTransaction as exc:
            raise DatabaseReadOnly(str(exc)) from exc
        except _UNAVAILABLE as exc:
            raise DatabaseUnavailable(str(exc)) from exc
        if row is None:
            raise RuntimeError(f"booking {client_id}/{seq} vanished during insert")
        return Booking(**row, commit_lsn=lsn[0] if lsn else None), created

    def get_booking(self, client_id: str, seq: int) -> Booking | None:
        try:
            with self._pool.connection() as conn:
                cur = conn.cursor(row_factory=dict_row)
                row = cur.execute(_SELECT_BOOKING, (client_id, seq)).fetchone()
        except errors.UndefinedTable:
            return None
        except _UNAVAILABLE as exc:
            raise DatabaseUnavailable(str(exc)) from exc
        return Booking(**row) if row else None

    def list_seqs(self, client_id: str, after_seq: int, limit: int) -> list[int]:
        """Stored sequence numbers for a client, in order. Used by the audit."""
        try:
            with self._pool.connection() as conn:
                rows = conn.execute(
                    _LIST_SEQS, (client_id, after_seq, limit)
                ).fetchall()
        except errors.UndefinedTable:
            return []
        except _UNAVAILABLE as exc:
            raise DatabaseUnavailable(str(exc)) from exc
        return [r[0] for r in rows]
