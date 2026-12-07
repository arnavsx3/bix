variable "session_id" {
  description = "Tags every resource, so a session's resources can be found and cleaned up. For example 20261208-1."
  type        = string

  validation {
    condition     = can(regex("^[a-z0-9-]{1,32}$", var.session_id))
    error_message = "session_id must be 1 to 32 lowercase letters, digits or hyphens."
  }
}

variable "ami_id" {
  description = "Golden AMI to run. Empty means the newest AMI named bix-app-* owned by this account."
  type        = string
  default     = ""
}

variable "primary_app_count" {
  description = "App servers in the primary region."
  type        = number
  default     = 2
}

variable "instance_type" {
  type    = string
  default = "t4g.micro"
}
