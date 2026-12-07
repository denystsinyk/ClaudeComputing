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

variable "execution_queue_arn" {
  type = string
}

variable "execution_queue_url" {
  type        = string
  description = "Execution queue URL; the dispatcher re-sends capacity-deferred jobs here with a delay."
}

variable "capacity_retry_delay_seconds" {
  type        = number
  default     = 20
  description = "Delay before a job that found no free execution slot is retried."
}

variable "execution_dlq_arn" {
  type = string
}

variable "private_subnet_ids" {
  type = list(string)
}

variable "runner_security_group_id" {
  type = string
}

variable "runner_image_tag" {
  type        = string
  default     = "latest"
  description = "Docker image tag pushed to ECR for Fargate execution tasks"
}

variable "runner_cpu" {
  type    = string
  default = "512"
}

variable "runner_memory" {
  type    = string
  default = "1024"
}

variable "max_active_executions" {
  type    = number
  default = 4
}

variable "stale_job_seconds" {
  type    = number
  default = 180
}

variable "stale_queued_job_seconds" {
  type    = number
  default = 600
}

variable "enable_stale_job_cleanup" {
  type    = bool
  default = true
}

variable "log_retention_days" {
  type    = number
  default = 14
}

variable "force_destroy_ecr" {
  type    = bool
  default = true
}

variable "lambda_zip_path" {
  type        = string
  default     = null
  description = "Optional prebuilt Lambda zip containing backend/ package; uses placeholder when null"
}
