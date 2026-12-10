<div align="center">

# Bix

**Two-region disaster recovery on AWS, with recovery time and data loss measured, not estimated.**

[![app](https://github.com/arnavsx3/bix/actions/workflows/app.yml/badge.svg)](https://github.com/arnavsx3/bix/actions/workflows/app.yml)
[![loadgen](https://github.com/arnavsx3/bix/actions/workflows/loadgen.yml/badge.svg)](https://github.com/arnavsx3/bix/actions/workflows/loadgen.yml)
[![failover](https://github.com/arnavsx3/bix/actions/workflows/failover.yml/badge.svg)](https://github.com/arnavsx3/bix/actions/workflows/failover.yml)
[![terraform](https://github.com/arnavsx3/bix/actions/workflows/terraform.yml/badge.svg)](https://github.com/arnavsx3/bix/actions/workflows/terraform.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

</div>

Bix runs a small booking API in two AWS regions. With one click, a game day
builds both regions, cuts the primary off in the middle of live traffic,
measures how long users could not book and which confirmed bookings were
lost, opens a pull request with the report, and destroys everything.

## Results

From **12 failover drills** on AWS. Medians, with the minimum and maximum
in brackets. Pilot light's lost bookings come from its 3 drills with the
WAL check; the other 2 ran before it and count for recovery time and cost.

| Standby | Health check | Drills | Recovery time (RTO) | Lost bookings | Standby cost |
|---|---|:-:|---|---|---|
| Warm (1 server) | 30 s × 3 | 3 | 119.7 s (119.7–120.8) | 1 (0–2) | USD 64.10/mo |
| Pilot light (0 servers) | 30 s × 3 | 5 | 139.2 s (127.4–165.4) | 2 (1–3) | USD 56.80/mo |
| Warm | 10 s × 3 | 2 | 89.8 s (59.5–120.1) | 2 (1–2) | USD 64.10/mo |
| Warm | **10 s × 1** | 2 | **58.7 s** (58.5–58.9) | 2 (1–3) | USD 64.10/mo |

<p align="center">
  <img src="docs/results/rto.svg" alt="Recovery time by phase for each configuration" width="720">
</p>

- **Faster health checks halved the outage**, from 119.7 s to 58.7 s.
  Detection fell from about 100 s to 14.5 s. Most of what remains is the
  60-second DNS TTL.
- **Pilot light saves USD 7.30 a month**, and recovers about 20 s slower
  and far less predictably, because it has to boot a server mid-failover.
- **No confirmed booking went missing** after failover in any drill. Every
  booking counted as lost was confirmed within 0.3 s of the cut.
- **A golden AMI serves traffic in 38.2 s**, against 122.8 s when the server
  is configured at boot (5 rounds each).

Every number above comes from a committed report in
[`reports/drills/`](reports/drills). The full table is in
[`docs/results/`](docs/results/README.md), and the method, findings and
limitations are in the [write-up](docs/writeup.md).

## How it works

```mermaid
flowchart LR
    LG["Load generator<br/>(GitHub runner)"] -->|bookings| R53{{"Route 53<br/>failover"}}
    R53 -->|healthy| P
    R53 -.->|after the cut| S

    subgraph P [us-east-1 · primary]
        PA["ALB + EC2"] --> PDB[("RDS PostgreSQL")]
    end

    subgraph S [us-west-1 · standby]
        SA["ALB + EC2"] --> SDB[("Read replica")]
        SF["Step Functions<br/>failover"] -.->|promote| SDB
        SF -.->|scale up| SA
    end

    PDB ==>|replication| SDB
```

1. **Build.** Terraform creates both regions from scratch, using golden
   AMIs built by Packer and Ansible.
2. **Load.** A load generator outside AWS makes five bookings a second.
   Each booking has a sequence number, so it can be traced afterwards.
3. **Cut.** Every primary subnet moves to a deny-all network ACL, the same
   mechanism as AWS FIS's network disruption.
4. **Fail over.** Route 53 moves traffic to the standby. A probe and a Step
   Functions workflow in the standby region promote the replica and scale
   up the app servers. Nothing on that path runs in the failed region.
5. **Measure.** Recovery is timed by phase, from outside AWS. Data loss is
   found by comparing each booking's WAL position with the replica's
   position at the cut, then auditing the promoted database.
6. **Report and destroy.** The drill opens a PR with its report, and
   Terraform destroys everything, even when the drill fails.

## What makes it interesting

- **Data loss measured per booking.** Bix compares WAL positions from
  `pg_stat_replication` with the WAL position of each booking's commit, so
  no clocks are compared ([ADR 0024](docs/adr/0024-rpo-from-primary-wal-position.md)).
- **It caught its own wrong assumption.** The cut does not stop RDS
  cross-region replication, so a plain audit after failover would have
  reported zero loss every time. The RPO method was redesigned around that
  finding ([ADR 0022](docs/adr/0022-rpo-from-replica-position-at-cut.md)).
- **Reproducible and disposable.** Each drill builds everything from
  scratch in about 45 minutes and leaves nothing behind. Budget alerts,
  an always-destroy step and a nightly cleanup keep the whole project
  inside a USD 45 budget.
- **Every decision is written down.** There are 25
  [architecture decision records](docs/adr/), each with the alternatives
  that were rejected.

## Stack

| | |
|---|---|
| **Infrastructure** | Terraform, two regions, VPCs across 2 AZs, ALB, EC2 Auto Scaling |
| **Data** | RDS PostgreSQL with an encrypted cross-region read replica |
| **Failover** | Route 53 failover routing, Lambda probe, CloudWatch alarm, Step Functions |
| **Images** | Packer and Ansible, arm64 golden AMIs |
| **App and tooling** | Python, FastAPI, psycopg, httpx, uv |
| **CI/CD** | GitHub Actions with OIDC (no stored AWS keys), Infracost for cost |
| **Security** | Session Manager only (no SSH), IMDSv2, least-privilege IAM with a permissions boundary |

## Run a game day

Needs the bootstrap stack and a golden AMI
([`infra/terraform/bootstrap/`](infra/terraform/bootstrap/README.md),
[`images/`](images/)).

```bash
# One drill: warm standby, 10-second health checks, 1 failure to trigger.
gh workflow run game-day.yml -f standby_mode=warm \
  -f health_check_interval=10 -f failure_threshold=1

# Several in a row, unattended.
gh workflow run game-day-queue.yml -f drills="pilot:30:3 warm:10:1"
```

## Repository

New to the project? **[Start here](docs/README.md)** for the key terms, a
reading order and a map of the code.

| Path | What is there |
|---|---|
| [`app/`](app/) | FastAPI booking API |
| [`loadgen/`](loadgen/) | Load generator, fault injection, audit, reports, drill runner |
| [`failover/`](failover/) | Standby probe Lambda and the Step Functions workflow |
| [`infra/terraform/`](infra/terraform/) | Bootstrap stack, modules and the two-region drill environment |
| [`images/`](images/), [`ansible/`](ansible/) | Golden AMI build |
| [`scripts/`](scripts/) | Results summary, boot-time experiment, cleanup |
| [`reports/drills/`](reports/drills/) | Every drill report, JSON and Markdown |
| [`docs/`](docs/) | [Plan](docs/PLAN.md), [ADRs](docs/adr/), [milestones](docs/milestones/README.md), [runbooks](docs/runbooks/), [results](docs/results/README.md), [write-up](docs/writeup.md) |

## License

[MIT](LICENSE)
