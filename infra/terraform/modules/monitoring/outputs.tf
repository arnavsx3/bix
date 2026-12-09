output "standby_5xx_alarm_arn" {
  value = aws_cloudwatch_metric_alarm.standby_5xx.arn
}

output "dashboard_name" {
  value = aws_cloudwatch_dashboard.bix.dashboard_name
}
