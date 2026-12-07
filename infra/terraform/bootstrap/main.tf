# Long-lived resources shared by every drill: the Terraform state bucket, the
# GitHub Actions roles, the IAM permissions boundary and the budget. Applied
# from a laptop, rarely. Drill environments live in envs/drill.

provider "aws" {
  # The state bucket lives in the standby region, so Terraform still works
  # while the primary region is cut (ADR 0004).
  region = "us-west-1"

  default_tags {
    tags = {
      project = "bix"
      session = "bootstrap"
      stack   = "bootstrap"
    }
  }
}

data "aws_caller_identity" "current" {}

data "aws_partition" "current" {}

locals {
  account_id   = data.aws_caller_identity.current.account_id
  partition    = data.aws_partition.current.partition
  state_bucket = "bix-tfstate-${local.account_id}"
}
