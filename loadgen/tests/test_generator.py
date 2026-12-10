import asyncio

import httpx
import pytest

from bix_loadgen.events import EventLog, Kind, Target, read_events
from bix_loadgen.generator import (
    CANARY_SEQ,
    LoadGenerator,
    Settings,
    healthy_fraction,
    parse_lsn,
    replica_positions,
)
from tests.fakes import PRIMARY, STANDBY, FakeApp

pytestmark = pytest.mark.anyio


def settings(**overrides) -> Settings:
    values = dict(
        url="http://app.test",
        client_id="drill-1",
        rate=50,
        standby_url="http://standby.test",
        primary_url="http://primary.test",
        probe_interval=0.05,
        replica_probe_interval=0.05,
        timeout=0.5,
    )
    values.update(overrides)
    return Settings(**values)


async def run_for(gen: LoadGenerator, seconds: float) -> None:
    stop = asyncio.Event()
    task = asyncio.create_task(gen.run(stop))
    await asyncio.sleep(seconds)
    stop.set()
    await task


async def test_canary_and_sequenced_bookings(tmp_path):
    app = FakeApp()
    path = tmp_path / "events.jsonl"
    events = EventLog(path)
    async with LoadGenerator(settings(), events, transport=app.transport()) as gen:
        canary = await gen.write_canary()
        await run_for(gen, 0.3)
    events.close()

    assert canary.confirmed and canary.seq == CANARY_SEQ
    bookings = [e for e in events.events if e.kind is Kind.BOOKING]
    seqs = [e.seq for e in bookings]
    assert seqs[0] == CANARY_SEQ
    assert sorted(seqs[1:]) == list(range(1, len(seqs)))
    assert len(seqs) >= 10
    assert all(e.confirmed and e.served_by == PRIMARY for e in bookings)
    assert all(e.created_at == app.created_at for e in bookings)
    lsns = [parse_lsn(e.commit_lsn) for e in bookings]
    assert len(set(lsns)) == len(lsns)
    # Every event made it to the file, with the database time and position.
    assert read_events(path) == events.events


async def test_primary_probe_records_the_replica_position():
    app = FakeApp()
    app.replica_lag_bytes = 0x200
    events = EventLog()
    async with LoadGenerator(settings(), events, transport=app.transport()) as gen:
        await gen.write_canary()
        await run_for(gen, 0.2)
        app.stage = "cut"
        await run_for(gen, 0.1)

    primary = [
        e for e in events.events if e.kind is Kind.STATUS and e.target is Target.PRIMARY
    ]
    answered = [e for e in primary if e.ok]
    assert answered
    for e in answered:
        assert e.replica_count == 1
        assert parse_lsn(e.wal_lsn) - parse_lsn(e.replica_flush_lsn) == 0x200
        assert e.replica_replay_lsn == e.replica_flush_lsn
    assert any(e.error == "ConnectError" for e in primary)


def test_replica_positions_takes_the_lowest():
    replicas = [
        {"flush_lsn": "1/A0", "replay_lsn": "1/90"},
        {"flush_lsn": "0/FFFFFFFF", "replay_lsn": "1/10"},
    ]
    assert replica_positions(replicas) == {
        "replica_count": 2,
        "replica_flush_lsn": "0/FFFFFFFF",
        "replica_replay_lsn": "1/10",
    }


@pytest.mark.parametrize(
    "replicas",
    [
        [],
        [{"flush_lsn": None, "replay_lsn": None}],
        [{"flush_lsn": "1/A0", "replay_lsn": "1/A0"}, {"flush_lsn": None}],
        [{"flush_lsn": "garbage", "replay_lsn": "1/A0"}],
    ],
)
def test_replica_positions_unknown(replicas):
    positions = replica_positions(replicas)
    assert positions["replica_count"] == len(replicas)
    assert positions["replica_flush_lsn"] is None


def test_replica_positions_from_a_replica():
    # A replica's /status has no replicas field.
    assert replica_positions(None) == {}


def test_parse_lsn():
    assert parse_lsn("0/0") == 0
    assert parse_lsn("0/3000148") == 0x3000148
    assert parse_lsn("1/0") == 1 << 32
    assert parse_lsn("16/B374D848") == (0x16 << 32) | 0xB374D848
    with pytest.raises(ValueError):
        parse_lsn("3000148")


async def test_records_each_failover_stage():
    app = FakeApp()
    events = EventLog()
    async with LoadGenerator(settings(), events, transport=app.transport()) as gen:
        await gen.write_canary()
        for stage in ("primary", "cut", "standby_read_only", "standby"):
            app.stage = stage
            await run_for(gen, 0.2)

    bookings = [e for e in events.events if e.kind is Kind.BOOKING]
    errors = {e.error for e in bookings if not e.confirmed}
    assert all(e.created_at is None for e in bookings if not e.confirmed)
    assert "ConnectError" in errors
    assert "read_only" in errors
    standby_writes = [e for e in bookings if e.confirmed and e.served_by == STANDBY]
    assert standby_writes, "no booking was confirmed by the standby"

    reads = [e for e in events.events if e.kind is Kind.READ]
    assert any(e.ok and e.served_by == STANDBY for e in reads)

    standby_status = [
        e for e in events.events if e.kind is Kind.STATUS and e.target is Target.STANDBY
    ]
    assert any(e.db_writable is False and e.last_replay_at for e in standby_status)
    assert any(e.db_writable is True for e in standby_status)


async def test_no_connection_reuse():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("connection"))
        return httpx.Response(201, json={})

    async with LoadGenerator(
        settings(), EventLog(), transport=httpx.MockTransport(handler)
    ) as gen:
        await gen.book(1)
    assert seen == ["close"]


async def test_skips_bookings_when_too_many_in_flight():
    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(1)
        return httpx.Response(201, json={})

    events = EventLog()
    gen = LoadGenerator(
        settings(rate=100, max_in_flight=3, timeout=5, standby_url=None),
        events,
        transport=httpx.MockTransport(slow),
    )
    await run_for(gen, 0.2)
    await gen.aclose()
    assert any(e.kind is Kind.SKIPPED for e in events.events)


async def test_route53_sample():
    class FakeRoute53:
        def get_health_check_status(self, HealthCheckId):
            assert HealthCheckId == "hc-1"
            return {
                "HealthCheckObservations": [
                    {"StatusReport": {"Status": "Failure: HTTP 503"}},
                    {"StatusReport": {"Status": "Failure: timeout"}},
                    {"StatusReport": {"Status": "Success: HTTP 200"}},
                    {"StatusReport": {"Status": "Failure: timeout"}},
                    {"StatusReport": {"Status": "Failure: timeout"}},
                    {"StatusReport": {"Status": "Failure: timeout"}},
                ]
            }

    events = EventLog()
    async with LoadGenerator(
        settings(health_check_id="hc-1"), events, route53=FakeRoute53()
    ) as gen:
        event = await gen.route53_sample()
    # 1 of 6 is below Route 53's 18% threshold.
    assert event.healthy is False
    assert event.healthy_fraction == pytest.approx(1 / 6)


async def test_route53_errors_are_recorded():
    class Broken:
        def get_health_check_status(self, HealthCheckId):
            raise RuntimeError("throttled")

    async with LoadGenerator(
        settings(health_check_id="hc-1"), EventLog(), route53=Broken()
    ) as gen:
        event = await gen.route53_sample()
    assert event.error == "throttled"
    assert event.healthy is None


def test_healthy_fraction():
    assert healthy_fraction([]) is None
    ok = {"StatusReport": {"Status": "Success: HTTP 200"}}
    assert healthy_fraction([ok, ok]) == 1.0


def test_rate_must_be_positive():
    with pytest.raises(ValueError):
        LoadGenerator(settings(rate=0), EventLog())
