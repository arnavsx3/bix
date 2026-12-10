# 0024. RPO from the primary's view of the replica's WAL position

- **Status:** accepted
- **Date:** 2026-12-10

## Context

ADR 0022 finds the bookings a real outage would lose from the replica's
last replay time at the cut. That needs two things it cannot always have:

- **A standby app server to ask.** Pilot light has none before failover
  (ADR 0011), so the probe through the standby's own name gets no answer
  before `T0`. Every pilot-light drill so far fell back to the audit after
  failover, which is only a lower bound (`audit_only` in the set B reports).
- **Replayed, not received.** The replay time says what the replica had
  applied. A promotion first replays everything the replica has received
  and flushed, so WAL that arrived but was not yet applied survives a real
  failover. ADR 0022 counts those bookings as lost.

The replay time is also a clock value, and it is compared with each
booking's `created_at`, which is when its transaction started, not when it
committed.

## Decision

Measure the RPO from the primary's side, in WAL positions (LSNs), and keep
ADR 0022's count next to it for comparison.

- **Each booking carries its commit position.** After the booking's
  transaction commits, the app reads `pg_current_wal_insert_lsn()` on the
  same connection and returns it as `commit_lsn`. The insert position is
  past the end of every record already in the WAL, including the booking's
  commit record. `pg_current_wal_lsn()` (the write position) would be the
  same with synchronous commit, but could be behind the commit record with
  asynchronous commit. If the read fails, the request fails, so no booking
  is confirmed without a position.
- **The primary reports where the replica is.** The primary's `/status`
  returns its WAL position and, from `pg_stat_replication`, each replica's
  `sent_lsn`, `write_lsn`, `flush_lsn` and `replay_lsn`.
- **The load generator probes the primary.** It asks the primary region's
  own name (`primary_url`), four times a second like the standby probe,
  and takes the last answer received before `T0`.
- **The line is the replica's flush position.** A confirmed booking whose
  `commit_lsn` is greater than the replica's `flush_lsn` at the cut was not
  safely on the replica, and a real region loss would lose it. With more
  than one replica, the lowest `flush_lsn` is used.
- **Method `primary_lsn_at_cut`.** The RPO is every booking this check
  finds, plus any the audit after failover finds missing. If the primary
  probe has no usable answer, the report falls back to ADR 0022's
  `replica_at_cut`, then to `audit_only`. Every report keeps the count of
  each check that could run, so drills with both show how they compare.

Drill reports move to `schema_version` 3. `scripts/summarize.py` reads
versions 2 and 3, so the reports already merged stay published.

## Alternatives considered

- **Keep ADR 0022 only.** Pilot-light drills would keep publishing a lower
  bound, and the warm drills would keep counting received but unreplayed
  bookings as lost.
- **Start a standby app server before the cut in pilot light.** That
  changes what pilot light is, and its cost and RTO with it.
- **Read the replica's `pg_last_wal_receive_lsn()` through the standby.**
  Same gap as today in pilot light, and the standby only answers once it
  has an app server.
- **`replay_lsn` as the line.** Matches ADR 0022, but a promotion keeps
  flushed WAL, so it would count bookings a real failover keeps.
- **Compare against the commit timestamp** (`track_commit_timestamp`). It
  needs a parameter group change and a database restart, and is still a
  clock comparison.

## Consequences

- Pilot-light drills get a real RPO, not a lower bound.
- No clock comparison: both sides of the line are positions in the same
  WAL, from the same database.
- The count can only be high, never low:
  - the insert position can be past other transactions' records, not only
    the booking's own commit;
  - the primary learns the replica's flush position from the replica's
    reports, which arrive after the flush;
  - up to 0.25 seconds pass between the last primary answer and `T0`, in
    which the replica may flush more. The report gives that probe's age.
- `pg_stat_replication` shows positions only to superusers and members of
  `pg_monitor` or `pg_read_all_stats`. The app uses the RDS master user;
  if a drill shows no positions, the report falls back to ADR 0022 and
  says so.
- One extra query per booking, and up to four extra `/status` requests a
  second on the primary during a drill.
- Needs a new golden AMI, because the app changes.
