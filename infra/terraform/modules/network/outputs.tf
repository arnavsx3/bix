output "vpc_id" {
  value = aws_vpc.this.id
}

output "vpc_cidr" {
  value = aws_vpc.this.cidr_block
}

output "public_subnet_ids" {
  value = aws_subnet.public[*].id
}

output "app_subnet_ids" {
  value = aws_subnet.app[*].id
}

output "db_subnet_ids" {
  value = aws_subnet.db[*].id
}

output "all_subnet_ids" {
  description = "Every subnet in the VPC. The fault script cuts all of them."
  value       = concat(aws_subnet.public[*].id, aws_subnet.app[*].id, aws_subnet.db[*].id)
}

output "fault_acl_id" {
  description = "Deny-all network ACL, or null if this region has none."
  value       = one(aws_network_acl.fault[*].id)
}
