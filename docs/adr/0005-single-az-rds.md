# 0005. Single-AZ RDS in each region

- **Status:** accepted
- **Date:** 2026-12-07

## Context

RDS Multi-AZ keeps a synchronous standby in a second AZ and fails over in
about a minute when the first AZ fails. It roughly doubles the database
cost. Bix measures recovery from a whole-region failure, which Multi-AZ
does not cover.

## Decision

Each region runs one `db.t4g.micro` instance with `multi_az = false`. The
database subnet group still spans two AZs, as RDS requires.

## Alternatives considered

- **Multi-AZ in the primary.** More realistic for production, but it adds to
  every drill's cost and nothing to what is measured. A network ACL cut
  isolates both AZs at once, so the Multi-AZ standby would be cut too.
- **Aurora PostgreSQL with Global Database.** Faster replication and managed
  cross-region failover, but the smallest Aurora instance costs several
  times more than `db.t4g.micro`, and managed failover would replace the
  Step Functions workflow this project is meant to build and measure.

## Consequences

- An AZ failure in the primary would take the database down until RDS
  replaces it. The drill does not test this.
- The write-up must say that production would use Multi-AZ as well as the
  cross-region replica.
