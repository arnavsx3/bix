output "session_id" {
  value = var.session_id
}

output "primary_url" {
  description = "The app in the primary region, through its ALB. Plain HTTP until milestone 2 adds TLS."
  value       = "http://${module.compute_primary.alb_dns_name}"
}

output "primary_asg_name" {
  value = module.compute_primary.asg_name
}

output "primary_ami_id" {
  value = local.primary_ami
}

output "primary_fault_acl_id" {
  description = "Deny-all ACL the game-day script moves the primary subnets onto."
  value       = module.network_primary.fault_acl_id
}

output "primary_subnet_ids" {
  value = module.network_primary.all_subnet_ids
}
