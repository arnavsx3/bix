# Architecture decision records

Each record explains one design choice: the problem, what was chosen, the
alternatives that were rejected, and the consequences. New records are
copied from [`0000-template.md`](0000-template.md) and numbered in
sequence.

Records marked *superseded* are kept because later ones build on what they
got wrong. Read the record that replaced them first.

## Foundations

| ADR | Decision |
|---|---|
| [0001](0001-regions.md) | `us-east-1` is the primary region and `us-west-1` the standby |
| [0004](0004-terraform-state.md) | Terraform state lives in `us-west-1`, with S3 native locking |
| [0008](0008-ci-roles-and-permissions-boundary.md) | GitHub Actions uses OIDC roles, limited by a permissions boundary |
| [0013](0013-delegated-subdomain-zone.md) | A delegated subdomain zone lives in the bootstrap stack |
| [0023](0023-alarm-topic-in-bootstrap.md) | The alarm email topic lives in the bootstrap stack |

## App, servers and network

| ADR | Decision |
|---|---|
| [0003](0003-app-design.md) | The booking API: idempotent bookings keyed by client ID and sequence number |
| [0009](0009-golden-ami-arm64.md) | Servers boot from a golden AMI on arm64 Amazon Linux 2023 |
| [0007](0007-database-credentials-in-ssm.md) | Database credentials are in SSM Parameter Store, one copy per region |
| [0006](0006-one-nat-gateway-per-region.md) | One NAT gateway per region, to save cost |

## Database and replication

| ADR | Decision |
|---|---|
| [0005](0005-single-az-rds.md) | Single-AZ RDS in each region |
| [0014](0014-cross-region-read-replica.md) | An encrypted cross-region read replica, with the AWS managed key |
| [0021](0021-heartbeat-for-replica-lag.md) | Heartbeat writes keep the replica lag metric meaningful |

## Failover

| ADR | Decision |
|---|---|
| [0015](0015-failover-routing.md) | Route 53 failover routing, with a name for each region |
| [0011](0011-failover-trigger-probe-in-standby.md) | Failover is triggered by a probe in the standby region |
| [0012](0012-failover-workflow.md) | A Step Functions workflow promotes the replica and scales up the app |
| [0016](0016-monitoring-in-standby.md) | Alarms, notifications and the dashboard live in the standby region |

## Game days and measurement

| ADR | Decision |
|---|---|
| [0002](0002-fault-injection-with-nacl-swap.md) | The primary is cut with a network ACL swap instead of AWS FIS |
| [0010](0010-load-generator-design.md) | The load generator runs outside AWS and records one event per request |
| [0017](0017-game-day-workflow-and-reports.md) | The game-day workflow, report PRs and the nightly cleanup |
| [0024](0024-rpo-from-primary-wal-position.md) | Data loss is measured from WAL positions reported by the primary |
| [0022](0022-rpo-from-replica-position-at-cut.md) | *Superseded by 0024.* Data loss from the replica's replay time at the cut |
| [0020](0020-cut-stops-replication.md) | *Superseded by 0022.* The cut covers every subnet and was thought to stop replication |
| [0018](0018-standby-cost-from-infracost.md) | The standby's cost comes from Infracost on each drill's own plan |
| [0019](0019-boot-time-experiment.md) | Experiment 3: golden AMI vs configuring at boot |
| [0025](0025-game-day-queue.md) | A queue workflow runs several game days back to back |
