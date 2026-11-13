variable "region" {
  description = "AWS region for all resources. Must support Bedrock KB + S3 Vectors + chosen Claude models."
  type        = string
  default     = "eu-west-1"
}

variable "name_prefix" {
  description = "Prefix for every resource name. Keeps the Terraform stack separate from dev- console resources."
  type        = string
  default     = "cariq-lite"

  validation {
    condition     = can(regex("^[a-z0-9-]{3,20}$", var.name_prefix))
    error_message = "name_prefix must be 3-20 chars of lowercase letters, digits or hyphens (S3-safe)."
  }
}

variable "budget_limit_usd" {
  description = "Monthly cost budget in USD. Alerts fire at 50%, 80% and 100% (forecast)."
  type        = number
  default     = 30
}

variable "budget_alert_email" {
  description = "Email address that receives budget alerts. Set in terraform.tfvars (gitignored)."
  type        = string
}

variable "embedding_model_id" {
  description = "Bedrock embedding model used by the Knowledge Base."
  type        = string
  default     = "amazon.titan-embed-text-v2:0"
}

variable "embedding_dimensions" {
  description = "Vector dimension; must match the embedding model (Titan V2 = 1024)."
  type        = number
  default     = 1024
}

variable "chunk_max_tokens" {
  description = "Fixed-size chunk length in tokens. Tuned via evals (stage 5)."
  type        = number
  default     = 400
}

variable "chunk_overlap_pct" {
  description = "Overlap between consecutive chunks, percent."
  type        = number
  default     = 20
}

variable "agent_model_id" {
  description = "Inference profile id for the agent + vision model (e.g. eu.anthropic.claude-...). Copy from the Bedrock console."
  type        = string
}

variable "judge_model_id" {
  description = "Inference profile id for the safety judge (different tier from the agent)."
  type        = string
}
