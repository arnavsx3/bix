# 0012. Failover workflow: Step Functions with SDK integrations

- **Status:** accepted
- **Date:** 2026-12-08

## Context

When the probe alarm fires, the standby region has to promote its read
replica and start app servers. It must do this using only standby-region
APIs, it may be started more than once by repeated alarms, and every step
needs a timestamp for the drill report.

## Decision

A Standard Step Functions state machine in `us-west-1`, defined in
`failover/workflow/failover.asl.json` and filled in by Terraform's
`templatefile()`. It uses AWS SDK integrations directly, with no Lambda
functions:

1. **Describe replica** (`rds:DescribeDBInstances`). If it has no replication
   source, it is already promoted, so only the scale-up runs.
2. **In parallel:**
   - **Promote replica** (`rds:PromoteReadReplica`). If another execution
     already started the promotion, the `InvalidDbInstanceState` error is
     caught and the workflow carries on.
   - **Scale up app servers** (`autoscaling:UpdateAutoScalingGroup`) to the
     warm size, so servers boot while the database is promoted.
3. **Wait and check** every 15 seconds until the instance is `available` and
   has no replication source.

Every task retries on throttling and timeouts. The whole execution times out
after 30 minutes. The workflow role may call only these APIs on these
resources, inside the permissions boundary (ADR 0008).

## Alternatives considered

- **A Lambda function doing the same calls.** Easier to unit-test, but it
  needs polling inside a 15-minute limit and gives no per-step history.
- **Aurora Global Database managed failover.** Replaces this workflow, which
  is part of what the project builds and measures, and costs more (ADR 0005).
- **ARC Region switch.** About USD 70 per month per plan, outside the budget
  (out of scope in `docs/PLAN.md`).

## Consequences

- The execution history gives a timestamp for every step, which the drill
  report reads. No extra storage is needed.
- **Split brain is not handled.** In a real partial outage the old primary
  could still accept writes from clients that reach it, and those writes
  would be lost after failover. The drill cannot hit this, because the cut
  isolates the primary completely. Fencing the old primary would need the
  primary region's APIs, which may be down. The write-up must say this.
- Testing: structural tests run in CI. The branching logic is tested with
  the free Step Functions `TestState` API and mocked results, without
  creating a state machine. A real execution on 2026-12-08 confirmed the
  field names the SDK integration returns: `DbInstances` and
  `DbInstanceStatus`, but `ReadReplicaSourceDBInstanceIdentifier`.
