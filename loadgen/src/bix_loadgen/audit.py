"""Finds the confirmed bookings a failover loses.

A booking is confirmed when the load generator received 200 or 201 for it.
Two checks find lost bookings (ADR 0022):

- At the cut: confirmed bookings the primary stored after the replica's last
  replay time at T0. A real region loss stops replication there, so these
  are what a real outage would lose.
- After failover: confirmed bookings missing from the promoted database.
  The drill's cut may not stop replication, so this can find fewer.

The RPO is every booking either check finds.

The audit reads through the app (GET /bookings/{client_id}), so it never
needs database credentials. It should run against the standby's own name, so
it reads the promoted database even if DNS still points somewhere else.
"""

import asyncio
import logging
from collections.abc import Iterable
from dataclasses import dataclass

import httpx

from bix_loadgen.analysis import Replication, epoch
from bix_loadgen.events import Event, Kind
from bix_loadgen.generator import REGION_HEADER

PAGE_SIZE = 5000
# The promoted database restarts once shortly after promotion, so a page
# request can fail for a while. Retry for up to this long before giving up.
RETRY_FOR_S = 300.0
RETRY_EVERY_S = 5.0

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class LostBooking:
    seq: int
    # When the client received the confirmation, in seconds after T0.
    # Negative means before the cut.
    confirmed_s: float


@dataclass(frozen=True)
class Audit:
    audited_region: str | None
    confirmed: int
    stored: int
    lost: list[LostBooking]
    # Attempts the client saw fail (or time out) that the database stored
    # anyway. Not data loss; reported so the counts add up.
    unconfirmed_stored: int

    @property
    def lost_count(self) -> int:
        return len(self.lost)

    @property
    def lost_window_s(self) -> tuple[float, float] | None:
        """Earliest and latest confirmation time of the lost bookings."""
        if not self.lost:
            return None
        times = [b.confirmed_s for b in self.lost]
        return min(times), max(times)


async def fetch_stored_seqs(
    url: str,
    client_id: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    request_timeout: float = 10.0,
    retry_for_s: float | None = None,
    retry_every_s: float | None = None,
) -> tuple[set[int], str | None]:
    """All sequence numbers stored for `client_id`, and the region that answered.

    Connection errors and 5xx answers are retried; other errors are not.
    """
    retry_for_s = RETRY_FOR_S if retry_for_s is None else retry_for_s
    retry_every_s = RETRY_EVERY_S if retry_every_s is None else retry_every_s
    seqs: set[int] = set()
    regions: set[str] = set()
    after = -1
    async with httpx.AsyncClient(
        transport=transport, timeout=request_timeout
    ) as client:

        async def get_page(after_seq: int) -> httpx.Response:
            loop = asyncio.get_running_loop()
            give_up_at = loop.time() + retry_for_s
            while True:
                try:
                    r = await client.get(
                        f"{url}/bookings/{client_id}",
                        params={"after_seq": after_seq, "limit": PAGE_SIZE},
                    )
                    if r.status_code < 500:
                        r.raise_for_status()
                        return r
                    problem = f"HTTP {r.status_code}"
                except httpx.TransportError as exc:
                    problem = type(exc).__name__
                if loop.time() >= give_up_at:
                    raise RuntimeError(
                        f"audit read failed for {retry_for_s:.0f} s: {problem}"
                    )
                log.warning("audit read failed (%s); retrying", problem)
                await asyncio.sleep(retry_every_s)

        while True:
            r = await get_page(after)
            if region := r.headers.get(REGION_HEADER):
                regions.add(region)
            page = r.json()
            seqs.update(page["seqs"])
            if page["next_after_seq"] is None:
                break
            after = page["next_after_seq"]
    if len(regions) > 1:
        raise RuntimeError(
            f"audit pages came from more than one region: {sorted(regions)}"
        )
    return seqs, next(iter(regions), None)


def compare(
    events: Iterable[Event], stored: set[int], t0: float, audited_region: str | None
) -> Audit:
    confirmed: dict[int, float] = {}
    attempted: set[int] = set()
    for e in events:
        if e.kind is not Kind.BOOKING or e.seq is None:
            continue
        attempted.add(e.seq)
        if e.confirmed and e.received_at is not None:
            # A retried seq (only the canary) keeps its first confirmation.
            confirmed.setdefault(e.seq, e.received_at)
    lost = [
        LostBooking(seq=seq, confirmed_s=at - t0)
        for seq, at in sorted(confirmed.items())
        if seq not in stored
    ]
    unconfirmed_stored = len((attempted - confirmed.keys()) & stored)
    return Audit(
        audited_region=audited_region,
        confirmed=len(confirmed),
        stored=len(stored),
        lost=lost,
        unconfirmed_stored=unconfirmed_stored,
    )


# How the lost bookings were found.
AT_CUT = "replica_at_cut"  # both checks
AUDIT_ONLY = "audit_only"  # no replica position at the cut; a lower bound


@dataclass(frozen=True)
class DataLoss:
    method: str
    # Every confirmed booking either check finds: the RPO.
    lost: list[LostBooking]
    # Confirmed bookings the replica did not have at the cut. None with
    # AUDIT_ONLY.
    missing_at_cut: int | None
    # Confirmed bookings missing from the promoted database.
    missing_after_failover: int

    @property
    def lost_count(self) -> int:
        return len(self.lost)

    @property
    def lost_window_s(self) -> tuple[float, float] | None:
        """Earliest and latest confirmation time of the lost bookings."""
        if not self.lost:
            return None
        times = [b.confirmed_s for b in self.lost]
        return min(times), max(times)


def data_loss(
    events: Iterable[Event], audit: Audit, repl: Replication, t0: float
) -> DataLoss:
    """Combines the check at the cut with the audit after failover.

    A booking is on the replica at the cut when the primary stored it no
    later than the replica's last replay time. `created_at` is when the
    booking's transaction started, a few milliseconds before it committed,
    so a booking whose commit straddles the replay time counts as replicated.
    """
    confirmed: dict[int, Event] = {}
    for e in events:
        if (
            e.kind is Kind.BOOKING
            and e.seq is not None
            and e.confirmed
            and e.received_at is not None
            and e.sent_at < t0
        ):
            confirmed.setdefault(e.seq, e)

    lost = {b.seq: b for b in audit.lost}
    baseline = repl.last_replay_at_t0
    timed = [e for e in confirmed.values() if e.created_at]
    if baseline is None or not timed or len(timed) < len(confirmed):
        return DataLoss(
            method=AUDIT_ONLY,
            lost=sorted(lost.values(), key=lambda b: b.seq),
            missing_at_cut=None,
            missing_after_failover=audit.lost_count,
        )

    at_cut = [e for e in timed if epoch(e.created_at) > baseline]
    for e in at_cut:
        lost.setdefault(e.seq, LostBooking(seq=e.seq, confirmed_s=e.received_at - t0))
    return DataLoss(
        method=AT_CUT,
        lost=sorted(lost.values(), key=lambda b: b.seq),
        missing_at_cut=len(at_cut),
        missing_after_failover=audit.lost_count,
    )
