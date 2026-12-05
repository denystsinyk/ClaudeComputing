terraform {
  required_version = ">= 1.10.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.80"
    }
  }
}

resource "aws_sqs_queue" "execution_dlq" {
  name                      = "${var.name_prefix}-execution-dlq"
  message_retention_seconds = 1209600
}

resource "aws_sqs_queue" "execution" {
  name                       = "${var.name_prefix}-execution"
  visibility_timeout_seconds = var.execution_visibility_timeout_seconds
  message_retention_seconds  = 86400
  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.execution_dlq.arn
    maxReceiveCount     = 3
  })
}

resource "aws_sqs_queue" "generation_dlq" {
  name                      = "${var.name_prefix}-generation-dlq"
  message_retention_seconds = 1209600
}

resource "aws_sqs_queue" "generation" {
  name                       = "${var.name_prefix}-generation"
  visibility_timeout_seconds = var.generation_visibility_timeout_seconds
  message_retention_seconds  = 86400
  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.generation_dlq.arn
    maxReceiveCount     = 3
  })
}
