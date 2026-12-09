# The topic every drill alarm notifies, in the standby region (ADR 0016).
# It lives here, not in the drill environment, so the email subscription is
# confirmed once instead of after every build (ADR 0023).

resource "aws_sns_topic" "alarms" {
  name = "bix-alarms"
}

# AWS emails a confirmation link; nothing is delivered until it is clicked.
resource "aws_sns_topic_subscription" "alarm_email" {
  for_each  = toset(var.alarm_emails)
  topic_arn = aws_sns_topic.alarms.arn
  protocol  = "email"
  endpoint  = each.value
}
