data "aws_caller_identity" "current" {}

locals {
  account_id = data.aws_caller_identity.current.account_id

  # S3 bucket names are global; suffix with account id to avoid collisions.
  uploads_bucket_name = "${var.name_prefix}-uploads-${local.account_id}"

  embedding_model_arn = "arn:aws:bedrock:${var.region}::foundation-model/${var.embedding_model_id}"
}
