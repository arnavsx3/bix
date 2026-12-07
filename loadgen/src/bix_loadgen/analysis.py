"""Recovery phases, measured from the events file.

All times are seconds after T0, the moment the last primary subnet moved to
the deny-all network ACL (ADR 0002).

| Phase          | Ends at                                                  |
|----------------|----------------------------------------------------------|
| detection      | first Route 53 sample after T0 that reports unhealthy    |
| traffic shift  | first response from the standby region, to any request   |
| read recovery  | first successful read served by the standby              |
| write recovery | first confirmed booking served by the standby (total RTO)|

Only requests sent after T0 through the main name count. Probes sent
straight to the standby's own name are used only for the replication check.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from bix_loadgen.events import Event, Kind, Target


@dataclass(frozen=True)
class Replication:
    """What the standby's status probes say about replication at the cut."""

    # Last replayed transaction, as of the last standby probe before T0.
    last_replay_at_t0: float | None
    # Approximate lag at T0. Meaningful only while bookings were being written,
    # because the replay time only moves when the primary commits.
    lag_at_t0_s: float | None
    # True if the replica replayed newer transactions after T0, before it was
    # promoted. Then the cut did not stop replication straight away, and the
    # audited RPO is a lower bound (docs/milestones/04-game-day.md).
    progressed_after_t0: bool | None


@dataclass(frozen=True)
class Phases:
    t0: float
    standby_region: str
    detection_s: float | None
    traffic_shift_s: float | None
    read_recovery_s: float | None
    write_recovery_s: float | None
    bookings_after_t0: int
    failed_bookings: int
    skipped_bookings: int
    replication: Replication

    @property
    def total_rto_s(self) -> float | None:
        return self.write_recovery_s


def measure(events: Iterable[Event], t0: float, standby_region: str) -> Phases:
    events = sorted(events, key=lambda e: e.sent_at)
    after = [e for e in events if e.sent_at >= t0]
    main = [e for e in after if e.target is Target.MAIN]

    def first(predicate) -> float | None:
        times = [e.received_at for e in main if e.received_at and predicate(e)]
        return min(times) - t0 if times else None

    def from_standby(e: Event) -> bool:
        return e.served_by == standby_region

    detection = None
    for e in after:
        if e.kind is Kind.ROUTE53 and e.healthy is False and e.received_at:
            detection = e.received_at - t0
            break

    write_recovery = first(
        lambda e: e.kind is Kind.BOOKING and e.confirmed and from_standby(e)
    )

    bookings = [e for e in after if e.kind is Kind.BOOKING]
    if write_recovery is not None:
        window_end = t0 + write_recovery
        in_window = [e for e in bookings if e.sent_at <= window_end]
    else:
        in_window = bookings

    return Phases(
        t0=t0,
        standby_region=standby_region,
        detection_s=detection,
        traffic_shift_s=first(lambda e: e.status is not None and from_standby(e)),
        read_recovery_s=first(
            lambda e: e.kind is Kind.READ and e.ok and from_standby(e)
        ),
        write_recovery_s=write_recovery,
        bookings_after_t0=len(bookings),
        failed_bookings=sum(1 for e in in_window if not e.confirmed),
        skipped_bookings=sum(1 for e in after if e.kind is Kind.SKIPPED),
        replication=replication(events, t0),
    )


def replication(events: Iterable[Event], t0: float) -> Replication:
    standby = [
        e
        for e in events
        if e.kind is Kind.STATUS and e.target is Target.STANDBY and e.ok
    ]
    before = [e for e in standby if e.sent_at < t0 and e.last_replay_at]
    if not before:
        return Replication(None, None, None)
    baseline = _epoch(before[-1].last_replay_at)
    # Only probes taken while the standby was still a replica.
    later = [
        _epoch(e.last_replay_at)
        for e in standby
        if e.sent_at >= t0 and e.last_replay_at and e.db_writable is False
    ]
    progressed = any(t > baseline for t in later) if later else None
    return Replication(
        last_replay_at_t0=baseline,
        lag_at_t0_s=max(0.0, t0 - baseline),
        progressed_after_t0=progressed,
    )


def _epoch(iso: str) -> float:
    return datetime.fromisoformat(iso).timestamp()
