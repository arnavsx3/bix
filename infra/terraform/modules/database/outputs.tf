output "instance_arn" {
  description = "Source for cross-region read replicas (milestone 2)."
  value       = aws_db_instance.this.arn
}

output "identifier" {
  value = aws_db_instance.this.identifier
}

output "address" {
  value = aws_db_instance.this.address
}

output "parameter_arns" {
  description = "SSM parameters the app servers read. The compute module scopes its IAM policy to these."
  value       = concat([for p in aws_ssm_parameter.plain : p.arn], [aws_ssm_parameter.password.arn])
}

output "parameter_path_arn" {
  description = "ARN pattern for the parameter path, for ssm:GetParametersByPath."
  value       = "arn:${data.aws_partition.current.partition}:ssm:${data.aws_region.current.region}:${data.aws_caller_identity.current.account_id}:parameter${local.parameter_prefix}"
}

output "is_replica" {
  value = local.is_replica
}

output "replica_lag_alarm_arn" {
  value = one(aws_cloudwatch_metric_alarm.replica_lag[*].arn)
}
