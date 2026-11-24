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
  description = "Attached to the ECS API task role."
  value       = aws_iam_policy.app.arn
}

output "app_url" {
  description = "The single public URL (frontend + /api)."
  value       = "https://${aws_cloudfront_distribution.app.domain_name}"
}

output "frontend_bucket_name" {
  value = aws_s3_bucket.frontend.bucket
}

output "cloudfront_distribution_id" {
  description = "For cache invalidation after deploying the frontend."
  value       = aws_cloudfront_distribution.app.id
}

output "ecr_repository_url" {
  description = "Push immutable API release images to this ECR repository."
  value       = aws_ecr_repository.api.repository_url
}

output "ecs_cluster_name" {
  value = aws_ecs_cluster.api.name
}

output "ecs_service_name" {
  value = aws_ecs_service.api.name
}

output "task_definition_family" {
  value = aws_ecs_task_definition.api.family
}

output "api_task_role_arn" {
  description = "PassRole scope for the API's ECS task role."
  value       = aws_iam_role.api_task.arn
}

output "api_execution_role_arn" {
  description = "PassRole scope for the API's ECS execution role."
  value       = aws_iam_role.api_execution.arn
}

output "database_instance_id" {
  description = "PostgreSQL host EC2 instance ID; use it for SSM Session Manager."
  value       = aws_instance.database.id
}

output "database_private_ip" {
  description = "Private address for the API's PostgreSQL connection string."
  value       = aws_instance.database.private_ip
}

output "load_balancer_dns_name" {
  description = "ALB origin hostname used by CloudFront."
  value       = aws_lb.api.dns_name
}

output "app_secret_name" {
  description = "Secrets Manager container name; set its value after apply."
  value       = aws_secretsmanager_secret.app.name
}

output "log_group_name" {
  description = "CloudWatch log group used by the API and database containers."
  value       = aws_cloudwatch_log_group.app.name
}

output "github_deploy_role_arn" {
  description = "Set as the AWS_DEPLOY_ROLE_ARN GitHub variable. Null when github_repository is unset."
  value       = local.github_ci_enabled ? aws_iam_role.github_deploy[0].arn : null
}
