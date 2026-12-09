# 0013. A delegated subdomain zone in the bootstrap stack

- **Status:** accepted
- **Date:** 2026-12-08

## Context

Route 53 failover routing and DNS-validated ACM certificates need a hosted
zone in this account. The account has none, and the Free plan cannot
register domains. The project owner has a domain at another DNS provider.

## Decision

- The bootstrap stack creates a public hosted zone for one subdomain of the
  existing domain, set with the `subdomain` variable:
  `bix.synapes-dev.online`. The domain is registered at Hostinger, which
  cannot hold NS records for a subdomain. So the parent domain's DNS is in
  Route 53 too: a second zone for `synapes-dev.online` (USD 0.50 per month)
  holds only the NS records that delegate `bix`, and the domain's
  nameservers at Hostinger point at it. The domain had no other records.
- The owner adds the zone's four name servers as NS records for that
  subdomain at the parent domain's DNS provider. Nothing else at the parent
  domain changes.
- Drill environments add their records to this zone: certificate
  validation, the regional names `primary` and `standby`, and the failover
  record `app`. They are destroyed with each drill; the zone stays.

## Alternatives considered

- **Hosted zone in the drill environment.** Each new zone gets new name
  servers, so the NS records at the parent would have to change before every
  drill, by hand.
- **Move the whole parent domain to Route 53.** Unnecessary, and it puts the
  owner's other DNS records at risk.
- **No domain; use the ALB DNS names.** Then there is no failover record, and
  no TLS certificate, so nothing would test DNS failover.

## Consequences

- USD 0.50 per month while the zone exists, prorated.
- Milestone 2 cannot finish until the subdomain is chosen and delegated.
  Until then, `subdomain` stays empty and the zone does not exist.
