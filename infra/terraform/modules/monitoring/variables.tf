variable "alarm_topic_arn" {
  description = "SNS topic in the standby region that the alarms notify, from the bootstrap stack."
  type        = string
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
