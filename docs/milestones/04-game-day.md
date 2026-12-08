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

- **RPO:** confirmed bookings, with a confirmation time before `T0`, that are
  missing from the promoted database, and the time range they came from.
- **Failed requests:** every booking attempt between `T0` and the end of the
  total RTO that did not succeed.
- The load generator opens a new connection for every request, so DNS
  changes take effect as soon as the TTL allows, the way they would for a
  new user.

## Does the cut stop replication? (open decision 2)

**Answered ([ADR 0020](../adr/0020-cut-stops-replication.md)):** yes. In a
test on AWS, the replica's replay time stopped at the cut and did not move
again until promotion.

The ACL swap covers every primary subnet, including the database subnets.
After the cut, no new booking can reach the primary database, so the
question is only about bookings confirmed shortly before `T0` that had not
replicated yet. If RDS replication traffic does not pass through the
subnet's network ACL, the replica keeps catching up after the cut, and the
audit would find fewer losses than a real region loss would cause.

Test: `/status` on the standby reports the replica's last replay time. If the
replay time moves past `T0`, replication continued through the cut. In that
case every report labels the audited RPO as a lower bound, and also reports
the replica lag at `T0` as the upper bound.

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
