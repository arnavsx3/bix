terraform {
  required_version = ">= 1.11"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.75"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.9"
    }
  }

  # Partial configuration: pass the bucket at init time, for example
  #   terraform init -backend-config="bucket=$TF_STATE_BUCKET"
  # One drill environment exists at a time, at this fixed key (ADR 0004).
  backend "s3" {
    key          = "drill/terraform.tfstate"
    region       = "us-west-1"
    encrypt      = true
    use_lockfile = true
  }
}
