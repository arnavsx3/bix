# 0021. Heartbeat writes keep replica lag meaningful

- **Status:** accepted
- **Date:** 2026-12-09

## Context

The replica lag alarm (`bix-standby-replica-lag`, over 60 seconds) went to
`ALARM` on a healthy replica in the milestone 2 test. RDS for PostgreSQL
reports `ReplicaLag` as `now() - pg_last_xact_replay_timestamp()` on the
replica, so it measures the time since the primary last committed a
transaction, not how far behind the replica is. With nobody booking, the
metric climbed from 2 to about 300 seconds and dropped back every five
minutes, when RDS wrote something itself.

Between building the environment and starting a drill, nobody books. The
alarm then says nothing useful, and a real replication problem would look
the same as an idle primary.

## Decision

Each app server writes a heartbeat row (`heartbeat` table, one row per
instance) every 10 seconds while its database is writable. On the primary
this commits a transaction at least every 10 seconds, so an idle but healthy
replica reports a lag under about 10 seconds, well below the 60-second
alarm threshold. On the standby before promotion the database is read-only,
so the heartbeat does nothing. After promotion it starts writing there.

`BIX_HEARTBEAT_INTERVAL` sets the interval; 0 turns it off.

## Alternatives considered

- **Raise the alarm threshold above five minutes.** No code, but the alarm
  would then miss any real lag under five minutes.
- **`OldestReplicationSlotLag` on the primary.** Measures unsent WAL in
  bytes, which is what we want, but the metric lives in `us-east-1`. The
  alarms and dashboard are in the standby region so they keep working when
  the primary region fails (milestone 3).
- **Lower `archive_timeout` on the primary.** A WAL switch on its own does
  not replay a transaction, so it would not reset the metric.
- **Heartbeat from the standby probe.** The probe in `us-west-1` only makes
  HTTP calls. Giving it database access to the primary would mean a
  cross-region database connection and a password in the Lambda.

## Consequences

- The replica lag alarm is `OK` on an idle, healthy replica and means what
  it says.
- A few rows written every 10 seconds per server. No measurable cost.
- The golden AMI has to be rebuilt to pick this up.
- The drill's RPO still comes from the booking audit, not from this metric.
