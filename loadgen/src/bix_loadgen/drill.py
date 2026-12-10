"""Runs one game-day drill against a built environment.

1. Start bookings and probes against app.<subdomain>.
2. Warm up, then check the steady state: bookings must be succeeding in the
   primary. If not, stop without cutting anything.
3. Cut the primary's subnets (fault.py). T0 is recorded.
4. Wait until bookings succeed in the standby and keep succeeding for the
   hold time, or until the timeout.
5. Stop the load, audit the promoted database, read the failover workflow's
   execution history, and write the report.

The environment comes from `terraform output -json` of envs/drill.
"""

import asyncio
import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from bix_loadgen.analysis import measure
from bix_loadgen.audit import compare, data_loss, fetch_stored_seqs
from bix_loadgen.events import EventLog, Kind
from bix_loadgen.fault import cut
from bix_loadgen.generator import LoadGenerator, Settings
from bix_loadgen.report import build_report, write_report

log = logging.getLogger(__name__)

PRIMARY_REGION = "us-east-1"
STANDBY_REGION = "us-west-1"
T0_MARKER = "t0"


class DrillAborted(RuntimeError):
    """The drill stopped before the cut. Nothing was changed."""


@dataclass(frozen=True)
class Environment:
    app_url: str
    standby_url: str
    # The primary region's own name, for the replica's WAL positions as the
    # primary sees them (ADR 0024).
    primary_url: str | None
    health_check_id: str | None
    primary_subnet_ids: list[str]
    fault_acl_id: str
    state_machine_arn: str | None

    @classmethod
    def from_terraform(cls, outputs: dict[str, Any]) -> "Environment":
        def value(name: str) -> Any:
            return outputs.get(name, {}).get("value")

        missing = [
            n
            for n in (
                "app_url",
                "standby_url",
                "primary_subnet_ids",
                "primary_fault_acl_id",
            )
            if not value(n)
        ]
        if missing:
            raise DrillAborted(
                f"terraform outputs missing {missing}; "
                "a drill needs both regions and DNS"
            )
        return cls(
            app_url=value("app_url"),
            standby_url=value("standby_url"),
            primary_url=value("primary_url"),
            health_check_id=value("health_check_id"),
            primary_subnet_ids=list(value("primary_subnet_ids")),
            fault_acl_id=value("primary_fault_acl_id"),
            state_machine_arn=value("failover_state_machine_arn"),
        )


@dataclass(frozen=True)
class DrillConfig:
    drill_id: str
    rate: float = 5.0
    warmup_s: float = 120.0
    # How long bookings must keep succeeding in the standby after recovery.
    hold_s: float = 60.0
    timeout_s: float = 1500.0
    # Share of warm-up bookings that must succeed in the primary.
    steady_state_min: float = 0.9
    steady_state_window_s: float = 30.0
    poll_s: float = 1.0
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass
class Clients:
    """AWS clients, replaceable in tests."""

    ec2: Any  # primary region
    stepfunctions: Any | None  # standby region
    route53: Any | None

    @classmethod
    def from_boto3(cls) -> "Clients":
        import boto3

        return cls(
            ec2=boto3.client("ec2", region_name=PRIMARY_REGION),
            stepfunctions=boto3.client("stepfunctions", region_name=STANDBY_REGION),
            route53=boto3.client("route53"),
        )


async def run_drill(
    env: Environment,
    config: DrillConfig,
    clients: Clients,
    events_path: Path | None,
    out_dir: Path,
    *,
    transport: Any | None = None,
    clock: Callable[[], float] = time.time,
) -> tuple[Path, Path]:
    events = EventLog(events_path)
    settings = Settings(
        url=env.app_url.rstrip("/"),
        client_id=config.drill_id,
        rate=config.rate,
        standby_url=env.standby_url.rstrip("/"),
        primary_url=env.primary_url.rstrip("/") if env.primary_url else None,
        health_check_id=env.health_check_id,
    )
    stop = asyncio.Event()
    try:
        async with LoadGenerator(
            settings, events, transport=transport, route53=clients.route53, clock=clock
        ) as gen:
            await gen.write_canary()
            events.marker("start", clock())
            load = asyncio.create_task(gen.run(stop))
            try:
                log.info("warming up for %.0f s", config.warmup_s)
                await asyncio.sleep(config.warmup_s)
                check_steady_state(events, config, clock())

                log.info("cutting %d primary subnets", len(env.primary_subnet_ids))
                result = await asyncio.to_thread(
                    cut,
                    clients.ec2,
                    env.primary_subnet_ids,
                    env.fault_acl_id,
                    clock=clock,
                )
                t0 = result.t0
                events.marker("cut_started", result.started_at)
                events.marker(T0_MARKER, t0)
                log.info("T0 = %.3f", t0)

                recovered = await wait_for_recovery(events, t0, config, clock)
                if recovered is None:
                    log.warning("no recovery within %.0f s", config.timeout_s)
                else:
                    log.info("writes recovered %.1f s after T0", recovered - t0)
            finally:
                stop.set()
                await load
            events.marker("stop", clock())
    finally:
        events.close()

    stored, region = await fetch_stored_seqs(
        settings.standby_url, config.drill_id, transport=transport
    )
    audit = compare(events.events, stored, t0, region)
    phases = measure(events.events, t0, STANDBY_REGION)
    timeline = await asyncio.to_thread(
        workflow_timeline, clients.stepfunctions, env.state_machine_arn, t0
    )
    meta = {
        **config.meta,
        "rate": config.rate,
        "cut_duration_s": round(result.t0 - result.started_at, 2),
        "failover_workflow": timeline,
    }
    loss = data_loss(events.events, audit, phases.replication, t0, phases.primary)
    report = build_report(
        drill_id=config.drill_id, meta=meta, phases=phases, audit=audit, loss=loss
    )
    return write_report(report, out_dir)


def check_steady_state(events: EventLog, config: DrillConfig, now: float) -> None:
    window = [
        e
        for e in events.events
        if e.kind is Kind.BOOKING and e.sent_at >= now - config.steady_state_window_s
    ]
    if not window:
        raise DrillAborted("no bookings during warm-up")
    ok = sum(1 for e in window if e.confirmed and e.served_by == PRIMARY_REGION)
    share = ok / len(window)
    if share < config.steady_state_min:
        raise DrillAborted(
            f"steady state not reached: {share:.0%} of {len(window)} recent bookings "
            f"succeeded in {PRIMARY_REGION}, need {config.steady_state_min:.0%}"
        )
    log.info("steady state: %.0f%% of %d bookings ok", share * 100, len(window))


async def wait_for_recovery(
    events: EventLog, t0: float, config: DrillConfig, clock: Callable[[], float]
) -> float | None:
    """Time of the first standby-confirmed booking, once writes have held.

    Writes have held when no booking failed for `hold_s` after a
    standby-confirmed booking. RDS restarts the database shortly after a
    promotion, so the first successful write can be followed by a second
    short outage; returning before it would audit a database that is down.
    """
    deadline = t0 + config.timeout_s
    while clock() < deadline:
        bookings = [
            e
            for e in events.events
            if e.kind is Kind.BOOKING and e.sent_at >= t0 and e.received_at
        ]
        first = next(
            (
                e.received_at
                for e in bookings
                if e.confirmed and e.served_by == STANDBY_REGION
            ),
            None,
        )
        last_failure = max(
            (e.received_at for e in bookings if not e.confirmed), default=t0
        )
        steady_since = next(
            (
                e.received_at
                for e in bookings
                if e.confirmed
                and e.served_by == STANDBY_REGION
                and e.received_at >= last_failure
            ),
            None,
        )
        if steady_since is not None and clock() - steady_since >= config.hold_s:
            if steady_since > first:
                log.info(
                    "writes failed again after the first standby write; "
                    "steady from %.1f s after T0",
                    steady_since - t0,
                )
            return first
        await asyncio.sleep(config.poll_s)
    return None


def workflow_timeline(
    sfn: Any,
    state_machine_arn: str | None,
    t0: float,
    *,
    wait_s: float = 600.0,
    poll_s: float = 15.0,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> list[dict]:
    """Entered and exited times of each workflow state, in seconds after T0.

    Reads every execution started after T0. Writes recover before the
    workflow ends, because it keeps waiting for the promoted instance to
    settle, so this waits up to `wait_s` for running executions to finish
    first. Returns an empty list when there is no workflow or no execution,
    which the report shows as such.
    """
    if sfn is None or not state_machine_arn:
        return []

    def executions() -> list[dict]:
        listed = sfn.list_executions(stateMachineArn=state_machine_arn, maxResults=20)
        return [
            ex for ex in listed.get("executions", []) if _epoch(ex["startDate"]) >= t0
        ]

    give_up_at = clock() + wait_s
    current = executions()
    while any(ex.get("status") == "RUNNING" for ex in current):
        if clock() >= give_up_at:
            log.warning("failover workflow still running; its timeline is partial")
            break
        log.info("waiting for the failover workflow to finish")
        sleep(poll_s)
        current = executions()

    timeline = []
    for ex in current:
        history = sfn.get_execution_history(
            executionArn=ex["executionArn"], maxResults=1000
        )
        for h in history.get("events", []):
            details = h.get("stateEnteredEventDetails") or h.get(
                "stateExitedEventDetails"
            )
            if not details and not h["type"].startswith("Execution"):
                continue
            timeline.append(
                {
                    "execution": ex["name"],
                    "event": h["type"],
                    "state": details.get("name") if details else None,
                    "at_s": round(_epoch(h["timestamp"]) - t0, 2),
                }
            )
    return sorted(timeline, key=lambda e: e["at_s"])


def _epoch(value: Any) -> float:
    if isinstance(value, datetime):
        return value.timestamp()
    return float(value)


def load_outputs(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text())
