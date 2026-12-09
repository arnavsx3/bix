# The drill environment: the primary region, and the standby region with a
# cross-region read replica. With subdomain set, DNS, TLS and Route 53
# failover are added on top.

data "aws_iam_policy" "boundary" {
  provider = aws.primary
  name     = "bix-workload-boundary"
}

# The newest golden AMI. Packer copies it to the standby region under the
# same name, so the standby looks it up by name. These lookups return empty
# lists instead of failing, so `terraform destroy` still works when no AMI
# exists; the compute module refuses to build without one.
data "aws_ami_ids" "app_primary" {
  provider = aws.primary
  owners   = ["self"]

  filter {
    name   = "name"
    values = ["bix-app-*"]
  }

  filter {
    name   = "state"
    values = ["available"]
  }
}

data "aws_ami" "chosen_primary" {
  provider = aws.primary
  count    = local.primary_ami == null ? 0 : 1
  owners   = ["self"]

  filter {
    name   = "image-id"
    values = [local.primary_ami]
  }
}

data "aws_ami_ids" "app_standby" {
  provider = aws.standby
  count    = var.enable_standby && local.primary_ami != null ? 1 : 0
  owners   = ["self"]

  filter {
    name   = "name"
    values = [data.aws_ami.chosen_primary[0].name]
  }

  filter {
    name   = "state"
    values = ["available"]
  }
}

data "aws_route53_zone" "project" {
  provider     = aws.primary
  count        = local.dns ? 1 : 0
  name         = var.subdomain
  private_zone = false
}

locals {
  dns = var.enable_standby && var.subdomain != ""
  # Newest first. Null when no AMI exists yet.
  primary_ami = var.ami_id != "" ? var.ami_id : try(data.aws_ami_ids.app_primary.ids[0], null)
  standby_ami = try(data.aws_ami_ids.app_standby[0].ids[0], null)
  # Experiment 3 configures at boot from the commit the golden AMI was
  # built from, so both boot modes run the same code (ADR 0019).
  ami_git_sha  = try(data.aws_ami.chosen_primary[0].tags["git_sha"], "unknown")
  boot_git_ref = local.ami_git_sha != "unknown" ? local.ami_git_sha : "main"
}

# Generated once per environment. The replica inherits it (ADR 0007).
resource "random_password" "db" {
  length  = 32
  special = false
}

# ---------------------------------------------------------------- primary region

module "network_primary" {
  source    = "../../modules/network"
  providers = { aws = aws.primary }

  name             = "bix-primary"
  cidr             = "10.10.0.0/16"
  azs              = ["us-east-1a", "us-east-1b"]
  create_fault_acl = true
}

module "compute_primary" {
  source    = "../../modules/compute"
  providers = { aws = aws.primary }

  name                     = "bix-primary"
  vpc_id                   = module.network_primary.vpc_id
  vpc_cidr                 = module.network_primary.vpc_cidr
  public_subnet_ids        = module.network_primary.public_subnet_ids
  app_subnet_ids           = module.network_primary.app_subnet_ids
  ami_id                   = local.primary_ami
  instance_type            = var.instance_type
  min_size                 = var.primary_app_count
  max_size                 = var.primary_app_count + 1
  desired_capacity         = var.primary_app_count
  permissions_boundary_arn = data.aws_iam_policy.boundary.arn
  parameter_path_arn       = module.database_primary.parameter_path_arn
  parameter_arns           = module.database_primary.parameter_arns
  enable_tls               = local.dns
  certificate_arn          = local.dns ? module.dns[0].primary_certificate_arn : null
}

module "database_primary" {
  source    = "../../modules/database"
  providers = { aws = aws.primary }

  name                  = "bix-primary"
  vpc_id                = module.network_primary.vpc_id
  subnet_ids            = module.network_primary.db_subnet_ids
  app_security_group_id = module.compute_primary.app_security_group_id
  password              = random_password.db.result
}

# ---------------------------------------------------------------- standby region

module "network_standby" {
  source    = "../../modules/network"
  providers = { aws = aws.standby }
  count     = var.enable_standby ? 1 : 0

  name = "bix-standby"
  cidr = "10.20.0.0/16"
  # The only two AZs this account has in us-west-1 (ADR 0001).
  azs = ["us-west-1a", "us-west-1c"]
}

module "compute_standby" {
  source    = "../../modules/compute"
  providers = { aws = aws.standby }
  count     = var.enable_standby ? 1 : 0

  name              = "bix-standby"
  vpc_id            = module.network_standby[0].vpc_id
  vpc_cidr          = module.network_standby[0].vpc_cidr
  public_subnet_ids = module.network_standby[0].public_subnet_ids
  app_subnet_ids    = module.network_standby[0].app_subnet_ids
  ami_id            = local.standby_ami
  instance_type     = var.instance_type
  # min_size follows the count, so pilot light really runs nothing. The
  # failover workflow raises min, desired and max together.
  min_size                 = var.standby_app_count
  max_size                 = var.standby_failover_app_count + 1
  desired_capacity         = var.standby_app_count
  permissions_boundary_arn = data.aws_iam_policy.boundary.arn
  parameter_path_arn       = module.database_standby[0].parameter_path_arn
  parameter_arns           = module.database_standby[0].parameter_arns
  enable_tls               = local.dns
  certificate_arn          = local.dns ? module.dns[0].standby_certificate_arn : null
  boot_mode                = var.standby_boot_mode
  configure_git_ref        = local.boot_git_ref
}

module "database_standby" {
  source    = "../../modules/database"
  providers = { aws = aws.standby }
  count     = var.enable_standby ? 1 : 0

  name                  = "bix-standby"
  vpc_id                = module.network_standby[0].vpc_id
  subnet_ids            = module.network_standby[0].db_subnet_ids
  app_security_group_id = module.compute_standby[0].app_security_group_id
  replica               = true
  replicate_source_db   = module.database_primary.instance_arn
  # Stored in the standby's SSM only; the replica inherits the real one.
  password      = random_password.db.result
  alarm_actions = [data.aws_sns_topic.alarms[0].arn]
}

# ---------------------------------------------------------------- automated failover

# Created by the bootstrap stack, with the email subscription (ADR 0023).
data "aws_sns_topic" "alarms" {
  provider = aws.standby
  count    = var.enable_standby ? 1 : 0
  name     = "bix-alarms"
}

locals {
  probe_url = local.dns ? "${module.dns[0].primary_url}/readyz" : "http://${module.compute_primary.alb_dns_name}/readyz"
}

module "failover" {
  source    = "../../modules/failover"
  providers = { aws = aws.standby }
  count     = var.enable_standby ? 1 : 0

  probe_url                = local.probe_url
  check_interval           = var.health_check_interval
  failure_threshold        = var.health_check_failure_threshold
  replica_identifier       = module.database_standby[0].identifier
  replica_arn              = module.database_standby[0].instance_arn
  asg_name                 = module.compute_standby[0].asg_name
  asg_arn                  = module.compute_standby[0].asg_arn
  failover_app_count       = var.standby_failover_app_count
  permissions_boundary_arn = data.aws_iam_policy.boundary.arn
  alarm_actions            = [data.aws_sns_topic.alarms[0].arn]
  auto_failover            = var.auto_failover
}

module "monitoring" {
  source    = "../../modules/monitoring"
  providers = { aws.primary = aws.primary, aws.standby = aws.standby }
  count     = var.enable_standby ? 1 : 0

  alarm_topic_arn        = data.aws_sns_topic.alarms[0].arn
  primary_alb_arn_suffix = module.compute_primary.alb_arn_suffix
  standby_alb_arn_suffix = module.compute_standby[0].alb_arn_suffix
  replica_identifier     = module.database_standby[0].identifier
  state_machine_arn      = module.failover[0].state_machine_arn
  probe_namespace        = module.failover[0].metric_namespace
  probe_metric           = module.failover[0].metric_name
  health_check_id        = local.dns ? module.dns[0].health_check_id : null
  alarm_arns = [
    module.failover[0].primary_down_alarm_arn,
    module.failover[0].probe_missing_alarm_arn,
    module.failover[0].workflow_failed_alarm_arn,
    module.database_standby[0].replica_lag_alarm_arn,
  ]
}

# ---------------------------------------------------------------- DNS and failover routing

module "dns" {
  source    = "../../modules/dns"
  providers = { aws.primary = aws.primary, aws.standby = aws.standby }
  count     = local.dns ? 1 : 0

  subdomain                      = var.subdomain
  zone_id                        = data.aws_route53_zone.project[0].zone_id
  primary_alb_dns_name           = module.compute_primary.alb_dns_name
  primary_alb_zone_id            = module.compute_primary.alb_zone_id
  standby_alb_dns_name           = module.compute_standby[0].alb_dns_name
  standby_alb_zone_id            = module.compute_standby[0].alb_zone_id
  health_check_interval          = var.health_check_interval
  health_check_failure_threshold = var.health_check_failure_threshold
}
