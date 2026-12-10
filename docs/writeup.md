# Bix write-up

Every number here comes from a drill report merged into `reports/drills/`
(`docs/PLAN.md`).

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
| RPO | Confirmed bookings committed past the replica's flush position at `T0`, plus any missing from the promoted database ([ADR 0024](adr/0024-rpo-from-primary-wal-position.md)) |
| Failed requests | Booking attempts after `T0` that failed before write recovery |
| Standby cost | Monthly list price of the standby resources, from Infracost on the drill's own plan ([ADR 0018](adr/0018-standby-cost-from-infracost.md)) |

Lost bookings are found at the cut and after failover. At the cut: every
booking response carries the WAL position just after its commit, and the
load generator probes the primary's `/status` four times a second for the
replica's flush position, as the primary sees it in `pg_stat_replication`.
A confirmed booking committed past the replica's flush position at `T0`
was not safely on the replica, so a real region loss would lose it
([ADR 0024](adr/0024-rpo-from-primary-wal-position.md)). Both positions
are in the same WAL, so no clocks are compared. After failover: the audit
pages through every stored sequence number in the promoted database,
through the standby's own name, and compares them with the confirmed
bookings.

Sets A and C, and the first runs of set B, used an earlier check at the cut
([ADR 0022](adr/0022-rpo-from-replica-position-at-cut.md)): the replica's
last replay time from the standby's `/status`, against the time the
primary stored each booking. Pilot light has no standby app server before
failover to ask, so those set B drills had only the audit, a lower bound.
Set B was rerun with the WAL check. Drills that ran both checks report
both, so the two can be compared.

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

From 12 merged drill reports, run on 2026-12-09 and 2026-12-10. The full
table, the charts and links to every report are in
[`results/README.md`](results/README.md), generated by
`scripts/summarize.py`. Each figure is the median, with the minimum and
maximum in brackets.

| Settings | Drills | Detection (s) | Total RTO (s) | Lost bookings | Standby cost (USD/month) |
|---|---|---|---|---|---|
| Warm, 30 s x 3 (set A) | 3 | 100.4 (94.8-103.2) | 119.7 (119.7-120.8) | 1 (0-2) | 64.10 |
| Pilot light, 30 s x 3 (set B) | 5 | 96.5 (96.4-100.7) | 139.2 (127.4-165.4) | 2 (1-3), 3 drills | 56.80 |
| Warm, 10 s x 3 (set C) | 2 | 42.3 (42.2-42.4) | 89.8 (59.5-120.1) | 2 (1-2) | 64.10 |
| Warm, 10 s x 1 (set D) | 2 | 14.5 (14.3-14.7) | 58.7 (58.5-58.9) | 2 (1-3) | 64.10 |

Set B has five drills: two from before ADR 0024, which count for RTO and
cost but had only the audit for the RPO, and three reruns with the WAL
check. Every drill recovered, and every failover workflow ended in
`ExecutionSucceeded`.

### Experiment 1: warm standby vs pilot light

- **Recovery.** Pilot light took a median of 139.2 s against 119.7 s for
  warm standby, about 20 s longer, and varied much more: 127.4 to 165.4 s
  over five drills, against 119.7 to 120.8 s over three. Detection was the
  same in both, because the health check settings were.
- **Why.** In warm standby, the standby already has a healthy app server,
  so the first request that reaches it after DNS moves can be served. In
  pilot light, the failover workflow first has to start a server, which
  must boot and pass the load balancer's health checks before anything is
  served. That adds a boot time, and boot times vary.
- **Cost.** USD 56.80 per month for pilot light against USD 64.10 for warm
  standby: USD 7.30 a month, about 11%, buys about 20 s off the median and
  a recovery time that hardly varies.
- **Data loss** was small in both: a median of 2 bookings for pilot light
  (WAL check, three drills) and 1 for warm standby (replay-time check).
  The standby's size does not change replication, so no difference is
  expected; the two sets also used different checks.

### Experiment 2: health check tuning

| Health check | Detection (s) | Total RTO (s) | Failed requests |
|---|---|---|---|
| 30 s x 3 (set A) | 100.4 | 119.7 | 597 |
| 10 s x 3 (set C) | 42.3 | 89.8 | 448 |
| 10 s x 1 (set D) | 14.5 | 58.7 | 292 |

- **Detection follows the settings.** It fell from about 100 s to about
  14 s as the interval and threshold went down. The Lambda probe in the
  standby uses the same settings, so the failover workflow started earlier
  too: at 31 and 35 s in set D, against 110 to 119 s in set A.
- **RTO halved.** With 10 s x 1, users could not book for 58.7 s instead of
  119.7 s, and half as many booking attempts failed. Both set D drills were
  within 0.4 s of each other.
- **What is left is mostly DNS.** In set D, the first answer from the
  standby came about 44 s after detection. The alias records have a fixed
  60-second TTL, so clients can keep the primary's address for up to a
  minute after Route 53 changes its answer. Lowering it further would need
  a different routing design, not a faster health check.
- **One set C drill took 120.1 s, the other 59.5 s,** with the same
  settings, the same detection time (42 s) and almost the same workflow
  timings. The extra minute fits a DNS answer cached for one more TTL
  somewhere between the runner and Route 53, but the drills cannot show
  where. Its median is the least reliable figure in the table.
- **Not measured: false alarms.** A threshold of 1 fails over after a
  single failed check. The drills only cut the primary on purpose, so they
  cannot show how often a brief blip would cause an unneeded failover.
  The standby cost is the same in every set; the faster health check
  costs a little more on the Route 53 bill, outside that figure.

### Data loss

- **The audit after failover found no missing booking in any of the 12
  drills.** The cut does not stop replication (below), so the replica
  keeps catching up, and this count cannot show what a real region loss
  would lose. That is why the RPO comes from the replica's position at
  the cut.
- **Every booking counted as lost was confirmed between 0.30 s before and
  0.14 s after `T0`.** That is within the primary probe's quarter-second
  interval, plus the time a request takes. In all three set B reruns and
  both set D drills, the replica was 0 or 360 bytes of WAL behind the
  primary at the last answer before the cut. So the counts of 1 to 3 are
  most likely bookings the replica did receive, which the method counts as
  lost because it can only err high (ADR 0024). The honest summary is that
  the RPO was under half a second of bookings in every drill.
- **The two checks at the cut agree.** In the two drills that ran both,
  the WAL check found 3 and 1, and the replay-time check 2 and 2.

### Other findings

- **RDS restarts the promoted database.** About a minute after a
  promotion, the new primary restarted once, and writes failed again
  briefly. The drill waits until writes have held for 60 s with no failure
  before it audits, and the audit retries, so this does not change the
  RTO, which ends at the first successful write. A real client would see
  a second, short outage.
- **EC2's describe calls are eventually consistent.** In one set B drill,
  all six subnet moves succeeded, but reading the associations straight
  back still showed three subnets on their old ACL, and the drill
  stopped before any measurement. The cut now reads them again for up to
  30 s. That drill is not among the 12.
- **GitHub's scheduled runs are not a safety net.** The nightly cleanup is
  scheduled for 21:30 UTC. On 2026-12-09 it started 8.5 hours late. The
  next one was created more than 12 hours late, waited behind a running
  game day, and was cancelled when another game day was queued after it in
  the same concurrency group. If a drill had left resources behind,
  nothing would have removed them for more than a day. The budget alerts
  to email, in the bootstrap stack, are what would catch a forgotten
  environment.

### Experiment 3: baked AMI vs configuring at boot

| Boot mode | Rounds | Seconds until healthy |
|---|---|---|
| Golden AMI (baked) | 5 | 38.2 (29.2-42.0) |
| Plain Amazon Linux 2023, Ansible at boot (configure) | 5 | 122.8 (121.8-144.8) |

- **Baking saves about 85 s per new server.** With the golden AMI, a new
  standby server passed the load balancer's health checks a median of
  38.2 s after the scale-up call; configured at boot, 122.8 s, about three
  times as long. EC2 started both kinds of instance within 15 s, so the
  difference is the work done at boot: installing packages and the app,
  which the golden AMI already holds.
- **Why it matters here.** Pilot light has to start a server during the
  failover (experiment 1), so its RTO includes one boot. Configured at
  boot, pilot light would most likely recover about 85 s later than it
  did, which would make it slower than warm standby by well over a
  minute instead of about 20 s. Warm standby already has a server, so it
  would not change.
- Both modes ran in one session on 2026-12-10, in `us-west-1`, with the
  same instance type, and each round started from an empty group.

### Does the cut stop replication?

No. In the milestone 3 test, the replica replayed transactions the
primary committed 7 and 47 seconds after the cut. The app could not write
then, so these were most likely RDS's own writes, and they still reached
the replica: RDS replication seems to travel outside the subnets' network
ACLs. An earlier test had seemed to show the opposite
([ADR 0020](adr/0020-cut-stops-replication.md)), but with the app cut
nothing new was committed, so it could not tell.

That is why the RPO is measured from the replica's position at the cut
([ADR 0022](adr/0022-rpo-from-replica-position-at-cut.md), then
[ADR 0024](adr/0024-rpo-from-primary-wal-position.md)). Each report also
says whether the replica kept replaying after the cut, and how many
bookings the audit after failover found missing.

## Limitations

- **A network ACL cut is not a region failure.** AWS control planes,
  CloudWatch and Route 53's API in `us-east-1` keep working during the
  drill. The failover path avoids depending on them, but the drill cannot
  prove it would survive their loss.
- **Replication and the cut.** The cut does not stop replication, so the
  RPO comes from the replica's position at the cut (ADR 0024). That count
  can only be high, never low: bookings the replica flushed in the last
  quarter second before `T0`, after the primary's last answer, count as
  lost, and each booking's position can be a little past its own commit.
  The earlier replay-time check (ADR 0022) had the same quarter-second
  margin, and also counted bookings the replica had received but not yet
  replayed.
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
