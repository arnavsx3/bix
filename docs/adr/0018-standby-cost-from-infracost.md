# 0018. Standby cost from Infracost on the drill's own plan

- **Status:** accepted
- **Date:** 2026-12-09

## Context

Experiment 1 compares warm standby with pilot light on recovery time and
monthly cost. The project rule is that no number is published unless a
committed drill report produced it, so the cost has to be in the report too.
Nothing runs for a month, so the cost can only be calculated, not measured.

## Decision

- The game day writes its Terraform plan to a file, prices that file with
  `infracost breakdown`, then applies the same file. The cost is therefore
  for exactly what the drill built.
- `bix-loadgen cost` sums the `monthlyCost` of every resource in the
  standby-only modules (`network_standby`, `compute_standby`,
  `database_standby`, `failover`) and adds it to the drill's meta as
  `standby_cost`. The report and `scripts/summarize.py` show it.
- The `dns` and `monitoring` modules span both regions and cost cents a
  month, so they are left out instead of being split.
- No usage file is passed, so usage-based charges (data transfer, Lambda
  requests, CloudWatch API calls) are left out. The report says so next to
  the number.
- The step runs only when the `INFRACOST_API_KEY` secret exists, and a
  pricing failure does not stop the drill. That drill's report has no cost.

## Alternatives considered

- **AWS Cost Explorer after the drill.** It reports what a 1-hour drill
  cost, not a month of standby, it lags by up to a day, and each API call
  costs USD 0.01.
- **The AWS Pricing Calculator by hand.** Not reproducible from the repo,
  and easy to get out of step with the Terraform code.
- **Infracost on the Terraform code instead of the plan.** It would have to
  re-evaluate the variables and counts, and could price something other
  than what was applied.

## Consequences

- The number is a list-price estimate, not a bill. Credits, the Free plan
  and usage are not in it.
- Warm standby and pilot light differ only in the Auto Scaling group's
  desired capacity, which Infracost prices, so the comparison holds.
- The drill job gains a separate `terraform plan` step and applies the saved
  plan. The plan file stays on the runner and is not uploaded.
- Infracost sends pricing queries (resource types, sizes and regions) to its
  pricing API, not the plan file.
