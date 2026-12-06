variable "name_prefix" {
  type        = string
  description = "Resource name prefix, e.g. sudosolver-dev"
}

variable "dynamodb_table_name" {
  type        = string
  default     = "SudoSolver"
  description = "Single-table DynamoDB table name"
}

variable "force_destroy_buckets" {
  type        = bool
  default     = true
  description = "Allow terraform destroy to delete non-empty dev S3 buckets"
}

variable "job_artifact_retention_days" {
  type        = number
  default     = 7
  description = "Lifecycle expiration in days for ephemeral jobs/* objects"
}
