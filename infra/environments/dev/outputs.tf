output "api_gateway_url" {
  value = module.api_auth.api_gateway_url
}

output "cognito_user_pool_id" {
  value = module.api_auth.cognito_user_pool_id
}

output "cognito_user_pool_client_id" {
  value = module.api_auth.cognito_user_pool_client_id
}

output "frontend_bucket_name" {
  value = module.frontend.frontend_bucket_name
}

output "cloudfront_distribution_id" {
  value = module.frontend.cloudfront_distribution_id
}

output "cloudfront_domain_name" {
  value = module.frontend.cloudfront_domain_name
}

output "artifacts_bucket_name" {
  value = module.data.artifacts_bucket_name
}

output "dynamodb_table_name" {
  value = module.data.dynamodb_table_name
}

output "execution_queue_url" {
  value = module.queues.execution_queue_url
}

output "generation_queue_url" {
  value = module.queues.generation_queue_url
}

output "ecr_repository_url" {
  value = module.execution.ecr_repository_url
}

output "ecs_cluster_arn" {
  value = module.execution.ecs_cluster_arn
}

output "runner_task_definition_arn" {
  value = module.execution.runner_task_definition_arn
}

output "github_ecr_role_arn" {
  value = module.oidc_github.ecr_push_role_arn
}

output "github_deploy_role_arn" {
  value = module.oidc_github.deploy_role_arn
}
