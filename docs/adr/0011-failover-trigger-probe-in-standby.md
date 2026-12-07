# 0011. Failover trigger: a probe in the standby region

- **Status:** accepted
- **Date:** 2026-12-08

## Context

Something has to decide that the primary region is down and start the
failover workflow. Route 53 health checks already watch the primary, but
Route 53 publishes their metrics to CloudWatch only in `us-east-1`, the
primary region itself. An alarm there would fail together with the region it
is watching. This was open decision 1 in `docs/PLAN.md`.

## Decision

- A Lambda function in `us-west-1` checks `https://primary.<subdomain>/readyz`
  over the internet, with certificate validation and a 3-second timeout.
- EventBridge Scheduler invokes it once a minute, its shortest interval. Each
  run checks every 10 seconds, 6 times, and stops early enough to finish
  inside its 62-second timeout.
- Each check publishes a high-resolution metric, `bix/failover`
  `PrimaryHealthy`, 1 or 0, in `us-west-1`.
- A CloudWatch alarm in `us-west-1` with 10-second periods goes to `ALARM`
  after M of N failed checks, using the same interval and threshold as the
  Route 53 health check, so experiment 2 tunes both together. Missing data
  counts as not breaching, so a broken probe cannot cause a failover. A
  separate alarm reports missing probe data.
- An EventBridge rule on the alarm's change to `ALARM` starts the failover
  workflow.

## Alternatives considered

- **Alarm on the Route 53 health check metric.** Its only home is
  `us-east-1`. It would work in drills, where only the primary subnets are
  cut, but not in a real outage of `us-east-1`.
- **CloudWatch Synthetics canary.** Runs at most once a minute, so detection
  would take at least a minute longer, and each run costs more than a Lambda
  invocation.
- **Poll `GetHealthCheckStatus` from the standby.** The Route 53 API is a
  control plane in `us-east-1`, the same dependency as above.
- **Manual failover only.** Common in real organisations, to avoid failing
  over on a false alarm, but then RTO measures how fast a person reacts.
  The runbook still covers the manual path.

## Consequences

- Detection and promotion are triggered independently. Route 53 moves
  traffic based on its own checks; the probe starts promotion. They can
  disagree for a few seconds, and the drill report shows both times.
- The probe's view is from one region, while Route 53 checks from many. A
  network problem between `us-west-1` and `us-east-1` alone could trigger a
  failover that Route 53 would not. M of N datapoints limits this.
- Cost: about 1,440 Lambda invocations of 50 seconds at 128 MB per day of
  running environment, plus one high-resolution alarm. A few cents per drill.
