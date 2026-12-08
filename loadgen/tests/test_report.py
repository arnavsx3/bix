import json

from bix_loadgen.analysis import Phases, Replication
from bix_loadgen.audit import Audit, LostBooking
from bix_loadgen.report import (
    SCHEMA_VERSION,
    build_report,
    render_markdown,
    write_report,
)

T0 = 1_796_724_000.0  # 2026-12-08T10:00:00Z


def phases(progressed=False, write_recovery=300.04):
    return Phases(
        t0=T0,
        standby_region="us-west-1",
        detection_s=30.123,
        traffic_shift_s=90.0,
        read_recovery_s=91.0,
        write_recovery_s=write_recovery,
        bookings_after_t0=1500,
        failed_bookings=1490,
        skipped_bookings=0,
        replication=Replication(
            last_replay_at_t0=T0 - 1.2, lag_at_t0_s=1.2, progressed_after_t0=progressed
        ),
    )


LOST = (LostBooking(41, -1.5), LostBooking(42, -0.4))


def audit(lost=LOST):
    return Audit(
        audited_region="us-west-1",
        confirmed=1000,
        stored=998,
        lost=list(lost),
        unconfirmed_stored=3,
    )


META = {
    "git_sha": "abc1234",
    "settings": {"standby_mode": "warm", "health_check_interval_s": 30},
}


def test_report_fields():
    report = build_report(drill_id="d1", meta=META, phases=phases(), audit=audit())
    assert report["schema_version"] == SCHEMA_VERSION
    assert report["t0"] == "2026-12-08T10:00:00.000+00:00"
    assert report["rto"]["detection_s"] == 30.12
    assert report["rto"]["total_s"] == 300.04
    assert report["rpo"] == {
        "lost_bookings": 2,
        "bound": "exact",
        "window_start_s": -1.5,
        "window_end_s": -0.4,
        "lost_seqs": [41, 42],
        "lost_seqs_truncated": False,
    }
    assert report["replication"]["lag_at_t0_s"] == 1.2
    json.dumps(report)  # must serialise


def test_rpo_bound():
    lower = build_report(drill_id="d", meta={}, phases=phases(True), audit=audit())
    assert lower["rpo"]["bound"] == "lower_bound"
    unknown_phases = phases()
    unknown_phases = Phases(
        **{**unknown_phases.__dict__, "replication": Replication(None, None, None)}
    )
    unknown = build_report(drill_id="d", meta={}, phases=unknown_phases, audit=audit())
    assert unknown["rpo"]["bound"] == "unknown"


def test_markdown():
    md = render_markdown(
        build_report(drill_id="d1", meta=META, phases=phases(), audit=audit())
    )
    assert md.startswith("# Drill d1")
    assert "| **Total RTO** | **300.0** |" in md
    assert "**Lost confirmed bookings:** 2 (exact" in md
    assert "41, 42" in md
    assert "| standby_mode | warm |" in md
    assert "**Replica lag at T0:** 1.2 s" in md


def test_markdown_cut_duration():
    meta = {**META, "cut_duration_s": 0.4}
    md = render_markdown(
        build_report(drill_id="d1", meta=meta, phases=phases(), audit=audit())
    )
    assert "- **Cut took:** 0.40 s, from the first subnet to T0" in md


def test_markdown_standby_cost():
    meta = {
        **META,
        "standby_cost": {"standby_monthly_usd": 76.871, "source": "infracost"},
    }
    md = render_markdown(
        build_report(drill_id="d1", meta=meta, phases=phases(), audit=audit())
    )
    assert "**Standby region cost:** USD 76.87 per month (infracost)." in md
    assert "Standby region cost" not in render_markdown(
        build_report(drill_id="d1", meta=META, phases=phases(), audit=audit())
    )


def test_markdown_when_never_recovered():
    report = build_report(
        drill_id="d1", meta={}, phases=phases(write_recovery=None), audit=audit(lost=())
    )
    md = render_markdown(report)
    assert "| **Total RTO** | **not reached** |" in md
    assert "Confirmed between" not in md


def test_markdown_unknown_lag():
    no_probes = Phases(
        **{**phases().__dict__, "replication": Replication(None, None, None)}
    )
    md = render_markdown(
        build_report(drill_id="d", meta={}, phases=no_probes, audit=audit())
    )
    assert "**Replica lag at T0:** unknown" in md
    assert "bound unknown" in md


def test_write_report(tmp_path):
    report = build_report(drill_id="d1", meta=META, phases=phases(), audit=audit())
    json_path, md_path = write_report(report, tmp_path / "reports")
    assert json_path.name == "2026-12-08-d1.json"
    assert md_path.name == "2026-12-08-d1.md"
    assert json.loads(json_path.read_text())["drill_id"] == "d1"


def test_markdown_workflow_timeline():
    meta = {
        "failover_workflow": [
            {
                "execution": "e",
                "event": "ExecutionStarted",
                "state": None,
                "at_s": 41.0,
            },
            {
                "execution": "e",
                "event": "TaskStateEntered",
                "state": "Promote replica",
                "at_s": 41.5,
            },
        ]
    }
    md = render_markdown(
        build_report(drill_id="d", meta=meta, phases=phases(), audit=audit())
    )
    assert "## Failover workflow (seconds after T0)" in md
    assert "| 41.5 | TaskStateEntered | Promote replica |" in md
