# Milestone 3: automated failover

Goal: when the primary region stops answering, the standby region detects it
on its own, promotes the replica and scales up its app servers, with no call
to anything in `us-east-1`.

## Failover trigger (open decision 1)

Proposed: a probe in `us-west-1`.

- A Lambda function in `us-west-1` checks `https://primary.<subdomain>/readyz`
  every 10 seconds and publishes a high-resolution CloudWatch metric,
  `bix/PrimaryHealthy`, in `us-west-1`. EventBridge Scheduler runs it once a
  minute, and each run checks 6 times, because schedules cannot run more often
  than once a minute.
- A CloudWatch alarm in `us-west-1` on that metric (10-second periods, M of N
  datapoints) changes to `ALARM`. An EventBridge rule on the alarm's state
  change starts the Step Functions workflow.
- Nothing in this path runs in `us-east-1`, so it would work in a real
  `us-east-1` outage. Route 53 health checks still move traffic, separately.

Rejected alternatives:

- **The Route 53 health check alarm.** Its metric is only published in
  `us-east-1`, the region that is failing.
- **A CloudWatch Synthetics canary.** It runs at most once a minute, which
  makes detection at least a minute slower than the 10-second probe.

## Build order

| Step | Work | Done when |
|---|---|---|
| 1 | Probe Lambda (`failover/probe/`) with unit tests, run locally against a fake endpoint | Tests pass |
| 2 | Step Functions workflow (`failover/`), using AWS SDK integrations without Lambda: check the replica, promote it, scale the standby Auto Scaling group, wait until the database is writable, record each step | Definition passes `aws stepfunctions validate-state-machine-definition` |
| 3 | `failover` Terraform module in `us-west-1`: probe, schedule, metric alarm, EventBridge rule, state machine, IAM roles with only the calls each one makes | `terraform validate` and `tflint` pass |
| 4 | Alarms: probe failing, replica lag, ALB 5xx in each region, failover workflow failed. SNS email topic in `us-west-1` | Alarms exist and are `OK` |
| 5 | Dashboard in `us-west-1` with widgets for both regions | Dashboard loads with data |
| 6 | Test: scale the primary app servers to 0 and let the system fail over by itself | Bookings succeed in `us-west-1` with no manual step; Step Functions history shows every step |
| 7 | Update `docs/runbooks/failover.md` for the automated path and for the manual fallback | Runbook reviewed |

## Design notes

- **Safe to run twice.** The alarm can fire more than once. The workflow
  first checks whether the replica is already promoted, and treats
  `InvalidDBInstanceState` from a second promotion as already done.
- **Scale-up runs in parallel with promotion.** Promotion takes minutes, and
  the app servers can boot during that time.
- **No app config change after promotion.** Promotion keeps the replica's
  endpoint, so the standby app servers reconnect to the same hostname and
  writes start working once the database is writable.
- **Split brain is a known limitation.** In a real partial outage, the old
  primary could still accept writes from clients that reach it. The drill
  cannot hit this, because the cut isolates the primary completely. It is
  documented in the ADR and the write-up, not solved.
- **Timeline.** The report reads step timestamps from the Step Functions
  execution history in `us-west-1`, so no extra storage is needed.

## ADRs written in this milestone

Numbered in sequence when written.

- Failover trigger: probe in the standby region (closes open decision 1).
- Failover workflow with SDK integrations, and accepting split brain.
- Dashboard and alarms in the standby region.

## Cost

About 5 sessions at about USD 0.30 per hour. The probe, alarms and workflow
cost cents per session. **About USD 5.**
