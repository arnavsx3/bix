# 0001. Regions: us-east-1 primary, us-west-1 standby

- **Status:** accepted
- **Date:** 2026-12-07

## Context

Bix measures recovery from the loss of a whole AWS region, so it needs two
regions. Both must offer every service in the plan: EC2 Auto Scaling, ALB,
RDS PostgreSQL with cross-region read replicas, Step Functions, Route 53
health checks, ACM and CloudWatch. They should also be far enough apart that
replication lag is real and measurable.

The account checks on 2026-12-07 confirmed all of these services are
reachable from this account in both regions, except AWS FIS (see ADR 0002).

## Decision

Primary region `us-east-1` (N. Virginia), standby region `us-west-1`
(N. California).

## Alternatives considered

- **`ap-south-1` and `ap-southeast-1` (Mumbai and Singapore).** The original
  plan. Closer to the developer. Rejected in favour of US regions, which are
  closer to the GitHub-hosted runners that act as the outside-AWS client.
- **`us-east-1` and `us-west-2` (Oregon).** The more common US pairing. Oregon
  has more AZs and lower list prices for EC2 and RDS than N. California. Not
  chosen; the project owner picked `us-west-1`. This is cheap to revisit,
  because every environment is rebuilt for each drill.

## Consequences

- The GitHub-hosted runners run in US data centres, so the load generator's
  latency to both regions is low and similar. That keeps network noise out of
  the RTO measurements.
- `us-east-1` hosts the control planes of global services such as Route 53
  and IAM. Route 53 health check metrics only reach CloudWatch in `us-east-1`,
  so a failover alarm there would depend on the failing region. This is open
  decision 1 in `docs/PLAN.md`.
- `us-west-1` has only two AZs available to this account (`us-west-1a` and
  `us-west-1c`). The design uses two AZs per region, so this is enough, but it
  leaves no room for a third.
- `us-west-1` list prices are higher than `us-west-2`, which raises the cost of
  the standby side and the warm-standby experiment.
