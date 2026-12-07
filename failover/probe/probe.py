"""Primary-region probe, run as a Lambda function in the standby region.

EventBridge Scheduler invokes it once a minute, the shortest schedule it
allows. Each invocation checks the primary's /readyz endpoint every
CHECK_INTERVAL seconds until the minute is used up, and publishes one
high-resolution CloudWatch metric datapoint per check:

    namespace bix/failover, metric PrimaryHealthy, 1 = healthy, 0 = not

A CloudWatch alarm on that metric, also in the standby region, starts the
failover workflow. Nothing here calls anything in the primary region except
the HTTPS check itself, so it keeps working during a real outage there.

Environment variables:
    PROBE_URL        URL to check, for example https://primary.bix.example.com/readyz
    CHECK_INTERVAL   seconds between checks (default 10)
    CHECK_TIMEOUT    seconds before a check counts as failed (default 3)
    METRIC_NAMESPACE (default bix/failover)
"""

import logging
import os
import ssl
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import boto3

log = logging.getLogger()
log.setLevel(logging.INFO)

METRIC_NAME = "PrimaryHealthy"
# Stop starting checks when less than this is left of the invocation, so the
# last check and its metric always finish before the Lambda timeout.
SAFETY_MARGIN_S = 5.0


@dataclass(frozen=True)
class Config:
    url: str
    interval: float = 10.0
    timeout: float = 3.0
    namespace: str = "bix/failover"

    @classmethod
    def from_env(cls) -> "Config":
        return cls(
            url=os.environ["PROBE_URL"],
            interval=float(os.environ.get("CHECK_INTERVAL", "10")),
            timeout=float(os.environ.get("CHECK_TIMEOUT", "3")),
            namespace=os.environ.get("METRIC_NAMESPACE", "bix/failover"),
        )


@dataclass(frozen=True)
class CheckResult:
    healthy: bool
    status: int | None
    latency_s: float
    error: str | None


def check(url: str, timeout: float) -> CheckResult:
    """One HTTP GET. Healthy means status 200 within the timeout."""
    # urllib also opens file: and other schemes; only HTTP(S) is allowed.
    if not url.startswith(("https://", "http://")):
        raise ValueError(f"PROBE_URL must be http(s): {url!r}")
    start = time.monotonic()
    request = urllib.request.Request(url, headers={"User-Agent": "bix-probe"})  # noqa: S310
    # The certificate is checked: a broken certificate is an outage for users.
    context = ssl.create_default_context()
    try:
        with urllib.request.urlopen(request, timeout=timeout, context=context) as r:  # noqa: S310
            status = r.status
    except urllib.error.HTTPError as exc:
        return CheckResult(
            False, exc.code, time.monotonic() - start, f"http_{exc.code}"
        )
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        return CheckResult(False, None, time.monotonic() - start, type(reason).__name__)
    return CheckResult(status == 200, status, time.monotonic() - start, None)


def run(
    config: Config,
    cloudwatch: Any,
    remaining_s: Callable[[], float],
    *,
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], float] = time.time,
    checker: Callable[[str, float], CheckResult] = check,
) -> list[CheckResult]:
    """Checks every `config.interval` seconds while time remains."""
    results = []
    while remaining_s() > config.timeout + SAFETY_MARGIN_S:
        started = time.monotonic()
        result = checker(config.url, config.timeout)
        results.append(result)
        publish(cloudwatch, config.namespace, result, now())
        log.info(
            "check healthy=%s status=%s latency=%.3fs error=%s",
            result.healthy,
            result.status,
            result.latency_s,
            result.error,
        )
        wait = config.interval - (time.monotonic() - started)
        if remaining_s() - wait <= config.timeout + SAFETY_MARGIN_S:
            break
        if wait > 0:
            sleep(wait)
    return results


def publish(cloudwatch: Any, namespace: str, result: CheckResult, at: float) -> None:
    cloudwatch.put_metric_data(
        Namespace=namespace,
        MetricData=[
            {
                "MetricName": METRIC_NAME,
                "Timestamp": at,
                "Value": 1.0 if result.healthy else 0.0,
                "Unit": "Count",
                # High resolution, so the alarm can use 10-second periods.
                "StorageResolution": 1,
            }
        ],
    )


def handler(event: dict, context: Any) -> dict:
    config = Config.from_env()
    cloudwatch = boto3.client("cloudwatch")
    results = run(
        config, cloudwatch, lambda: context.get_remaining_time_in_millis() / 1000
    )
    return {
        "checks": len(results),
        "healthy": sum(r.healthy for r in results),
        "url": config.url,
    }
