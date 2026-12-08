# One region's PostgreSQL database, single-AZ (ADR 0005), and the SSM
# parameters the app servers read at boot (ADR 0007).
#
# With replicate_source_db set, the database is an encrypted cross-region
# read replica of that source instead (ADR 0014).

terraform {
  required_version = ">= 1.11"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.75"
    }
  }
}

data "aws_region" "current" {}

data "aws_partition" "current" {}

data "aws_caller_identity" "current" {}

locals {
  # A plain flag, not replicate_source_db != null: on a fresh build the
  # source ARN is unknown at plan time, and count cannot depend on it.
  is_replica = var.replica
}

# A cross-region replica of an encrypted database must name a KMS key in its
# own region. The AWS managed RDS key needs no key policy of our own.
data "aws_kms_alias" "rds" {
  count = local.is_replica ? 1 : 0
  name  = "alias/aws/rds"
}

resource "aws_db_subnet_group" "this" {
  name       = var.name
  subnet_ids = var.subnet_ids
}

resource "aws_security_group" "db" {
  name        = "${var.name}-db"
  description = "PostgreSQL from the app servers only"
  vpc_id      = var.vpc_id
  tags        = { Name = "${var.name}-db" }
}

resource "aws_vpc_security_group_ingress_rule" "from_app" {
  security_group_id            = aws_security_group.db.id
  description                  = "PostgreSQL from app servers"
  referenced_security_group_id = var.app_security_group_id
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
}

# No parameters are set. rds.force_ssl is already 1 by default on PostgreSQL
# 15 and later, and RDS reports a value equal to the default as a system
# value, so setting it here showed up as drift on every plan.
resource "aws_db_parameter_group" "this" {
  name   = var.name
  family = "postgres${split(".", var.engine_version)[0]}"
}

resource "aws_db_instance" "this" {
  identifier          = var.name
  replicate_source_db = var.replicate_source_db

  lifecycle {
    precondition {
      condition     = var.replica == (var.replicate_source_db != null)
      error_message = "Set replicate_source_db exactly when replica is true."
    }
  }
  instance_class = var.instance_class

  # A replica inherits the engine, storage, database name and credentials
  # from its source, so these are set only on a primary.
  engine            = local.is_replica ? null : "postgres"
  engine_version    = local.is_replica ? null : var.engine_version
  allocated_storage = local.is_replica ? null : 20
  db_name           = local.is_replica ? null : var.db_name
  username          = local.is_replica ? null : var.username
  password          = local.is_replica ? null : var.password

  storage_type      = "gp3"
  storage_encrypted = true
  kms_key_id        = local.is_replica ? data.aws_kms_alias.rds[0].target_key_arn : null
  port              = 5432

  db_subnet_group_name   = aws_db_subnet_group.this.name
  vpc_security_group_ids = [aws_security_group.db.id]
  parameter_group_name   = aws_db_parameter_group.this.name
  publicly_accessible    = false
  multi_az               = false

  # Cross-region read replicas need automated backups on the source. The
  # replica gets backups when it is promoted (failover workflow).
  backup_retention_period  = local.is_replica ? 0 : 1
  delete_automated_backups = true
  skip_final_snapshot      = true
  deletion_protection      = false
  apply_immediately        = true

  auto_minor_version_upgrade = false
  copy_tags_to_snapshot      = true
}

locals {
  parameter_prefix = "${var.parameter_prefix}/db"
  parameters = {
    host = aws_db_instance.this.address
    port = tostring(aws_db_instance.this.port)
    name = var.db_name
    user = var.username
  }
}

resource "aws_ssm_parameter" "plain" {
  for_each = local.parameters
  name     = "${local.parameter_prefix}/${each.key}"
  type     = "String"
  value    = each.value
}

resource "aws_ssm_parameter" "password" {
  name  = "${local.parameter_prefix}/password"
  type  = "SecureString"
  value = var.password
}

# Replica lag in seconds, as RDS reports it. Only on a replica.
resource "aws_cloudwatch_metric_alarm" "replica_lag" {
  count               = local.is_replica ? 1 : 0
  alarm_name          = "${var.name}-replica-lag"
  alarm_description   = "Cross-region replica is more than ${var.replica_lag_alarm_s} seconds behind the primary."
  namespace           = "AWS/RDS"
  metric_name         = "ReplicaLag"
  dimensions          = { DBInstanceIdentifier = aws_db_instance.this.identifier }
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 5
  datapoints_to_alarm = 3
  threshold           = var.replica_lag_alarm_s
  comparison_operator = "GreaterThanThreshold"
  # After promotion the metric stops; that is not a problem.
  treat_missing_data = "notBreaching"
  alarm_actions      = var.alarm_actions
  ok_actions         = var.alarm_actions
}
