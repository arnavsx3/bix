variable "name" {
  description = "Name prefix, for example bix-primary. At most 28 characters, because of ALB name limits."
  type        = string

  validation {
    condition     = length(var.name) <= 28
    error_message = "name must be at most 28 characters."
  }
}

variable "vpc_id" {
  type = string
}

variable "vpc_cidr" {
  description = "VPC range, used to allow database traffic out of the app servers."
  type        = string
}

variable "public_subnet_ids" {
  description = "Subnets for the load balancer."
  type        = list(string)
}

variable "app_subnet_ids" {
  description = "Private subnets for the app servers."
  type        = list(string)
}

variable "ami_id" {
  description = "Golden AMI built by Packer. Null is allowed so destroy works without one; building fails."
  type        = string
  nullable    = true
}

variable "instance_type" {
  type    = string
  default = "t4g.micro"
}

variable "min_size" {
  type = number
}

variable "max_size" {
  type = number
}

variable "desired_capacity" {
  type = number
}

variable "permissions_boundary_arn" {
  description = "Boundary required on every workload role (ADR 0008)."
  type        = string
}

variable "parameter_path_arn" {
  description = "ARN of the SSM path holding the app settings."
  type        = string
}

variable "parameter_arns" {
  description = "ARNs of the individual SSM parameters holding the app settings."
  type        = list(string)
}

variable "log_group_name" {
  description = "Log group for the app log. Must match the CloudWatch agent config in the AMI."
  type        = string
  default     = "/bix/drill/app"
}

variable "enable_tls" {
  description = "Serve HTTPS with certificate_arn and redirect HTTP to it. A separate flag because the certificate ARN is unknown at plan time, and count needs a known value."
  type        = bool
  default     = false
}

variable "certificate_arn" {
  description = "Validated ACM certificate for HTTPS. Required when enable_tls is true."
  type        = string
  default     = null
}

variable "boot_mode" {
  description = "baked: servers run the golden AMI. configure: servers run plain Amazon Linux 2023 and apply the Ansible playbook at boot (experiment 3, ADR 0019)."
  type        = string
  default     = "baked"
  validation {
    condition     = contains(["baked", "configure"], var.boot_mode)
    error_message = "boot_mode must be baked or configure."
  }
}

variable "configure_repository" {
  description = "GitHub repository the configure boot mode clones."
  type        = string
  default     = "arnavsx3/bix"
}

variable "configure_git_ref" {
  description = "Commit, tag or branch the configure boot mode checks out. Use the golden AMI's commit, so both modes run the same code."
  type        = string
  default     = "main"
  validation {
    condition     = can(regex("^[0-9A-Za-z._/-]+$", var.configure_git_ref))
    error_message = "configure_git_ref may only contain letters, digits and . _ / -"
  }
}
