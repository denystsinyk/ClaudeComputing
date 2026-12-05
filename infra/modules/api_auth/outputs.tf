output "api_gateway_url" {
  value = aws_apigatewayv2_api.http.api_endpoint
}

output "cognito_user_pool_id" {
  value = aws_cognito_user_pool.main.id
}

output "cognito_user_pool_client_id" {
  value = aws_cognito_user_pool_client.spa.id
}

output "api_lambda_arn" {
  value = aws_lambda_function.api.arn
}

output "generator_lambda_arn" {
  value = aws_lambda_function.generator.arn
}
