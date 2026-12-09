"""Compares every confirmed booking with what the promoted database stored.

A booking is confirmed when the load generator received 200 or 201 for it.
A confirmed booking missing from the database after failover is lost, and the
lost bookings are the measured RPO.

The audit reads through the app (GET /bookings/{client_id}), so it never
needs database credentials. It should run against the standby's own name, so
it reads the promoted database even if DNS still points somewhere else.
"""

import asyncio
import logging
from collections.abc import Iterable
from dataclasses import dataclass

import httpx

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
