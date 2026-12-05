output "dynamodb_table_name" {
  value = aws_dynamodb_table.sudosolver.name
}

output "dynamodb_table_arn" {
  value = aws_dynamodb_table.sudosolver.arn
}

output "artifacts_bucket_name" {
  value = aws_s3_bucket.artifacts.bucket
}

output "artifacts_bucket_arn" {
  value = aws_s3_bucket.artifacts.arn
}

output "ssm_user_keys_arn_pattern" {
  value = "arn:aws:ssm:${data.aws_region.current.name}:${data.aws_caller_identity.current.account_id}:parameter/sudosolver/users/*"
}
