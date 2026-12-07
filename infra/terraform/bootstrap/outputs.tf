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
