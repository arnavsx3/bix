# 0009. Golden AMI on arm64 Amazon Linux 2023

- **Status:** accepted
- **Date:** 2026-12-07

## Context

App servers must boot and serve quickly, because in pilot-light mode the
standby has no servers until failover starts. Every server should run
exactly the same software in both regions. The budget favours the cheapest
instances that can run the app.

## Decision

- **Packer bakes one AMI** with the Ansible roles (hardening, app, CloudWatch
  agent), in `us-east-1`, and copies it to `us-west-1`. The AMI holds no
  settings or secrets; servers read those at boot (ADR 0007).
- **Amazon Linux 2023 on arm64.** It ships the SSM agent, Python 3.13 and the
  CloudWatch agent as packages, and has security updates until 2029.
- **Graviton instances:** `t4g.micro` for app servers, `t4g.small` for the
  Packer build so `dnf` runs faster.
- **The app is installed with uv from `uv.lock`**, so the servers run the same
  dependency versions as CI and local tests.
- Drill environments use the newest AMI named `bix-app-*` unless an AMI ID
  is passed.
- The root volume is encrypted with the AWS managed EBS key in each region.

## Alternatives considered

- **Configure at boot** with user data running Ansible. No AMI to manage, but
  every new server spends minutes installing packages, which adds directly
  to the pilot-light RTO. Experiment 3 measures exactly this difference.
- **Containers on ECS.** Avoids AMIs, but adds a container registry that has
  to be replicated to the standby, and a second compute platform to learn
  and debug within the time budget.
- **x86 `t3.micro`.** About 20% more expensive than `t4g.micro` for the same
  size, with no benefit for this app.

## Consequences

- A code change reaches the servers only through a new bake and an instance
  refresh, about 10 minutes.
- Each AMI keeps an EBS snapshot in each region. Old AMIs must be
  deregistered, which the nightly cleanup does in milestone 4.
- The build needs SSH from the build machine to a temporary instance with a
  public IP, in the default VPC. Production servers never allow SSH.
