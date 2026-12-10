# Milestone 4: game day

Goal: one click in GitHub Actions builds both regions, makes bookings, cuts
the primary region, measures RTO and RPO, opens a PR with the drill report,
and destroys everything, even if the drill fails.

## Build order

| Step | Work | Done when |
|---|---|---|
| 1 | Fault script (`scripts/`): record the primary subnets' ACL associations, move all of them to the deny-all ACL, record `T0` (ADR 0002) | Tested against a running environment |
| 2 | Load generator (`loadgen/`): sequenced bookings at a fixed rate, a read probe and a status probe every second, and polling of the Route 53 health check status. Every attempt goes to a JSON Lines file | Tests pass against the app in Docker Compose |
| 3 | Audit (`loadgen/`): page through all stored sequence numbers in the promoted database and compare them with the confirmed bookings | Tests pass, including deliberately missing bookings |
| 4 | Report (`loadgen/`): JSON with a fixed schema, rendered to Markdown | Example report renders |
| 5 | Drill runner: warm-up load, check steady state, cut, wait until bookings succeed in the standby for a set time or a timeout, stop, audit, collect the Step Functions history and the alarm history, write the report | One drill run by hand from a laptop |
| 6 | Test open decision 2 (below) | Result recorded in an ADR |
| 7 | `game-day.yml` workflow: inputs for the experiment settings, jobs for build, drill, report PR and destroy with `if: always()`, one drill at a time, a job timeout | One drill runs from the Actions tab |
| 8 | `nightly-cleanup.yml`: destroy the drill state if it is not empty, then list resources tagged `project=bix` in both regions, other than the bootstrap stack, and fail if any exist. Also deregister all but the 2 newest AMIs and delete their snapshots | Runs green on an empty account; catches a resource left on purpose |
| 9 | `docs/runbooks/cleanup.md` | Runbook reviewed |
| 10 | `game-day-queue.yml`: run a list of game days one after another, each started only when the drill environment is free ([ADR 0025](../adr/0025-game-day-queue.md)) | A list of drills runs from one dispatch |

To run several drills unattended, for example the rest of a set:

```bash
gh workflow run game-day-queue.yml -f drills="pilot:30:3 warm:10:1 warm:10:1"
```

## Measurements

All times are measured from `T0`, when the last subnet moves to the deny-all
ACL.

| Phase | Ends at |
|---|---|
| Detection | Route 53 reports the primary health check unhealthy |
| Traffic shift | First response from the standby region, to any request |
| Read recovery | First successful read served by the standby |
| Database promotion | First successful booking served by the standby |
| Total RTO | Same as database promotion |

- **RPO:** confirmed bookings committed past the replica's flush position
  at `T0`, as the primary reported it, plus any missing from the promoted
  database, and the time range they came from
  ([ADR 0024](../adr/0024-rpo-from-primary-wal-position.md), which replaced
  the replay-time check of
  [ADR 0022](../adr/0022-rpo-from-replica-position-at-cut.md)).
- **Failed requests:** every booking attempt between `T0` and the end of the
  total RTO that did not succeed.
- The load generator opens a new connection for every request, so DNS
  changes take effect as soon as the TTL allows, the way they would for a
  new user.

## Does the cut stop replication? (open decision 2)

**Answered: no ([ADR 0022](../adr/0022-rpo-from-replica-position-at-cut.md)).**
[ADR 0020](../adr/0020-cut-stops-replication.md) first concluded that it
does, from a test where nothing was committed after the cut. In the
milestone 3 test, the replica replayed transactions the primary committed
after the cut. The RPO is therefore measured from the replica's position at
`T0`.

The ACL swap covers every primary subnet, including the database subnets.
After the cut, no new booking can reach the primary database, so the
question is only about bookings confirmed shortly before `T0` that had not
replicated yet. If RDS replication traffic does not pass through the
subnet's network ACL, the replica keeps catching up after the cut, and the
audit would find fewer losses than a real region loss would cause.

Measurement ([ADR 0024](../adr/0024-rpo-from-primary-wal-position.md)):
`/status` on the primary reports the replica's flush position from
`pg_stat_replication`, and each booking response carries the WAL position
just after its commit. Bookings committed past the flush position at `T0`
count as lost, as do any the audit cannot find. The standby's `/status`
still reports the replica's last replay time, so each report also gives
the replay-time count of ADR 0022 when a standby app server could answer,
and whether the replay time moved after `T0`.

## Reports

- Written to `reports/drills/<date>-<drill-id>.json` and `.md`, with the git
  commit, all experiment settings, every phase time, the RPO, the failed
  request count, and links to the workflow run.
- The workflow opens a PR with the report. A report counts as committed once
  you merge it, which is what the "no number without a committed report" rule
  needs.

## ADRs written in this milestone

Numbered in sequence when written.

- What the cut covers and how RPO is reported (closes open decision 2).
- Load generator design: already written as ADR 0010.
- One drill environment at a time, at a fixed state key: covered by ADR 0004.
- Reports arrive as PRs.

## Cost

About 8 sessions at about USD 0.30 per hour, including several full drills.
**About USD 8.**
