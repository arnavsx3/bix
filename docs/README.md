# Start here

A reading path through Bix for someone new to the project. Steps 1 to 3
take about half an hour and cover the whole system; the rest is detail.

## The words you need

| Term | Meaning here |
|---|---|
| **RTO** (recovery time) | Seconds from the cut until the standby region confirms a booking |
| **RPO** (data loss) | Confirmed bookings that a real region loss would have lost |
| **T0** | The moment the last primary subnet moved to the deny-all network ACL |
| **Warm standby** | The standby region runs 1 app server before failover |
| **Pilot light** | The standby region runs no app servers; only the database replica is on |
| **WAL, LSN** | PostgreSQL's write-ahead log, and a position in it. The replica copies the primary's WAL, so comparing positions shows what it had |
| **Game day** | One full drill: build, load, cut, fail over, measure, report, destroy |

## Reading order

1. **[README](../README.md).** What Bix is and what it measured.
2. **[Write-up](writeup.md).** The setup, how each number is measured,
   the results, the findings and the limitations. The best single
   overview.
3. **[Decision records](adr/README.md).** Why each part is built the way
   it is, grouped by topic. For measurement, start with
   [0002](adr/0002-fault-injection-with-nacl-swap.md) (the cut) and
   [0024](adr/0024-rpo-from-primary-wal-position.md) (data loss).
4. **[Plan](PLAN.md).** Goals, the budget, the experiments and the open
   questions as they were decided.
5. **[Milestones](milestones/README.md).** How the project was built, in
   five steps, with what "done" meant for each.
6. **[Results](results/README.md).** The full table, the charts and a link
   to every report in [`reports/drills/`](../reports/drills/).
7. **Runbooks.** Doing it by hand: [failover](runbooks/failover.md) and
   [cleanup](runbooks/cleanup.md).

## Where things are in the code

| To understand | Read |
|---|---|
| The booking API, and the WAL positions it reports | [`app/src/bix_app/`](../app/src/bix_app/) (`main.py`, `db.py`) |
| A whole drill, step by step | [`loadgen/src/bix_loadgen/drill.py`](../loadgen/src/bix_loadgen/drill.py) |
| How the primary is cut | [`loadgen/src/bix_loadgen/fault.py`](../loadgen/src/bix_loadgen/fault.py) |
| How load is made and recorded | [`generator.py`](../loadgen/src/bix_loadgen/generator.py), [`events.py`](../loadgen/src/bix_loadgen/events.py) |
| How RTO and RPO are worked out | [`analysis.py`](../loadgen/src/bix_loadgen/analysis.py), [`audit.py`](../loadgen/src/bix_loadgen/audit.py), [`report.py`](../loadgen/src/bix_loadgen/report.py) |
| What triggers failover, and what it does | [`failover/probe/probe.py`](../failover/probe/probe.py), [`failover/workflow/failover.asl.json`](../failover/workflow/failover.asl.json) |
| The infrastructure | [`infra/terraform/modules/`](../infra/terraform/modules/), assembled in [`envs/drill/main.tf`](../infra/terraform/envs/drill/main.tf) |
| The one-click game day | [`.github/workflows/game-day.yml`](../.github/workflows/game-day.yml) |
| The golden AMI | [`images/app.pkr.hcl`](../images/app.pkr.hcl) and [`ansible/`](../ansible/) |

## Trying it locally

`loadgen/e2e/run.sh` runs a whole drill on one machine with Docker: two
"regions" with real PostgreSQL replication, the cut, promotion, the audit
and the report. It needs no AWS account, and shows the measuring code
working end to end in a few minutes.
