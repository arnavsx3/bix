"""Drill reports: JSON with a fixed schema, rendered to Markdown.

Reports are the only source of published numbers (docs/PLAN.md), so the JSON
keeps everything needed to check them: the settings, every phase, the RPO,
how it was found, and the replica's position at the cut, from the standby
(ADR 0022) and from the primary (ADR 0024).
"""

import json
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from bix_loadgen.analysis import Phases
from bix_loadgen.audit import AT_CUT, PRIMARY_LSN, Audit, DataLoss

# 2: the RPO combines the replica's position at the cut with the audit.
# 3: the position at the cut comes from the primary's WAL positions when it
#    can (ADR 0024); rpo.by_method and replication.primary are new.
SCHEMA_VERSION = 3
MAX_LISTED_LOST = 200


def build_report(
    *,
    drill_id: str,
    meta: dict[str, Any],
    phases: Phases,
    audit: Audit,
    loss: DataLoss,
) -> dict[str, Any]:
    window = loss.lost_window_s
    return {
        "schema_version": SCHEMA_VERSION,
        "drill_id": drill_id,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "meta": meta,
        "t0": datetime.fromtimestamp(phases.t0, UTC).isoformat(timespec="milliseconds"),
        "rto": {
            "detection_s": _round(phases.detection_s),
            "traffic_shift_s": _round(phases.traffic_shift_s),
            "read_recovery_s": _round(phases.read_recovery_s),
            "write_recovery_s": _round(phases.write_recovery_s),
            "total_s": _round(phases.total_rto_s),
        },
        "rpo": {
            "lost_bookings": loss.lost_count,
            "method": loss.method,
            "missing_at_cut": loss.missing_at_cut,
            "missing_after_failover": loss.missing_after_failover,
            "by_method": dict(loss.by_method),
            "window_start_s": _round(window[0]) if window else None,
            "window_end_s": _round(window[1]) if window else None,
            "lost_seqs": [b.seq for b in loss.lost[:MAX_LISTED_LOST]],
            "lost_seqs_truncated": loss.lost_count > MAX_LISTED_LOST,
        },
        "requests": {
            "bookings_after_t0": phases.bookings_after_t0,
            "failed_bookings": phases.failed_bookings,
            "skipped_bookings": phases.skipped_bookings,
        },
        "audit": {
            "audited_region": audit.audited_region,
            "confirmed": audit.confirmed,
            "stored": audit.stored,
            "unconfirmed_stored": audit.unconfirmed_stored,
        },
        "replication": {
            **_rounded(asdict(phases.replication)),
            "primary": _rounded(asdict(phases.primary)),
        },
        "standby_region": phases.standby_region,
    }


def render_markdown(report: dict[str, Any]) -> str:
    rto, rpo, req, aud = (
        report["rto"],
        report["rpo"],
        report["requests"],
        report["audit"],
    )
    meta = report["meta"]
    lines = [
        f"# Drill {report['drill_id']}",
        "",
        f"- **T0 (cut):** {report['t0']}",
        f"- **Standby region:** `{report['standby_region']}`",
        f"- **Commit:** `{meta.get('git_sha', 'unknown')}`",
    ]
    if url := meta.get("run_url"):
        lines.append(f"- **Workflow run:** {url}")
    if (cut_s := meta.get("cut_duration_s")) is not None:
        lines.append(f"- **Cut took:** {cut_s:.2f} s, from the first subnet to T0")
    if settings := meta.get("settings"):
        lines += ["", "## Settings", "", "| Setting | Value |", "|---|---|"]
        lines += [f"| {k} | {v} |" for k, v in settings.items()]
    if cost := meta.get("standby_cost"):
        lines += [
            "",
            f"**Standby region cost:** USD {cost['standby_monthly_usd']:.2f} per "
            f"month ({cost['source']}).",
        ]
    lines += [
        "",
        "## Recovery time (seconds after T0)",
        "",
        "| Phase | Seconds |",
        "|---|---|",
        f"| Detection (Route 53 unhealthy) | {_fmt(rto['detection_s'])} |",
        f"| Traffic shift (first standby response) | {_fmt(rto['traffic_shift_s'])} |",
        f"| Read recovery | {_fmt(rto['read_recovery_s'])} |",
        f"| Write recovery | {_fmt(rto['write_recovery_s'])} |",
        f"| **Total RTO** | **{_fmt(rto['total_s'])}** |",
        "",
        "## Data loss",
        "",
        f"- **Lost confirmed bookings (RPO):** {rpo['lost_bookings']}",
    ]
    repl = report["replication"]
    primary = repl.get("primary") or {}
    by_method = rpo.get("by_method") or {rpo["method"]: rpo["missing_at_cut"]}
    from_primary = by_method.get(PRIMARY_LSN)
    from_standby = by_method.get(AT_CUT)
    if rpo["method"] == PRIMARY_LSN:
        lines.append(
            f"- Past the replica's flush position at the cut: {from_primary}, "
            f"from a primary probe {_seconds(primary.get('probe_age_s'))} "
            "before T0 (the RPO)"
        )
    if rpo["method"] in (PRIMARY_LSN, AT_CUT):
        if from_standby is None:
            lines.append("- After the replica's replay time at the cut: not measured")
        else:
            suffix = " (the RPO)" if rpo["method"] == AT_CUT else " (for comparison)"
            lines.append(
                f"- After the replica's replay time at the cut: {from_standby}, "
                f"from a replica probe {_seconds(repl['probe_age_s'])} before "
                f"T0{suffix}"
            )
        lines.append(f"- Missing after failover: {rpo['missing_after_failover']}")
    else:
        lines.append(
            "- At least this many: no replica position at the cut, so this is "
            "only the audit after failover"
        )
    if rpo["window_start_s"] is not None:
        lines.append(
            f"- **Confirmed between:** {_fmt(rpo['window_start_s'])} s and "
            f"{_fmt(rpo['window_end_s'])} s after T0"
        )
    if rpo["lost_seqs"]:
        listed = ", ".join(str(s) for s in rpo["lost_seqs"])
        more = " (list truncated)" if rpo["lost_seqs_truncated"] else ""
        lines.append(f"- **Lost sequence numbers:** {listed}{more}")
    if primary.get("flush_lsn_at_t0"):
        lag = primary.get("lag_bytes_at_t0")
        lines.append(
            f"- **Replica flush position at T0:** `{primary['flush_lsn_at_t0']}`, "
            f"{'unknown' if lag is None else f'{lag:,}'} bytes behind the primary"
        )
    lines += [
        f"- **Replica lag at T0:** {_seconds(repl['lag_at_t0_s'])}",
        f"- **Replica kept replaying after the cut:** "
        f"{_yes_no(repl['progressed_after_t0'])}",
        "",
        "## Requests",
        "",
        f"- Bookings attempted after T0: {req['bookings_after_t0']}",
        f"- Failed before write recovery: {req['failed_bookings']}",
        f"- Skipped because of overload: {req['skipped_bookings']}",
        f"- Audit: {aud['confirmed']} confirmed, {aud['stored']} stored in "
        f"`{aud['audited_region']}`, {aud['unconfirmed_stored']} stored without "
        "confirmation",
        "",
    ]
    if timeline := meta.get("failover_workflow"):
        lines += [
            "## Failover workflow (seconds after T0)",
            "",
            "| Seconds | Event | State |",
            "|---|---|---|",
        ]
        lines += [
            f"| {e['at_s']:.1f} | {e['event']} | {e.get('state') or ''} |"
            for e in timeline
        ]
        lines.append("")
    return "\n".join(lines)


def write_report(report: dict[str, Any], out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    date = report["t0"][:10]
    stem = out_dir / f"{date}-{report['drill_id']}"
    json_path = stem.with_suffix(".json")
    md_path = stem.with_suffix(".md")
    json_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown(report), encoding="utf-8")
    return json_path, md_path


def _rounded(values: dict[str, Any]) -> dict[str, Any]:
    return {k: _round(v) if isinstance(v, float) else v for k, v in values.items()}


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 2)


def _fmt(value: float | None) -> str:
    return "not reached" if value is None else f"{value:.1f}"


def _seconds(value: float | None) -> str:
    return "unknown" if value is None else f"{value:.1f} s"


def _yes_no(value: bool | None) -> str:
    return "unknown" if value is None else ("yes" if value else "no")
