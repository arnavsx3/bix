# Bix write-up

**Status: draft.** The method and limitations are written. The results
sections stay empty until drill reports are merged into `reports/drills/`,
because no number is published without one (`docs/PLAN.md`).

## Question

How long are users unable to book, and how many confirmed bookings are
lost, when a small two-region deployment on AWS loses its primary region?
And how do the standby size and the health check settings change both
answers, and the monthly cost?

## Setup

- **App.** A FastAPI booking API on arm64 EC2 instances behind an
  Application Load Balancer in each region ([ADR 0003](adr/0003-app-design.md)).
  Every booking is keyed by a client ID and a sequence number, and retries
  are idempotent, so each confirmed booking can be looked up afterwards.
- **Regions.** Primary `us-east-1`, standby `us-west-1`
  ([ADR 0001](adr/0001-regions.md)).
- **Database.** RDS PostgreSQL in the primary, with an encrypted
  cross-region read replica in the standby
  ([ADR 0014](adr/0014-cross-region-read-replica.md)).
- **Traffic.** Route 53 failover records on `app.<subdomain>`. The primary
  record has a health check on the primary's own name; the secondary has
  none, so it is always the fallback
  ([ADR 0015](adr/0015-failover-routing.md)).
- **Failover.** A Lambda probe in `us-west-1` checks the primary. A
  CloudWatch alarm in `us-west-1` starts a Step Functions workflow there,
  which promotes the replica and scales up the standby app servers
  ([ADR 0011](adr/0011-failover-trigger-probe-in-standby.md),
  [ADR 0012](adr/0012-failover-workflow.md)). Nothing on the failover path
  runs in `us-east-1`.

## Method

### The fault

AWS FIS is not available on the account's Free plan, so the drill does what
FIS's network disruption does by hand: it moves every primary subnet,
including the database subnets, to a deny-all network ACL
([ADR 0002](adr/0002-fault-injection-with-nacl-swap.md)). `T0` is the time
the last subnet moved. All times are seconds after `T0`.

### Load and probes

The load generator runs on a GitHub Actions runner, outside AWS
([ADR 0010](adr/0010-load-generator-design.md)). It makes bookings at a
fixed rate with consecutive sequence numbers, and does not retry failed
ones. Every second it reads a canary booking and calls `/status` through
the main name and through the standby's own name. It samples the Route 53
health check every 2 seconds. Every request opens a new connection and
resolves DNS again. Every attempt is written to a JSON Lines file, and the
analysis works only from that file and the audit.

### Measurements

| Measure | Ends at |
|---|---|
| Detection | Route 53 reports the primary health check unhealthy |
| Traffic shift | First response from the standby region, to any request |
| Read recovery | First successful read served by the standby |
| Write recovery (total RTO) | First successful booking served by the standby |
| RPO | Confirmed bookings, confirmed before `T0`, missing from the promoted database |
| Failed requests | Booking attempts after `T0` that failed before write recovery |
| Standby cost | Monthly list price of the standby resources, from Infracost on the drill's own plan ([ADR 0018](adr/0018-standby-cost-from-infracost.md)) |

The audit pages through every stored sequence number in the promoted
database, through the standby's own name, and compares them with the
bookings the load generator saw confirmed.

### Experiments

| Set | Standby | Health check interval | Failure threshold | Drills |
|---|---|---|---|---|
| A (baseline) | Warm (1 server) | 30 s | 3 | 3 |
| B | Pilot light (0 servers) | 30 s | 3 | 3 |
| C | Warm | 10 s | 3 | 2 |
| D | Warm | 10 s | 1 | 2 |

- **Experiment 1**, warm standby vs pilot light, compares A with B.
- **Experiment 2**, health check tuning, compares A, C and D. The standby
  probe uses the same interval and threshold as Route 53.
- **Experiment 3**, baked AMI vs configuring at boot, scales the standby
  from 0 to 1 server five times in each mode and measures the time until
  the load balancer reports it healthy
  ([ADR 0019](adr/0019-boot-time-experiment.md)).

Each drill builds both regions from scratch, runs, and is destroyed. Results
are medians with the minimum and maximum, and the number of drills is given
next to every figure.

## Results

None yet. The tables and charts will be generated into
[`results/README.md`](results/README.md) by `scripts/summarize.py` from the
merged reports, and summarised here.

### Experiment 1: warm standby vs pilot light

To be written from sets A and B.

### Experiment 2: health check tuning

To be written from sets A, C and D.

### Experiment 3: baked AMI vs configuring at boot

To be written from the boot-time reports.

### Does the cut stop replication?

Each report records the replica's last replay time, seen through the
standby's `/status`. If it moves past `T0`, replication continued through
the cut and the audited RPO is only a lower bound; the replica lag at `T0`
is then reported as the upper bound. A manual test before the first drill
found that replication stops at the cut
([ADR 0020](adr/0020-cut-stops-replication.md)); each drill report checks it
again.

## Limitations

- **A network ACL cut is not a region failure.** AWS control planes,
  CloudWatch and Route 53's API in `us-east-1` keep working during the
  drill. The failover path avoids depending on them, but the drill cannot
  prove it would survive their loss.
- **Replication and the cut.** A test showed the cut stops replication
  (ADR 0020). If a drill ever finds otherwise, its RPO is only a lower
  bound, and the report says so.
- **Split brain is not handled.** In a real partial outage, clients that
  can still reach the old primary could write to it after the replica is
  promoted. The drill isolates the primary completely, so it cannot hit
  this.
- **Small samples.** Two or three drills per set show the size of each
  phase, not its distribution.
- **DNS caching.** Alias records to an ALB have a fixed 60-second TTL, and
  the load generator resolves DNS on every request. Clients that cache DNS
  longer would see a longer outage.
- **List-price cost.** The standby cost comes from Infracost and AWS list
  prices without usage-based charges. It is not a bill.
- **No failback.** Each drill ends with the standby promoted and is then
  destroyed. Returning to the primary region is not tested.
