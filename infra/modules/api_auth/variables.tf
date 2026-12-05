variable "name_prefix" {
  type = string
}

variable "dynamodb_table_name" {
  type = string
}

variable "dynamodb_table_arn" {
  type = string
}

variable "artifacts_bucket_name" {
  type = string
}

variable "artifacts_bucket_arn" {
  type = string
}

variable "execution_queue_url" {
  type = string
}

variable "execution_queue_arn" {
  type = string
}

variable "generation_queue_url" {
  type = string
}

variable "generation_queue_arn" {
  type = string
}

variable "ssm_user_keys_arn_pattern" {
  type = string
}

variable "cors_allow_origins" {
  type = list(string)
}

variable "log_retention_days" {
  type    = number
  default = 14
}

variable "api_lambda_zip_path" {
  type    = string
  default = null
}

variable "api_lambda_handler" {
  type    = string
  default = "backend.aws.api.lambda_handler"
}

variable "generation_lambda_zip_path" {
  type    = string
  default = null
}

variable "generation_lambda_handler" {
  type    = string
  default = "services.generator.aws.lambda_handler"
}
