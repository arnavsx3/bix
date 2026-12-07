variable "subdomain" {
  description = "Delegated subdomain, for example bix.example.com."
  type        = string
}

variable "zone_id" {
  description = "Route 53 hosted zone for the subdomain, from the bootstrap stack."
  type        = string
}

variable "primary_alb_dns_name" {
  type = string
}

variable "primary_alb_zone_id" {
  type = string
}

variable "standby_alb_dns_name" {
  type = string
}

variable "standby_alb_zone_id" {
  type = string
}

variable "health_check_interval" {
  description = "Seconds between Route 53 checks from each checker: 10 or 30."
  type        = number
  default     = 30

  validation {
    condition     = contains([10, 30], var.health_check_interval)
    error_message = "health_check_interval must be 10 or 30."
  }
}

variable "health_check_failure_threshold" {
  description = "Consecutive failed checks before Route 53 marks the primary unhealthy."
  type        = number
  default     = 3

  validation {
    condition     = var.health_check_failure_threshold >= 1 && var.health_check_failure_threshold <= 10
    error_message = "health_check_failure_threshold must be between 1 and 10."
  }
}
