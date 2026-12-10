# 0022. RPO from the replica's position at the cut

- **Status:** superseded by 0024
- **Date:** 2026-12-09

[ADR 0024](0024-rpo-from-primary-wal-position.md) takes the replica's
position from the primary, as WAL positions, so pilot light gets a real
RPO too. The replay-time check below still runs in every drill where a
standby app server answers, and is reported next to the new one. Reports
from before ADR 0024 (`schema_version` 2) used this check alone.

## Context

ADR 0020 assumed that cutting every primary subnet stops replication, so
the bookings missing from the promoted database after failover would be the
real loss. The milestone 3 test on 2026-12-09 showed otherwise. After the
cut at 14:10:10, the replica replayed transactions the primary committed at
14:10:17 and 14:10:57. The app could not write then, so these were most
likely RDS's own writes, and they still reached the replica. RDS
cross-region replication seems to travel outside the subnets' network ACLs.

The 2026-12-08 evidence in ADR 0020 could not show this: with the app cut,
nothing new was committed, so the replay time stood still whether or not
replication was still running.

So the replica can keep catching up after the drill's cut, which a real
region loss would not allow. An audit after failover would then find fewer
lost bookings than a real outage loses.

## Decision

Measure the RPO from where the replica was at the cut, not only from what
it has after failover.

- The standby's `/status` already reports the replica's last replay time,
  which is the commit time of the last replayed transaction on the
  primary's clock. The load generator probes it four times a second and
  takes the last answer received before `T0`.
- Each booking response carries `created_at`, also on the primary's clock.
  The load generator records it.
- A confirmed booking with `created_at` after the replica's replay time at
  the cut was not on the replica. In a real region loss, replication would
  stop there, so these bookings are what a real outage would lose.
- The published RPO is every confirmed booking that was not on the replica
  at the cut, plus any the audit after failover finds missing. The report
  shows both counts, and whether the replica kept replaying after the cut.
- Without a replica position at the cut (no probe answered before `T0`, or
  bookings without `created_at`), the report says so, uses the audit
  alone, and the summary marks the result "at least".

Drill reports move to `schema_version` 2.

The cut stays as ADR 0020 describes. It still covers every primary subnet,
and it is still what takes the app down, so the RTO is unchanged.

## Alternatives considered

- **Keep the audit only, labelled a lower bound.** Honest, but the
  published RPO could be zero for every drill, even if a real outage would
  lose bookings.
- **Find a cut that stops replication.** RDS replication does not pass
  through anything the account controls in the subnets. Stopping or
  rebooting the primary database is gentler than a region loss and takes
  minutes (ADR 0020). Deleting the primary is not repeatable.
- **Compare against the load generator's clock.** Simpler, but the replay
  time is on the database's clock, and any clock difference between the
  runner and RDS would move bookings across the line.
- **Ask the replica for each booking at the cut.** Exact, but it means a
  read per booking at 5 bookings per second, or a new endpoint for the
  set of stored sequence numbers. The timestamps give nearly the same
  answer with one probe.

## Consequences

- The RPO describes a real region loss, not the drill's leaky cut.
- The count can be slightly high. Up to 0.25 seconds of bookings (the probe
  interval) that reached the replica between the last probe and `T0` count
  as lost. Bookings already received by the replica but not yet replayed
  also count as lost, although a real promotion would keep them. The
  report gives the probe's age, so each drill shows its own margin.
- The count can miss bookings whose commit happened just after the replay
  time while their transaction began just before it. Transactions take
  milliseconds, so this is rare, and the audit still catches any booking
  that is actually missing.
- The standby gets four status requests a second during a drill instead of
  one.
- ADR 0020's evidence section is wrong about replication stopping; that
  ADR is marked superseded by this one.
