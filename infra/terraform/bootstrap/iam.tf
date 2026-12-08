# GitHub Actions roles and the permissions boundary for workload roles
# (ADR 0008).
#
# - bix-github-plan: read-only, for `terraform plan` on pull requests.
# - bix-github-deploy: builds and destroys drill environments. Only jobs that
#   run in the GitHub environment `drill` can assume it.
# - bix-workload-boundary: every IAM role the deploy role creates must carry
#   this boundary, so the deploy role cannot create a role more powerful than
#   the workloads need.

locals {
  oidc_host        = "token.actions.githubusercontent.com"
  role_prefix      = "bix-"
  ci_role_prefix   = "bix-github-"
  boundary_name    = "bix-workload-boundary"
  boundary_arn     = "arn:${local.partition}:iam::${local.account_id}:policy/${local.boundary_name}"
  workload_roles   = "arn:${local.partition}:iam::${local.account_id}:role/${local.role_prefix}*"
  ci_roles         = "arn:${local.partition}:iam::${local.account_id}:role/${local.ci_role_prefix}*"
  instance_profile = "arn:${local.partition}:iam::${local.account_id}:instance-profile/${local.role_prefix}*"
  drill_state_keys = "${aws_s3_bucket.state.arn}/drill/*"
}

# The account already has the GitHub OIDC provider, so it is read, not
# created.
data "aws_iam_openid_connect_provider" "github" {
  url = "https://${local.oidc_host}"
}

# ---------------------------------------------------------------- trust

data "aws_iam_policy_document" "trust_plan" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [data.aws_iam_openid_connect_provider.github.arn]
    }
    condition {
      test     = "StringEquals"
      variable = "${local.oidc_host}:aud"
      values   = ["sts.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "${local.oidc_host}:sub"
      values = [
        "${var.github_subject_prefix}:pull_request",
        "${var.github_subject_prefix}:ref:refs/heads/main",
      ]
    }
  }
}

data "aws_iam_policy_document" "trust_deploy" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [data.aws_iam_openid_connect_provider.github.arn]
    }
    condition {
      test     = "StringEquals"
      variable = "${local.oidc_host}:aud"
      values   = ["sts.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "${local.oidc_host}:sub"
      values   = ["${var.github_subject_prefix}:environment:drill"]
    }
  }
}

# ---------------------------------------------------------------- plan role

data "aws_iam_policy_document" "plan" {
  statement {
    sid       = "StateList"
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.state.arn]
  }

  statement {
    sid       = "StateRead"
    actions   = ["s3:GetObject"]
    resources = [local.drill_state_keys]
  }

  # S3 native locking writes a .tflock object next to the state, even for
  # plan.
  statement {
    sid       = "StateLock"
    actions   = ["s3:PutObject", "s3:DeleteObject"]
    resources = ["${aws_s3_bucket.state.arn}/drill/*.tflock"]
  }

  # Refreshing the database password parameter decrypts it.
  statement {
    sid       = "DecryptParametersViaSsm"
    actions   = ["kms:Decrypt"]
    resources = ["*"]
    condition {
      test     = "StringLike"
      variable = "kms:ViaService"
      values   = [for r in var.regions : "ssm.${r}.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "plan" {
  name                 = "${local.ci_role_prefix}plan"
  description          = "Read-only role for terraform plan in GitHub Actions"
  assume_role_policy   = data.aws_iam_policy_document.trust_plan.json
  max_session_duration = 3600
}

resource "aws_iam_role_policy_attachment" "plan_read_only" {
  role       = aws_iam_role.plan.name
  policy_arn = "arn:${local.partition}:iam::aws:policy/ReadOnlyAccess"
}

resource "aws_iam_role_policy" "plan" {
  name   = "state-and-decrypt"
  role   = aws_iam_role.plan.id
  policy = data.aws_iam_policy_document.plan.json
}

# ---------------------------------------------------------------- deploy role

data "aws_iam_policy_document" "deploy" {
  # Regional services the drill environment uses, only in the project's
  # regions.
  statement {
    sid = "RegionalServices"
    actions = [
      "acm:*",
      "autoscaling:*",
      "cloudwatch:*",
      "ec2:*",
      "elasticloadbalancing:*",
      "events:*",
      "lambda:*",
      "logs:*",
      "rds:*",
      "scheduler:*",
      "sns:*",
      "ssm:*",
      "states:*",
      "tag:GetResources",
      "kms:DescribeKey",
      "kms:ListAliases",
      "kms:CreateGrant",
    ]
    resources = ["*"]
    condition {
      test     = "StringEquals"
      variable = "aws:RequestedRegion"
      values   = var.regions
    }
  }

  # Route 53 is global; its API is called through us-east-1.
  statement {
    sid       = "Route53"
    actions   = ["route53:*"]
    resources = ["*"]
  }

  statement {
    sid       = "IamRead"
    actions   = ["iam:Get*", "iam:List*"]
    resources = ["*"]
  }

  # Workload roles can be created and changed only with the boundary
  # attached.
  statement {
    sid = "WorkloadRolesWithBoundary"
    actions = [
      "iam:CreateRole",
      "iam:PutRolePermissionsBoundary",
      "iam:AttachRolePolicy",
      "iam:DetachRolePolicy",
      "iam:PutRolePolicy",
      "iam:DeleteRolePolicy",
    ]
    resources = [local.workload_roles]
    condition {
      test     = "StringEquals"
      variable = "iam:PermissionsBoundary"
      values   = [local.boundary_arn]
    }
  }

  statement {
    sid = "WorkloadRoles"
    actions = [
      "iam:DeleteRole",
      "iam:TagRole",
      "iam:UntagRole",
      "iam:UpdateRole",
      "iam:UpdateRoleDescription",
      "iam:UpdateAssumeRolePolicy",
    ]
    resources = [local.workload_roles]
  }

  statement {
    sid = "InstanceProfiles"
    actions = [
      "iam:CreateInstanceProfile",
      "iam:DeleteInstanceProfile",
      "iam:AddRoleToInstanceProfile",
      "iam:RemoveRoleFromInstanceProfile",
      "iam:TagInstanceProfile",
      "iam:UntagInstanceProfile",
    ]
    resources = [local.instance_profile]
  }

  statement {
    sid       = "PassWorkloadRoles"
    actions   = ["iam:PassRole"]
    resources = [local.workload_roles]
    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values = [
        "ec2.amazonaws.com",
        "events.amazonaws.com",
        "lambda.amazonaws.com",
        "scheduler.amazonaws.com",
        "states.amazonaws.com",
      ]
    }
  }

  statement {
    sid       = "ServiceLinkedRoles"
    actions   = ["iam:CreateServiceLinkedRole"]
    resources = ["*"]
    condition {
      test     = "StringEquals"
      variable = "iam:AWSServiceName"
      values = [
        "autoscaling.amazonaws.com",
        "elasticloadbalancing.amazonaws.com",
        "rds.amazonaws.com",
      ]
    }
  }

  # Writing and reading the SecureString database password. CloudTrail showed
  # these KMS calls, made through SSM, in the first deploy.
  statement {
    sid       = "ParametersViaSsm"
    actions   = ["kms:Encrypt", "kms:Decrypt", "kms:GenerateDataKey"]
    resources = ["*"]
    condition {
      test     = "StringLike"
      variable = "kms:ViaService"
      values   = [for r in var.regions : "ssm.${r}.amazonaws.com"]
    }
  }

  statement {
    sid       = "StateList"
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.state.arn]
  }

  statement {
    sid       = "StateReadWrite"
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
    resources = [local.drill_state_keys]
  }

  # Guards. Explicit denies win over every allow above.

  # Reads stay allowed: envs/drill looks up the boundary policy.
  statement {
    sid         = "DenyChangingCiRolesAndBoundary"
    effect      = "Deny"
    not_actions = ["iam:Get*", "iam:List*"]
    resources   = [local.ci_roles, local.boundary_arn]
  }

  # Keeps a mistake from launching anything outside the budget.
  statement {
    sid       = "DenyLargeInstances"
    effect    = "Deny"
    actions   = ["ec2:RunInstances"]
    resources = ["arn:${local.partition}:ec2:*:*:instance/*"]
    condition {
      test     = "StringNotEquals"
      variable = "ec2:InstanceType"
      values   = ["t4g.micro", "t4g.small"]
    }
  }

  # Negated conditions also match when the key is missing, for example a
  # ModifyDBInstance call that does not change the class. The Null check
  # limits the deny to calls that set a class.
  statement {
    sid    = "DenyLargeDatabases"
    effect = "Deny"
    actions = [
      "rds:CreateDBInstance",
      "rds:CreateDBInstanceReadReplica",
      "rds:ModifyDBInstance",
    ]
    resources = ["*"]
    condition {
      test     = "StringNotEquals"
      variable = "rds:DatabaseClass"
      values   = ["db.t4g.micro"]
    }
    condition {
      test     = "Null"
      variable = "rds:DatabaseClass"
      values   = ["false"]
    }
  }
}

resource "aws_iam_role" "deploy" {
  name                 = "${local.ci_role_prefix}deploy"
  description          = "Builds and destroys Bix drill environments from GitHub Actions"
  assume_role_policy   = data.aws_iam_policy_document.trust_deploy.json
  max_session_duration = 7200
}

resource "aws_iam_role_policy" "deploy" {
  name   = "deploy-drill"
  role   = aws_iam_role.deploy.id
  policy = data.aws_iam_policy_document.deploy.json
}

# ---------------------------------------------------------------- boundary

# The most any workload role (app servers, failover workflow, probe) can ever
# do. Each role's own policy grants a subset of this.
data "aws_iam_policy_document" "boundary" {
  statement {
    sid = "Workloads"
    actions = [
      # Session Manager agent
      "ssm:UpdateInstanceInformation",
      "ssm:ListInstanceAssociations",
      "ssm:ListAssociations",
      "ssm:DescribeAssociation",
      "ssm:GetDocument",
      "ssm:DescribeDocument",
      "ssmmessages:*",
      "ec2messages:*",
      # App settings
      "ssm:GetParameter",
      "ssm:GetParameters",
      "ssm:GetParametersByPath",
      # Logs and metrics
      "logs:CreateLogStream",
      "logs:CreateLogGroup",
      "logs:DescribeLogGroups",
      "logs:DescribeLogStreams",
      "logs:PutLogEvents",
      "cloudwatch:PutMetricData",
      "cloudwatch:DescribeAlarms",
      "ec2:DescribeTags",
      "ec2:DescribeInstances",
      "ec2:DescribeVolumes",
      # Failover workflow (milestone 3)
      "rds:DescribeDBInstances",
      "rds:PromoteReadReplica",
      "autoscaling:DescribeAutoScalingGroups",
      "autoscaling:UpdateAutoScalingGroup",
      "autoscaling:SetDesiredCapacity",
      "states:StartExecution",
      "lambda:InvokeFunction",
      "sns:Publish",
    ]
    resources = ["*"]
    condition {
      test     = "StringEquals"
      variable = "aws:RequestedRegion"
      values   = var.regions
    }
  }

  statement {
    sid       = "DecryptParametersViaSsm"
    actions   = ["kms:Decrypt"]
    resources = ["*"]
    condition {
      test     = "StringLike"
      variable = "kms:ViaService"
      values   = [for r in var.regions : "ssm.${r}.amazonaws.com"]
    }
  }
}

resource "aws_iam_policy" "boundary" {
  name        = local.boundary_name
  description = "Permissions boundary for every IAM role created by Bix drill environments"
  policy      = data.aws_iam_policy_document.boundary.json
}
