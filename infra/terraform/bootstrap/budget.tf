# One budget for the whole project. AWS Budgets has no custom period, so this
# is an annual budget starting at the beginning of the project, which covers
# the project's whole life (it must end before the Free plan expires on
# 2027-01-27).
#
# Credits are excluded. Otherwise the credits net the spend to zero and the
# alerts never fire. Alerts notify; they do not stop spending.
resource "aws_budgets_budget" "project" {
  name              = "bix-project"
  budget_type       = "COST"
  limit_amount      = tostring(var.budget_limit_usd)
  limit_unit        = "USD"
  time_unit         = "ANNUALLY"
  time_period_start = var.budget_start

  cost_types {
    include_credit = false
    include_refund = false
  }

  dynamic "notification" {
    for_each = [50, 80, 100]
    content {
      comparison_operator        = "GREATER_THAN"
      threshold                  = notification.value
      threshold_type             = "PERCENTAGE"
      notification_type          = "ACTUAL"
      subscriber_email_addresses = var.budget_alert_emails
    }
  }

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "FORECASTED"
    subscriber_email_addresses = var.budget_alert_emails
  }
}
