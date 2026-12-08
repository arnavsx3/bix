# 0008. GitHub Actions roles and a permissions boundary

- **Status:** accepted
- **Date:** 2026-12-07

## Context

GitHub Actions must plan, build and destroy drill environments without
stored AWS keys. The deploy role has to create IAM roles for app servers and
the failover workflow, and a role that can create roles can normally grant
itself anything.

## Decision

- **OIDC.** Both roles trust the account's existing GitHub OIDC provider,
  with `aud = sts.amazonaws.com` and an exact `sub` match. The repository
  uses GitHub's immutable subjects, so `sub` starts with
  `repo:arnavsx3@199928164/bix@1486206414` (owner and repository IDs)
  instead of `repo:arnavsx3/bix`. A different repository created later
  under the same name cannot assume the roles.
- **`bix-github-plan`** is for pull requests and pushes to `main`. It has AWS
  `ReadOnlyAccess`, read access to the drill state, permission to write the
  state lock file, and `kms:Decrypt` through SSM only.
- **`bix-github-deploy`** is for jobs in the GitHub environment `drill` only.
  It can use the services the drill needs, only in `us-east-1` and
  `us-west-1`, plus Route 53. It can read and write only `drill/*` in the
  state bucket.
- **Permissions boundary.** The deploy role can create or change roles named
  `bix-*` only if they carry the `bix-workload-boundary` policy. The boundary
  allows only what app servers, the probe and the failover workflow need.
  It can pass roles only to EC2, Lambda, Step Functions, EventBridge and
  EventBridge Scheduler.
- **Guards.** Explicit denies stop the deploy role from changing the CI roles
  or the boundary, from launching EC2 instances other than `t4g.micro` and
  `t4g.small`, and from creating databases other than `db.t4g.micro`.

## Alternatives considered

- **`AdministratorAccess` on the deploy role.** Simplest, but any workflow
  change could do anything in the account.
- **A precise list of actions for the deploy role.** Least privilege in
  theory, but it would take dozens of rounds of trial and error to find every
  action Terraform calls, and each round costs a deploy. Service-level
  wildcards limited by region, plus the boundary and the denies, cover the
  real risks: escalating privileges and running up the bill.
- **Long-lived access keys as GitHub secrets.** Keys can leak and do not
  expire.

## Consequences

- A compromised workflow could still delete or create resources in the two
  regions within the allowed services and sizes, but it could not give
  itself more IAM permissions or touch the bootstrap stack.
- Every new workload role (milestone 3) must stay within the boundary. If it
  needs a new action, the boundary in the bootstrap stack changes first.
- Jobs that deploy must declare `environment: drill`, which also allows
  protection rules such as required reviewers.
