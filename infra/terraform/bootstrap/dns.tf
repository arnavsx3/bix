# Hosted zone for the project's subdomain (ADR 0013). It lives here, not in
# the drill environment, so the NS delegation at the parent domain's DNS
# provider keeps pointing at the same name servers across drills.
#
# Empty until the subdomain is chosen (open decision 3).

resource "aws_route53_zone" "project" {
  count   = var.subdomain == "" ? 0 : 1
  name    = var.subdomain
  comment = "Bix drills. Delegated from the parent domain with NS records."
}
