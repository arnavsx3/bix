import json
from dataclasses import replace

from bix_loadgen.analysis import Phases, PrimaryView, Replication
from bix_loadgen.audit import (
    AT_CUT,
    AUDIT_ONLY,
    PRIMARY_LSN,
    Audit,
    DataLoss,
    LostBooking,
)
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
            last_replay_at_t0=T0 - 1.2,
            probe_age_s=0.18,
            lag_at_t0_s=1.2,
            progressed_after_t0=progressed,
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


def loss(lost=LOST, method=AT_CUT, by_method=None):
    found = len(lost) if method != AUDIT_ONLY else None
    return DataLoss(
        method=method,
        lost=list(lost),
        missing_at_cut=found,
        missing_after_failover=1,
        by_method=by_method
        or {m: found if m == method else None for m in (PRIMARY_LSN, AT_CUT)},
    )


PRIMARY_VIEW = PrimaryView(
    flush_lsn_at_t0="1/A0",
    wal_lsn_at_t0="1/12A0",
    lag_bytes_at_t0=0x1200,
    probe_age_s=0.123,
    replica_count=1,
)


def primary_report(by_method):
    return build_report(
        drill_id="d1",
        meta=META,
        phases=replace(phases(), primary=PRIMARY_VIEW),
        audit=audit(),
        loss=loss(method=PRIMARY_LSN, by_method=by_method),
    )


META = {
    "git_sha": "abc1234",
    "settings": {"standby_mode": "warm", "health_check_interval_s": 30},
}


def test_report_fields():
    report = build_report(
        drill_id="d1", meta=META, phases=phases(), audit=audit(), loss=loss()
    )
    assert report["schema_version"] == SCHEMA_VERSION
    assert report["t0"] == "2026-12-08T10:00:00.000+00:00"
    assert report["rto"]["detection_s"] == 30.12
    assert report["rto"]["total_s"] == 300.04
    assert report["rpo"] == {
        "lost_bookings": 2,
        "method": "replica_at_cut",
        "missing_at_cut": 2,
        "missing_after_failover": 1,
        "by_method": {"primary_lsn_at_cut": None, "replica_at_cut": 2},
        "window_start_s": -1.5,
        "window_end_s": -0.4,
        "lost_seqs": [41, 42],
        "lost_seqs_truncated": False,
    }
    assert report["replication"]["lag_at_t0_s"] == 1.2
    assert report["replication"]["probe_age_s"] == 0.18
    assert report["replication"]["primary"] == {
        "flush_lsn_at_t0": None,
        "wal_lsn_at_t0": None,
        "lag_bytes_at_t0": None,
        "probe_age_s": None,
        "replica_count": None,
    }
    json.dumps(report)  # must serialise


def test_report_fields_from_the_primary():
    report = primary_report({PRIMARY_LSN: 2, AT_CUT: 3})
    assert report["schema_version"] == 3
    assert report["rpo"]["method"] == "primary_lsn_at_cut"
    assert report["rpo"]["by_method"] == {
        "primary_lsn_at_cut": 2,
        "replica_at_cut": 3,
    }
    assert report["replication"]["primary"]["flush_lsn_at_t0"] == "1/A0"
    assert report["replication"]["primary"]["probe_age_s"] == 0.12


def test_markdown_from_the_primary():
    md = render_markdown(primary_report({PRIMARY_LSN: 2, AT_CUT: 3}))
    assert (
        "- Past the replica's flush position at the cut: 2, from a primary probe "
        "0.1 s before T0 (the RPO)\n" in md
    )
    assert (
        "- After the replica's replay time at the cut: 3, from a replica probe "
        "0.2 s before T0 (for comparison)\n" in md
    )
    assert "- Missing after failover: 1\n" in md
    assert "**Replica flush position at T0:** `1/A0`, 4,608 bytes behind" in md


def test_markdown_from_the_primary_without_the_standby_check():
    # Pilot light: no standby app server to ask before the cut.
    md = render_markdown(primary_report({PRIMARY_LSN: 2, AT_CUT: None}))
    assert "- After the replica's replay time at the cut: not measured\n" in md


def test_markdown_schema_2_report():
    """Reports already merged have no by_method or primary view."""
    report = build_report(
        drill_id="d1", meta=META, phases=phases(), audit=audit(), loss=loss()
    )
    del report["rpo"]["by_method"]
    del report["replication"]["primary"]
    md = render_markdown(report)
    assert "- After the replica's replay time at the cut: 2, from a replica" in md
    assert "flush position" not in md


def test_markdown_audit_only():
    report = build_report(
        drill_id="d",
        meta={},
        phases=phases(),
        audit=audit(),
        loss=loss(method=AUDIT_ONLY),
    )
    assert report["rpo"]["missing_at_cut"] is None
    md = render_markdown(report)
    assert "- At least this many: no replica position at the cut" in md
    assert "at the cut:" not in md


def test_markdown():
    md = render_markdown(
        build_report(
            drill_id="d1", meta=META, phases=phases(), audit=audit(), loss=loss()
        )
    )
    assert md.startswith("# Drill d1")
    assert "| **Total RTO** | **300.0** |" in md
    assert "- **Lost confirmed bookings (RPO):** 2\n" in md
    assert (
        "- After the replica's replay time at the cut: 2, from a replica probe "
        "0.2 s before T0 (the RPO)\n" in md
    )
    assert "Past the replica's flush position" not in md
    assert "- Missing after failover: 1\n" in md
    assert "41, 42" in md
    assert "| standby_mode | warm |" in md
    assert "**Replica lag at T0:** 1.2 s" in md
    assert "**Replica kept replaying after the cut:** no" in md


def test_markdown_cut_duration():
    meta = {**META, "cut_duration_s": 0.4}
    md = render_markdown(
        build_report(
            drill_id="d1", meta=meta, phases=phases(), audit=audit(), loss=loss()
        )
    )
    assert "- **Cut took:** 0.40 s, from the first subnet to T0" in md


def test_markdown_standby_cost():
    meta = {
        **META,
        "standby_cost": {"standby_monthly_usd": 76.871, "source": "infracost"},
    }
    md = render_markdown(
        build_report(
            drill_id="d1", meta=meta, phases=phases(), audit=audit(), loss=loss()
        )
    )
    assert "**Standby region cost:** USD 76.87 per month (infracost)." in md
    assert "Standby region cost" not in render_markdown(
        build_report(
            drill_id="d1", meta=META, phases=phases(), audit=audit(), loss=loss()
        )
    )


def test_markdown_when_never_recovered():
    report = build_report(
        drill_id="d1",
        meta={},
        phases=phases(write_recovery=None),
        audit=audit(lost=()),
        loss=loss(lost=()),
    )
    md = render_markdown(report)
    assert "| **Total RTO** | **not reached** |" in md
    assert "Confirmed between" not in md


def test_markdown_unknown_lag():
    no_probes = Phases(
        **{**phases().__dict__, "replication": Replication(None, None, None, None)}
    )
    md = render_markdown(
        build_report(
            drill_id="d",
            meta={},
            phases=no_probes,
            audit=audit(),
            loss=loss(method=AUDIT_ONLY),
        )
    )
    assert "**Replica lag at T0:** unknown" in md
    assert "**Replica kept replaying after the cut:** unknown" in md


def test_write_report(tmp_path):
    report = build_report(
        drill_id="d1", meta=META, phases=phases(), audit=audit(), loss=loss()
    )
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
        build_report(
            drill_id="d", meta=meta, phases=phases(), audit=audit(), loss=loss()
        )
    )
    assert "## Failover workflow (seconds after T0)" in md
    assert "| 41.5 | TaskStateEntered | Promote replica |" in md
