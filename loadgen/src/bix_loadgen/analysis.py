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

    # Commit time, on the primary database's clock, of the last transaction
    # the replica had replayed, from the last standby probe answered before
    # T0. A real region loss would leave the replica with exactly this much,
    # so bookings stored after it are what a real outage would lose
    # (ADR 0022).
    last_replay_at_t0: float | None
    # Seconds between that probe's answer and T0. The replica may have
    # replayed more in this gap, so it limits the RPO's precision.
    probe_age_s: float | None
    # Newest booking the primary stored before the cut, minus the replay
    # time above. Both are on the database's clock. None without bookings
    # that carry the database time.
    lag_at_t0_s: float | None
    # True if the replica replayed newer transactions after T0, before it was
    # promoted. Then the cut did not stop replication straight away, and the
    # audit after failover finds fewer lost bookings than a real outage
    # would lose.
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
    events = list(events)
    standby = [
        e
        for e in events
        if e.kind is Kind.STATUS and e.target is Target.STANDBY and e.ok
    ]
    # Answered before T0, so the replica's answer describes the time before
    # the cut. Probes run concurrently, so take the newest answer.
    before = [
        e
        for e in standby
        if e.received_at is not None
        and e.received_at <= t0
        and e.last_replay_at
        and e.db_writable is not True
    ]
    if not before:
        return Replication(None, None, None, None)
    last = max(before, key=lambda e: e.received_at)
    baseline = epoch(last.last_replay_at)
    # Sent before T0, so stored by the primary, on the primary's clock.
    stored_before_cut = [
        epoch(e.created_at)
        for e in events
        if e.kind is Kind.BOOKING and e.sent_at < t0 and e.confirmed and e.created_at
    ]
    lag = max(0.0, max(stored_before_cut) - baseline) if stored_before_cut else None
    # Only probes taken while the standby was still a replica.
    later = [
        epoch(e.last_replay_at)
        for e in standby
        if e.sent_at >= t0 and e.last_replay_at and e.db_writable is False
    ]
    progressed = any(t > baseline for t in later) if later else None
    return Replication(
        last_replay_at_t0=baseline,
        probe_age_s=t0 - last.received_at,
        lag_at_t0_s=lag,
        progressed_after_t0=progressed,
    )


def epoch(iso: str) -> float:
    """Unix time of an ISO 8601 timestamp from the app."""
    return datetime.fromisoformat(iso).timestamp()
