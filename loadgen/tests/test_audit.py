from dataclasses import replace

import httpx
import pytest

from bix_loadgen.analysis import PrimaryView, Replication
from bix_loadgen.audit import (
    AT_CUT,
    AUDIT_ONLY,
    PRIMARY_LSN,
    compare,
    data_loss,
    fetch_stored_seqs,
)
from bix_loadgen.events import Event, Kind, Target
from tests.fakes import STANDBY, FakeApp

T0 = 1_000.0


def booking(seq, received, confirmed=True, created_at=None):
    return Event(
        kind=Kind.BOOKING,
        sent_at=received - 0.05,
        received_at=received,
        target=Target.MAIN,
        status=201 if confirmed else None,
        seq=seq,
        confirmed=confirmed,
        created_at=created_at,
    )


def stored_at(seconds_after_epoch: float) -> str:
    """An app timestamp, `seconds_after_epoch` after 1970-01-01."""
    from datetime import UTC, datetime

    return datetime.fromtimestamp(seconds_after_epoch, UTC).isoformat()


def repl(replay_at: float | None) -> Replication:
    return Replication(
        last_replay_at_t0=replay_at,
        probe_age_s=0.2,
        lag_at_t0_s=None,
        progressed_after_t0=True,
    )


def timed_events():
    """Bookings stored by the primary 3, 2, 1 and 0.5 s before T0."""
    return [
        booking(1, T0 - 3, created_at=stored_at(T0 - 3.01)),
        booking(2, T0 - 2, created_at=stored_at(T0 - 2.01)),
        booking(3, T0 - 1, created_at=stored_at(T0 - 1.01)),
        booking(4, T0 - 0.5, created_at=stored_at(T0 - 0.51)),
        booking(5, T0 + 1, confirmed=False),
    ]


def test_data_loss_counts_what_the_replica_lacked_at_the_cut():
    events = timed_events()
    # The replica caught up after the cut, so the audit finds nothing.
    audit = compare(events, {1, 2, 3, 4}, T0, STANDBY)
    loss = data_loss(events, audit, repl(T0 - 2.0), T0)
    assert loss.method == AT_CUT
    assert [b.seq for b in loss.lost] == [3, 4]
    assert loss.missing_at_cut == 2
    assert loss.missing_after_failover == 0
    assert loss.lost_window_s == pytest.approx((-1.0, -0.5))


def test_data_loss_includes_what_the_audit_finds():
    events = timed_events()
    # 2 was on the replica at the cut by its timestamp, but is missing.
    audit = compare(events, {1, 3}, T0, STANDBY)
    loss = data_loss(events, audit, repl(T0 - 1.5), T0)
    assert [b.seq for b in loss.lost] == [2, 3, 4]
    assert loss.missing_at_cut == 2
    assert loss.missing_after_failover == 2


def test_data_loss_without_replica_position_is_the_audit_only():
    events = timed_events()
    audit = compare(events, {1, 2, 3}, T0, STANDBY)
    loss = data_loss(events, audit, repl(None), T0)
    assert loss.method == AUDIT_ONLY
    assert [b.seq for b in loss.lost] == [4]
    assert loss.missing_at_cut is None


def test_data_loss_without_database_times_is_the_audit_only():
    events = [booking(1, T0 - 2), booking(2, T0 - 1)]
    audit = compare(events, {1}, T0, STANDBY)
    loss = data_loss(events, audit, repl(T0 - 5), T0)
    assert loss.method == AUDIT_ONLY
    assert [b.seq for b in loss.lost] == [2]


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


def with_lsns(events):
    """Gives each booking before the cut a commit position: seq N at N * 0x100."""
    return [
        replace(e, commit_lsn=f"0/{e.seq * 0x100:X}") if e.sent_at < T0 else e
        for e in events
    ]


def test_data_loss_counts_bookings_past_the_flush_position():
    events = with_lsns(timed_events())
    audit = compare(events, {1, 2, 3, 4}, T0, STANDBY)
    # Flushed up to booking 2's commit: 3 and 4 were not safe.
    loss = data_loss(events, audit, repl(T0 - 2.5), T0, PrimaryView("0/200"))
    assert loss.method == PRIMARY_LSN
    assert [b.seq for b in loss.lost] == [3, 4]
    assert loss.missing_at_cut == 2
    # The replay time check ran too, and is kept for comparison only.
    assert loss.by_method == {PRIMARY_LSN: 2, AT_CUT: 3}


def test_data_loss_commit_at_the_flush_position_is_safe():
    events = with_lsns(timed_events())
    audit = compare(events, {1, 2, 3, 4}, T0, STANDBY)
    loss = data_loss(events, audit, repl(None), T0, PrimaryView("0/400"))
    assert loss.method == PRIMARY_LSN
    assert loss.lost == []
    assert loss.by_method == {PRIMARY_LSN: 0, AT_CUT: None}


def test_data_loss_primary_check_includes_the_audit():
    events = with_lsns(timed_events())
    audit = compare(events, {2, 3}, T0, STANDBY)
    loss = data_loss(events, audit, repl(None), T0, PrimaryView("0/300"))
    # 4 was past the flush position; 1 and 4 are missing after failover.
    assert [b.seq for b in loss.lost] == [1, 4]
    assert loss.missing_at_cut == 1
    assert loss.missing_after_failover == 2


def test_data_loss_lsn_compares_as_numbers_not_text():
    events = [replace(booking(1, T0 - 1), commit_lsn="0/A00")]
    audit = compare(events, {1}, T0, STANDBY)
    # As text "0/A00" sorts before "0/FF", but 0xA00 is past 0xFF.
    loss = data_loss(events, audit, repl(None), T0, PrimaryView("0/FF"))
    assert loss.missing_at_cut == 1


def test_data_loss_falls_back_without_commit_positions():
    events = timed_events()
    audit = compare(events, {1, 2, 3, 4}, T0, STANDBY)
    loss = data_loss(events, audit, repl(T0 - 2.0), T0, PrimaryView("0/200"))
    assert loss.method == AT_CUT
    assert loss.by_method == {PRIMARY_LSN: None, AT_CUT: 2}


def test_data_loss_falls_back_without_a_flush_position():
    events = with_lsns(timed_events())
    audit = compare(events, {1, 2, 3, 4}, T0, STANDBY)
    loss = data_loss(events, audit, repl(None), T0, PrimaryView())
    assert loss.method == AUDIT_ONLY
    assert loss.missing_at_cut is None
    assert loss.by_method == {PRIMARY_LSN: None, AT_CUT: None}
