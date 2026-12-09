# GitHub issues tokens with immutable subjects for this repository, which
# contain the owner and repository IDs, so a renamed or recreated repository
# with the same name cannot assume the roles. Read the prefix with:
#   gh api repos/OWNER/REPO/actions/oidc/customization/sub --jq .sub_claim_prefix
variable "github_subject_prefix" {
  description = "Start of the OIDC sub claim GitHub sends for the repository, without the trailing colon."
  type        = string
  default     = "repo:arnavsx3@199928164/bix@1486206414"
  validation {
    condition     = can(regex("^repo:[^:]+$", var.github_subject_prefix))
    error_message = "github_subject_prefix must look like repo:owner@id/name@id."
  }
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

variable "alarm_emails" {
  description = "Addresses subscribed to the drill alarms. Each gets a confirmation email once."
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
  description = "Subdomain delegated to Route 53 for the drills. Empty means no hosted zone. The parent domain's DNS is at Hostinger."
  type        = string
  default     = "bix.synapes-dev.online"

  validation {
    condition     = var.subdomain == "" || can(regex("^([a-z0-9-]+\\.)+[a-z]{2,}$", var.subdomain))
    error_message = "subdomain must be a lowercase DNS name such as bix.example.com."
  }
}

variable "parent_domain" {
  description = "Parent domain of subdomain, hosted in Route 53 because its registrar cannot delegate subdomains. Empty means the parent's DNS is elsewhere."
  type        = string
  default     = "synapes-dev.online"
  validation {
    condition     = var.parent_domain == "" || endswith(var.subdomain, ".${var.parent_domain}")
    error_message = "subdomain must be inside parent_domain."
  }
}
