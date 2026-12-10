# 0025. A queue workflow for back-to-back game days

- **Status:** accepted
- **Date:** 2026-12-10

## Context

`game-day.yml` and `nightly-cleanup.yml` share the `drill-environment`
concurrency group, so only one of them uses the drill environment at a time
(ADR 0004, ADR 0017). GitHub keeps only one pending run per concurrency
group. Dispatching another run while one runs and one waits cancels the
waiting one. So at most two game days can be lined up, and every further
drill needs someone to dispatch it after the previous one starts. Each game
day takes about 45 minutes, and the milestone 5 matrix still had several to
run.

## Decision

Add `game-day-queue.yml`, a workflow that takes an ordered list of drills
(`mode:interval:threshold`, at most 6) and runs them one after another:

- Before each drill, it waits until no run of `game-day.yml` or
  `nightly-cleanup.yml` is queued or running, so it never cancels a waiting
  run.
- It dispatches `game-day.yml` with `GITHUB_TOKEN`, finds the new run, and
  waits for it to finish. Each game day still builds, drills, opens its
  report PR and destroys on its own, exactly as before.
- It stops at the first game day that does not succeed, unless told not
  to, so a broken setup does not spend money on the rest of the list.
- It is in its own concurrency group, `game-day-queue`, and needs only
  `actions: write`. It has no AWS access.

## Alternatives considered

- **Dispatch by hand after each start.** Works, but needs someone at the
  right moment, about every 45 minutes.
- **A matrix in `game-day.yml` with `max-parallel: 1`.** The drill, report
  and destroy jobs would have to become one job per matrix entry, and a
  failed destroy could block the next drill's apply. A larger change to
  the workflow that every result depends on.
- **Remove the concurrency group.** Two drills would share the Terraform
  state and the Route 53 names.

## Consequences

- A whole set of drills runs from one dispatch, unattended.
- The queue job waits while the drills run. It is limited to 6 hours, which
  is about 6 game days.
- If someone dispatches a game day by hand while the queue is between
  drills, the queue waits for it, then starts its next drill.
- Cancelling the queue does not cancel the game day it started. That game
  day finishes and destroys its environment as usual.
