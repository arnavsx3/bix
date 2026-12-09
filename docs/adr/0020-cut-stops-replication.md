# 0020. The cut covers every primary subnet and stops replication

- **Status:** superseded by 0022
- **Date:** 2026-12-08

## Context

Open decision 2 in `docs/PLAN.md`: if RDS replication traffic did not pass
through the subnets' network ACLs, the cross-region replica would keep
catching up after the cut, and the audit would find fewer lost bookings
than a real region loss would cause.

## Decision

- The cut moves every primary subnet, including the two database subnets,
  to the deny-all network ACL (ADR 0002).
- Every drill report keeps checking replication itself. The standby's
  `/status` reports the replica's last replay time once a second. If any
  value after `T0`, while the standby is still a replica, is newer than the
  last value before `T0`, the report labels the RPO a lower bound and
  reports the replica lag at `T0` as the upper bound.

## Evidence

**Update, 2026-12-09:** this evidence was wrong. With the app cut, nothing
new was committed, so the replay time stood still whether or not
replication continued. The milestone 3 test showed the replica replaying
transactions committed after the cut. The cut itself stands; the RPO is
now measured as [ADR 0022](0022-rpo-from-replica-position-at-cut.md)
describes.

A manual test on 2026-12-08 ran both regions without DNS, made bookings
against the primary, and cut all six primary subnets with `fault.cut`.
From the moment the database subnets were cut, the replica's last replay
time stopped moving, and it stayed the same in every standby status probe
until the failover workflow promoted the replica. Replication stopped at the
cut.

That test moved the subnets one after another, so the database subnets were
cut slightly before the recorded `T0`. The cut now moves them in parallel.
The test was not a drill, so its times and counts are not published.

## Alternatives considered

- **Cutting only the app subnets.** Replication would continue, and the RPO
  would only be a lower bound.
- **Stopping the primary database during the drill.** A stop flushes and
  replicates first, which is gentler than a region loss and takes minutes.

## Consequences

- The audited RPO is the real loss for this kind of failure, as long as the
  report's own replication check agrees. A report that says otherwise is
  labelled, not hidden.
- A network ACL cut is still not a full region failure: AWS control planes
  in `us-east-1` keep working (see the write-up limitations).
