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

# Hostinger, where the parent domain is registered, cannot hold NS records
# for a subdomain. So the parent domain's DNS is in Route 53 too, and this
# zone delegates the subdomain to the zone above. The parent domain's
# nameservers at Hostinger point at this zone (parent_name_servers).
resource "aws_route53_zone" "parent" {
  count   = var.parent_domain == "" ? 0 : 1
  name    = var.parent_domain
  comment = "Parent of the Bix subdomain. Only delegates the subdomain."
}

resource "aws_route53_record" "subdomain_delegation" {
  count   = var.parent_domain == "" || var.subdomain == "" ? 0 : 1
  zone_id = aws_route53_zone.parent[0].zone_id
  name    = var.subdomain
  type    = "NS"
  ttl     = 3600
  records = aws_route53_zone.project[0].name_servers
}
