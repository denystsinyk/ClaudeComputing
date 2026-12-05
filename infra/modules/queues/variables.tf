variable "name_prefix" {
  type        = string
  description = "Resource name prefix, e.g. sudosolver-dev"
}

variable "execution_visibility_timeout_seconds" {
  type        = number
  default     = 60
  description = "Visibility timeout for the execution SQS queue (at least 2x Dispatcher Lambda timeout)"
}

variable "generation_visibility_timeout_seconds" {
  type        = number
  default     = 360
  description = "Visibility timeout for the generation SQS queue"
}
