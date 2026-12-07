# 0010. Load generator: outside AWS, one event per request

- **Status:** accepted
- **Date:** 2026-12-08

## Context

RTO and RPO must be measured the way a user would experience them, and every
number must be checkable later from a committed report. Measuring from inside
AWS would miss DNS and the internet path, and CloudWatch metrics have
one-minute resolution for most of what matters here.

## Decision

- **Runs on the GitHub Actions runner**, outside AWS, as the Python package
  `bix-loadgen`.
- **Bookings at a fixed rate** (5 per second by default), each with the next
  sequence number and the drill ID as `client_id`. Ticks follow a fixed
  timeline, so a slow request does not delay the next one. Failed bookings
  are not retried, because retries would blur the recovery time.
- **Probes every second:** a read of a canary booking written before the
  drill, `/status` through the main name, and `/status` through the
  standby's own name, which records the replica's last replay time.
- **Route 53 samples every 2 seconds** with `GetHealthCheckStatus`, which is
  how detection time is measured.
- **No connection reuse.** Every request opens a new connection and resolves
  DNS again, so traffic follows the failover as soon as the TTL allows.
- **Everything is an event** in a JSON Lines file: send time, receive time,
  status, the `X-Bix-Region` header, and the error. Analysis, audit and
  report are pure functions of that file plus the stored sequence numbers.
- **Audit through the app.** The audit pages through
  `GET /bookings/{client_id}` on the standby's own name, so it needs no
  database access, and it fails if pages come from more than one region.

## Alternatives considered

- **Locust or k6.** Good at load, but neither records per-request region
  headers and sequence numbers in a form the audit can use without custom
  code, which is most of the work anyway.
- **Measuring with CloudWatch metrics or ALB logs.** One-minute resolution,
  and blind to failed DNS and connection attempts, which are exactly the
  failures during a cut.
- **Retrying failed bookings.** Closer to a real client, but it hides when
  writes came back, which is the number being measured.

## Consequences

- Times come from the runner's wall clock, kept in sync by NTP, so they can
  be compared with AWS timestamps to within a fraction of a second.
- Detection is measured to within the 2-second sampling interval, and the
  other phases to within the request rate.
- Route 53 `GetHealthCheckStatus` calls go to the Route 53 API in
  `us-east-1`. That is fine for measurement during a drill, where only the
  primary subnets are cut, but it is not part of the failover path.
- The events file for a 20-minute drill is a few MB. It is kept as a workflow
  artifact, not committed.
