# Milestone 5: experiments and write-up

Goal: run the experiments in `docs/PLAN.md`, publish the medians with charts
in the README, and write up what was learned, including the limits of the
method.

## Drill matrix

A full drill takes about 75 minutes of wall-clock time (about 30 to build,
20 to run, 15 to destroy, plus margin) and costs about USD 0.40.

| Set | Standby | Health check interval | Failure threshold | Drills |
|---|---|---|---|---|
| A (baseline) | Warm (1 server) | 30 s | 3 | 3 |
| B | Pilot light (0 servers) | 30 s | 3 | 3 |
| C | Warm | 10 s | 3 | 2 |
| D | Warm | 10 s | 1 | 2 |

- Experiment 1 (warm vs pilot light) compares A with B.
- Experiment 2 (health check tuning) compares A, C and D. The standby probe
  uses the same interval and threshold as the Route 53 health check, so both
  detection paths change together.
- 10 drills in total. Three or fewer drills per set is a small sample, so
  results are reported as medians with minimum and maximum, and the sample
  size is stated next to every number.

## Experiment 3: baked AMI vs configuring at boot

This does not need a full drill. In one session, the standby Auto Scaling
group is scaled from 0 to 1 five times with the golden AMI, and five times
with a plain Amazon Linux 2023 AMI whose user data runs the same Ansible
roles. The measurement is the time from the scale-up call until the ALB
reports the target healthy. About USD 0.50.

`scripts/boot_time.py` runs the rounds and writes the reports. The
`standby_boot_mode` variable switches the standby between the two images.
The session's commands are in the
[drill environment README](../../infra/terraform/envs/drill/README.md#experiment-3-boot-time),
and the method is in [ADR 0019](../adr/0019-boot-time-experiment.md).

## Standby cost

The drill workflow runs Infracost on the Terraform plan of the standby
region and stores the monthly figure in the drill report, so the cost of warm
standby and pilot light comes from committed reports like every other number.
Infracost needs a free API key, stored as the `INFRACOST_API_KEY` GitHub
secret. Without it, drills still run and their reports have no cost. Which
resources count as standby is in
[ADR 0018](../adr/0018-standby-cost-from-infracost.md).

## Build order

| Step | Work | Done when |
|---|---|---|
| 1 | Infracost step in `game-day.yml` | Cost appears in a report |
| 2 | Run sets A to D and merge each report PR | 10 reports in `reports/drills/` |
| 3 | Experiment 3 script and session | Report in `reports/drills/` |
| 4 | `scripts/summarize.py`: reads every report and writes the results table and SVG charts | Running it twice gives the same output |
| 5 | README results section with the charts; `docs/writeup.md` with method, results and limitations | Reviewed by you |

## Limitations the write-up must cover

- A network ACL cut is not a real region failure. AWS control planes and
  CloudWatch in `us-east-1` keep working during the drill.
- Split brain is possible in a real partial outage and is not handled.
- Small sample sizes.
- The cut does not stop replication, so the RPO comes from the replica's
  position at the cut (ADR 0024), with its margin.
- Sets A and C and the first set B drills used the replay-time check
  (ADR 0022). The first set B drills had only the audit, so set B is rerun
  with the WAL check (ADR 0024). The first runs still count for RTO and
  cost.

## Cost

10 drills at about USD 0.40, experiment 3 at about USD 0.50, and a margin for
reruns: **about USD 6.**
