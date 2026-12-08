output "app_security_group_id" {
  value = aws_security_group.app.id
}

output "alb_dns_name" {
  value = aws_lb.this.dns_name
}

output "alb_zone_id" {
  description = "Hosted zone of the ALB, for Route 53 alias records (milestone 2)."
  value       = aws_lb.this.zone_id
}

output "alb_arn_suffix" {
  description = "For CloudWatch ALB metrics."
  value       = aws_lb.this.arn_suffix
}

output "target_group_arn" {
  description = "For the experiment 3 script, which watches target health."
  value       = aws_lb_target_group.app.arn
}

output "target_group_arn_suffix" {
  value = aws_lb_target_group.app.arn_suffix
}

output "asg_name" {
  value = aws_autoscaling_group.app.name
}

output "asg_arn" {
  description = "For the failover workflow's IAM policy."
  value       = aws_autoscaling_group.app.arn
}
