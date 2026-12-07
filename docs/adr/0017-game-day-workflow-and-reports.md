# 0017. Game-day workflow, report PRs and nightly cleanup

- **Status:** accepted
- **Date:** 2026-12-08

## Context

The plan asks for a one-click game day that always destroys what it built,
a rule that no number is published without a committed drill report, and a
nightly job that catches anything left running.

## Decision

- **`game-day.yml`**, started by hand, with the experiment settings as
  inputs. Three jobs:
  - `drill`: `terraform apply`, wait until the standby probe reports the
    primary healthy, then `bix-loadgen drill`, which aborts before the cut if
    bookings are not succeeding. The events file and the report are uploaded
    as an artifact whatever happens.
  - `destroy`: needs `drill` with `if: always()`, so it runs after a failure,
    a timeout or a cancellation. It retries `terraform destroy` three times.
  - `report`: only after a successful drill. It commits the report to a new
    branch and opens a pull request. **A report counts as committed once the
    PR is merged.**
- **`nightly-cleanup.yml`** at 03:00 India time. It destroys the drill state
  if it is not empty, unless the state changed in the last 3 hours, which
  means someone may be using it. Then it keeps the 2 newest golden AMIs,
  deletes the rest with their snapshots, and fails if anything tagged
  `project=bix` is left outside the `bootstrap` and `images` stacks.
- Both workflows share one concurrency group, so the cleanup never destroys
  a drill in progress and two drills never overlap.
- Both run in the GitHub environment `drill`, the only identity the deploy
  role trusts (ADR 0008), limited to the `main` branch.

## Alternatives considered

- **Committing reports straight to `main` from the workflow.** Simpler, but
  then a broken drill could publish a number nobody looked at. The PR is the
  review step.
- **Destroy as the last step of the drill job.** A crashed or cancelled job
  would skip it. A separate job with `if: always()` still runs.
- **Nightly cleanup that always destroys.** It could destroy a session in
  progress from a laptop, which does not share the concurrency group.

## Consequences

- Repository settings must allow GitHub Actions to create pull requests.
- A drill that fails after the cut produces no report PR, but its events and
  any partial report stay in the artifact for 30 days for debugging.
- If GitHub Actions is down when a drill fails, nothing destroys the
  environment until the next nightly run. The budget alerts are the backstop.
