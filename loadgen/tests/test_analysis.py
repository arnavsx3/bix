import pytest

from bix_loadgen.analysis import PrimaryView, measure, primary_view, replication
from bix_loadgen.events import Event, Kind, Target

T0 = 1_000.0
PRIMARY, STANDBY = "us-east-1", "us-west-1"


def booking(sent, *, status=201, region=PRIMARY, seq=1, latency=0.05, created_at=None):
    ok = status in (200, 201)
    return Event(
        kind=Kind.BOOKING,
        sent_at=sent,
        received_at=sent + latency,
        target=Target.MAIN,
        status=status,
        served_by=region if status else None,
        seq=seq,
        confirmed=ok,
        error=None if ok else ("read_only" if status == 503 else "ConnectError"),
        created_at=created_at,
    )


def read(sent, *, status=200, region=PRIMARY):
    return Event(
        kind=Kind.READ,
        sent_at=sent,
        received_at=sent + 0.05,
        target=Target.MAIN,
        status=status,
        served_by=region if status else None,
    )


def r53(sent, healthy):
    return Event(
        kind=Kind.ROUTE53, sent_at=sent, received_at=sent + 0.1, healthy=healthy
    )


def standby_status(sent, replay_iso, writable=False):
    return Event(
        kind=Kind.STATUS,
        sent_at=sent,
        received_at=sent + 0.05,
        target=Target.STANDBY,
        status=200,
        served_by=STANDBY,
        db_writable=writable,
        last_replay_at=replay_iso,
    )


def failover_events():
    return [
        booking(T0 - 2, seq=1),
        booking(T0 - 1, seq=2),
        r53(T0 - 1, True),
        # Cut at T0
        booking(T0 + 1, status=None, seq=3),
        r53(T0 + 20, True),
        r53(T0 + 30, False),  # detection: 30.1
        read(T0 + 40, status=None),
        booking(T0 + 90, status=503, region=STANDBY, seq=4),  # traffic shift: 90.05
        read(T0 + 91, region=STANDBY),  # read recovery: 91.05
        booking(T0 + 200, status=503, region=STANDBY, seq=5),
        booking(T0 + 300, region=STANDBY, seq=6),  # write recovery: 300.05
        booking(T0 + 301, region=STANDBY, seq=7),
    ]


def test_phases():
    phases = measure(failover_events(), T0, STANDBY)
    assert phases.detection_s == pytest.approx(30.1)
    assert phases.traffic_shift_s == pytest.approx(90.05)
    assert phases.read_recovery_s == pytest.approx(91.05)
    assert phases.write_recovery_s == pytest.approx(300.05)
    assert phases.total_rto_s == phases.write_recovery_s
    assert phases.bookings_after_t0 == 5
    # seq 3, 4 and 5 failed before write recovery; 6 and 7 did not fail.
    assert phases.failed_bookings == 3


def test_phases_not_reached():
    events = [booking(T0 - 1), booking(T0 + 1, status=None, seq=2)]
    phases = measure(events, T0, STANDBY)
    assert phases.detection_s is None
    assert phases.traffic_shift_s is None
    assert phases.write_recovery_s is None
    assert phases.failed_bookings == 1


def test_events_before_t0_do_not_count():
    events = [booking(T0 - 5, region=STANDBY), booking(T0 + 10, region=STANDBY, seq=2)]
    assert measure(events, T0, STANDBY).write_recovery_s == pytest.approx(10.05)


def test_standby_probes_do_not_count_as_traffic_shift():
    events = [standby_status(T0 + 1, "1970-01-01T00:16:39+00:00")]
    assert measure(events, T0, STANDBY).traffic_shift_s is None


def test_replication_stopped_at_cut():
    events = [
        standby_status(T0 - 2, "1970-01-01T00:16:37.500+00:00"),
        standby_status(T0 - 1, "1970-01-01T00:16:38.800+00:00"),
        standby_status(T0 + 5, "1970-01-01T00:16:38.800+00:00"),
        standby_status(T0 + 60, "1970-01-01T00:16:38.800+00:00"),
    ]
    repl = replication(events, T0)
    assert repl.last_replay_at_t0 == pytest.approx(998.8)
    # The probe sent at T0 - 1 was answered 0.05 s later.
    assert repl.probe_age_s == pytest.approx(0.95)
    # No bookings with the database time, so no lag.
    assert repl.lag_at_t0_s is None
    assert repl.progressed_after_t0 is False


def test_lag_is_on_the_database_clock():
    events = [
        booking(T0 - 2, seq=1, created_at="1970-01-01T00:16:38.000+00:00"),
        booking(T0 - 1, seq=2, created_at="1970-01-01T00:16:39.500+00:00"),
        standby_status(T0 - 1, "1970-01-01T00:16:38.000+00:00"),
        # Stored by the standby after failover, on its own clock: ignored.
        booking(T0 + 90, seq=3, region=STANDBY, created_at="1970-01-01T00:18:10+00:00"),
    ]
    assert replication(events, T0).lag_at_t0_s == pytest.approx(1.5)


def test_probe_answered_after_the_cut_is_not_the_position_at_the_cut():
    late = standby_status(T0 - 0.02, "1970-01-01T00:16:39.900+00:00")
    events = [standby_status(T0 - 1, "1970-01-01T00:16:38.800+00:00"), late]
    assert late.received_at > T0
    assert replication(events, T0).last_replay_at_t0 == pytest.approx(998.8)


def test_replication_continued_after_cut():
    events = [
        standby_status(T0 - 1, "1970-01-01T00:16:38.800+00:00"),
        standby_status(T0 + 5, "1970-01-01T00:16:39.900+00:00"),
    ]
    assert replication(events, T0).progressed_after_t0 is True


def test_replication_ignores_probes_after_promotion():
    events = [
        standby_status(T0 - 1, "1970-01-01T00:16:38.800+00:00"),
        standby_status(T0 + 300, "1970-01-01T00:21:40+00:00", writable=True),
    ]
    assert replication(events, T0).progressed_after_t0 is None


def test_replication_unknown_without_probes():
    repl = replication([], T0)
    assert repl.last_replay_at_t0 is None
    assert repl.progressed_after_t0 is None


def primary_status(sent, flush, wal=None, *, writable=True, latency=0.05):
    return Event(
        kind=Kind.STATUS,
        sent_at=sent,
        received_at=sent + latency,
        target=Target.PRIMARY,
        status=200,
        served_by=PRIMARY,
        db_writable=writable,
        wal_lsn=wal or flush,
        replica_count=1,
        replica_flush_lsn=flush,
        replica_replay_lsn=flush,
    )


def test_primary_view_at_the_cut():
    events = [
        primary_status(T0 - 1, "0/1000", "0/1200"),
        primary_status(T0 - 0.3, "0/2000", "0/2400"),
        # Answered after T0: not the position at the cut.
        primary_status(T0 - 0.02, "0/3000"),
    ]
    view = primary_view(events, T0)
    assert view.flush_lsn_at_t0 == "0/2000"
    assert view.wal_lsn_at_t0 == "0/2400"
    assert view.lag_bytes_at_t0 == 0x400
    assert view.probe_age_s == pytest.approx(0.25)
    assert view.replica_count == 1


def test_primary_view_takes_the_highest_position():
    # A slow answer arrives last but holds an older position.
    events = [
        primary_status(T0 - 0.5, "0/2000", latency=0.1),
        primary_status(T0 - 0.9, "0/1000", latency=0.6),
    ]
    view = primary_view(events, T0)
    assert view.flush_lsn_at_t0 == "0/2000"
    assert view.probe_age_s == pytest.approx(0.4)


def test_primary_view_ignores_answers_without_a_position():
    events = [
        primary_status(T0 - 1, None),
        # A primary that is not writable is not the primary.
        primary_status(T0 - 1, "0/1000", writable=False),
        # The main name's probes are not the primary's own.
        Event(**{**primary_status(T0 - 1, "0/1000").__dict__, "target": Target.MAIN}),
    ]
    assert primary_view(events, T0) == PrimaryView()


def test_measure_includes_the_primary_view():
    events = failover_events() + [primary_status(T0 - 1, "0/1000")]
    assert measure(events, T0, STANDBY).primary.flush_lsn_at_t0 == "0/1000"
