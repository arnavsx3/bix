output "alarm_topic_arn" {
  description = "SNS topic in the standby region for every alarm notification."
  value       = aws_sns_topic.alarms.arn
}

output "standby_5xx_alarm_arn" {
  value = aws_cloudwatch_metric_alarm.standby_5xx.arn
}

output "dashboard_name" {
  value = aws_cloudwatch_dashboard.bix.dashboard_name
}
