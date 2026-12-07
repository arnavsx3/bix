# Automated failover in the standby region (ADRs 0011 and 0012):
#
#   EventBridge Scheduler (every minute)
#     -> probe Lambda (checks the primary every check_interval seconds)
#     -> metric bix/failover PrimaryHealthy
#     -> alarm "primary down" (failure_threshold failed checks in a row)
#     -> EventBridge rule on the alarm entering ALARM
#     -> Step Functions failover workflow (promote replica, scale up servers)
#
# Every resource here is in the standby region, and every role carries the
# workload permissions boundary (ADR 0008).

terraform {
  required_version = ">= 1.11"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.75"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.8"
    }
  }
}

data "aws_region" "current" {}

locals {
  region         = data.aws_region.current.region
  namespace      = "bix/failover"
  metric         = "PrimaryHealthy"
  probe_name     = "bix-probe"
  workflow_name  = "bix-failover"
  role_suffix    = local.region
  repo_failover  = "${path.module}/../../../../failover"
  probe_log_name = "/aws/lambda/${local.probe_name}"
}

# ---------------------------------------------------------------- probe

data "archive_file" "probe" {
  type        = "zip"
  source_file = "${local.repo_failover}/probe/probe.py"
  output_path = "${path.root}/.build/probe.zip"
}

resource "aws_cloudwatch_log_group" "probe" {
  name              = local.probe_log_name
  retention_in_days = 3
}

data "aws_iam_policy_document" "assume_lambda" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "probe" {
  name                 = "bix-probe-${local.role_suffix}"
  assume_role_policy   = data.aws_iam_policy_document.assume_lambda.json
  permissions_boundary = var.permissions_boundary_arn
}

data "aws_iam_policy_document" "probe" {
  statement {
    sid       = "Logs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.probe.arn}:*"]
  }

  statement {
    sid       = "Metric"
    actions   = ["cloudwatch:PutMetricData"]
    resources = ["*"]
    condition {
      test     = "StringEquals"
      variable = "cloudwatch:namespace"
      values   = [local.namespace]
    }
  }
}

resource "aws_iam_role_policy" "probe" {
  name   = "probe"
  role   = aws_iam_role.probe.id
  policy = data.aws_iam_policy_document.probe.json
}

resource "aws_lambda_function" "probe" {
  function_name    = local.probe_name
  description      = "Checks the primary region's /readyz from the standby region"
  role             = aws_iam_role.probe.arn
  runtime          = "python3.13"
  architectures    = ["arm64"]
  handler          = "probe.handler"
  filename         = data.archive_file.probe.output_path
  source_code_hash = data.archive_file.probe.output_base64sha256
  memory_size      = 128
  # Six checks at 10-second intervals fit; see failover/probe/probe.py.
  timeout = 62

  environment {
    variables = {
      PROBE_URL        = var.probe_url
      CHECK_INTERVAL   = tostring(var.check_interval)
      CHECK_TIMEOUT    = "3"
      METRIC_NAMESPACE = local.namespace
    }
  }

  depends_on = [aws_cloudwatch_log_group.probe, aws_iam_role_policy.probe]
}

data "aws_iam_policy_document" "assume_scheduler" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["scheduler.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "scheduler" {
  name                 = "bix-probe-scheduler-${local.role_suffix}"
  assume_role_policy   = data.aws_iam_policy_document.assume_scheduler.json
  permissions_boundary = var.permissions_boundary_arn
}

resource "aws_iam_role_policy" "scheduler" {
  name = "invoke-probe"
  role = aws_iam_role.scheduler.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = "lambda:InvokeFunction"
      Resource = aws_lambda_function.probe.arn
    }]
  })
}

resource "aws_scheduler_schedule" "probe" {
  name                = local.probe_name
  description         = "Runs the primary probe every minute"
  schedule_expression = "rate(1 minute)"
  state               = var.probe_enabled ? "ENABLED" : "DISABLED"

  flexible_time_window {
    mode = "OFF"
  }

  target {
    arn      = aws_lambda_function.probe.arn
    role_arn = aws_iam_role.scheduler.arn

    # A missed run is better than a late one; the next starts in a minute.
    retry_policy {
      maximum_retry_attempts = 0
    }
  }

  depends_on = [aws_iam_role_policy.scheduler]
}

# ---------------------------------------------------------------- alarms

# Breaching when a check reports 0. Missing data is not breaching, so a
# broken probe cannot start a failover; probe_missing reports that instead.
resource "aws_cloudwatch_metric_alarm" "primary_down" {
  alarm_name          = "bix-primary-down"
  alarm_description   = "The standby probe saw ${var.failure_threshold} failed checks of ${var.probe_url} in a row. Starts the failover workflow."
  namespace           = local.namespace
  metric_name         = local.metric
  statistic           = "Minimum"
  period              = var.check_interval
  evaluation_periods  = var.failure_threshold
  datapoints_to_alarm = var.failure_threshold
  threshold           = 1
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = var.alarm_actions
  ok_actions          = var.alarm_actions
}

resource "aws_cloudwatch_metric_alarm" "probe_missing" {
  alarm_name          = "bix-probe-missing"
  alarm_description   = "The standby probe has published nothing for 3 minutes, so automated failover is not watching."
  namespace           = local.namespace
  metric_name         = local.metric
  statistic           = "SampleCount"
  period              = 60
  evaluation_periods  = 3
  threshold           = 1
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "breaching"
  alarm_actions       = var.alarm_actions
}

# ---------------------------------------------------------------- workflow

data "aws_iam_policy_document" "assume_states" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["states.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "workflow" {
  name                 = "bix-failover-${local.role_suffix}"
  assume_role_policy   = data.aws_iam_policy_document.assume_states.json
  permissions_boundary = var.permissions_boundary_arn
}

data "aws_iam_policy_document" "workflow" {
  statement {
    sid       = "Replica"
    actions   = ["rds:DescribeDBInstances", "rds:PromoteReadReplica"]
    resources = [var.replica_arn]
  }

  statement {
    sid       = "ScaleUp"
    actions   = ["autoscaling:UpdateAutoScalingGroup"]
    resources = [var.asg_arn]
  }
}

resource "aws_iam_role_policy" "workflow" {
  name   = "failover"
  role   = aws_iam_role.workflow.id
  policy = data.aws_iam_policy_document.workflow.json
}

resource "aws_sfn_state_machine" "failover" {
  name     = local.workflow_name
  type     = "STANDARD"
  role_arn = aws_iam_role.workflow.arn
  definition = templatefile("${local.repo_failover}/workflow/failover.asl.json", {
    replica_identifier = var.replica_identifier
    asg_name           = var.asg_name
    app_count          = var.failover_app_count
    app_max            = var.failover_app_count + 1
    poll_seconds       = 15
  })

  depends_on = [aws_iam_role_policy.workflow]
}

# ---------------------------------------------------------------- trigger

resource "aws_cloudwatch_event_rule" "primary_down" {
  name        = "bix-start-failover"
  description = "Starts the failover workflow when the primary-down alarm fires"
  state       = var.auto_failover ? "ENABLED" : "DISABLED"

  event_pattern = jsonencode({
    source        = ["aws.cloudwatch"]
    "detail-type" = ["CloudWatch Alarm State Change"]
    resources     = [aws_cloudwatch_metric_alarm.primary_down.arn]
    detail = {
      state = { value = ["ALARM"] }
    }
  })
}

data "aws_iam_policy_document" "assume_events" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["events.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "trigger" {
  name                 = "bix-failover-trigger-${local.role_suffix}"
  assume_role_policy   = data.aws_iam_policy_document.assume_events.json
  permissions_boundary = var.permissions_boundary_arn
}

resource "aws_iam_role_policy" "trigger" {
  name = "start-failover"
  role = aws_iam_role.trigger.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = "states:StartExecution"
      Resource = aws_sfn_state_machine.failover.arn
    }]
  })
}

resource "aws_cloudwatch_event_target" "start_failover" {
  rule     = aws_cloudwatch_event_rule.primary_down.name
  arn      = aws_sfn_state_machine.failover.arn
  role_arn = aws_iam_role.trigger.arn
}

resource "aws_cloudwatch_metric_alarm" "workflow_failed" {
  alarm_name          = "bix-failover-workflow-failed"
  alarm_description   = "A failover workflow execution failed or timed out. Follow docs/runbooks/failover.md to fail over by hand."
  namespace           = "AWS/States"
  metric_name         = "ExecutionsFailed"
  dimensions          = { StateMachineArn = aws_sfn_state_machine.failover.arn }
  statistic           = "Sum"
  period              = 60
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = var.alarm_actions
}
