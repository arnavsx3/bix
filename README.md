# Bix

> Two-region disaster recovery on AWS, with measured RTO and RPO.

**Status: written, not yet deployed.** The code for all five milestones is
in the repo and passes local checks: unit tests, `terraform validate`,
tflint, actionlint and Step Functions TestState. On AWS, the bootstrap stack
is applied, and both regions have been built, failed over automatically and
destroyed in a manual test without DNS. No game-day drill has run yet, so no
results exist. Every number in this repo will come from a
recorded drill report in `reports/drills/`.

## What it is

Bix runs a small booking API in two AWS regions. A one-click game day cuts the
primary region off while bookings are being made, then measures:

- **RTO:** how long users could not use the app, measured from outside AWS and
  broken into detection, traffic shift and database promotion.
- **RPO:** exactly which confirmed bookings were lost. Every booking carries a
  sequence number and the WAL position of its commit. The drill counts the
  confirmed bookings committed past the replica's flush position at the
  moment of the cut, as the primary reported it, and an audit checks each
  one against the promoted database
  ([ADR 0024](docs/adr/0024-rpo-from-primary-wal-position.md)).

After the drill, everything is destroyed. The environment exists only while a
drill or test is running.

## How a game day works

1. Terraform builds both regions.
2. A load generator outside AWS makes sequenced bookings and probes the app
   every second.
3. A script cuts the primary region's network by moving its subnets to a
   deny-all network ACL, the same mechanism AWS FIS uses.
4. The Route 53 health check fails and traffic moves to the standby region. A
   Step Functions workflow in the standby region promotes the RDS read replica
   and scales up the app servers.
5. The drill counts the bookings the replica did not have at the cut, the
   audit checks the promoted database, and a drill report is written.
6. Terraform destroys everything, even if the drill failed.

## Architecture

| Layer | Services |
|---|---|
| Regions | Primary `us-east-1` (N. Virginia), standby `us-west-1` (N. California) |
| Network | VPC per region across 2 AZs, public and private subnets, one NAT gateway per region |
| Compute | EC2 Auto Scaling groups behind an Application Load Balancer, TLS from ACM |
| Images | Golden AMIs built by Packer with Ansible, copied to both regions |
| Database | RDS PostgreSQL with a cross-region read replica |
| Traffic | Route 53 failover routing and health checks |
| Failover | AWS Step Functions in the standby region |
| Monitoring | CloudWatch alarms, logs and a dashboard |
| Security | Session Manager only (no SSH), IMDSv2, least-privilege IAM, database in private subnets |
| CI/CD | GitHub Actions with OIDC (no stored AWS keys) |
| Fault injection | Network ACL swap on the primary subnets ([ADR 0002](docs/adr/0002-fault-injection-with-nacl-swap.md)) |

## Budget

The whole project has a hard ceiling of **USD 45** of AWS spend, enforced by
AWS Budgets alerts, an always-destroy step in every drill and a nightly cleanup
job. See [`docs/PLAN.md`](docs/PLAN.md#budget).

## Repository layout

```text
bix/
├── app/                 # FastAPI booking API
├── loadgen/             # load generator, fault script, audit, reports, drill runner
├── failover/            # standby probe Lambda and Step Functions failover workflow
├── ansible/             # playbook and roles baked into the AMI by Packer
├── images/              # Packer template for the golden AMI
├── infra/terraform/
│   ├── bootstrap/       # state bucket, GitHub OIDC roles, permissions boundary,
│   │                    # budget, hosted zone for the subdomain
│   ├── modules/         # network, compute, database, dns, failover, monitoring
│   └── envs/drill/      # the two-region drill environment
├── scripts/             # cleanup, results summary, Ansible test
├── reports/drills/      # drill reports (committed)
├── docs/
│   ├── PLAN.md          # project plan
│   ├── adr/             # architecture decision records
│   ├── milestones/      # build plan for each milestone
│   ├── results/         # results page and charts, generated from the reports
│   └── runbooks/        # failover and cleanup runbooks
└── .github/workflows/   # CI, game day and nightly cleanup
```

## Results

From 12 drills on AWS. Medians, with the minimum and maximum in brackets:

| Settings | Drills | Total RTO (s) | Lost bookings | Standby cost (USD/month) |
|---|---|---|---|---|
| Warm standby, health check 30 s x 3 | 3 | 119.7 (119.7-120.8) | 1 (0-2) | 64.10 |
| Pilot light, health check 30 s x 3 | 5 | 139.2 (127.4-165.4) | 2 (1-3) | 56.80 |
| Warm standby, health check 10 s x 3 | 2 | 89.8 (59.5-120.1) | 2 (1-2) | 64.10 |
| Warm standby, health check 10 s x 1 | 2 | 58.7 (58.5-58.9) | 2 (1-3) | 64.10 |

- A faster health check halved the time users could not book, from
  119.7 s to 58.7 s. Most of what is left is the 60-second DNS TTL.
- Pilot light saves USD 7.30 a month over warm standby, and recovers
  about 20 s slower and much less predictably.
- Every booking counted as lost was confirmed within 0.3 s of the cut, and
  the audit found none missing after failover in any drill.
- A new server from the golden AMI served traffic after a median of
  38.2 s, against 122.8 s when configured at boot (5 rounds each).

![Recovery time by phase](docs/results/rto.svg)

The full table, every report and the charts are in
[`docs/results/`](docs/results/README.md). The method, the findings and
the limitations are in the [write-up](docs/writeup.md).

## Roadmap

Each milestone has a detailed plan in
[`docs/milestones/`](docs/milestones/README.md).

1. One region: VPC, ALB, Auto Scaling, RDS, app, golden AMI, CI checks.
2. Standby region: second VPC, cross-region replica, Route 53 failover.
3. Automated failover: Step Functions workflow and alarms.
4. Game day: fault injection, load generator, audit, drill reports, always-destroy.
5. Experiments and write-up.

## License

[MIT](LICENSE)
