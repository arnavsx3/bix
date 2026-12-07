output "state_bucket" {
  description = "Terraform state bucket, in us-west-1."
  value       = aws_s3_bucket.state.bucket
}

output "plan_role_arn" {
  description = "Set as the GitHub repository variable AWS_PLAN_ROLE_ARN."
  value       = aws_iam_role.plan.arn
}

output "deploy_role_arn" {
  description = "Set as the GitHub repository variable AWS_DEPLOY_ROLE_ARN."
  value       = aws_iam_role.deploy.arn
}

output "permissions_boundary_arn" {
  description = "Boundary that every workload role must carry."
  value       = aws_iam_policy.boundary.arn
}

output "hosted_zone_id" {
  description = "Route 53 zone for the subdomain, or null before one is chosen."
  value       = one(aws_route53_zone.project[*].zone_id)
}

output "name_servers" {
  description = "Add these as NS records for the subdomain at the parent domain's DNS provider."
  value       = one(aws_route53_zone.project[*].name_servers)
}
