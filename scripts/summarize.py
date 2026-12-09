# /// script
# requires-python = ">=3.13"
# dependencies = ["matplotlib>=3.11,<4"]
# ///
"""Summarises committed drill reports into a results page and charts.

    uv run scripts/summarize.py [--reports reports/drills] [--out docs/results]

Reads every reports/drills/*.json, groups drills by their settings (standby
mode, health check interval, failure threshold), and writes:

- docs/results/README.md: medians with min, max and the number of drills
- docs/results/rto.svg: total RTO by phase for each group
- docs/results/rpo.svg: lost bookings for each group

Boot-time reports from experiment 3 (scripts/boot_time.py) get their own
table, grouped by boot mode.

Only committed reports are read, so every published number comes from one
(docs/PLAN.md). The output is the same on every run for the same reports,
so a re-run shows up as no diff.
"""

import argparse
import json
import statistics
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PHASES = (
    ("detection_s", "Detection"),
    ("traffic_shift_s", "Traffic shift"),
    ("read_recovery_s", "Read recovery"),
    ("write_recovery_s", "Write recovery (total RTO)"),
)


@dataclass(frozen=True)
class Group:
    standby_mode: str
    interval_s: int
    threshold: int

    @property
    def label(self) -> str:
        return f"{self.standby_mode}, {self.interval_s} s x {self.threshold}"


# Report schema each kind of report must have. Drill reports moved to 2
# when the RPO started using the replica's position at the cut (ADR 0022).
SCHEMAS = {"boot_time": 1, None: 2}


def load_reports(directory: Path) -> list[dict[str, Any]]:
    reports = []
    for path in sorted(directory.glob("*.json")):
        report = json.loads(path.read_text())
        if report.get("schema_version") != SCHEMAS.get(report.get("kind"), -1):
            print(f"skipping {path}: unknown schema", file=sys.stderr)
            continue
        report["_file"] = path.name
        reports.append(report)
    return reports


def group_of(report: dict[str, Any]) -> Group:
    s = report.get("meta", {}).get("settings", {})
    return Group(
        standby_mode=str(s.get("standby_mode", "unknown")),
        interval_s=int(s.get("health_check_interval_s", 0)),
        threshold=int(s.get("failure_threshold", 0)),
    )


@dataclass(frozen=True)
class Stat:
    median: float | None
    low: float | None
    high: float | None
    n: int

    def cell(self, digits: int = 1) -> str:
        if self.n == 0 or self.median is None:
            return "n/a"
        return (
            f"{self.median:.{digits}f} ({self.low:.{digits}f}-{self.high:.{digits}f})"
        )


def stat(values: list[float | None]) -> Stat:
    known = [v for v in values if v is not None]
    if not known:
        return Stat(None, None, None, 0)
    return Stat(statistics.median(known), min(known), max(known), len(known))


def standby_cost(report: dict[str, Any]) -> float | None:
    cost = report.get("meta", {}).get("standby_cost") or {}
    return cost.get("standby_monthly_usd")


BOOT_KIND = "boot_time"


def is_boot(report: dict[str, Any]) -> bool:
    return report.get("kind") == BOOT_KIND


def summarise(reports: list[dict[str, Any]]) -> dict[Group, dict[str, Any]]:
    groups: dict[Group, list[dict[str, Any]]] = defaultdict(list)
    for r in reports:
        if not is_boot(r):
            groups[group_of(r)].append(r)
    out = {}
    for group in sorted(
        groups, key=lambda g: (g.standby_mode, -g.interval_s, g.threshold)
    ):
        rs = groups[group]
        out[group] = {
            "drills": len(rs),
            "recovered": sum(1 for r in rs if r["rto"]["total_s"] is not None),
            "phases": {k: stat([r["rto"][k] for r in rs]) for k, _ in PHASES},
            "lost": stat([float(r["rpo"]["lost_bookings"]) for r in rs]),
            "failed": stat([float(r["requests"]["failed_bookings"]) for r in rs]),
            "cost": stat([standby_cost(r) for r in rs]),
            # Some drills had no replica position at the cut, so their loss
            # is only what the audit after failover found.
            "audit_only": any(r["rpo"]["method"] != "replica_at_cut" for r in rs),
            "files": [r["_file"] for r in rs],
        }
    return out


def summarise_boot(reports: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Experiment 3: every round of every boot report, pooled by boot mode."""
    modes: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in reports:
        if is_boot(r):
            modes[str(r["meta"]["settings"]["boot_mode"])].append(r)
    return {
        mode: {
            "healthy": stat([rd["healthy_s"] for r in rs for rd in r["rounds"]]),
            "files": [r["_file"] for r in rs],
        }
        for mode, rs in sorted(modes.items())
    }


def render_boot(boot: dict[str, dict[str, Any]]) -> list[str]:
    lines = [
        "## Experiment 3: time until a new server serves traffic",
        "",
        "Seconds from scaling the standby from 0 to 1 server until the load",
        "balancer reports it healthy: median, with the minimum and maximum.",
        "",
        "| Boot mode | Rounds | Seconds until healthy | Reports |",
        "|---|---|---|---|",
    ]
    for mode, b in boot.items():
        files = ", ".join(f"[{f}](../../reports/drills/{f})" for f in b["files"])
        lines.append(f"| {mode} | {b['healthy'].n} | {b['healthy'].cell()} | {files} |")
    lines.append("")
    return lines


def render_markdown(
    summary: dict[Group, dict[str, Any]], boot: dict[str, dict[str, Any]] | None = None
) -> str:
    lines = [
        "# Results",
        "",
        "Generated by `scripts/summarize.py` from the committed reports in",
        "`reports/drills/`. Do not edit by hand.",
        "",
    ]
    if not summary and not boot:
        lines += ["No drill reports yet, so there are no results.", ""]
        return "\n".join(lines)
    if not summary:
        return "\n".join(lines + render_boot(boot))
    lines += [
        "Each cell is the median, with the minimum and maximum in brackets.",
        "Times are seconds after the cut. Small samples: see the drill counts.",
        "",
        "| Settings | Drills | "
        + " | ".join(label for _, label in PHASES)
        + " | Lost bookings | Failed requests | Standby cost (USD/month) |",
        "|---|---|" + "---|" * (len(PHASES) + 3),
    ]
    for group, s in summary.items():
        drills = f"{s['drills']}"
        if s["recovered"] != s["drills"]:
            drills += f" ({s['drills'] - s['recovered']} did not recover)"
        lost = s["lost"].cell(0) + (" (at least)" if s["audit_only"] else "")
        lines.append(
            f"| {group.label} | {drills} | "
            + " | ".join(s["phases"][k].cell() for k, _ in PHASES)
            + f" | {lost} | {s['failed'].cell(0)} | {s['cost'].cell(2)} |"
        )
    lines += [
        "",
        "Settings are standby mode, then the health check interval times the",
        "failure threshold. Lost bookings are the confirmed bookings the",
        "replica did not have at the cut, plus any the audit after failover",
        'found missing (ADR 0022). "At least" marks groups where a drill had',
        "only the audit. Standby cost is the monthly list price of the",
        "standby region's resources from Infracost, without usage-based",
        "charges.",
        "",
        "![Recovery time by phase](rto.svg)",
        "",
        "![Lost bookings](rpo.svg)",
        "",
        "## Reports",
        "",
    ]
    for group, s in summary.items():
        files = ", ".join(f"[{f}](../../reports/drills/{f})" for f in s["files"])
        lines.append(f"- {group.label}: {files}")
    lines.append("")
    if boot:
        lines += render_boot(boot)
    return "\n".join(lines)


def render_charts(summary: dict[Group, dict[str, Any]], out: Path) -> list[Path]:
    import matplotlib

    matplotlib.use("svg")
    import matplotlib.pyplot as plt

    # Fixed IDs and no date, so the same data gives the same file.
    plt.rcParams["svg.hashsalt"] = "bix"
    plt.rcParams["svg.fonttype"] = "none"
    metadata = {"Date": None, "Creator": None}

    labels = [g.label for g in summary]
    x = range(len(labels))
    written = []

    fig, ax = plt.subplots(figsize=(8, 4.5))
    width = 0.8 / len(PHASES)
    for i, (key, label) in enumerate(PHASES):
        medians = [s["phases"][key].median or 0 for s in summary.values()]
        ax.bar([p + i * width for p in x], medians, width, label=label)
    ax.set_xticks([p + width * (len(PHASES) - 1) / 2 for p in x], labels)
    ax.set_ylabel("Seconds after the cut (median)")
    ax.set_title("Recovery time by phase")
    ax.legend(fontsize="small")
    fig.tight_layout()
    path = out / "rto.svg"
    fig.savefig(path, metadata=metadata)
    plt.close(fig)
    written.append(path)

    fig, ax = plt.subplots(figsize=(8, 4))
    ax.bar(list(x), [s["lost"].median or 0 for s in summary.values()])
    ax.set_xticks(list(x), labels)
    ax.set_ylabel("Lost confirmed bookings (median)")
    ax.set_title("Data loss at failover")
    fig.tight_layout()
    path = out / "rpo.svg"
    fig.savefig(path, metadata=metadata)
    plt.close(fig)
    written.append(path)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[1])
    parser.add_argument("--reports", type=Path, default=Path("reports/drills"))
    parser.add_argument("--out", type=Path, default=Path("docs/results"))
    args = parser.parse_args(argv)

    reports = load_reports(args.reports)
    summary = summarise(reports)
    boot = summarise_boot(reports)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "README.md").write_text(
        render_markdown(summary, boot), encoding="utf-8"
    )
    if summary:
        render_charts(summary, args.out)
    drills = sum(s["drills"] for s in summary.values())
    print(f"{drills} drill(s) in {len(summary)} group(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
