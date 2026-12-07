variable "project_name" {
  type    = string
  default = "sudosolver"
}

variable "environment" {
  type    = string
  default = "dev"
}

variable "aws_region" {
  type    = string
  default = "us-east-1"
}

variable "github_repo" {
  type    = string
  default = "denystsinyk/ClaudeComputing"
}

variable "github_oidc_subject_prefix" {
  type = string
  # This repo uses GitHub's immutable OIDC subjects. Read the value with
  # `gh api repos/<owner>/<repo>/actions/oidc/customization/sub` (sub_claim_prefix).
  default = "repo:denystsinyk@183238860/ClaudeComputing@1437686715"
}

variable "create_oidc_provider" {
  type    = bool
  default = true
}

variable "enable_vpc_endpoints" {
  type    = bool
  default = true
}

variable "single_az_endpoints" {
  type    = bool
  default = true
}

variable "runner_image_tag" {
  type    = string
  default = "latest"
}

variable "max_active_executions" {
  type    = number
  default = 4
}

variable "max_queued_jobs" {
  type    = number
  default = 32

  validation {
    condition     = var.max_queued_jobs >= 1 && floor(var.max_queued_jobs) == var.max_queued_jobs
    error_message = "max_queued_jobs must be a positive integer."
  }
}

variable "force_destroy_buckets" {
  type    = bool
  default = true
}

variable "execution_lambda_zip_path" {
  type    = string
  default = null
}

variable "api_lambda_zip_path" {
  type    = string
  default = null
}

variable "budget_alert_email" {
  type        = string
  default     = ""
  description = "Email for monthly AWS cost alerts. Leave empty to skip creating the budget."
}

variable "monthly_budget_usd" {
  type        = number
  default     = 20
  description = "Monthly cost budget in USD for budget alerts."
}
