variable "probe_url" {
  description = "Primary endpoint the probe checks, for example https://primary.bix.example.com/readyz."
  type        = string
}

variable "check_interval" {
  description = "Seconds between probe checks, and the alarm period: 10 or 30."
  type        = number
  default     = 10

  validation {
    condition     = contains([10, 30], var.check_interval)
    error_message = "check_interval must be 10 or 30, the high-resolution alarm periods."
  }
}

variable "failure_threshold" {
  description = "Failed checks in a row that start the failover."
  type        = number
  default     = 3

  validation {
    condition     = var.failure_threshold >= 1 && var.failure_threshold <= 10
    error_message = "failure_threshold must be between 1 and 10."
  }
}

variable "replica_identifier" {
  type = string
}

variable "replica_arn" {
  type = string
}

variable "asg_name" {
  description = "Standby app servers' Auto Scaling group."
  type        = string
}

variable "asg_arn" {
  type = string
}

variable "failover_app_count" {
  description = "App servers the workflow scales the standby to."
  type        = number
}

variable "permissions_boundary_arn" {
  type = string
}

variable "alarm_actions" {
  description = "SNS topics notified by the failover alarms."
  type        = list(string)
  default     = []
}

variable "probe_enabled" {
  description = "Run the probe schedule."
  type        = bool
  default     = true
}

variable "auto_failover" {
  description = "Start the workflow when the primary-down alarm fires. False leaves the alarm as a notification only, for manual failover tests."
  type        = bool
  default     = true
}
