resource "terraform_data" "cost_guardrails" {
  lifecycle {
    precondition {
      condition     = var.lb_min_bandwidth_mbps == var.lb_max_bandwidth_mbps
      error_message = "G-COST-2: lb min/max Mbps must match (default 10). See OCI_COST_GUARDRAILS.md."
    }
    precondition {
      condition     = var.db_volume_vpus_per_gb == 10
      error_message = "G-COST: db block volumes must stay at 10 VPUs unless ticket."
    }
    precondition {
      condition     = var.lb_max_bandwidth_mbps <= 10
      error_message = "LB max > 10 Mbps requires finance ticket — set lb_max_bandwidth_mbps=10 for MVP."
    }
  }
}