"""Sequenced bookings, availability probes and Route 53 sampling.

Runs outside AWS, on the GitHub Actions runner, so it sees what a user would
see. Every request is recorded as an event (see events.py).

- Bookings at a fixed rate, each with the next sequence number. A booking is
  confirmed only when the app answers 200 or 201. Failed bookings are not
  retried, because a retry would blur when the app recovered.
- A read probe every second, for a canary booking written before the drill.
- A status probe every second through the main name. If given, one every
  quarter second through the standby's own name, which records the
  replica's last replay time (ADR 0022), and one every quarter second
  through the primary's own name, which records the replica's WAL positions
  as the primary sees them (ADR 0024). The RPO is read from the last of
  these before the cut, so a shorter interval makes it more precise.
- The Route 53 health check status every few seconds, if a health check ID is
  given.

Requests do not reuse connections, so each one resolves DNS again and follows
a failover as soon as the record's TTL allows, like a new user would.
"""

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any

import httpx

from bix_loadgen.events import Event, EventLog, Kind, Target

log = logging.getLogger(__name__)

CANARY_SEQ = 0
REGION_HEADER = "X-Bix-Region"
# Route 53 treats an endpoint as healthy when more than 18% of its checkers
# report it healthy.
ROUTE53_HEALTHY_FRACTION = 0.18


@dataclass(frozen=True)
class Settings:
    url: str
    client_id: str
    rate: float = 5.0
    standby_url: str | None = None
    primary_url: str | None = None
    health_check_id: str | None = None
    timeout: float = 2.0
    probe_interval: float = 1.0
    replica_probe_interval: float = 0.25
    route53_interval: float = 2.0
    max_in_flight: int = 50


class LoadGenerator:
    def __init__(
        self,
        settings: Settings,
        log_: EventLog,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        route53: Any | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if settings.rate <= 0:
            raise ValueError("rate must be positive")
        self.settings = settings
        self.log = log_
        self._clock = clock
        self._route53 = route53
        self._client = httpx.AsyncClient(
            transport=transport,
            timeout=settings.timeout,
            # No keep-alive: every request opens a new connection and
            # resolves DNS again.
            limits=httpx.Limits(max_keepalive_connections=0),
            headers={"Connection": "close", "User-Agent": "bix-loadgen"},
        )
        self._next_seq = CANARY_SEQ + 1
        self._in_flight: set[asyncio.Task] = set()

    async def __aenter__(self) -> "LoadGenerator":
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._in_flight:
            await asyncio.gather(*self._in_flight, return_exceptions=True)
        await self._client.aclose()

    # ------------------------------------------------------------ requests

    async def _request(
        self,
        kind: Kind,
        method: str,
        url: str,
        target: Target,
        *,
        json: dict | None = None,
        seq: int | None = None,
    ) -> tuple[Event, Any]:
        sent = self._clock()
        try:
            r = await self._client.request(method, url, json=json)
        except httpx.HTTPError as exc:
            event = Event(
                kind=kind,
                sent_at=sent,
                received_at=self._clock(),
                target=target,
                seq=seq,
                error=type(exc).__name__,
                confirmed=False if kind is Kind.BOOKING else None,
            )
            return event, None
        received = self._clock()
        try:
            body = r.json()
        except ValueError:
            body = None
        error = None
        if not r.is_success:
            error = (
                body.get("error") if isinstance(body, dict) else f"http_{r.status_code}"
            )
        event = Event(
            kind=kind,
            sent_at=sent,
            received_at=received,
            target=target,
            status=r.status_code,
            served_by=r.headers.get(REGION_HEADER),
            error=error,
            seq=seq,
            confirmed=r.status_code in (200, 201) if kind is Kind.BOOKING else None,
        )
        return event, body

    async def book(self, seq: int) -> Event:
        event, body = await self._request(
            Kind.BOOKING,
            "POST",
            f"{self.settings.url}/bookings",
            Target.MAIN,
            json={"client_id": self.settings.client_id, "seq": seq},
            seq=seq,
        )
        if event.confirmed and isinstance(body, dict):
            event = replace(
                event,
                created_at=body.get("created_at"),
                commit_lsn=body.get("commit_lsn"),
            )
        self.log.add(event)
        return event

    async def read_probe(self) -> Event:
        event, _ = await self._request(
            Kind.READ,
            "GET",
            f"{self.settings.url}/bookings/{self.settings.client_id}/{CANARY_SEQ}",
            Target.MAIN,
        )
        self.log.add(event)
        return event

    async def status_probe(self, target: Target) -> Event:
        base = {
            Target.MAIN: self.settings.url,
            Target.STANDBY: self.settings.standby_url,
            Target.PRIMARY: self.settings.primary_url,
        }[target]
        event, body = await self._request(Kind.STATUS, "GET", f"{base}/status", target)
        if isinstance(body, dict) and isinstance(body.get("db"), dict):
            db = body["db"]
            event = replace(
                event,
                db_writable=db.get("writable"),
                last_replay_at=db.get("last_replay_at"),
                wal_lsn=db.get("wal_lsn"),
                **replica_positions(db.get("replicas")),
            )
        self.log.add(event)
        return event

    async def route53_sample(self) -> Event:
        sent = self._clock()
        try:
            resp = await asyncio.to_thread(
                self._route53.get_health_check_status,
                HealthCheckId=self.settings.health_check_id,
            )
        except Exception as exc:  # noqa: BLE001 - any failure is recorded, not raised
            event = Event(
                kind=Kind.ROUTE53,
                sent_at=sent,
                received_at=self._clock(),
                error=str(exc),
            )
        else:
            fraction = healthy_fraction(resp.get("HealthCheckObservations", []))
            event = Event(
                kind=Kind.ROUTE53,
                sent_at=sent,
                received_at=self._clock(),
                healthy=fraction is not None and fraction > ROUTE53_HEALTHY_FRACTION,
                healthy_fraction=fraction,
            )
        self.log.add(event)
        return event

    # ------------------------------------------------------------ setup

    async def write_canary(self, attempts: int = 30, delay: float = 1.0) -> Event:
        """Writes the booking the read probe looks for. Run before the drill."""
        for _ in range(attempts):
            event = await self.book(CANARY_SEQ)
            if event.confirmed:
                return event
            await asyncio.sleep(delay)
        raise RuntimeError("could not write the canary booking")

    # ------------------------------------------------------------ loops

    async def run(self, stop: asyncio.Event) -> None:
        """Runs every loop until `stop` is set."""
        loops = [
            self._every(1 / self.settings.rate, stop, self._booking_tick),
            self._every(self.settings.probe_interval, stop, self.read_probe),
            self._every(
                self.settings.probe_interval,
                stop,
                lambda: self.status_probe(Target.MAIN),
            ),
        ]
        for url, target in (
            (self.settings.standby_url, Target.STANDBY),
            (self.settings.primary_url, Target.PRIMARY),
        ):
            if url:
                loops.append(
                    self._every(
                        self.settings.replica_probe_interval,
                        stop,
                        lambda target=target: self.status_probe(target),
                    )
                )
        if self.settings.health_check_id and self._route53 is not None:
            loops.append(
                self._every(self.settings.route53_interval, stop, self.route53_sample)
            )
        await asyncio.gather(*loops)

    async def _every(self, interval: float, stop: asyncio.Event, action) -> None:
        """Starts `action` every `interval` seconds without waiting for it.

        Ticks are scheduled against a fixed timeline, so a slow request does
        not delay the next one.
        """
        loop = asyncio.get_running_loop()
        next_at = loop.time()
        while not stop.is_set():
            self._spawn(action)
            next_at += interval
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(
                    stop.wait(), timeout=max(0, next_at - loop.time())
                )

    def _spawn(self, action) -> None:
        task = asyncio.create_task(action())
        self._in_flight.add(task)
        task.add_done_callback(self._in_flight.discard)

    async def _booking_tick(self) -> None:
        seq = self._next_seq
        self._next_seq += 1
        # This task counts itself, hence >.
        if len(self._in_flight) > self.settings.max_in_flight:
            self.log.add(Event(kind=Kind.SKIPPED, sent_at=self._clock(), seq=seq))
            return
        await self.book(seq)


def replica_positions(replicas: Any) -> dict[str, Any]:
    """The lowest flush and replay positions among a primary's replicas.

    The lowest, because each replica holds at least that much, so it is
    safe whichever one is promoted. A position is None if any replica's is
    unknown, for example when the database user may not see them.
    """
    if not isinstance(replicas, list):
        return {}

    def lowest(key: str) -> str | None:
        values = [r.get(key) if isinstance(r, dict) else None for r in replicas]
        if not values or any(not isinstance(v, str) for v in values):
            return None
        try:
            return min(values, key=parse_lsn)
        except ValueError:
            return None

    return {
        "replica_count": len(replicas),
        "replica_flush_lsn": lowest("flush_lsn"),
        "replica_replay_lsn": lowest("replay_lsn"),
    }


def parse_lsn(text: str) -> int:
    """A PostgreSQL LSN, "X/Y" with both halves in hex, as an integer."""
    high, sep, low = text.partition("/")
    if not sep:
        raise ValueError(f"not an LSN: {text!r}")
    return (int(high, 16) << 32) | int(low, 16)


def healthy_fraction(observations: list[dict]) -> float | None:
    """Share of Route 53 checkers whose last check succeeded."""
    statuses = [o.get("StatusReport", {}).get("Status", "") for o in observations]
    if not statuses:
        return None
    return sum(s.startswith("Success") for s in statuses) / len(statuses)
