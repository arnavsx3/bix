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
  description = "Name servers of the subdomain's zone. The parent zone delegates to them."
  value       = one(aws_route53_zone.project[*].name_servers)
}

output "parent_name_servers" {
  description = "Set these as the parent domain's nameservers at its registrar."
  value       = one(aws_route53_zone.parent[*].name_servers)
}

output "alarm_topic_arn" {
  description = "SNS topic in us-west-1 that the drill alarms notify. The drill environment finds it by name."
  value       = aws_sns_topic.alarms.arn
}
