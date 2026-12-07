# Milestone plans

| Milestone | Plan | Estimated time | Estimated AWS cost |
|---|---|---|---|
| 1. One region | [01-one-region.md](01-one-region.md) | 2–3 days | USD 3 |
| 2. Standby region | [02-standby-region.md](02-standby-region.md) | 1–2 days | USD 7 |
| 3. Automated failover | [03-automated-failover.md](03-automated-failover.md) | 1–2 days | USD 5 |
| 4. Game day | [04-game-day.md](04-game-day.md) | 3–4 days | USD 8 |
| 5. Experiments and write-up | [05-experiments.md](05-experiments.md) | 2–3 days | USD 6 |
| Fixed costs | Hosted zone, health checks, AMI snapshots for about 2 months | | USD 3 |
| **Total** | | **about 2–3 weeks** | **about USD 32**, inside the USD 45 ceiling |

These are estimates from AWS list prices, not measurements.

## Deadline

The account's Free plan ends on **2027-01-27**, and the account closes then.
All drills must be finished and every environment destroyed before that
date, unless the account is upgraded to the Paid plan.

## Review points

You review at the end of each milestone, before the next one starts. Each
milestone plan lists what counts as done for every step.

## Things only you can do

| When | What |
|---|---|
| Milestone 1, step 5 | Nothing to do, but the budget alerts go to `arnavsx3@gmail.com` unless you name another address |
| Milestone 2, step 1 | Choose the domain and subdomain, then add the NS records at the domain's DNS provider |
| Milestone 3, step 4 | Confirm the SNS subscription email for alarms |
| Milestone 4, step 7 | Merge the report PRs the game day opens |
| Milestone 5, step 1 | Create a free Infracost API key and add it as a GitHub secret |
| Any time | Decide whether to upgrade to the Paid plan; that would allow AWS FIS (ADR 0002) |
