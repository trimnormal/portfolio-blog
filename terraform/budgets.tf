# Cost alerts (AWS Budgets). Originally created in the console; imported here (#6).
# The alert email is private, so it lives in an SSM SecureString created once by hand
# (/family-apps/budget-alert-email) and is marked sensitive so plans don't print it.

data "aws_ssm_parameter" "budget_alert_email" {
  name = "/family-apps/budget-alert-email"
}

locals {
  budget_email = sensitive(data.aws_ssm_parameter.budget_alert_email.value)

  # Actual spend past 85% and 100%, and forecast past 100%, of each monthly limit.
  standard_budget_alerts = [
    { type = "ACTUAL", threshold = 85, threshold_type = "PERCENTAGE" },
    { type = "ACTUAL", threshold = 100, threshold_type = "PERCENTAGE" },
    { type = "FORECASTED", threshold = 100, threshold_type = "PERCENTAGE" },
  ]

  budgets = {
    "My Zero-Spend Budget" = {
      limit  = "1.0"
      start  = "2022-12-01_00:00"
      alerts = [{ type = "ACTUAL", threshold = 0.01, threshold_type = "ABSOLUTE_VALUE" }]
    }
    "$5 Monthly AWS Cost"    = { limit = "5.0", start = "2024-07-01_00:00", alerts = local.standard_budget_alerts }
    "$10 Monthly Budget"     = { limit = "10.0", start = "2024-07-01_00:00", alerts = local.standard_budget_alerts }
    "My Monthly Cost Budget" = { limit = "20.0", start = "2024-08-01_00:00", alerts = local.standard_budget_alerts }
    "$30"                    = { limit = "30.0", start = "2024-08-01_00:00", alerts = local.standard_budget_alerts }
    "$40"                    = { limit = "40.0", start = "2024-08-01_00:00", alerts = local.standard_budget_alerts }
  }
}

import {
  for_each = local.budgets
  to       = aws_budgets_budget.monthly[each.key]
  id       = "${data.aws_caller_identity.current.account_id}:${each.key}"
}

resource "aws_budgets_budget" "monthly" {
  for_each = local.budgets

  name              = each.key
  budget_type       = "COST"
  time_unit         = "MONTHLY"
  limit_amount      = each.value.limit
  limit_unit        = "USD"
  time_period_start = each.value.start

  dynamic "notification" {
    for_each = each.value.alerts
    content {
      notification_type          = notification.value.type
      comparison_operator        = "GREATER_THAN"
      threshold                  = notification.value.threshold
      threshold_type             = notification.value.threshold_type
      subscriber_email_addresses = [local.budget_email]
    }
  }
}
