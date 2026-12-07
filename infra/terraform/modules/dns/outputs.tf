output "primary_certificate_arn" {
  description = "Validated certificate for the primary ALB."
  value       = aws_acm_certificate_validation.primary.certificate_arn
}

output "standby_certificate_arn" {
  description = "Validated certificate for the standby ALB."
  value       = aws_acm_certificate_validation.standby.certificate_arn
}

output "app_url" {
  value = "https://${local.app_name}"
}

output "primary_url" {
  value = "https://${local.primary_name}"
}

output "standby_url" {
  value = "https://${local.standby_name}"
}

output "health_check_id" {
  description = "Sampled by the load generator to measure detection time."
  value       = aws_route53_health_check.primary.id
}

output "zone_name" {
  value = data.aws_route53_zone.this.name
}
