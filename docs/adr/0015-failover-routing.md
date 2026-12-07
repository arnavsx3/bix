# 0015. Route 53 failover routing with regional names

- **Status:** accepted
- **Date:** 2026-12-08

## Context

Users reach the app at one name, which must move to the standby when the
primary fails. The probe, the health check and the load generator also need
to reach each region directly, after traffic has moved. Both ALBs need TLS
certificates for the names they answer.

## Decision

- Three names in the delegated zone (ADR 0013):
  - `primary.<subdomain>`, an alias to the primary ALB;
  - `standby.<subdomain>`, an alias to the standby ALB;
  - `app.<subdomain>`, a failover pair of aliases: `PRIMARY` to the primary
    ALB with a health check, `SECONDARY` to the standby ALB without one.
- **The health check targets `https://primary.<subdomain>/readyz`**, so it
  keeps checking the primary after `app` has moved. `/readyz` fails when the
  database is unreachable or read-only (ADR 0003). Interval (10 or 30
  seconds) and failure threshold are variables, for experiment 2.
- **The secondary record has no health check.** Route 53 always treats it as
  healthy, so it is always the fallback. If both records had health checks
  and both were unhealthy, Route 53 would answer with the primary.
- **One ACM certificate per region**, validated through DNS, covering that
  region's own name and `app.<subdomain>`. The validation records for the
  shared name are created once.
- Health checks and records belong to the drill environment and are
  destroyed with it.

## Alternatives considered

- **Health check on the `app` name.** After failover it would check the
  standby, so detection and recovery would be mixed up.
- **`evaluate_target_health` on the aliases instead of a health check.** It
  only reflects ALB target health, which checks `/healthz` and stays healthy
  when the database is cut.
- **Weighted or latency routing.** Not designed for active-passive failover.

## Consequences

- Traffic shift includes the ALB alias TTL of 60 seconds, which Route 53 sets
  and cannot be lowered. The report counts it as part of the traffic shift.
- HTTPS health checks do not validate certificates, so a broken certificate
  on the primary would not trigger a failover. The standby probe does
  validate them (ADR 0011).
- Health checks cost about USD 0.75 to 2 per month each, prorated, more for
  the 10-second interval.
