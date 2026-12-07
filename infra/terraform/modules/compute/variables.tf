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

variable "certificate_arn" {
  description = "Validated ACM certificate for HTTPS. Null serves plain HTTP."
  type        = string
  default     = null
}
