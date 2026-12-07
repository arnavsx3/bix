variable "name" {
  description = "Name prefix for the region's network resources, for example bix-primary."
  type        = string
}

variable "cidr" {
  description = "VPC address range, a /16."
  type        = string

  validation {
    condition     = can(cidrhost(var.cidr, 0)) && endswith(var.cidr, "/16")
    error_message = "cidr must be a valid /16."
  }
}

variable "azs" {
  description = "Exactly two availability zones."
  type        = list(string)

  validation {
    condition     = length(var.azs) == 2
    error_message = "azs must list exactly two availability zones."
  }
}

variable "create_fault_acl" {
  description = "Create the deny-all network ACL used to cut this region off. True for the primary only."
  type        = bool
  default     = false
}
