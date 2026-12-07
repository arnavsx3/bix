variable "alarm_email" {
  description = "Address subscribed to alarm notifications. Empty means no subscription."
  type        = string
  default     = ""
}

variable "primary_alb_arn_suffix" {
  type = string
}

variable "standby_alb_arn_suffix" {
  type = string
}

variable "replica_identifier" {
  type = string
}

variable "state_machine_arn" {
  type = string
}

variable "probe_namespace" {
  type = string
}

variable "probe_metric" {
  type = string
}

variable "health_check_id" {
  description = "Route 53 health check on the primary, or null before DNS is enabled."
  type        = string
  default     = null
}

variable "alarm_arns" {
  description = "Alarms to show on the dashboard. All must be in the standby region."
  type        = list(string)
  default     = []
}
