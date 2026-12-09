# One region's app tier: an internet-facing ALB and an Auto Scaling group of
# app servers on the golden AMI, with a least-privilege instance role.
#
# With enable_tls, the ALB serves HTTPS with certificate_arn and redirects
# HTTP to it. Without it, the ALB serves plain HTTP (milestone 1, before the
# domain).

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

# Instances launched by an Auto Scaling group do not get the provider's
# default tags, so they are copied into the launch template.
data "aws_default_tags" "current" {}

locals {
  region    = data.aws_region.current.region
  tags      = data.aws_default_tags.current.tags
  tls       = var.enable_tls
  configure = var.boot_mode == "configure"
}

# ---------------------------------------------------------------- configure at boot

# Experiment 3 (ADR 0019): plain Amazon Linux 2023 plus the playbook at boot,
# instead of the golden AMI. uv's version and checksum come from the app
# role, so both boot modes install the same uv.
data "aws_ssm_parameter" "al2023" {
  count = local.configure ? 1 : 0
  name  = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-arm64"
}

locals {
  app_role_defaults = yamldecode(file("${path.module}/../../../../ansible/roles/app/defaults/main.yml"))
  image_id          = local.configure ? data.aws_ssm_parameter.al2023[0].insecure_value : var.ami_id
  user_data = local.configure ? base64encode(templatefile("${path.module}/configure-at-boot.sh.tftpl", {
    uv_version   = local.app_role_defaults.bix_uv_version
    uv_sha256    = local.app_role_defaults.bix_uv_sha256.aarch64
    ansible_core = ">=2.22,<2.23"
    repository   = var.configure_repository
    git_ref      = var.configure_git_ref
  })) : null
}

# ---------------------------------------------------------------- security groups

resource "aws_security_group" "alb" {
  name        = "${var.name}-alb"
  description = "HTTP from the internet to the load balancer"
  vpc_id      = var.vpc_id
  tags        = { Name = "${var.name}-alb" }
}

resource "aws_vpc_security_group_ingress_rule" "alb_http" {
  security_group_id = aws_security_group.alb.id
  description       = "HTTP from anywhere"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 80
  to_port           = 80
}

resource "aws_vpc_security_group_ingress_rule" "alb_https" {
  count             = local.tls ? 1 : 0
  security_group_id = aws_security_group.alb.id
  description       = "HTTPS from anywhere"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

resource "aws_vpc_security_group_egress_rule" "alb_to_app" {
  security_group_id            = aws_security_group.alb.id
  description                  = "To app servers"
  referenced_security_group_id = aws_security_group.app.id
  ip_protocol                  = "tcp"
  from_port                    = 8080
  to_port                      = 8080
}

resource "aws_security_group" "app" {
  name        = "${var.name}-app"
  description = "App servers"
  vpc_id      = var.vpc_id
  tags        = { Name = "${var.name}-app" }
}

resource "aws_vpc_security_group_ingress_rule" "app_from_alb" {
  security_group_id            = aws_security_group.app.id
  description                  = "From the load balancer"
  referenced_security_group_id = aws_security_group.alb.id
  ip_protocol                  = "tcp"
  from_port                    = 8080
  to_port                      = 8080
}

resource "aws_vpc_security_group_egress_rule" "app_https" {
  security_group_id = aws_security_group.app.id
  description       = "AWS APIs (SSM, CloudWatch) through the NAT gateway"
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

resource "aws_vpc_security_group_egress_rule" "app_db" {
  security_group_id = aws_security_group.app.id
  description       = "PostgreSQL inside the VPC"
  cidr_ipv4         = var.vpc_cidr
  ip_protocol       = "tcp"
  from_port         = 5432
  to_port           = 5432
}

# ---------------------------------------------------------------- load balancer

resource "aws_lb" "this" {
  name                       = var.name
  load_balancer_type         = "application"
  internal                   = false
  subnets                    = var.public_subnet_ids
  security_groups            = [aws_security_group.alb.id]
  drop_invalid_header_fields = true
  idle_timeout               = 30
}

resource "aws_lb_target_group" "app" {
  name                 = "${var.name}-app"
  port                 = 8080
  protocol             = "HTTP"
  vpc_id               = var.vpc_id
  target_type          = "instance"
  deregistration_delay = 10

  # /healthz checks only the process (ADR 0003), so a database outage does
  # not make the Auto Scaling group replace healthy servers.
  health_check {
    path                = "/healthz"
    interval            = 5
    timeout             = 2
    healthy_threshold   = 2
    unhealthy_threshold = 2
    matcher             = "200"
  }
}

resource "aws_lb_listener" "http" {
  load_balancer_arn = aws_lb.this.arn
  port              = 80
  protocol          = "HTTP"

  default_action {
    type             = local.tls ? "redirect" : "forward"
    target_group_arn = local.tls ? null : aws_lb_target_group.app.arn

    dynamic "redirect" {
      for_each = local.tls ? [1] : []
      content {
        port        = "443"
        protocol    = "HTTPS"
        status_code = "HTTP_301"
      }
    }
  }
}

resource "aws_lb_listener" "https" {
  count             = local.tls ? 1 : 0
  load_balancer_arn = aws_lb.this.arn
  port              = 443
  protocol          = "HTTPS"
  ssl_policy        = "ELBSecurityPolicy-TLS13-1-2-2021-06"
  certificate_arn   = var.certificate_arn

  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.app.arn
  }
}

# ---------------------------------------------------------------- logs

resource "aws_cloudwatch_log_group" "app" {
  # Must match the CloudWatch agent config baked into the AMI.
  name              = var.log_group_name
  retention_in_days = 3
}

# ---------------------------------------------------------------- instance role

data "aws_iam_policy_document" "assume_ec2" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "app" {
  name                 = "bix-app-${local.region}"
  assume_role_policy   = data.aws_iam_policy_document.assume_ec2.json
  permissions_boundary = var.permissions_boundary_arn
}

data "aws_iam_policy_document" "app" {
  # Session Manager. This is the part of AmazonSSMManagedInstanceCore that
  # the agent needs, without its read access to every SSM parameter.
  statement {
    sid = "SessionManager"
    actions = [
      "ssm:UpdateInstanceInformation",
      "ssm:ListInstanceAssociations",
      "ssm:ListAssociations",
      "ssm:DescribeAssociation",
      "ssm:GetDocument",
      "ssm:DescribeDocument",
      "ssmmessages:CreateControlChannel",
      "ssmmessages:CreateDataChannel",
      "ssmmessages:OpenControlChannel",
      "ssmmessages:OpenDataChannel",
      "ec2messages:AcknowledgeMessage",
      "ec2messages:DeleteMessage",
      "ec2messages:FailMessage",
      "ec2messages:GetEndpoint",
      "ec2messages:GetMessages",
      "ec2messages:SendReply",
    ]
    resources = ["*"]
  }

  statement {
    sid       = "AppSettings"
    actions   = ["ssm:GetParametersByPath", "ssm:GetParameters", "ssm:GetParameter"]
    resources = concat([var.parameter_path_arn], var.parameter_arns)
  }

  statement {
    sid       = "DecryptAppSettings"
    actions   = ["kms:Decrypt"]
    resources = ["*"]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["ssm.${local.region}.amazonaws.com"]
    }
  }

  statement {
    sid = "AppLogs"
    actions = [
      "logs:CreateLogStream",
      "logs:PutLogEvents",
      "logs:DescribeLogStreams",
    ]
    resources = ["${aws_cloudwatch_log_group.app.arn}:*"]
  }

  statement {
    sid       = "HostMetrics"
    actions   = ["cloudwatch:PutMetricData"]
    resources = ["*"]
    condition {
      test     = "StringEquals"
      variable = "cloudwatch:namespace"
      values   = ["bix/host"]
    }
  }

  # The CloudWatch agent looks up the instance's Auto Scaling group name.
  statement {
    sid       = "AgentLookups"
    actions   = ["ec2:DescribeTags", "ec2:DescribeInstances", "ec2:DescribeVolumes"]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "app" {
  name   = "app-server"
  role   = aws_iam_role.app.id
  policy = data.aws_iam_policy_document.app.json
}

resource "aws_iam_instance_profile" "app" {
  name = "bix-app-${local.region}"
  role = aws_iam_role.app.name
}

# ---------------------------------------------------------------- servers

resource "aws_launch_template" "app" {
  name_prefix = "${var.name}-app-"
  image_id    = local.image_id
  user_data   = local.user_data

  lifecycle {
    precondition {
      condition     = local.image_id != null
      error_message = "No golden AMI found in this region. Build one with Packer (images/) first."
    }
  }

  instance_type          = var.instance_type
  update_default_version = true
  vpc_security_group_ids = [aws_security_group.app.id]

  iam_instance_profile {
    arn = aws_iam_instance_profile.app.arn
  }

  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
    instance_metadata_tags      = "disabled"
  }

  monitoring {
    enabled = false
  }

  tag_specifications {
    resource_type = "instance"
    tags          = merge(local.tags, { Name = "${var.name}-app" })
  }

  tag_specifications {
    resource_type = "volume"
    tags          = merge(local.tags, { Name = "${var.name}-app" })
  }

  tag_specifications {
    resource_type = "network-interface"
    tags          = merge(local.tags, { Name = "${var.name}-app" })
  }
}

resource "aws_autoscaling_group" "app" {
  name                = "${var.name}-app"
  min_size            = var.min_size
  max_size            = var.max_size
  desired_capacity    = var.desired_capacity
  vpc_zone_identifier = var.app_subnet_ids
  target_group_arns   = [aws_lb_target_group.app.arn]
  health_check_type   = "ELB"
  # Configuring at boot takes minutes. A 90-second grace period would make
  # the group replace each server before it finished.
  health_check_grace_period = local.configure ? 900 : 90
  default_instance_warmup   = 30

  # terraform apply waits until this many servers pass the ALB health check.
  wait_for_elb_capacity     = var.desired_capacity
  wait_for_capacity_timeout = "10m"
  # A launch can fail when an AZ is out of t4g capacity, and the group
  # retries in the other AZ by itself. Without this, Terraform stops at the
  # first failed launch even though the group recovers.
  ignore_failed_scaling_activities = true

  launch_template {
    id      = aws_launch_template.app.id
    version = aws_launch_template.app.latest_version
  }

  instance_refresh {
    strategy = "Rolling"
    preferences {
      min_healthy_percentage = 50
    }
  }

  # The provider's default tags do not apply to Auto Scaling groups.
  dynamic "tag" {
    for_each = merge(local.tags, { Name = "${var.name}-app" })
    content {
      key                 = tag.key
      value               = tag.value
      propagate_at_launch = false
    }
  }

  # Servers read their settings at boot, so the parameters and the policy
  # that allows reading them must exist first.
  depends_on = [aws_iam_role_policy.app]
}
