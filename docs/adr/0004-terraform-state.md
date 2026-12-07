# 0004. Terraform state in us-west-1 with S3 native locking

- **Status:** accepted
- **Date:** 2026-12-07

## Context

Every drill builds and destroys an environment with Terraform, from GitHub
Actions and from a laptop. The state needs a shared, durable home with
locking. During a drill the primary region, `us-east-1`, is cut off, and
the destroy step runs right after.

## Decision

- One S3 bucket, `bix-tfstate-<account-id>`, in **`us-west-1`**, created by
  the bootstrap stack. Versioned, encrypted with SSE-S3, public access
  blocked, TLS required. Old state versions expire after 30 days.
- **S3 native locking** (`use_lockfile = true`), with no DynamoDB table.
- Fixed keys: `bootstrap/terraform.tfstate` and `drill/terraform.tfstate`.
  Only one drill environment exists at a time.
- The bootstrap stack keeps its own state in the bucket it creates. The first
  apply uses local state, then migrates it (see the bootstrap README).
- The bucket name contains the account ID, so it is not committed. It is
  passed with `-backend-config` from a shell variable or a GitHub repository
  variable.

## Alternatives considered

- **Bucket in `us-east-1`.** The more common choice, but then tooling that
  needs state would depend on the region being cut.
- **DynamoDB locking.** Deprecated in favour of S3 native locking since
  Terraform 1.11, and one more resource to pay for and manage.
- **One state key per session.** Allows parallel environments, which the
  budget does not allow anyway, and makes nightly cleanup search for state.
- **HCP Terraform.** Free tier works, but it adds an account and moves runs
  out of GitHub Actions.

## Consequences

- Terraform works during a drill, whatever happens to `us-east-1`.
- Parallel drills are impossible by design. The game-day workflow also uses
  a concurrency group.
- The state holds the database password (ADR 0007), so reading the state is
  as sensitive as reading the password. Only the two CI roles and the
  account's administrator can read it.
