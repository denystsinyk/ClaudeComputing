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

resource "aws_ecr_repository" "runner" {
  name                 = "${var.name_prefix}-runner"
  image_tag_mutability = "MUTABLE"
  force_delete         = var.force_destroy_ecr

  image_scanning_configuration {
    scan_on_push = true
  }
}

resource "aws_ecr_lifecycle_policy" "runner" {
  repository = aws_ecr_repository.runner.name

  policy = jsonencode({
    rules = [
      {
        rulePriority = 1
        description  = "Keep last 10 runner images"
        selection = {
          tagStatus   = "any"
          countType   = "imageCountMoreThan"
          countNumber = 10
        }
        action = {
          type = "expire"
        }
      }
    ]
  })
}

resource "aws_cloudwatch_log_group" "runner" {
  name              = "/ecs/${var.name_prefix}-runner"
  retention_in_days = var.log_retention_days
}

resource "aws_cloudwatch_log_group" "dispatcher" {
  name              = "/aws/lambda/${var.name_prefix}-dispatcher"
  retention_in_days = var.log_retention_days
}

resource "aws_cloudwatch_log_group" "finalizer" {
  name              = "/aws/lambda/${var.name_prefix}-finalizer"
  retention_in_days = var.log_retention_days
}

resource "aws_ecs_cluster" "main" {
  name = var.name_prefix
}

resource "aws_iam_role" "ecs_execution" {
  name = "${var.name_prefix}-ecs-exec-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect    = "Allow"
        Principal = { Service = "ecs-tasks.amazonaws.com" }
        Action    = "sts:AssumeRole"
      }
    ]
  })
}

resource "aws_iam_role_policy_attachment" "ecs_execution" {
  role       = aws_iam_role.ecs_execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

resource "aws_ecs_task_definition" "runner" {
  family                   = "${var.name_prefix}-runner"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = var.runner_cpu
  memory                   = var.runner_memory
  execution_role_arn       = aws_iam_role.ecs_execution.arn
  # Intentionally omit task_role_arn so user code never receives AWS IAM credentials.

  volume {
    name = "tmp"
  }

  container_definitions = jsonencode([
    {
      name                   = "runner"
      image                  = "${aws_ecr_repository.runner.repository_url}:${var.runner_image_tag}"
      essential              = true
      readonlyRootFilesystem = true
      mountPoints = [
        {
          sourceVolume  = "tmp"
          containerPath = "/tmp"
          readOnly      = false
        }
      ]
      linuxParameters = {
        initProcessEnabled = true
        capabilities = {
          drop = ["ALL"]
        }
      }
      logConfiguration = {
        logDriver = "awslogs"
        options = {
          "awslogs-group"         = aws_cloudwatch_log_group.runner.name
          "awslogs-region"        = data.aws_region.current.name
          "awslogs-stream-prefix" = "runner"
        }
      }
    }
  ])
}

data "archive_file" "placeholder" {
  type        = "zip"
  output_path = "${path.module}/.terraform-placeholder-execution.zip"

  source {
    content  = "def lambda_handler(event, context):\n    return {'status': 'placeholder_not_packaged'}\n"
    filename = "placeholder.py"
  }
}

locals {
  lambda_zip_path = coalesce(var.lambda_zip_path, data.archive_file.placeholder.output_path)
  lambda_zip_hash = filebase64sha256(local.lambda_zip_path)
  use_real_code   = var.lambda_zip_path != null
}

resource "aws_iam_role" "dispatcher" {
  name = "${var.name_prefix}-dispatcher-role"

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

resource "aws_iam_role_policy" "dispatcher" {
  name = "${var.name_prefix}-dispatcher-policy"
  role = aws_iam_role.dispatcher.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.dispatcher.arn}:*"
      },
      {
        Effect   = "Allow"
        Action   = ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes"]
        Resource = var.execution_queue_arn
      },
      {
        # Re-send capacity-deferred jobs with a delay instead of consuming SQS receives.
        Effect   = "Allow"
        Action   = ["sqs:SendMessage"]
        Resource = var.execution_queue_arn
      },
      {
        Effect = "Allow"
        Action = ["dynamodb:GetItem", "dynamodb:UpdateItem", "dynamodb:Query"]
        Resource = [
          var.dynamodb_table_arn,
          "${var.dynamodb_table_arn}/index/*"
        ]
      },
      {
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject"]
        Resource = "${var.artifacts_bucket_arn}/jobs/*"
      },
      {
        Effect   = "Allow"
        Action   = ["ecs:RunTask"]
        Resource = "${aws_ecs_task_definition.runner.arn_without_revision}:*"
      },
      {
        Effect   = "Allow"
        Action   = ["iam:PassRole"]
        Resource = aws_iam_role.ecs_execution.arn
      }
    ]
  })
}

resource "aws_lambda_function" "dispatcher" {
  function_name    = "${var.name_prefix}-dispatcher"
  role             = aws_iam_role.dispatcher.arn
  runtime          = "python3.12"
  handler          = local.use_real_code ? "backend.aws.dispatcher.lambda_handler" : "placeholder.lambda_handler"
  filename         = local.lambda_zip_path
  source_code_hash = local.lambda_zip_hash
  timeout          = 30
  memory_size      = 256

  environment {
    variables = {
      SUDOSOLVER_TABLE_NAME        = var.dynamodb_table_name
      SUDOSOLVER_ARTIFACTS_BUCKET  = var.artifacts_bucket_name
      ECS_CLUSTER_ARN              = aws_ecs_cluster.main.arn
      RUNNER_TASK_DEFINITION_ARN   = aws_ecs_task_definition.runner.arn
      RUNNER_SUBNET_IDS            = join(",", var.private_subnet_ids)
      RUNNER_SECURITY_GROUP_ID     = var.runner_security_group_id
      RUNNER_CONTAINER_NAME        = "runner"
      MAX_ACTIVE_EXECUTIONS        = tostring(var.max_active_executions)
      PRESIGNED_URL_TTL_SECONDS    = "300"
      EXECUTION_QUEUE_URL          = var.execution_queue_url
      CAPACITY_RETRY_DELAY_SECONDS = tostring(var.capacity_retry_delay_seconds)
    }
  }

  depends_on = [aws_cloudwatch_log_group.dispatcher]
}

resource "aws_lambda_event_source_mapping" "execution_sqs" {
  event_source_arn                   = var.execution_queue_arn
  function_name                      = aws_lambda_function.dispatcher.arn
  batch_size                         = 5
  function_response_types            = ["ReportBatchItemFailures"]
  maximum_batching_window_in_seconds = 0
}

resource "aws_iam_role" "finalizer" {
  name = "${var.name_prefix}-finalizer-role"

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

resource "aws_iam_role_policy" "finalizer" {
  name = "${var.name_prefix}-finalizer-policy"
  role = aws_iam_role.finalizer.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.finalizer.arn}:*"
      },
      {
        Effect   = "Allow"
        Action   = ["s3:GetObject"]
        Resource = "${var.artifacts_bucket_arn}/jobs/*/results.json"
      },
      {
        # Lets S3 answer a missing results.json with 404 instead of 403, so the finalizer
        # can classify a runner that died before writing output (OOM, crash) instead of
        # reporting a storage error.
        Effect   = "Allow"
        Action   = ["s3:ListBucket"]
        Resource = var.artifacts_bucket_arn
      },
      {
        Effect   = "Allow"
        Action   = ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes"]
        Resource = var.execution_dlq_arn
      },
      {
        Effect = "Allow"
        Action = ["dynamodb:GetItem", "dynamodb:UpdateItem", "dynamodb:Query", "dynamodb:Scan"]
        Resource = [
          var.dynamodb_table_arn,
          "${var.dynamodb_table_arn}/index/*"
        ]
      }
    ]
  })
}

resource "aws_lambda_function" "finalizer" {
  function_name    = "${var.name_prefix}-finalizer"
  role             = aws_iam_role.finalizer.arn
  runtime          = "python3.12"
  handler          = local.use_real_code ? "backend.aws.finalizer.lambda_handler" : "placeholder.lambda_handler"
  filename         = local.lambda_zip_path
  source_code_hash = local.lambda_zip_hash
  timeout          = 30
  memory_size      = 256

  environment {
    variables = {
      SUDOSOLVER_TABLE_NAME       = var.dynamodb_table_name
      SUDOSOLVER_ARTIFACTS_BUCKET = var.artifacts_bucket_name
      RUNNER_CONTAINER_NAME       = "runner"
      MAX_ACTIVE_EXECUTIONS       = tostring(var.max_active_executions)
      STALE_JOB_SECONDS           = tostring(var.stale_job_seconds)
      STALE_QUEUED_JOB_SECONDS    = tostring(var.stale_queued_job_seconds)
    }
  }

  depends_on = [aws_cloudwatch_log_group.finalizer]
}

resource "aws_lambda_event_source_mapping" "execution_dead_letters" {
  count                   = local.use_real_code ? 1 : 0
  event_source_arn        = var.execution_dlq_arn
  function_name           = aws_lambda_function.finalizer.arn
  batch_size              = 5
  function_response_types = ["ReportBatchItemFailures"]
  depends_on              = [aws_iam_role_policy.finalizer]
}

resource "aws_cloudwatch_event_rule" "ecs_task_stopped" {
  name        = "${var.name_prefix}-ecs-task-stopped"
  description = "Route Fargate runner task STOPPED events to Finalizer Lambda"

  event_pattern = jsonencode({
    source      = ["aws.ecs"]
    detail-type = ["ECS Task State Change"]
    detail = {
      clusterArn = [aws_ecs_cluster.main.arn]
      lastStatus = ["STOPPED"]
    }
  })
}

resource "aws_cloudwatch_event_target" "finalizer" {
  rule = aws_cloudwatch_event_rule.ecs_task_stopped.name
  arn  = aws_lambda_function.finalizer.arn
}

resource "aws_lambda_permission" "eventbridge_finalizer" {
  statement_id  = "AllowEventBridgeEcsStopped"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.finalizer.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.ecs_task_stopped.arn
}

resource "aws_cloudwatch_event_rule" "stale_job_cleanup" {
  count               = var.enable_stale_job_cleanup ? 1 : 0
  name                = "${var.name_prefix}-stale-job-cleanup"
  description         = "Periodically recover stuck queued and running jobs and release slots"
  schedule_expression = "rate(5 minutes)"
}

resource "aws_cloudwatch_event_target" "stale_job_cleanup" {
  count = var.enable_stale_job_cleanup ? 1 : 0
  rule  = aws_cloudwatch_event_rule.stale_job_cleanup[0].name
  arn   = aws_lambda_function.finalizer.arn
}

resource "aws_lambda_permission" "stale_job_cleanup" {
  count         = var.enable_stale_job_cleanup ? 1 : 0
  statement_id  = "AllowEventBridgeStaleCleanup"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.finalizer.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.stale_job_cleanup[0].arn
}
