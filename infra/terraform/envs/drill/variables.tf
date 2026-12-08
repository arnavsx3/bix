variable "session_id" {
  description = "Tags every resource, so a session's resources can be found and cleaned up. For example 20261208-1."
  type        = string

  validation {
    condition     = can(regex("^[a-z0-9-]{1,32}$", var.session_id))
    error_message = "session_id must be 1 to 32 lowercase letters, digits or hyphens."
  }
}

variable "ami_id" {
  description = "Golden AMI ID in the primary region. Empty means the newest bix-app-* AMI. The standby uses the copy with the same name."
  type        = string
  default     = ""
}

variable "instance_type" {
  type    = string
  default = "t4g.micro"
}

variable "primary_app_count" {
  description = "App servers in the primary region."
  type        = number
  default     = 2
}

variable "enable_standby" {
  description = "Build the standby region. False gives the milestone 1 environment, primary only."
  type        = bool
  default     = true
}

variable "standby_app_count" {
  description = "App servers running in the standby before failover: 1 for warm standby, 0 for pilot light."
  type        = number
  default     = 1

  validation {
    condition     = contains([0, 1], var.standby_app_count)
    error_message = "standby_app_count must be 0 (pilot light) or 1 (warm standby)."
  }
}

variable "standby_failover_app_count" {
  description = "App servers the failover workflow scales the standby to."
  type        = number
  default     = 2
}

variable "subdomain" {
  description = "Delegated subdomain with a hosted zone from the bootstrap stack. Empty means no DNS, TLS or Route 53 failover yet."
  type        = string
  default     = ""
}

variable "health_check_interval" {
  description = "Route 53 health check interval, and the standby probe's check interval: 10 or 30 seconds."
  type        = number
  default     = 30
}

variable "health_check_failure_threshold" {
  description = "Consecutive failures before Route 53, and the standby probe alarm, treat the primary as down."
  type        = number
  default     = 3
}

variable "auto_failover" {
  description = "Let the probe alarm start the failover workflow. False is for manual failover tests (milestone 2)."
  type        = bool
  default     = true
}

variable "alarm_email" {
  description = "Address for alarm notifications. AWS emails a confirmation link first."
  type        = string
  default     = ""
}

variable "standby_boot_mode" {
  description = "How standby app servers get the app: baked (golden AMI) or configure (plain Amazon Linux 2023 and the Ansible playbook at boot). Only experiment 3 uses configure (ADR 0019)."
  type        = string
  default     = "baked"
}
