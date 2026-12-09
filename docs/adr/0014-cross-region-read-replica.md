# 0014. Encrypted cross-region read replica with the AWS managed key

- **Status:** accepted
- **Date:** 2026-12-08

## Context

The standby region needs a copy of the bookings that can become writable in
minutes. The primary database is encrypted at rest. An encrypted RDS
replica in another region must be encrypted with a KMS key in its own
region.

## Decision

- The standby database is an RDS cross-region read replica of the primary,
  `db.t4g.micro`, single-AZ, created by the same `database` module with
  `replicate_source_db` set.
- It is encrypted with the AWS managed key `alias/aws/rds` in `us-west-1`.
- The primary keeps 1 day of automated backups, which replicas require. The
  replica has none until the failover workflow promotes it and turns them on.
- A CloudWatch alarm in `us-west-1` fires when `ReplicaLag` stays above 60
  seconds.

## Alternatives considered

- **A customer managed KMS key.** USD 1 per month per key in each region, and
  a key policy to maintain. It adds control over key rotation and access,
  which short-lived drill data does not need.
- **Unencrypted databases.** Saves nothing, since the managed key is free,
  and goes against the plan's security rules.
- **Logical replication or AWS DMS.** More setup, more failure modes, and RDS
  promotion is the standard managed path being measured.

## Consequences

- Building the replica takes most of the 20 to 30 minutes of each
  two-region build, because RDS copies a snapshot across regions first.
- Replication is asynchronous, so some confirmed bookings can be lost at
  failover. That loss is what the RPO measures (ADR 0022).
- Cross-region data transfer is billed per GB, a few cents per drill at
  this booking rate.
