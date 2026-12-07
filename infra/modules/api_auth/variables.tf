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

variable "max_queued_jobs" {
  type = number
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

variable "api_throttling_burst_limit" {
  type        = number
  default     = 20
  description = "API Gateway stage burst limit across all routes."
}

variable "api_throttling_rate_limit" {
  type        = number
  default     = 10
  description = "API Gateway stage steady-state requests per second across all routes."
}
