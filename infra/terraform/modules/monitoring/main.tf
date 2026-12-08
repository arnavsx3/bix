# Alarm notifications, ALB error alarms and one dashboard for both regions
# (ADR 0016). Notifications and the dashboard live in the standby region, so
# they keep working while the primary is down.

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

data "aws_region" "primary" {
  provider = aws.primary
}

data "aws_region" "standby" {
  provider = aws.standby
}

locals {
  primary = data.aws_region.primary.region
  standby = data.aws_region.standby.region
}

# ---------------------------------------------------------------- notifications

resource "aws_sns_topic" "alarms" {
  provider = aws.standby
  name     = "bix-alarms"
}

# AWS emails a confirmation link; nothing is delivered until it is clicked.
resource "aws_sns_topic_subscription" "email" {
  provider  = aws.standby
  count     = var.alarm_email == "" ? 0 : 1
  topic_arn = aws_sns_topic.alarms.arn
  protocol  = "email"
  endpoint  = var.alarm_email
}

# ---------------------------------------------------------------- ALB 5xx

# Errors from the app itself (target 5xx), not from the load balancer.
resource "aws_cloudwatch_metric_alarm" "standby_5xx" {
  provider            = aws.standby
  alarm_name          = "bix-standby-5xx"
  alarm_description   = "The standby app servers are returning 5xx responses."
  namespace           = "AWS/ApplicationELB"
  metric_name         = "HTTPCode_Target_5XX_Count"
  dimensions          = { LoadBalancer = var.standby_alb_arn_suffix }
  statistic           = "Sum"
  period              = 60
  evaluation_periods  = 3
  datapoints_to_alarm = 2
  threshold           = 10
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alarms.arn]
}

# Lives in the primary region, because alarms watch metrics in their own
# region. It has no notification action: the topic is in the standby, and
# during a primary outage this alarm cannot be relied on anyway. The
# dashboard shows its state.
resource "aws_cloudwatch_metric_alarm" "primary_5xx" {
  provider            = aws.primary
  alarm_name          = "bix-primary-5xx"
  alarm_description   = "The primary app servers are returning 5xx responses."
  namespace           = "AWS/ApplicationELB"
  metric_name         = "HTTPCode_Target_5XX_Count"
  dimensions          = { LoadBalancer = var.primary_alb_arn_suffix }
  statistic           = "Sum"
  period              = 60
  evaluation_periods  = 3
  datapoints_to_alarm = 2
  threshold           = 10
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
}

# ---------------------------------------------------------------- dashboard

locals {
  # One row per metric. concat(...) removes only the outer list; flatten()
  # would also flatten each row into loose strings, which PutDashboard
  # rejects.
  alb_metrics = concat([
    for r in [
      { region = local.primary, lb = var.primary_alb_arn_suffix, label = "primary" },
      { region = local.standby, lb = var.standby_alb_arn_suffix, label = "standby" },
      ] : [
      ["AWS/ApplicationELB", "RequestCount", "LoadBalancer", r.lb, { region = r.region, label = "${r.label} requests", stat = "Sum" }],
      ["AWS/ApplicationELB", "HTTPCode_Target_5XX_Count", "LoadBalancer", r.lb, { region = r.region, label = "${r.label} 5xx", stat = "Sum" }],
    ]
  ]...)

  widgets = concat(
    [
      {
        type   = "metric"
        width  = 12
        height = 6
        properties = {
          title  = "Standby probe: primary healthy (1) or not (0)"
          region = local.standby
          stat   = "Minimum"
          period = 10
          view   = "timeSeries"
          yAxis  = { left = { min = 0, max = 1 } }
          metrics = [
            [var.probe_namespace, var.probe_metric, { region = local.standby, label = "probe" }],
          ]
        }
      },
      {
        type   = "metric"
        width  = 12
        height = 6
        properties = {
          title   = "Requests and app 5xx per region"
          region  = local.standby
          period  = 60
          view    = "timeSeries"
          metrics = local.alb_metrics
        }
      },
      {
        type   = "metric"
        width  = 12
        height = 6
        properties = {
          title  = "Replica lag (seconds)"
          region = local.standby
          stat   = "Maximum"
          period = 60
          view   = "timeSeries"
          metrics = [
            ["AWS/RDS", "ReplicaLag", "DBInstanceIdentifier", var.replica_identifier, { region = local.standby }],
          ]
        }
      },
      {
        type   = "metric"
        width  = 12
        height = 6
        properties = {
          title  = "Failover workflow executions"
          region = local.standby
          stat   = "Sum"
          period = 60
          view   = "timeSeries"
          metrics = [
            ["AWS/States", "ExecutionsStarted", "StateMachineArn", var.state_machine_arn, { region = local.standby }],
            ["AWS/States", "ExecutionsSucceeded", "StateMachineArn", var.state_machine_arn, { region = local.standby }],
            ["AWS/States", "ExecutionsFailed", "StateMachineArn", var.state_machine_arn, { region = local.standby }],
          ]
        }
      },
      {
        type   = "alarm"
        width  = 24
        height = 4
        properties = {
          title  = "Alarms"
          alarms = var.alarm_arns
        }
      },
    ],
    var.health_check_id == null ? [] : [
      {
        type   = "metric"
        width  = 12
        height = 6
        properties = {
          title  = "Route 53 health check on the primary (published in us-east-1 only)"
          region = "us-east-1"
          stat   = "Minimum"
          period = 60
          view   = "timeSeries"
          yAxis  = { left = { min = 0, max = 1 } }
          metrics = [
            ["AWS/Route53", "HealthCheckStatus", "HealthCheckId", var.health_check_id, { region = "us-east-1" }],
          ]
        }
      },
    ],
  )
}

resource "aws_cloudwatch_dashboard" "bix" {
  provider       = aws.standby
  dashboard_name = "bix"
  dashboard_body = jsonencode({ widgets = local.widgets })
}
