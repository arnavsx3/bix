locals {
  default_tags = {
    project = "bix"
    session = var.session_id
    stack   = "drill"
  }
}

provider "aws" {
  alias  = "primary"
  region = "us-east-1"

  default_tags {
    tags = local.default_tags
  }
}

provider "aws" {
  alias  = "standby"
  region = "us-west-1"

  default_tags {
    tags = local.default_tags
  }
}
