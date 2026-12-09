import httpx
import pytest

from bix_loadgen.audit import compare, fetch_stored_seqs
from bix_loadgen.events import Event, Kind, Target
from tests.fakes import STANDBY, FakeApp

T0 = 1_000.0


def booking(seq, received, confirmed=True):
    return Event(
        kind=Kind.BOOKING,
        sent_at=received - 0.05,
        received_at=received,
        target=Target.MAIN,
        status=201 if confirmed else None,
        seq=seq,
        confirmed=confirmed,
    )


def test_compare_finds_lost_bookings():
    events = [
        booking(0, T0 - 60),
        booking(1, T0 - 3),
        booking(2, T0 - 2),
        booking(3, T0 - 0.5),
        booking(4, T0 + 1, confirmed=False),
        booking(5, T0 + 2, confirmed=False),
        booking(6, T0 + 300),
    ]
    # 2 and 3 were confirmed but never replicated. 5 failed for the client but
    # was stored anyway.
    stored = {0, 1, 5, 6}
    audit = compare(events, stored, T0, STANDBY)
    assert audit.confirmed == 5
    assert audit.stored == 4
    assert [b.seq for b in audit.lost] == [2, 3]
    assert audit.lost_count == 2
    assert audit.lost_window_s == pytest.approx((-2.0, -0.5))
    assert audit.unconfirmed_stored == 1
    assert audit.audited_region == STANDBY


def test_compare_nothing_lost():
    audit = compare([booking(1, T0 - 1)], {1}, T0, STANDBY)
    assert audit.lost == []
    assert audit.lost_window_s is None


def test_retried_canary_keeps_first_confirmation():
    events = [
        booking(0, T0 - 10, confirmed=False),
        booking(0, T0 - 9),
        booking(0, T0 - 8),
    ]
    audit = compare(events, set(), T0, STANDBY)
    assert audit.confirmed == 1
    assert audit.lost[0].confirmed_s == pytest.approx(-9)


@pytest.mark.anyio
async def test_fetch_pages_through_everything(monkeypatch):
    monkeypatch.setattr("bix_loadgen.audit.PAGE_SIZE", 3)
    app = FakeApp()
    app.stage = "standby"
    app.stored = {s: STANDBY for s in range(10)}
    seqs, region = await fetch_stored_seqs(
        "http://standby.test", "drill-1", transport=app.transport()
    )
    assert seqs == set(range(10))
    assert region == STANDBY


@pytest.mark.anyio
async def test_fetch_refuses_mixed_regions(monkeypatch):
    monkeypatch.setattr("bix_loadgen.audit.PAGE_SIZE", 1)
    regions = iter(["us-east-1", "us-west-1"])

    def handler(request):
        after = int(request.url.params["after_seq"])
        body = {"seqs": [after + 1], "next_after_seq": after + 1 if after < 0 else None}
        return httpx.Response(200, json=body, headers={"X-Bix-Region": next(regions)})

    with pytest.raises(RuntimeError, match="more than one region"):
        await fetch_stored_seqs(
            "http://x.test", "drill-1", transport=httpx.MockTransport(handler)
        )


@pytest.mark.anyio
async def test_fetch_retries_while_the_database_restarts():
    answers = iter(["refuse", 503, 200])

    def handler(request):
        answer = next(answers)
        if answer == "refuse":
            raise httpx.ConnectError("restarting", request=request)
        if answer == 503:
            return httpx.Response(503, json={"error": "db_unavailable"})
        body = {"seqs": [1, 2], "next_after_seq": None}
        return httpx.Response(200, json=body, headers={"X-Bix-Region": STANDBY})

    seqs, region = await fetch_stored_seqs(
        "http://standby.test",
        "drill-1",
        transport=httpx.MockTransport(handler),
        retry_every_s=0,
    )
    assert seqs == {1, 2}
    assert region == STANDBY


@pytest.mark.anyio
async def test_fetch_gives_up_after_retry_time():
    def handler(request):
        return httpx.Response(503, json={"error": "db_unavailable"})

    with pytest.raises(RuntimeError, match="audit read failed"):
        await fetch_stored_seqs(
            "http://standby.test",
            "drill-1",
            transport=httpx.MockTransport(handler),
            retry_for_s=0,
            retry_every_s=0,
        )
