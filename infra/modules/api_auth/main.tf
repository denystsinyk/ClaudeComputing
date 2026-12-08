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

  prevent_user_existence_errors = "ENABLED"
  enable_token_revocation       = true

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

locals {
  api_zip_path = coalesce(var.api_lambda_zip_path, data.archive_file.api_placeholder.output_path)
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
        # Job inputs and submission snapshots are write-only for the API.
        Effect = "Allow"
        Action = ["s3:PutObject"]
        Resource = [
          "${var.artifacts_bucket_arn}/jobs/*/input.zip",
          "${var.artifacts_bucket_arn}/submissions/*",
          "${var.artifacts_bucket_arn}/workspaces/*"
        ]
      },
      {
        # Workspace snapshots and the published problem catalog.
        Effect = "Allow"
        Action = ["s3:GetObject"]
        Resource = [
          "${var.artifacts_bucket_arn}/workspaces/*",
          "${var.artifacts_bucket_arn}/problems/public/*"
        ]
      },
      {
        Effect   = "Allow"
        Action   = ["s3:DeleteObject"]
        Resource = "${var.artifacts_bucket_arn}/workspaces/*"
      },
      {
        # Lets S3 answer a missing key with 404 instead of 403, so a GET that races a
        # concurrent workspace save can tell "snapshot replaced" from "access denied".
        Effect   = "Allow"
        Action   = ["s3:ListBucket"]
        Resource = var.artifacts_bucket_arn
      },
      {
        Effect   = "Allow"
        Action   = ["sqs:SendMessage", "sqs:GetQueueAttributes"]
        Resource = var.execution_queue_arn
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
      MAX_QUEUED_JOBS             = tostring(var.max_queued_jobs)
      COGNITO_USER_POOL_ID        = aws_cognito_user_pool.main.id
      COGNITO_CLIENT_ID           = aws_cognito_user_pool_client.spa.id
    }
  }

  depends_on = [aws_cloudwatch_log_group.api]
}

resource "aws_apigatewayv2_api" "http" {
  name          = "${var.name_prefix}-api"
  protocol_type = "HTTP"

  cors_configuration {
    allow_origins = var.cors_allow_origins
    allow_methods = ["GET", "POST", "PUT", "OPTIONS"]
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

# One route per method the API serves, not ANY: an ANY route also matches CORS
# preflight OPTIONS requests, which carry no token, so the JWT authorizer rejected
# them with 401 and browsers blocked every authenticated call. With no OPTIONS
# route, API Gateway answers preflights from cors_configuration.
resource "aws_apigatewayv2_route" "authenticated_proxy" {
  for_each = toset(["GET", "PUT", "POST"])

  api_id             = aws_apigatewayv2_api.http.id
  route_key          = "${each.key} /{proxy+}"
  authorization_type = "JWT"
  authorizer_id      = aws_apigatewayv2_authorizer.cognito.id
  target             = "integrations/${aws_apigatewayv2_integration.api.id}"
}

moved {
  from = aws_apigatewayv2_route.authenticated_proxy
  to   = aws_apigatewayv2_route.authenticated_proxy["GET"]
}

resource "aws_cloudwatch_log_group" "api_access" {
  name              = "/aws/apigateway/${var.name_prefix}-api"
  retention_in_days = var.log_retention_days
}

resource "aws_apigatewayv2_stage" "default" {
  api_id      = aws_apigatewayv2_api.http.id
  name        = "$default"
  auto_deploy = true

  default_route_settings {
    throttling_burst_limit = var.api_throttling_burst_limit
    throttling_rate_limit  = var.api_throttling_rate_limit
  }

  access_log_settings {
    destination_arn = aws_cloudwatch_log_group.api_access.arn
    format = jsonencode({
      requestId        = "$context.requestId"
      routeKey         = "$context.routeKey"
      status           = "$context.status"
      latencyMs        = "$context.responseLatency"
      integrationError = "$context.integrationErrorMessage"
      userId           = "$context.authorizer.claims.sub"
      requestTime      = "$context.requestTime"
    })
  }
}

resource "aws_lambda_permission" "api_gateway" {
  statement_id  = "AllowExecutionFromAPIGateway"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.api.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.http.execution_arn}/*/*"
}
