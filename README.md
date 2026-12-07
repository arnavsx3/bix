# Bix

> Two-region disaster recovery on AWS, with measured RTO and RPO.

**Status: planning.** Nothing is built yet and no results exist. Every number
in this repo will come from a recorded drill report in `reports/drills/`.

## What it is

Bix runs a small booking API in two AWS regions. A one-click game day cuts the
primary region off while bookings are being made, then measures:

- **RTO:** how long users could not use the app, measured from outside AWS and
  broken into detection, traffic shift and database promotion.
- **RPO:** exactly which confirmed bookings were lost. Every booking carries a
  sequence number, and an audit checks each one against the promoted database.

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
5. The audit counts lost bookings and writes a drill report.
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

The layout below is the plan. Directories are added as each milestone lands.

```text
bix/
├── app/                 # FastAPI booking API
├── loadgen/             # load generator, availability probe and booking audit
├── ansible/             # playbooks and roles used by Packer
├── images/              # Packer templates for the golden AMIs
├── failover/            # Step Functions failover workflow
├── infra/terraform/
│   ├── bootstrap/       # state bucket, GitHub OIDC role, budgets
│   ├── modules/         # network, compute, database, dns, monitoring
│   └── envs/drill/      # the two-region drill environment
├── scripts/             # cleanup and helper scripts
├── reports/drills/      # drill reports (committed)
├── docs/
│   ├── PLAN.md          # project plan
│   ├── adr/             # architecture decision records
│   ├── milestones/      # build plan for each milestone
│   └── runbooks/        # failover and cleanup runbooks
└── .github/workflows/   # CI, game day and nightly cleanup
```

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
