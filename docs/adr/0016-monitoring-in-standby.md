# 0016. Alarms, notifications and the dashboard live in the standby region

- **Status:** accepted
- **Date:** 2026-12-08

## Context

Monitoring that runs in the region that fails is no help during the
failure. CloudWatch alarms can only watch metrics in their own region, and
Route 53 health check metrics exist only in `us-east-1`.

## Decision

- One SNS topic, `bix-alarms`, in `us-west-1`, with an optional email
  subscription. Every alarm that notifies uses it. The topic is created by
  the bootstrap stack, so the subscription is confirmed once
  ([ADR 0023](0023-alarm-topic-in-bootstrap.md)).
- Alarms in `us-west-1`: primary down (from the standby probe), probe
  missing, failover workflow failed, replica lag, and standby app 5xx.
- The primary app 5xx alarm has to be in `us-east-1`. It has no notification
  action, and the dashboard shows its state.
- One dashboard, `bix`, in `us-west-1`, with cross-region widgets: the probe
  metric, requests and app 5xx in both regions, replica lag, workflow
  executions, the Route 53 health check (read from `us-east-1`), and the
  standby alarms.
- No log-based alarms or anomaly detection.

## Alternatives considered

- **An SNS topic per region.** Two confirmation emails and duplicate alerts,
  for one alarm that cannot be trusted during a primary outage anyway.
- **One dashboard per region.** More to look at during a drill. The
  cross-region dashboard keeps loading from the standby during the cut,
  except for the primary's widgets, which stop getting data. That is itself
  a useful signal.

## Consequences

- The dashboard costs USD 3 per month, prorated to the hours each drill
  environment exists, which is cents.
- The email subscription must be confirmed by clicking a link before alarms
  are delivered. Until then, alarms still change state and still trigger
  the failover; only the emails are missing.
