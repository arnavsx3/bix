"""HTTP API.

Endpoints:

- GET  /healthz                    process is up (ALB target health)
- GET  /readyz                     database reachable and writable (Route 53)
- GET  /status                     region, instance and database role; on a
                                   primary, its replicas' WAL positions
- POST /bookings                   create a booking, idempotent on (client_id, seq)
- GET  /bookings/{client_id}/{seq} read one booking
- GET  /bookings/{client_id}       stored sequence numbers, paged, for the audit

Every response carries an X-Bix-Region header, so the load generator can tell
which region answered even when the request failed.
"""

import logging
import threading
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import datetime
from typing import Annotated

from fastapi import FastAPI, Path, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from bix_app import __version__
from bix_app.config import Settings, load_settings
from bix_app.db import Database, DatabaseReadOnly, DatabaseUnavailable

CLIENT_ID_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"
MAX_SEQ = 2**62
MAX_PAGE = 5000

log = logging.getLogger(__name__)


class BookingIn(BaseModel):
    client_id: str = Field(pattern=CLIENT_ID_PATTERN)
    seq: int = Field(ge=0, le=MAX_SEQ)
    payload: str | None = Field(default=None, max_length=256)


class BookingOut(BaseModel):
    id: int
    client_id: str
    seq: int
    payload: str | None
    # Region whose database first stored the booking.
    region: str
    created_at: datetime
    # WAL position just after the commit, at or past the booking's commit
    # record. Only on POST /bookings (ADR 0024).
    commit_lsn: str | None = None
    # Region that answered this request.
    served_by: str
    created: bool | None = None


class SeqPage(BaseModel):
    client_id: str
    seqs: list[int]
    # Pass as after_seq to get the next page. None when this is the last page.
    next_after_seq: int | None


ClientId = Annotated[str, Path(pattern=CLIENT_ID_PATTERN)]
Seq = Annotated[int, Path(ge=0, le=MAX_SEQ)]


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    db = Database(settings)

    def heartbeat(stop: threading.Event) -> None:
        while not stop.wait(settings.heartbeat_interval):
            try:
                db.beat()
            except Exception:
                log.exception("heartbeat failed")

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        db.open()
        db.ensure_schema()
        stop = threading.Event()
        beater = None
        if settings.heartbeat_interval > 0:
            beater = threading.Thread(
                target=heartbeat, args=(stop,), name="heartbeat", daemon=True
            )
            beater.start()
        yield
        stop.set()
        if beater is not None:
            beater.join(timeout=settings.db_timeout + 1)
        db.close()

    app = FastAPI(title="Bix booking API", version=__version__, lifespan=lifespan)

    @app.middleware("http")
    async def region_header(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Bix-Region"] = settings.region
        return response

    @app.exception_handler(DatabaseUnavailable)
    async def unavailable(_: Request, exc: DatabaseUnavailable):
        log.warning("database unavailable: %s", exc)
        return JSONResponse({"error": "db_unavailable"}, status_code=503)

    @app.exception_handler(DatabaseReadOnly)
    async def read_only(_: Request, exc: DatabaseReadOnly):
        return JSONResponse({"error": "read_only"}, status_code=503)

    def booking_out(booking, created: bool | None = None) -> BookingOut:
        return BookingOut(
            **booking.__dict__, served_by=settings.region, created=created
        )

    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}

    @app.get("/readyz")
    def readyz(response: Response):
        state = db.state()
        if not state.writable:
            response.status_code = 503
        return {"ready": state.writable, "region": settings.region}

    @app.get("/status")
    def status():
        state = db.state(replication=True)
        return {
            "region": settings.region,
            "instance_id": settings.instance_id,
            "version": __version__,
            "db": {
                "reachable": state.reachable,
                "in_recovery": state.in_recovery,
                "read_only": state.read_only,
                "writable": state.writable,
                "last_replay_at": state.last_replay_at,
                # Primary only (ADR 0024).
                "wal_lsn": state.wal_lsn,
                "replicas": (
                    None
                    if state.replicas is None
                    else [asdict(r) for r in state.replicas]
                ),
            },
        }

    @app.post("/bookings", response_model=BookingOut)
    def create_booking(body: BookingIn, response: Response):
        booking, created = db.create_booking(body.client_id, body.seq, body.payload)
        response.status_code = 201 if created else 200
        return booking_out(booking, created)

    @app.get("/bookings/{client_id}/{seq}", response_model=BookingOut)
    def get_booking(client_id: ClientId, seq: Seq):
        booking = db.get_booking(client_id, seq)
        if booking is None:
            return JSONResponse({"error": "not_found"}, status_code=404)
        return booking_out(booking)

    @app.get("/bookings/{client_id}", response_model=SeqPage)
    def list_seqs(
        client_id: ClientId,
        after_seq: Annotated[int, Query(ge=-1, le=MAX_SEQ)] = -1,
        limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = 1000,
    ):
        seqs = db.list_seqs(client_id, after_seq, limit)
        next_after = seqs[-1] if len(seqs) == limit else None
        return SeqPage(client_id=client_id, seqs=seqs, next_after_seq=next_after)

    return app


app = create_app()
