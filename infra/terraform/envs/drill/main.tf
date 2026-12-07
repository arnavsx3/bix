# The drill environment. Milestone 1 builds the primary region only;
# milestone 2 adds the standby region with the same modules.

data "aws_iam_policy" "boundary" {
  provider = aws.primary
  name     = "bix-workload-boundary"
}

data "aws_ami" "app_primary" {
  provider    = aws.primary
  count       = var.ami_id == "" ? 1 : 0
  owners      = ["self"]
  most_recent = true

  filter {
    name   = "name"
    values = ["bix-app-*"]
  }

  filter {
    name   = "state"
    values = ["available"]
  }
}

locals {
  primary_ami = var.ami_id != "" ? var.ami_id : data.aws_ami.app_primary[0].id
}

# Generated once per environment and shared by every region, so the standby
# replica (milestone 2) has the same credentials (ADR 0007).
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
