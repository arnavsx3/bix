"""Command line interface.

    bix-loadgen run    --url URL --client-id ID --events events.jsonl [...]
    bix-loadgen report --events events.jsonl --audit-url URL --client-id ID \\
                       --drill-id ID --standby-region REGION [...]
    bix-loadgen drill  --outputs tf-outputs.json --drill-id ID [...]
    bix-loadgen cost   --infracost infracost.json --meta meta.json

`run` writes a canary booking, then makes bookings and probes until the
duration ends or it gets SIGTERM or SIGINT. Sending it SIGUSR1 records a
`t0` marker, for drills where the cut is made by hand. Under `uv run`, use
SIGTERM to stop it from a script: uv forwards SIGTERM and SIGUSR1 to the
program, but not SIGINT.

`report` audits the stored bookings, measures the phases and writes the JSON
and Markdown report. T0 comes from --t0 (epoch seconds) or from the `t0`
marker in the events file.

`drill` runs a whole game day against a built environment (drill.py): load,
steady-state check, the cut, recovery, audit and report. It changes the
primary region's network, so it only runs with --yes.

`cost` adds the standby region's monthly cost from an Infracost breakdown to
the drill's meta file, so the report carries it (cost.py).
"""

import argparse
import asyncio
import json
import logging
import signal
import sys
import time
from pathlib import Path

from bix_loadgen.analysis import measure
from bix_loadgen.audit import compare, data_loss, fetch_stored_seqs
from bix_loadgen.events import EventLog, find_marker, read_events
from bix_loadgen.generator import LoadGenerator, Settings
from bix_loadgen.report import build_report, write_report

T0_MARKER = "t0"

log = logging.getLogger("bix_loadgen")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="bix-loadgen", description=__doc__.split("\n\n")[0]
    )
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="make bookings and probe the app")
    run.add_argument(
        "--url", required=True, help="main URL, for example https://app.bix.example.com"
    )
    run.add_argument(
        "--client-id", required=True, help="drill ID, used as the booking client_id"
    )
    run.add_argument(
        "--events", required=True, type=Path, help="JSON Lines file to append events to"
    )
    run.add_argument(
        "--rate", type=float, default=5.0, help="bookings per second (default 5)"
    )
    run.add_argument(
        "--duration", type=float, help="seconds to run; default until interrupted"
    )
    run.add_argument(
        "--standby-url", help="standby region's own URL, for the replication check"
    )
    run.add_argument(
        "--primary-url",
        help="primary region's own URL, for the replica's WAL positions",
    )
    run.add_argument("--health-check-id", help="Route 53 health check to sample")
    run.add_argument(
        "--timeout", type=float, default=2.0, help="request timeout in seconds"
    )

    rep = sub.add_parser("report", help="audit bookings and write the drill report")
    rep.add_argument("--events", required=True, type=Path)
    rep.add_argument(
        "--audit-url", required=True, help="URL that reaches the promoted database"
    )
    rep.add_argument("--client-id", required=True)
    rep.add_argument("--drill-id", required=True)
    rep.add_argument("--standby-region", required=True)
    rep.add_argument(
        "--t0", type=float, help="cut time, epoch seconds; default the t0 marker"
    )
    rep.add_argument(
        "--meta", type=Path, help="JSON file with git_sha, run_url and settings"
    )
    rep.add_argument("--out-dir", type=Path, default=Path("reports/drills"))

    dr = sub.add_parser("drill", help="run a full drill: load, cut, recover, report")
    dr.add_argument(
        "--outputs", required=True, type=Path, help="terraform output -json"
    )
    dr.add_argument("--drill-id", required=True)
    dr.add_argument("--rate", type=float, default=5.0)
    dr.add_argument(
        "--warmup", type=float, default=120.0, help="seconds before the cut"
    )
    dr.add_argument("--hold", type=float, default=60.0, help="seconds writes must hold")
    dr.add_argument(
        "--timeout", type=float, default=1500.0, help="seconds to wait after T0"
    )
    dr.add_argument("--events", type=Path, help="JSON Lines file to append events to")
    dr.add_argument(
        "--meta", type=Path, help="JSON file with git_sha, run_url and settings"
    )
    dr.add_argument("--out-dir", type=Path, default=Path("reports/drills"))
    dr.add_argument(
        "--yes", action="store_true", help="confirm cutting the primary region"
    )

    cost = sub.add_parser("cost", help="add the standby cost to the meta file")
    cost.add_argument(
        "--infracost", required=True, type=Path, help="infracost breakdown JSON"
    )
    cost.add_argument(
        "--meta", required=True, type=Path, help="meta JSON file to update"
    )

    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    # Every request is already an event; httpx would log each one again.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if args.command == "run":
        return asyncio.run(_run(args))
    if args.command == "drill":
        return asyncio.run(_drill(args))
    if args.command == "cost":
        return _cost(args)
    return asyncio.run(_report(args))


async def _run(args: argparse.Namespace) -> int:
    settings = Settings(
        url=args.url.rstrip("/"),
        client_id=args.client_id,
        rate=args.rate,
        standby_url=args.standby_url.rstrip("/") if args.standby_url else None,
        primary_url=args.primary_url.rstrip("/") if args.primary_url else None,
        health_check_id=args.health_check_id,
        timeout=args.timeout,
    )
    route53 = None
    if settings.health_check_id:
        import boto3

        route53 = boto3.client("route53")

    events = EventLog(args.events)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)

    def mark_t0() -> None:
        at = time.time()
        events.marker(T0_MARKER, at)
        log.info("recorded t0 marker at %.3f", at)

    loop.add_signal_handler(signal.SIGUSR1, mark_t0)
    if args.duration:
        loop.call_later(args.duration, stop.set)

    try:
        async with LoadGenerator(settings, events, route53=route53) as gen:
            log.info("writing canary booking to %s", settings.url)
            await gen.write_canary()
            events.marker("start", time.time())
            log.info(
                "running at %s bookings/s; SIGUSR1 marks t0, SIGINT stops",
                settings.rate,
            )
            await gen.run(stop)
            events.marker("stop", time.time())
    finally:
        events.close()
    return 0


async def _report(args: argparse.Namespace) -> int:
    events = read_events(args.events)
    t0 = args.t0 if args.t0 is not None else find_marker(events, T0_MARKER)
    if t0 is None:
        print("no --t0 given and no t0 marker in the events file", file=sys.stderr)
        return 2
    meta = json.loads(args.meta.read_text()) if args.meta else {}

    stored, region = await fetch_stored_seqs(args.audit_url.rstrip("/"), args.client_id)
    if region != args.standby_region:
        log.warning(
            "audit was answered by %s, not the standby %s", region, args.standby_region
        )
    audit = compare(events, stored, t0, region)
    phases = measure(events, t0, args.standby_region)
    loss = data_loss(events, audit, phases.replication, t0, phases.primary)
    report = build_report(
        drill_id=args.drill_id, meta=meta, phases=phases, audit=audit, loss=loss
    )
    json_path, md_path = write_report(report, args.out_dir)
    print(json_path)
    print(md_path)
    return 0


async def _drill(args: argparse.Namespace) -> int:
    from bix_loadgen.drill import (
        Clients,
        DrillAborted,
        DrillConfig,
        Environment,
        load_outputs,
        run_drill,
    )

    if not args.yes:
        print("refusing to cut the primary region without --yes", file=sys.stderr)
        return 2
    try:
        env = Environment.from_terraform(load_outputs(args.outputs))
    except DrillAborted as exc:
        print(exc, file=sys.stderr)
        return 2
    config = DrillConfig(
        drill_id=args.drill_id,
        rate=args.rate,
        warmup_s=args.warmup,
        hold_s=args.hold,
        timeout_s=args.timeout,
        meta=json.loads(args.meta.read_text()) if args.meta else {},
    )
    try:
        json_path, md_path = await run_drill(
            env, config, Clients.from_boto3(), args.events, args.out_dir
        )
    except DrillAborted as exc:
        log.error("drill aborted before the cut: %s", exc)
        return 3
    print(json_path)
    print(md_path)
    return 0


def _cost(args: argparse.Namespace) -> int:
    from bix_loadgen.cost import CostError, standby_cost

    try:
        cost = standby_cost(json.loads(args.infracost.read_text()))
    except CostError as exc:
        print(exc, file=sys.stderr)
        return 2
    meta = json.loads(args.meta.read_text()) if args.meta.exists() else {}
    meta["standby_cost"] = cost
    args.meta.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(f"standby: USD {cost['standby_monthly_usd']:.2f} per month")
    return 0


if __name__ == "__main__":
    sys.exit(main())
