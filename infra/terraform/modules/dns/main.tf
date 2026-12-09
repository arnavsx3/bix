# DNS and TLS for both regions (ADR 0015):
#
#   primary.<subdomain>  -> primary ALB   (health-checked by Route 53)
#   standby.<subdomain>  -> standby ALB
#   app.<subdomain>      -> failover: primary while healthy, else standby
#
# Each region's certificate covers its own name and app.<subdomain>. The
# validation records are shared between the two certificates where the names
# overlap, so they are created once.

terraform {
  required_version = ">= 1.11"

  required_providers {
    aws = {
      source                = "hashicorp/aws"
      version               = "~> 6.75"
      configuration_aliases = [aws.primary, aws.standby]
    }
  }
}

locals {
  app_name     = "app.${var.subdomain}"
  primary_name = "primary.${var.subdomain}"
  standby_name = "standby.${var.subdomain}"
}

data "aws_route53_zone" "this" {
  provider     = aws.primary
  zone_id      = var.zone_id
  private_zone = false
}

# ---------------------------------------------------------------- certificates

resource "aws_acm_certificate" "primary" {
  provider                  = aws.primary
  domain_name               = local.primary_name
  subject_alternative_names = [local.app_name]
  validation_method         = "DNS"

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_acm_certificate" "standby" {
  provider                  = aws.standby
  domain_name               = local.standby_name
  subject_alternative_names = [local.app_name]
  validation_method         = "DNS"

  lifecycle {
    create_before_destroy = true
  }
}

locals {
  # for_each keys must be known at plan time, and the validation options of
  # a new certificate are not, so the records are keyed by the names in the
  # configuration. ACM gives the same validation record for the same name in
  # the same account, so the shared app.<subdomain> entry is kept once.
  validation_names = toset([local.primary_name, local.standby_name, local.app_name])
  validation_options = {
    for o in concat(
      tolist(aws_acm_certificate.primary.domain_validation_options),
      tolist(aws_acm_certificate.standby.domain_validation_options),
    ) : o.domain_name => o...
  }
}

resource "aws_route53_record" "validation" {
  provider = aws.primary
  for_each = local.validation_names

  zone_id         = var.zone_id
  name            = local.validation_options[each.key][0].resource_record_name
  type            = local.validation_options[each.key][0].resource_record_type
  records         = [local.validation_options[each.key][0].resource_record_value]
  ttl             = 60
  allow_overwrite = true
}

resource "aws_acm_certificate_validation" "primary" {
  provider                = aws.primary
  certificate_arn         = aws_acm_certificate.primary.arn
  validation_record_fqdns = [for r in aws_route53_record.validation : r.fqdn]
}

resource "aws_acm_certificate_validation" "standby" {
  provider                = aws.standby
  certificate_arn         = aws_acm_certificate.standby.arn
  validation_record_fqdns = [for r in aws_route53_record.validation : r.fqdn]
}

# ---------------------------------------------------------------- regional names

resource "aws_route53_record" "primary" {
  provider = aws.primary
  zone_id  = var.zone_id
  name     = local.primary_name
  type     = "A"

  alias {
    name                   = var.primary_alb_dns_name
    zone_id                = var.primary_alb_zone_id
    evaluate_target_health = false
  }
}

resource "aws_route53_record" "standby" {
  provider = aws.primary
  zone_id  = var.zone_id
  name     = local.standby_name
  type     = "A"

  alias {
    name                   = var.standby_alb_dns_name
    zone_id                = var.standby_alb_zone_id
    evaluate_target_health = false
  }
}

# ---------------------------------------------------------------- failover

# Checks the primary through its own name, so it keeps checking the primary
# after app.<subdomain> has moved. Route 53 does not validate the
# certificate on HTTPS health checks.
resource "aws_route53_health_check" "primary" {
  provider          = aws.primary
  type              = "HTTPS"
  fqdn              = local.primary_name
  port              = 443
  resource_path     = "/readyz"
  enable_sni        = true
  request_interval  = var.health_check_interval
  failure_threshold = var.health_check_failure_threshold

  tags = { Name = "bix-primary-readyz" }

  depends_on = [aws_route53_record.primary]
}

resource "aws_route53_record" "app_primary" {
  provider        = aws.primary
  zone_id         = var.zone_id
  name            = local.app_name
  type            = "A"
  set_identifier  = "primary"
  health_check_id = aws_route53_health_check.primary.id

  failover_routing_policy {
    type = "PRIMARY"
  }

  alias {
    name                   = var.primary_alb_dns_name
    zone_id                = var.primary_alb_zone_id
    evaluate_target_health = false
  }
}

# No health check: Route 53 then always treats the secondary as healthy, so
# it is always the fallback (ADR 0015).
resource "aws_route53_record" "app_standby" {
  provider       = aws.primary
  zone_id        = var.zone_id
  name           = local.app_name
  type           = "A"
  set_identifier = "standby"

  failover_routing_policy {
    type = "SECONDARY"
  }

  alias {
    name                   = var.standby_alb_dns_name
    zone_id                = var.standby_alb_zone_id
    evaluate_target_health = false
  }
}
