"""Run with: uv run --with matplotlib --with pytest pytest scripts/tests"""

import importlib.util
import json
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "summarize", Path(__file__).parent.parent / "summarize.py"
)
summarize = importlib.util.module_from_spec(spec)
spec.loader.exec_module(summarize)


def report(
    drill_id,
    mode="warm",
    interval=30,
    threshold=3,
    total=300.0,
    lost=2,
    method="replica_at_cut",
    cost=None,
):
    meta = {
        "settings": {
            "standby_mode": mode,
            "health_check_interval_s": interval,
            "failure_threshold": threshold,
        }
    }
    if cost is not None:
        meta["standby_cost"] = {"standby_monthly_usd": cost}
    return {
        "schema_version": 2,
        "drill_id": drill_id,
        "meta": meta,
        "rto": {
            "detection_s": 40.0,
            "traffic_shift_s": 100.0,
            "read_recovery_s": 101.0,
            "write_recovery_s": total,
            "total_s": total,
        },
        "rpo": {"lost_bookings": lost, "method": method},
        "requests": {"failed_bookings": 1000},
    }


@pytest.fixture
def reports_dir(tmp_path):
    d = tmp_path / "reports"
    d.mkdir()
    for r in [
        report("a1", total=300, cost=80.5),
        report("a2", total=320, cost=80.5),
        report("a3", total=None),
        report("b1", mode="pilot", total=500, lost=5, method="audit_only"),
    ]:
        (d / f"2026-12-10-{r['drill_id']}.json").write_text(json.dumps(r))
    (d / "2026-12-10-a1.md").write_text("ignored")
    return d


def test_groups_and_medians(reports_dir):
    summary = summarize.summarise(summarize.load_reports(reports_dir))
    groups = {g.label: s for g, s in summary.items()}
    warm = groups["warm, 30 s x 3"]
    assert warm["drills"] == 3
    assert warm["recovered"] == 2
    total = warm["phases"]["write_recovery_s"]
    assert (total.median, total.low, total.high, total.n) == (310, 300, 320, 2)
    assert groups["pilot, 30 s x 3"]["audit_only"] is True
    assert warm["audit_only"] is False


def test_markdown(reports_dir):
    md = summarize.render_markdown(
        summarize.summarise(summarize.load_reports(reports_dir))
    )
    assert "| warm, 30 s x 3 | 3 (1 did not recover) |" in md
    assert "310.0 (300.0-320.0)" in md
    assert "5 (5-5) (at least) | 1000 (1000-1000) | n/a |" in md
    assert "| 80.50 (80.50-80.50) |" in md
    assert "[2026-12-10-a1.json](../../reports/drills/2026-12-10-a1.json)" in md


def boot_report(name, mode, seconds):
    return {
        "schema_version": 1,
        "kind": "boot_time",
        "experiment_id": name,
        "meta": {"settings": {"boot_mode": mode}},
        "rounds": [{"healthy_s": s} for s in seconds],
        "_file": f"{name}.json",
    }


def test_boot_reports_have_their_own_table(reports_dir):
    drills = summarize.load_reports(reports_dir)
    boots = [
        boot_report("b1", "baked", [60.0, 64.0]),
        boot_report("b2", "baked", [70.0]),
        boot_report("c1", "configure", [300.0, 320.0, 340.0]),
    ]
    summary = summarize.summarise(drills + boots)
    assert sum(s["drills"] for s in summary.values()) == 4
    boot = summarize.summarise_boot(drills + boots)
    assert list(boot) == ["baked", "configure"]
    md = summarize.render_markdown(summary, boot)
    assert "| baked | 3 | 64.0 (60.0-70.0) | [b1.json]" in md
    assert "| configure | 3 | 320.0 (300.0-340.0) |" in md
    only_boot = summarize.render_markdown({}, boot)
    assert "Experiment 3" in only_boot
    assert "No drill reports yet" not in only_boot


def test_no_reports(tmp_path):
    md = summarize.render_markdown(summarize.summarise([]))
    assert "No drill reports yet" in md


def test_output_is_reproducible(reports_dir, tmp_path):
    out1, out2 = tmp_path / "o1", tmp_path / "o2"
    for out in (out1, out2):
        summarize.main(["--reports", str(reports_dir), "--out", str(out)])
    for name in ("README.md", "rto.svg", "rpo.svg"):
        assert (out1 / name).read_bytes() == (out2 / name).read_bytes(), name


def test_skips_unknown_schema(tmp_path):
    (tmp_path / "x.json").write_text(json.dumps({"schema_version": 99}))
    # A drill report from before ADR 0022.
    (tmp_path / "y.json").write_text(json.dumps({"schema_version": 1}))
    assert summarize.load_reports(tmp_path) == []
