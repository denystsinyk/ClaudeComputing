variable "name_prefix" {
  type        = string
  description = "Resource name prefix, e.g. sudosolver-dev"
}

variable "artifacts_bucket_arn" {
  type        = string
  description = "Artifacts bucket ARN; the S3 endpoint policy only allows runner job objects in it"
}

variable "aws_region" {
  type        = string
  description = "AWS region for VPC endpoint service names"
}

variable "vpc_cidr" {
  type        = string
  default     = "10.20.0.0/16"
  description = "CIDR block for the isolated execution VPC"
}

variable "availability_zones" {
  type        = list(string)
  default     = ["us-east-1a", "us-east-1b"]
  description = "Availability zones for private subnets"
}

variable "enable_vpc_endpoints" {
  type        = bool
  default     = true
  description = "Provision ECR and CloudWatch Logs interface endpoints for private Fargate pulls"
}

variable "single_az_endpoints" {
  type        = bool
  default     = true
  description = "Place interface endpoints in one AZ to halve hourly VPC endpoint charges in dev"
}
