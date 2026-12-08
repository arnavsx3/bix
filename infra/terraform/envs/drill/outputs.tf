output "session_id" {
  value = var.session_id
}

output "primary_url" {
  description = "The primary region. HTTPS on its own name once DNS is enabled, otherwise plain HTTP on the ALB."
  value       = local.dns ? module.dns[0].primary_url : "http://${module.compute_primary.alb_dns_name}"
}

output "standby_url" {
  value = var.enable_standby ? (local.dns ? module.dns[0].standby_url : "http://${module.compute_standby[0].alb_dns_name}") : null
}

output "app_url" {
  description = "The failover name users and the load generator use. Null until DNS is enabled."
  value       = local.dns ? module.dns[0].app_url : null
}

output "health_check_id" {
  value = local.dns ? module.dns[0].health_check_id : null
}

output "primary_ami_id" {
  value = local.primary_ami
}

output "primary_asg_name" {
  value = module.compute_primary.asg_name
}

output "standby_asg_name" {
  value = var.enable_standby ? module.compute_standby[0].asg_name : null
}

output "standby_db_identifier" {
  value = var.enable_standby ? module.database_standby[0].identifier : null
}

output "primary_fault_acl_id" {
  description = "Deny-all ACL the game-day script moves the primary subnets onto."
  value       = module.network_primary.fault_acl_id
}

output "primary_subnet_ids" {
  value = module.network_primary.all_subnet_ids
}

output "failover_state_machine_arn" {
  value = var.enable_standby ? module.failover[0].state_machine_arn : null
}

output "dashboard_url" {
  value = var.enable_standby ? "https://us-west-1.console.aws.amazon.com/cloudwatch/home?region=us-west-1#dashboards/dashboard/${module.monitoring[0].dashboard_name}" : null
}

output "standby_target_group_arn" {
  description = "For the experiment 3 script (scripts/boot_time.py)."
  value       = var.enable_standby ? module.compute_standby[0].target_group_arn : null
}

output "standby_boot_mode" {
  value = var.standby_boot_mode
}

output "standby_boot_git_ref" {
  description = "Commit the configure boot mode checks out."
  value       = local.boot_git_ref
}
