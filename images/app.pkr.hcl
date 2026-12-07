# Golden AMI for the Bix app servers: Amazon Linux 2023 on arm64, configured
# by the Ansible playbook in ansible/playbooks/golden-ami.yml, built in
# us-east-1 and copied to us-west-1 (ADR 0009).
#
#   cd images && packer init . && packer build -var git_sha=$(git rev-parse --short HEAD) .
#
# A build runs one t4g.small instance for about 10 minutes in the default VPC.

packer {
  required_version = ">= 1.11.0"
  required_plugins {
    amazon = {
      version = "~> 1.8"
      source  = "github.com/hashicorp/amazon"
    }
    ansible = {
      version = "~> 1.1"
      source  = "github.com/hashicorp/ansible"
    }
  }
}

variable "region" {
  type    = string
  default = "us-east-1"
}

variable "copy_regions" {
  description = "Regions the finished AMI is copied to."
  type        = list(string)
  default     = ["us-west-1"]
}

variable "instance_type" {
  type    = string
  default = "t4g.small"
}

# Graviton instances are not offered in every AZ (not in us-east-1e), and
# the default VPC has a subnet in each one, so the AZ is fixed.
variable "availability_zone" {
  type    = string
  default = "us-east-1a"
}

variable "git_sha" {
  description = "Commit the AMI was built from, recorded as a tag."
  type        = string
  default     = "unknown"
}

locals {
  timestamp = formatdate("YYYYMMDDhhmmss", timestamp())
  tags = {
    project = "bix"
    session = "images"
    stack   = "images"
    git_sha = var.git_sha
  }
}

source "amazon-ebs" "app" {
  region          = var.region
  ami_name        = "bix-app-${local.timestamp}"
  ami_description = "Bix app server, Amazon Linux 2023 arm64, commit ${var.git_sha}"
  ami_regions     = var.copy_regions
  instance_type   = var.instance_type

  availability_zone = var.availability_zone

  source_ami_filter {
    filters = {
      name                = "al2023-ami-2023.*-kernel-*-arm64"
      architecture        = "arm64"
      virtualization-type = "hvm"
      root-device-type    = "ebs"
    }
    owners      = ["amazon"]
    most_recent = true
  }

  # Packer connects over SSH only while building. The security group it
  # creates allows SSH from this machine's public IP alone, and the hardening
  # role disables sshd for every server launched from the AMI.
  ssh_username                              = "ec2-user"
  associate_public_ip_address               = true
  temporary_security_group_source_public_ip = true

  # Encrypted with the AWS managed EBS key in each region.
  encrypt_boot = true

  imds_support = "v2.0"
  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }

  tags            = merge(local.tags, { Name = "bix-app-${local.timestamp}", source_ami = "{{ .SourceAMI }}" })
  snapshot_tags   = local.tags
  run_tags        = merge(local.tags, { Name = "bix-packer-build" })
  run_volume_tags = local.tags
}

build {
  sources = ["source.amazon-ebs.app"]

  provisioner "ansible" {
    playbook_file    = "${path.root}/../ansible/playbooks/golden-ami.yml"
    galaxy_file      = "${path.root}/../ansible/requirements.yml"
    collections_path = "${path.root}/../ansible/.collections"
    user             = "ec2-user"
    use_proxy        = false
    ansible_env_vars = [
      "ANSIBLE_CONFIG=${path.root}/../ansible/ansible.cfg",
      "ANSIBLE_HOST_KEY_CHECKING=False",
    ]
  }

  # Remove what the build left behind.
  provisioner "shell" {
    inline = [
      "sudo dnf clean all",
      "sudo rm -f /tmp/uv-*.tar.gz",
      "sudo rm -f /home/ec2-user/.ssh/authorized_keys",
    ]
  }

  post-processor "manifest" {
    output     = "${path.root}/manifest.json"
    strip_path = true
  }
}
