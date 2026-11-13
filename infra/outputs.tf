output "uploads_bucket_name" {
  description = "S3 bucket for manuals and chat images. Set as S3_UPLOADS_BUCKET in the API env."
  value       = aws_s3_bucket.uploads.bucket
}

output "uploads_bucket_arn" {
  description = "Used by IAM policies in later stages."
  value       = aws_s3_bucket.uploads.arn
}

output "region" {
  value = var.region
}

output "knowledge_base_id" {
  description = "Set as KB_ID in the API env."
  value       = aws_bedrockagent_knowledge_base.manuals.id
}

output "knowledge_base_arn" {
  description = "Used by the app IAM policy in stage 3."
  value       = aws_bedrockagent_knowledge_base.manuals.arn
}

output "kb_data_source_id" {
  description = "Set as KB_DATA_SOURCE_ID in the API env."
  value       = aws_bedrockagent_data_source.manuals.data_source_id
}

output "app_policy_arn" {
  description = "Attached to the EC2 instance role in stage 7."
  value       = aws_iam_policy.app.arn
}
