output "execution_queue_url" {
  value = aws_sqs_queue.execution.url
}

output "execution_queue_arn" {
  value = aws_sqs_queue.execution.arn
}

output "execution_dlq_arn" {
  value = aws_sqs_queue.execution_dlq.arn
}
