locals {
  name_prefix      = "${var.project_name}-${var.environment}"
  default_exec_zip = "${path.module}/../../build/execution_lambdas.zip"
  exec_zip = (
    var.execution_lambda_zip_path != null
    ? var.execution_lambda_zip_path
    : (fileexists(local.default_exec_zip) ? local.default_exec_zip : null)
  )
}

module "networking" {
  source = "../../modules/networking"

  name_prefix          = local.name_prefix
  aws_region           = var.aws_region
  artifacts_bucket_arn = module.data.artifacts_bucket_arn
  enable_vpc_endpoints = var.enable_vpc_endpoints
  single_az_endpoints  = var.single_az_endpoints
}

module "data" {
  source = "../../modules/data"

  name_prefix           = local.name_prefix
  force_destroy_buckets = var.force_destroy_buckets
}

module "queues" {
  source = "../../modules/queues"

  name_prefix = local.name_prefix
}

module "execution" {
  source = "../../modules/execution"

  name_prefix              = local.name_prefix
  dynamodb_table_name      = module.data.dynamodb_table_name
  dynamodb_table_arn       = module.data.dynamodb_table_arn
  artifacts_bucket_name    = module.data.artifacts_bucket_name
  artifacts_bucket_arn     = module.data.artifacts_bucket_arn
  execution_queue_arn      = module.queues.execution_queue_arn
  execution_queue_url      = module.queues.execution_queue_url
  execution_dlq_arn        = module.queues.execution_dlq_arn
  private_subnet_ids       = module.networking.private_subnet_ids
  runner_security_group_id = module.networking.runner_security_group_id
  runner_image_tag         = var.runner_image_tag
  max_active_executions    = var.max_active_executions
  force_destroy_ecr        = var.force_destroy_buckets
  lambda_zip_path          = local.exec_zip
}

module "frontend" {
  source = "../../modules/frontend"

  name_prefix           = local.name_prefix
  force_destroy_buckets = var.force_destroy_buckets
}

module "api_auth" {
  source = "../../modules/api_auth"

  name_prefix           = local.name_prefix
  dynamodb_table_name   = module.data.dynamodb_table_name
  dynamodb_table_arn    = module.data.dynamodb_table_arn
  artifacts_bucket_name = module.data.artifacts_bucket_name
  artifacts_bucket_arn  = module.data.artifacts_bucket_arn
  execution_queue_url   = module.queues.execution_queue_url
  execution_queue_arn   = module.queues.execution_queue_arn
  max_queued_jobs       = var.max_queued_jobs
  cors_allow_origins = [
    "https://${module.frontend.cloudfront_domain_name}",
    "http://127.0.0.1:5173",
  ]
  # The API Lambda shares the packaged backend zip; the catalog lives in private S3.
  api_lambda_zip_path = var.api_lambda_zip_path != null ? var.api_lambda_zip_path : local.exec_zip
}

module "oidc_github" {
  source = "../../modules/oidc_github"

  name_prefix                = local.name_prefix
  github_repo                = var.github_repo
  github_oidc_subject_prefix = var.github_oidc_subject_prefix
  create_oidc_provider       = var.create_oidc_provider
  ecr_repository_arn         = module.execution.ecr_repository_arn
}

# RFC observability: notify the team before the course account overspends.
resource "aws_budgets_budget" "monthly" {
  count = var.budget_alert_email == "" ? 0 : 1

  name         = "${local.name_prefix}-monthly"
  budget_type  = "COST"
  limit_amount = tostring(var.monthly_budget_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 80
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.budget_alert_email]
  }

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "FORECASTED"
    subscriber_email_addresses = [var.budget_alert_email]
  }
}
