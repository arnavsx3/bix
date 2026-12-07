# Milestone 2: standby region

Goal: both regions run at once. The standby database is a cross-region read
replica of the primary. Users reach the app at one HTTPS name, and Route 53
sends them to the standby region when the primary's health check fails.
Failover of the database is still manual in this milestone.

## Needs from you

- **The domain** (open decision 3). Tell me the domain and subdomain, for
  example `bix.example.com`. After the bootstrap stack creates the hosted
  zone, you add four NS records at the domain's DNS provider. Until that is
  done, no certificate can be issued and this milestone is blocked.

## Build order

| Step | Work | Done when |
|---|---|---|
| 1 | Hosted zone for the subdomain in the bootstrap stack; you add the NS delegation | `dig NS` on the subdomain returns the Route 53 name servers |
| 2 | Standby calls of the `network` and `compute` modules in `envs/drill` | `terraform plan` shows both regions |
| 3 | Cross-region read replica in the `database` module, encrypted with the `aws/rds` key in `us-west-1`; backups enabled on the primary, which replicas require | Replica reaches `available`; a booking written in the primary can be read through the standby ALB |
| 4 | ACM certificate per region, validated through DNS in the hosted zone; HTTPS listener on each ALB, HTTP redirects to HTTPS | Both regional names serve valid TLS |
| 5 | `dns` module: region names `primary.<subdomain>` and `standby.<subdomain>`, a Route 53 health check on `https://primary.<subdomain>/readyz`, and failover alias records for `app.<subdomain>` | `app.<subdomain>` resolves to the primary ALB |
| 6 | Replica lag alarm in `us-west-1` | Alarm exists and is `OK` with a healthy replica |
| 7 | Manual failover test: scale the primary app servers to 0, watch `app.<subdomain>` move to the standby, promote the replica by hand, make a booking | Booking succeeds in the standby region; steps written to `docs/runbooks/failover.md` |
| 8 | Destroy | No resources tagged `stack=drill` remain in either region |

## Design notes

- **Health check target.** The health check calls the primary through its
  own name, not through `app.<subdomain>`, so it keeps checking the primary
  after traffic has moved. Route 53 HTTPS health checks do not validate the
  certificate, but the certificate still covers the regional names so
  browsers and the load generator can use them.
- **No health check on the secondary record.** If both records were
  unhealthy, Route 53 would answer with the primary. Leaving the secondary
  without a health check means Route 53 always treats it as healthy, so it is
  always the fallback.
- **The standby app before promotion.** It serves reads from the replica, and
  bookings fail with `503 read_only`. The load generator uses this to tell
  "traffic has moved" apart from "writes work again".
- **DNS TTL.** Alias records to an ALB have a fixed 60-second TTL. This is
  part of the traffic-shift time and is reported as such, not hidden.
- **Standby size is a variable.** `standby_app_count` is 1 (warm standby) or
  0 (pilot light). Milestone 5 compares the two.
- Health checks and failover records are part of the drill environment and
  are destroyed with it. Only the hosted zone persists, because the NS
  delegation points at it.

## ADRs written in this milestone

Numbered in sequence when written.

- Delegated subdomain zone in the bootstrap stack.
- Failover routing: health check on the regional name, secondary without
  a health check.
- Encrypted cross-region replica with the AWS managed key.

## Cost

About 6 sessions at about USD 0.30 per hour. Each build waits 20 to 30
minutes for the replica. Hosted zone USD 0.50 per month. **About USD 7.**
