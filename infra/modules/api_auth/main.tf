terraform {
  required_version = ">= 1.10.0"
  required_providers {
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.7"
    }
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.80"
    }
  }
}

data "aws_region" "current" {}

resource "aws_cognito_user_pool" "main" {
  name = "${var.name_prefix}-users"

  username_attributes      = ["email"]
  auto_verified_attributes = ["email"]

  admin_create_user_config {
    allow_admin_create_user_only = true
  }

  password_policy {
    minimum_length    = 12
    require_lowercase = true
    require_uppercase = true
    require_numbers   = true
    require_symbols   = false
  }
}

resource "aws_cognito_user_pool_client" "spa" {
  name            = "${var.name_prefix}-spa"
  user_pool_id    = aws_cognito_user_pool.main.id
  generate_secret = false

  explicit_auth_flows = [
    "ALLOW_USER_SRP_AUTH",
    "ALLOW_USER_PASSWORD_AUTH",
    "ALLOW_REFRESH_TOKEN_AUTH",
  ]
}

resource "aws_cloudwatch_log_group" "api" {
  name              = "/aws/lambda/${var.name_prefix}-api"
  retention_in_days = var.log_retention_days
}

resource "aws_cloudwatch_log_group" "generator" {
  name              = "/aws/lambda/${var.name_prefix}-generator"
  retention_in_days = var.log_retention_days
}

data "archive_file" "api_placeholder" {
  type        = "zip"
  output_path = "${path.module}/.terraform-placeholder-api.zip"

  source {
    content  = <<-PY
import json

def lambda_handler(event, _context):
    path = event.get("rawPath", "")
    method = event.get("requestContext", {}).get("http", {}).get("method", "GET")
    if method == "GET" and path == "/health":
        return {
            "statusCode": 200,
            "headers": {"Content-Type": "application/json"},
            "body": json.dumps({"status": "ok"}),
        }
    return {
        "statusCode": 501,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps({"error": {"code": "aws_api_adapter_pending"}}),
    }
PY
    filename = "placeholder_api.py"
  }
}

data "archive_file" "generator_placeholder" {
  type        = "zip"
  output_path = "${path.module}/.terraform-placeholder-generator.zip"

  source {
    content  = "def lambda_handler(event, _context):\n    return {'status': 'aws_generator_adapter_pending'}\n"
    filename = "placeholder_generator.py"
  }
}

locals {
  api_zip_path       = coalesce(var.api_lambda_zip_path, data.archive_file.api_placeholder.output_path)
  generator_zip_path = coalesce(var.generation_lambda_zip_path, data.archive_file.generator_placeholder.output_path)
}

resource "aws_iam_role" "api" {
  name = "${var.name_prefix}-api-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect    = "Allow"
        Principal = { Service = "lambda.amazonaws.com" }
        Action    = "sts:AssumeRole"
      }
    ]
  })
}

resource "aws_iam_role_policy" "api" {
  name = "${var.name_prefix}-api-policy"
  role = aws_iam_role.api.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.api.arn}:*"
      },
      {
        Effect = "Allow"
        Action = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:Query"]
        Resource = [
          var.dynamodb_table_arn,
          "${var.dynamodb_table_arn}/index/*"
        ]
      },
      {
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject"]
        Resource = "${var.artifacts_bucket_arn}/*"
      },
      {
        Effect   = "Allow"
        Action   = ["sqs:SendMessage", "sqs:GetQueueAttributes"]
        Resource = [var.execution_queue_arn, var.generation_queue_arn]
      },
      {
        Effect   = "Allow"
        Action   = ["ssm:GetParameter", "ssm:PutParameter", "ssm:DeleteParameter"]
        Resource = var.ssm_user_keys_arn_pattern
      }
    ]
  })
}

resource "aws_lambda_function" "api" {
  function_name    = "${var.name_prefix}-api"
  role             = aws_iam_role.api.arn
  runtime          = "python3.12"
  handler          = var.api_lambda_zip_path != null ? var.api_lambda_handler : "placeholder_api.lambda_handler"
  filename         = local.api_zip_path
  source_code_hash = filebase64sha256(local.api_zip_path)
  timeout          = 30
  memory_size      = 256

  environment {
    variables = {
      SUDOSOLVER_TABLE_NAME       = var.dynamodb_table_name
      SUDOSOLVER_ARTIFACTS_BUCKET = var.artifacts_bucket_name
      EXECUTION_QUEUE_URL         = var.execution_queue_url
      GENERATION_QUEUE_URL        = var.generation_queue_url
      COGNITO_USER_POOL_ID        = aws_cognito_user_pool.main.id
      COGNITO_CLIENT_ID           = aws_cognito_user_pool_client.spa.id
    }
  }

  depends_on = [aws_cloudwatch_log_group.api]
}

resource "aws_iam_role" "generator" {
  name = "${var.name_prefix}-generator-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect    = "Allow"
        Principal = { Service = "lambda.amazonaws.com" }
        Action    = "sts:AssumeRole"
      }
    ]
  })
}

resource "aws_iam_role_policy" "generator" {
  name = "${var.name_prefix}-generator-policy"
  role = aws_iam_role.generator.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.generator.arn}:*"
      },
      {
        Effect   = "Allow"
        Action   = ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes"]
        Resource = var.generation_queue_arn
      },
      {
        Effect   = "Allow"
        Action   = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem"]
        Resource = var.dynamodb_table_arn
      },
      {
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject"]
        Resource = ["${var.artifacts_bucket_arn}/problems/users/*", "${var.artifacts_bucket_arn}/jobs/*"]
      },
      {
        Effect   = "Allow"
        Action   = ["ssm:GetParameter"]
        Resource = var.ssm_user_keys_arn_pattern
      }
    ]
  })
}

resource "aws_lambda_function" "generator" {
  function_name    = "${var.name_prefix}-generator"
  role             = aws_iam_role.generator.arn
  runtime          = "python3.12"
  handler          = var.generation_lambda_zip_path != null ? var.generation_lambda_handler : "placeholder_generator.lambda_handler"
  filename         = local.generator_zip_path
  source_code_hash = filebase64sha256(local.generator_zip_path)
  timeout          = 180
  memory_size      = 512

  environment {
    variables = {
      SUDOSOLVER_TABLE_NAME       = var.dynamodb_table_name
      SUDOSOLVER_ARTIFACTS_BUCKET = var.artifacts_bucket_name
    }
  }

  depends_on = [aws_cloudwatch_log_group.generator]
}

resource "aws_lambda_event_source_mapping" "generation_sqs" {
  event_source_arn = var.generation_queue_arn
  function_name    = aws_lambda_function.generator.arn
  batch_size       = 1
}

resource "aws_apigatewayv2_api" "http" {
  name          = "${var.name_prefix}-api"
  protocol_type = "HTTP"

  cors_configuration {
    allow_origins = var.cors_allow_origins
    allow_methods = ["GET", "POST", "PUT", "DELETE", "OPTIONS"]
    allow_headers = ["Authorization", "Content-Type"]
    max_age       = 3600
  }
}

resource "aws_apigatewayv2_authorizer" "cognito" {
  api_id           = aws_apigatewayv2_api.http.id
  authorizer_type  = "JWT"
  identity_sources = ["$request.header.Authorization"]
  name             = "cognito-jwt"

  jwt_configuration {
    audience = [aws_cognito_user_pool_client.spa.id]
    issuer   = "https://${aws_cognito_user_pool.main.endpoint}"
  }
}

resource "aws_apigatewayv2_integration" "api" {
  api_id                 = aws_apigatewayv2_api.http.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.api.invoke_arn
  payload_format_version = "2.0"
}

resource "aws_apigatewayv2_route" "health" {
  api_id             = aws_apigatewayv2_api.http.id
  route_key          = "GET /health"
  authorization_type = "NONE"
  target             = "integrations/${aws_apigatewayv2_integration.api.id}"
}

resource "aws_apigatewayv2_route" "authenticated_proxy" {
  api_id             = aws_apigatewayv2_api.http.id
  route_key          = "ANY /{proxy+}"
  authorization_type = "JWT"
  authorizer_id      = aws_apigatewayv2_authorizer.cognito.id
  target             = "integrations/${aws_apigatewayv2_integration.api.id}"
}

resource "aws_apigatewayv2_stage" "default" {
  api_id      = aws_apigatewayv2_api.http.id
  name        = "$default"
  auto_deploy = true
}

resource "aws_lambda_permission" "api_gateway" {
  statement_id  = "AllowExecutionFromAPIGateway"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.api.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.http.execution_arn}/*/*"
}
