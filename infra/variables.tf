variable "region" {
  description = "AWS region for all resources. Must support Bedrock KB, S3 Vectors, and configured model profiles."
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
  description = "Inference profile id for the diagnosis agent. Copy from the Bedrock console."
  type        = string
}

variable "judge_model_id" {
  description = "Inference profile id for the safety judge."
  type        = string
}

variable "image_model_id" {
  description = "Inference profile id for image extraction."
  type        = string
}

variable "topic_model_id" {
  description = "Inference profile id for the text-only topic checker."
  type        = string
}

variable "rerank_enabled" {
  description = "Rerank Knowledge Base results with a Bedrock reranker before the agent sees them (RERANK_ENABLED). Off by default because var.region (eu-west-1) offers no reranker; set rerank_region when enabling. Any rerank error falls back to retrieval order."
  type        = bool
  default     = false
}

variable "rerank_model_id" {
  description = "Bedrock reranker foundation model id. Cohere Rerank 3.5 is offered in us-east-1, us-west-2, eu-central-1, ca-central-1 and ap-northeast-1; Amazon Rerank 1.0 is not offered in us-east-1."
  type        = string
  default     = "cohere.rerank-v3-5:0"

  validation {
    condition     = can(regex("^(cohere\\.rerank-v3-5:0|amazon\\.rerank-v1:0)$", var.rerank_model_id))
    error_message = "rerank_model_id must be cohere.rerank-v3-5:0 or amazon.rerank-v1:0."
  }
}

variable "rerank_region" {
  description = "Region used for the Rerank API when var.region does not offer the reranker (e.g. eu-central-1 for an eu-west-1 stack). Null uses var.region."
  type        = string
  default     = null
}

variable "langsmith_tracing" {
  description = "Send LangChain/LangGraph traces to LangSmith. On by default: add a langsmith_api_key field to the app secret (CLI, never Terraform) before the first deploy, or ECS tasks fail to start. Only the key NAME lives in Terraform."
  type        = bool
  default     = true
}

variable "langsmith_project" {
  description = "LangSmith project that receives production traces."
  type        = string
  default     = "cariq-lite"
}

variable "langsmith_endpoint" {
  description = "LangSmith API endpoint (use https://eu.api.smith.langchain.com for EU workspaces)."
  type        = string
  default     = "https://api.smith.langchain.com"
}

variable "instance_type" {
  description = "EC2 instance type for the PostgreSQL host."
  type        = string
  default     = "t3.small"
}

variable "github_repository" {
  description = "GitHub owner/repo allowed to deploy via OIDC, e.g. octocat/cariq-lite. Null skips the CI role."
  type        = string
  default     = null

  validation {
    condition     = var.github_repository == null || can(regex("^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", var.github_repository))
    error_message = "github_repository must look like owner/repo."
  }
}

variable "github_oidc_subject_ids" {
  description = "Owner and repository IDs for GitHub's immutable OIDC subject format. Null uses the legacy name-only format."
  type = object({
    owner_id      = string
    repository_id = string
  })
  default = null

  validation {
    condition = var.github_oidc_subject_ids == null ? true : (
      can(regex("^[0-9]+$", var.github_oidc_subject_ids.owner_id)) &&
      can(regex("^[0-9]+$", var.github_oidc_subject_ids.repository_id))
    )
    error_message = "github_oidc_subject_ids must contain numeric owner_id and repository_id values."
  }
}

variable "create_github_oidc_provider" {
  description = "Create the account-wide GitHub OIDC provider. Set false if the account already has one."
  type        = bool
  default     = true
}
