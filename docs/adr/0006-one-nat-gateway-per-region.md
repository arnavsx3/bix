# 0006. One NAT gateway per region

- **Status:** accepted
- **Date:** 2026-12-07

## Context

App servers in private subnets need outbound HTTPS to reach SSM, CloudWatch
and other AWS APIs. A NAT gateway costs about USD 0.045 per hour plus a
public IPv4 address. The usual high-availability layout puts one in each AZ.

## Decision

One NAT gateway per region, in the first public subnet. Both app subnets
route through it. Database subnets have no route out of the VPC at all.

## Alternatives considered

- **One NAT gateway per AZ.** Survives an AZ failure. Doubles the NAT cost in
  each region, and the drill cuts both AZs at once anyway.
- **VPC interface endpoints for SSM, CloudWatch Logs and others.** No NAT
  needed, but each endpoint costs about USD 0.01 per hour per AZ, and five or
  more of them in two AZs cost more than one NAT gateway.
- **Public subnets for the app servers.** No NAT cost, but it puts the
  servers on the internet, which goes against the plan's security rules.

## Consequences

- If the NAT gateway's AZ fails, app servers in the other AZ lose access to
  AWS APIs. Already-running servers keep serving traffic, but new servers
  cannot read their settings at boot.
- Saves about USD 0.10 per hour across both regions while the environment
  runs.
