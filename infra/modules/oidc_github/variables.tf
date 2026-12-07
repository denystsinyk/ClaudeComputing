variable "name_prefix" {
  type = string
}

variable "github_repo" {
  type        = string
  default     = "denystsinyk/ClaudeComputing"
  description = "GitHub owner/repo allowed to assume OIDC roles"
}

variable "create_oidc_provider" {
  type        = bool
  default     = true
  description = "Set false if the AWS account already has an OIDC provider for token.actions.githubusercontent.com"
}

variable "ecr_repository_arn" {
  type = string
}

variable "github_oidc_subject_prefix" {
  type        = string
  default     = ""
  description = "Immutable OIDC subject prefix (repo:<owner>@<id>/<repo>@<id>), trusted alongside the legacy repo:<owner>/<repo> form. Empty trusts only the legacy form."
}
