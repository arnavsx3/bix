# Bix project plan

Two-region disaster recovery on AWS, with measured RTO and RPO.

## Goal

A booking app runs in two AWS regions. A one-click game day in GitHub Actions
cuts the primary region off while bookings are being made. It measures how long
users were down (RTO) and exactly which confirmed bookings were lost (RPO), then
destroys everything.

## Game day sequence

1. Terraform builds both regions (expected 20–30 minutes, mostly the database
   replica).
2. A load generator on the GitHub Actions runner, outside AWS, makes bookings
   with sequence numbers and probes the app every second.
3. A script cuts the primary region's network by moving every primary subnet
   to a deny-all network ACL. This is what AWS FIS does, but FIS is not
   available on the account's Free plan (ADR 0002).
4. The Route 53 health check fails and traffic moves to the standby region. A
   Step Functions workflow in the standby region promotes the read replica and
   scales up the app servers.
5. The load generator records the first successful read and the first
   successful booking served by the standby region.
6. The drill counts the confirmed bookings committed past the replica's
   flush position at the cut, as the primary reported it, and the audit
   compares every confirmed booking against the promoted database
   ([ADR 0024](adr/0024-rpo-from-primary-wal-position.md)).
7. A drill report (JSON and Markdown) is written to `reports/drills/`.
8. Terraform destroys everything. This step runs even if the drill fails.

## Architecture

| Layer | Services |
|---|---|
| Regions | Primary `us-east-1` (N. Virginia), standby `us-west-1` (N. California). Confirm prices and service availability first. |
| Network | VPC per region across 2 AZs, public and private subnets, one NAT gateway per region |
| Compute | EC2 Auto Scaling groups behind an ALB, TLS from ACM |
| Images | Packer bakes golden AMIs with Ansible (app, systemd, CloudWatch agent, OS hardening) and copies them to both regions |
| Database | RDS PostgreSQL in the primary region, cross-region read replica in the standby region |
| Traffic | Route 53 failover routing on a subdomain of the existing domain, with health checks |
| Failover | Step Functions in the standby region, so failover works while the primary region is down |
| Monitoring | CloudWatch alarms (replica lag, health check, 5xx), logs, one dashboard |
| Security | Session Manager only (no SSH), IMDSv2, least-privilege IAM roles, database in private subnets |
| CI/CD | GitHub Actions with OIDC; `terraform plan` and tflint on PRs, manual game-day workflow, nightly cleanup |
| Fault injection | Network ACL swap on the primary subnets, done by the game-day script (ADR 0002) |

## Measurements

- **RTO, by phase:** detection (failure until the health check is unhealthy),
  traffic shift (until the first request reaches the standby), database
  promotion (until bookings succeed again), and total.
- **RPO:** number of confirmed bookings lost, and the time window they came from.
  A booking is lost if the replica did not have it at the cut, or if it is
  missing from the promoted database.
- **Failed requests** during the failover.
- **Monthly standby cost** for each standby option, calculated with Infracost
  from AWS list prices. Nothing runs for a month to produce this number.

Results are reported as medians over N drills. No number is published unless a
committed drill report produced it.

## Experiments

1. **Warm standby vs pilot light:** 1 app server running in the standby region
   vs 0. Compare RTO with monthly cost.
2. **Health check tuning:** 30 s vs 10 s request interval and different failure
   thresholds. Measure the change in detection time.
3. **Baked AMIs vs configuring at boot:** time for a new pilot-light server to
   serve traffic.

## Open decisions

Each of these needs an ADR before the milestone that depends on it. The
milestone plans in [`docs/milestones/`](milestones/README.md) propose an
answer to each.

1. **Failover trigger (milestone 3).** Route 53 only publishes health check
   metrics to CloudWatch in `us-east-1`, which is the primary region. An alarm
   there would depend on the region that is failing. Options:
   - A probe in `us-west-1` (CloudWatch Synthetics canary or a scheduled
     Lambda) that checks the primary endpoint, with the alarm and the Step
     Functions trigger also in `us-west-1`.
   - Keep the alarm in `us-east-1`. This works in drills, because the ACL
     swap only cuts the primary subnets and CloudWatch keeps running, but it
     would not survive a real `us-east-1` outage.

   Route 53 failover records and health checks run on the Route 53 data plane
   and keep working without the control plane in `us-east-1`. The failover
   path must not call the Route 53 API to change records.

   **Decided ([ADR 0011](adr/0011-failover-trigger-probe-in-standby.md)):**
   a scheduled Lambda probe in `us-west-1`, checking every 10 seconds. A
   Synthetics canary runs at most once a minute, which is too slow.
2. **What the fault cuts (milestone 4).** If the ACL swap only covers the app
   subnets, the primary database keeps replicating after the cut, and the
   replica catches up on bookings a real region loss would lose. RPO would
   then look better than it is. Decide which subnets are disrupted, and test
   whether the cut stops replication to `us-west-1`.

   **Decided ([ADR 0020](adr/0020-cut-stops-replication.md)):** cut every
   primary subnet, including the database subnets.
   **Revised ([ADR 0022](adr/0022-rpo-from-replica-position-at-cut.md)):**
   the milestone 3 test showed replication continues after the cut, probably
   outside the subnets' network ACLs. The RPO is now measured from the
   replica's position at the cut, which is what a real region loss would
   leave, plus anything the audit finds missing.
   **Revised again ([ADR 0024](adr/0024-rpo-from-primary-wal-position.md)):**
   the replica's position comes from the primary, as WAL positions, so
   pilot light (no standby app server before failover) gets a real RPO
   too. The replay-time check from ADR 0022 is kept for comparison. Set B
   is rerun with it.
3. **Domain (milestone 2).** Choose the existing domain and subdomain. The
   account has no hosted zones and cannot register domains on the Free plan,
   so the plan is a hosted zone for the subdomain in this account, delegated
   with NS records at the domain's current DNS provider. The hosted zone
   (USD 0.50 per month) lives in the bootstrap stack so the delegation
   survives each drill's destroy. Each region needs its own ACM certificate,
   validated through DNS. **Decided:** `bix.synapes-dev.online`, a
   subdomain of the owner's domain. Hostinger, the registrar, cannot
   delegate subdomains, so the parent domain's DNS is also in Route 53 and
   delegates the subdomain (ADR 0013). The domain's nameservers at
   Hostinger point at Route 53. See
   [milestone 2](milestones/02-standby-region.md).

## Out of scope (stretch goals)

- ARC Region switch orchestration (USD 70 per plan per month, prorated; only for
  a few days if attempted).
- Failback to the primary region. Each drill rebuilds both regions instead.

## Budget

**Hard ceiling: USD 45 of AWS spend for the whole project.** The account has
about USD 190 in credits; the ceiling exists so the project cannot use most of
them.

Estimates from AWS list prices, checked against the AWS Price List API on
2026-12-08 (breakdown below):

| Item | Estimate |
|---|---|
| Running environment (2 ALBs, 2 NAT gateways, 3 small ARM instances, 2 micro RDS instances, public IPv4) | about USD 0.25 per hour before usage charges; the milestone plans use USD 0.30 to cover them. About USD 1 per 3-hour session |
| About 20 build and debug sessions | about USD 20 |
| About 10 recorded drills (no FIS charge, see ADR 0002) | about USD 10 |
| Route 53 hosted zones (subdomain and parent domain) and health checks | about USD 2.50 per month |
| **Total** | **about USD 35–45** |

Free costs: local development of the app and Ansible roles in Docker, and
GitHub Actions minutes on a public repository.

### Hourly list prices

On-demand list prices for the default drill environment: 2 app servers in
the primary, 1 warm standby server, all `t4g.micro`. Checked on 2026-12-08
with the AWS Price List API. These are estimates, not measurements.

| Item | `us-east-1` | `us-west-1` |
|---|---|---|
| NAT gateway | USD 0.045 | USD 0.048 |
| Application Load Balancer | USD 0.0225 | USD 0.0252 |
| RDS `db.t4g.micro` PostgreSQL, single-AZ | USD 0.016 | USD 0.021 |
| App servers, `t4g.micro` (2 primary, 1 standby) | USD 0.0168 | USD 0.010 |
| Public IPv4, 3 per region (NAT gateway, 2 ALB nodes) at USD 0.005 each | USD 0.015 | USD 0.015 |
| Storage: 20 GB RDS gp3, 8 GB gp3 per server | USD 0.005 | USD 0.005 |
| **Per region** | **about USD 0.12** | **about USD 0.12** |

Charged by use and left out above: ALB capacity units (USD 0.008 per
LCU-hour), NAT gateway data processing (USD 0.045 and USD 0.048 per GB),
replication from `us-east-1` to `us-west-1` (USD 0.02 per GB), CloudWatch
alarms (USD 0.10 per month, USD 0.30 for high resolution, prorated), and
Route 53 health checks (USD 0.50 to 0.75 per month plus USD 1 to 2 for each
of HTTPS and fast interval, prorated to the hours a drill runs). Between
sessions, the hosted zone costs USD 0.50 per month and AMI snapshots about
USD 0.05 per GB-month in each region.

### Cost controls

- AWS Budgets cost budget of USD 45 with alerts at 50%, 80% and 100% of actual
  spend, plus a forecast alert. Configure it to exclude credits, otherwise
  credits net the spend to zero and the alerts never fire. Alerts notify; they
  do not stop spending.
- The game-day workflow always runs `terraform destroy`, including on failure.
- A nightly GitHub Actions job destroys any leftover drill environment and
  reports tagged resources that still exist.
- Every resource is tagged with `project=bix` and a session ID.

### Account checks

Checked on 2026-12-07 with read-only API calls:

- **Plan:** Free plan, active. USD 192.70 of credits left. The plan expires on
  2027-01-27, and the account closes then, or earlier if the credits run out
  ([AWS docs](https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/free-tier-plans.html)).
  The project must finish before that date, or the account must be upgraded.
- **Available in both regions:** EC2 Auto Scaling, ELB, RDS PostgreSQL
  (`db.t4g.micro`), ACM, Step Functions, EventBridge, Lambda, CloudWatch
  Synthetics, Systems Manager, CloudWatch, S3, Route 53 health checks, Cost
  Explorer.
- **Not available on the Free plan:** AWS FIS (replaced, see ADR 0002) and
  Route 53 domain registration.
- **Existing resources to reuse, not recreate:** the GitHub Actions OIDC
  provider (`token.actions.githubusercontent.com`) already exists, and so does
  an unrelated USD 2 monthly budget. The account has no Route 53 hosted zones.
- `us-west-1` offers two AZs: `us-west-1a` and `us-west-1c`.

## Milestones

Each milestone has a step-by-step plan in
[`docs/milestones/`](milestones/README.md), with estimated time, cost and a
definition of done for every step.

1. **One region:** VPC, ALB, Auto Scaling, RDS, app, Packer AMI, CI checks,
   Terraform state bucket, GitHub OIDC role, AWS Budgets.
2. **Standby region:** second VPC, cross-region replica, Route 53 failover.
3. **Automated failover:** Step Functions workflow and alarms.
4. **Game day:** fault injection, load generator, audit, drill reports,
   always-destroy, nightly cleanup.
5. **Experiments, README charts and write-up.**

## Decision records

Every design choice gets an ADR in `docs/adr/`, for example the choice of
regions, single-AZ RDS, one NAT gateway per region, and keeping the failover
workflow in the standby region.
