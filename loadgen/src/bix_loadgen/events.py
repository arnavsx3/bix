"""Event records, written as JSON Lines.

Every request the load generator makes, and every Route 53 health check
sample, becomes one event. The analysis and the audit read nothing else, so a
drill can be re-analysed later from its events file.

Times are Unix epoch seconds from the wall clock, so they can be compared with
timestamps from AWS (Step Functions history, alarm history). GitHub-hosted
runners keep their clocks synchronised with NTP.
"""

import json
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass, fields
from enum import StrEnum
from pathlib import Path
from typing import IO, Self


class Kind(StrEnum):
    BOOKING = "booking"  # POST /bookings
    READ = "read"  # GET /bookings/{client_id}/{canary_seq}
    STATUS = "status"  # GET /status
    SKIPPED = "skipped"  # a booking tick dropped because too many were in flight
    ROUTE53 = "route53"  # a Route 53 health check status sample
    MARKER = "marker"  # a named moment, for example the cut


class Target(StrEnum):
    MAIN = "main"  # the public name that Route 53 fails over
    STANDBY = "standby"  # the standby region's own name, bypassing DNS failover
    PRIMARY = "primary"  # the primary region's own name, for its WAL positions


@dataclass(frozen=True)
class Event:
    kind: Kind
    sent_at: float
    received_at: float | None = None
    target: Target | None = None
    status: int | None = None
    served_by: str | None = None
    error: str | None = None
    # Bookings
    seq: int | None = None
    confirmed: bool | None = None
    # When the primary's database stored the booking, on the database's
    # clock. Compared with the replica's last replay time, which is on the
    # same clock, to tell whether the replica had the booking at the cut.
    created_at: str | None = None
    # WAL position on the primary just after the booking committed, at or
    # past its commit record (ADR 0024). Compared with the replica's flush
    # position that the primary reported at the cut.
    commit_lsn: str | None = None
    # Status probes
    db_writable: bool | None = None
    last_replay_at: str | None = None
    # Status probes answered by a primary (ADR 0024): its WAL position, how
    # many replicas it streams to, and the lowest flush and replay positions
    # among them. The positions are None if any replica's is unknown.
    wal_lsn: str | None = None
    replica_count: int | None = None
    replica_flush_lsn: str | None = None
    replica_replay_lsn: str | None = None
    # Route 53 samples
    healthy: bool | None = None
    healthy_fraction: float | None = None
    # Markers
    name: str | None = None

    @property
    def ok(self) -> bool:
        return self.status is not None and 200 <= self.status < 300

    def to_json(self) -> str:
        return json.dumps({k: v for k, v in asdict(self).items() if v is not None})

    @classmethod
    def from_dict(cls, data: dict) -> Self:
        known = {f.name for f in fields(cls)}
        values = {k: v for k, v in data.items() if k in known}
        values["kind"] = Kind(values["kind"])
        if values.get("target") is not None:
            values["target"] = Target(values["target"])
        return cls(**values)


class EventLog:
    """Appends events to a JSON Lines file and keeps them in memory."""

    def __init__(self, path: Path | None = None) -> None:
        self.events: list[Event] = []
        self._file: IO[str] | None = path.open("a", encoding="utf-8") if path else None

    def add(self, event: Event) -> None:
        self.events.append(event)
        if self._file:
            self._file.write(event.to_json() + "\n")
            self._file.flush()

    def marker(self, name: str, at: float) -> None:
        self.add(Event(kind=Kind.MARKER, sent_at=at, name=name))

    def close(self) -> None:
        if self._file:
            self._file.close()
            self._file = None


def read_events(path: Path) -> list[Event]:
    with path.open(encoding="utf-8") as f:
        return list(parse_lines(f))


def parse_lines(lines: Iterable[str]) -> Iterator[Event]:
    for line in lines:
        line = line.strip()
        if line:
            yield Event.from_dict(json.loads(line))


def find_marker(events: Iterable[Event], name: str) -> float | None:
    for e in events:
        if e.kind is Kind.MARKER and e.name == name:
            return e.sent_at
    return None
