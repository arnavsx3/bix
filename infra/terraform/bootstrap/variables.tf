variable "github_repository" {
  description = "GitHub repository allowed to assume the CI roles, as owner/name."
  type        = string
  default     = "arnavsx3/bix"
}

variable "budget_limit_usd" {
  description = "Ceiling for all AWS spend on the project, excluding credits."
  type        = number
  default     = 45
}

variable "budget_start" {
  description = "Start of the budget period, format YYYY-MM-DD_HH:MM."
  type        = string
  default     = "2026-12-01_00:00"
}

variable "budget_alert_emails" {
  description = "Addresses that receive budget alerts."
  type        = list(string)
  default     = ["arnavsx3dev@gmail.com"]
}

variable "regions" {
  description = "The only regions the CI roles may use."
  type        = list(string)
  default     = ["us-east-1", "us-west-1"]
}

variable "allow_state_bucket_destroy" {
  description = "Set to true only when tearing the project down, so destroy can empty the state bucket."
  type        = bool
  default     = false
}

variable "subdomain" {
  description = "Subdomain delegated to Route 53 for the drills, for example bix.example.com. Empty means no hosted zone yet."
  type        = string
  default     = ""

  validation {
    condition     = var.subdomain == "" || can(regex("^([a-z0-9-]+\\.)+[a-z]{2,}$", var.subdomain))
    error_message = "subdomain must be a lowercase DNS name such as bix.example.com."
  }
}
