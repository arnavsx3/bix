variable "name" {
  description = "Identifier for the database and its related resources."
  type        = string
}

variable "vpc_id" {
  type = string
}

variable "subnet_ids" {
  description = "Database subnets, in two AZs."
  type        = list(string)
}

variable "app_security_group_id" {
  description = "Security group of the app servers, the only clients allowed."
  type        = string
}

variable "engine_version" {
  description = "PostgreSQL version, for example 18.7."
  type        = string
  default     = "18.7"
}

variable "instance_class" {
  type    = string
  default = "db.t4g.micro"
}

variable "db_name" {
  type    = string
  default = "bix"
}

variable "username" {
  type    = string
  default = "bix"
}

variable "password" {
  description = "Master password. Generated in the environment so every region gets the same value. A replica inherits it and only stores it in SSM."
  type        = string
  sensitive   = true
}

variable "parameter_prefix" {
  description = "SSM path the app servers read their settings from."
  type        = string
  default     = "/bix/drill"
}

variable "replica" {
  description = "True for a cross-region read replica of replicate_source_db."
  type        = bool
  default     = false
}

variable "replicate_source_db" {
  description = "ARN of the source database. Required when replica is true."
  type        = string
  default     = null
}

variable "replica_lag_alarm_s" {
  description = "Replica lag, in seconds, that raises the replica lag alarm."
  type        = number
  default     = 60
}

variable "alarm_actions" {
  description = "SNS topics notified by this module's alarms."
  type        = list(string)
  default     = []
}
