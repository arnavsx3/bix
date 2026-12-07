# 0003. Booking API design

- **Status:** accepted
- **Date:** 2026-12-07

## Context

The app exists to be measured. The drill needs to know, for every booking,
whether the client was told it succeeded and whether it survived failover.
It also needs health signals that separate "the server is up" from "the
region can take writes", and it must fail fast when the network is cut,
because a hanging request hides the moment of failure.

## Decision

- **FastAPI with psycopg 3 and a connection pool, no ORM.** There is one table
  and four queries.
- **Bookings are keyed by `(client_id, seq)`.** The load generator uses the
  drill ID as `client_id` and a counter as `seq`. A retry of the same key
  returns the stored booking with `200` instead of creating a second one, so
  the audit can match every confirmed booking exactly.
- **Three health endpoints.** `/healthz` checks only the process, for ALB
  target health, so a database outage does not make the Auto Scaling group
  replace healthy servers. `/readyz` returns 200 only when the database is
  reachable and writable, for the Route 53 health check. `/status` reports the
  region, the instance, whether the database is a replica, and the replica's
  last replay time.
- **Errors say why.** Writes to a replica return `503 read_only`; an
  unreachable database returns `503 db_unavailable`. Every response carries an
  `X-Bix-Region` header.
- **Short timeouts.** Connection timeout, `statement_timeout` and
  `tcp_user_timeout` are 2 seconds, with TCP keepalives, so requests fail in
  seconds after a network ACL cut.
- **Schema created by the app**, under an advisory lock, only when the
  database is writable.
- Python 3.13, which Amazon Linux 2023 packages, so the AMI does not need a
  separate Python build.

## Alternatives considered

- **SQLAlchemy or another ORM.** More code and configuration than one table
  needs.
- **Async psycopg.** Sync endpoints run in FastAPI's thread pool, which is
  enough for a few requests per second and simpler to reason about.
- **A migration tool such as Alembic.** Not needed for one table that never
  changes during the project.
- **`/healthz` checking the database.** Then a database outage would make the
  ALB mark every server unhealthy and the Auto Scaling group would keep
  replacing them, which adds noise to the drill.

## Consequences

- The audit only needs `GET /bookings/{client_id}`, so the load generator
  never needs database credentials or network access to the database.
- The read-only and database-down behaviour is tested locally, with a
  read-only role and an unreachable port. Real replica behaviour is first
  tested in milestone 2.
- Schema changes would need a migration tool later. None are planned.
