output "state_machine_arn" {
  description = "The drill report reads this workflow's execution history."
  value       = aws_sfn_state_machine.failover.arn
}

output "primary_down_alarm_name" {
  value = aws_cloudwatch_metric_alarm.primary_down.alarm_name
}

output "probe_function_name" {
  value = aws_lambda_function.probe.function_name
}

output "metric_namespace" {
  value = local.namespace
}

output "metric_name" {
  value = local.metric
}

output "primary_down_alarm_arn" {
  value = aws_cloudwatch_metric_alarm.primary_down.arn
}

output "probe_missing_alarm_arn" {
  value = aws_cloudwatch_metric_alarm.probe_missing.arn
}

output "workflow_failed_alarm_arn" {
  value = aws_cloudwatch_metric_alarm.workflow_failed.arn
}
