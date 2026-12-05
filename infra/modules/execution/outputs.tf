output "ecr_repository_url" {
  value = aws_ecr_repository.runner.repository_url
}

output "ecr_repository_arn" {
  value = aws_ecr_repository.runner.arn
}

output "ecs_cluster_arn" {
  value = aws_ecs_cluster.main.arn
}

output "runner_task_definition_arn" {
  value = aws_ecs_task_definition.runner.arn
}

output "dispatcher_lambda_arn" {
  value = aws_lambda_function.dispatcher.arn
}

output "finalizer_lambda_arn" {
  value = aws_lambda_function.finalizer.arn
}
