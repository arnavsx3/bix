"""End to end against the real app and database.

Start them with `docker compose up -d --build --wait` in app/, then run
`BIX_LOADGEN_TEST_URL=http://localhost:8080 uv run pytest -m integration`.
The test deletes some bookings straight from the database, as if they had
never replicated, and checks that the audit reports exactly those as lost.
"""

import asyncio
import os
import time
import uuid

import psycopg
import pytest

from bix_loadgen.audit import compare, fetch_stored_seqs
from bix_loadgen.events import EventLog, Kind
from bix_loadgen.generator import LoadGenerator, Settings

URL = os.environ.get("BIX_LOADGEN_TEST_URL")
DSN = os.environ.get(
    "BIX_LOADGEN_TEST_DSN", "host=localhost port=55432 dbname=bix user=bix password=bix"
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.anyio,
    pytest.mark.skipif(not URL, reason="BIX_LOADGEN_TEST_URL not set"),
]


async def test_audit_finds_deleted_bookings():
    client_id = f"it-{uuid.uuid4().hex[:12]}"
    events = EventLog()
    settings = Settings(url=URL, client_id=client_id, rate=20, probe_interval=0.5)
    async with LoadGenerator(settings, events) as gen:
        await gen.write_canary()
        stop = asyncio.Event()
        task = asyncio.create_task(gen.run(stop))
        await asyncio.sleep(2)
        stop.set()
        await task

    confirmed = sorted(
        e.seq for e in events.events if e.kind is Kind.BOOKING and e.confirmed
    )
    assert len(confirmed) >= 20
    removed = set(confirmed[5:8])
    with psycopg.connect(DSN, autocommit=True) as conn:
        conn.execute(
            "DELETE FROM bookings WHERE client_id = %s AND seq = ANY(%s)",
            (client_id, list(removed)),
        )

    stored, region = await fetch_stored_seqs(URL, client_id)
    audit = compare(events.events, stored, time.time(), region)
    assert {b.seq for b in audit.lost} == removed
    assert audit.confirmed == len(confirmed)
    assert region == "local"
