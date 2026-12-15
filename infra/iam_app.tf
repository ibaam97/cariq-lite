# Permissions for the API process. This standalone policy is attached to the
# ECS task role in stage 7. Access is limited to configured models, this KB, and
# the manuals/images prefixes in the uploads bucket.
locals {
  llm_profile_ids = toset([
    var.agent_model_id,
    var.judge_model_id,
    var.image_model_id,
    var.topic_model_id,
  ])
  llm_model_ids = toset([
    for id in local.llm_profile_ids :
    replace(id, "/^(eu|us|apac|global)\\./", "")
  ])
  rerank_region = coalesce(var.rerank_region, var.region)
}

data "aws_iam_policy_document" "app" {
  statement {
    sid     = "InvokeInferenceProfiles"
    effect  = "Allow"
    actions = ["bedrock:InvokeModel"]
    resources = [
      for id in local.llm_profile_ids :
      "arn:aws:bedrock:${var.region}:${local.account_id}:inference-profile/${id}"
    ]
  }

  statement {
    sid     = "InvokeUnderlyingModels"
    effect  = "Allow"
    actions = ["bedrock:InvokeModel"]
    # Geo inference profiles may route to any Region in their geography.
    resources = [
      for id in local.llm_model_ids :
      "arn:aws:bedrock:*::foundation-model/${id}"
    ]
  }

  dynamic "statement" {
    for_each = var.rerank_enabled ? [1] : []
    content {
      sid     = "RerankInvokeModel"
      effect  = "Allow"
      actions = ["bedrock:InvokeModel"]
      resources = [
        "arn:aws:bedrock:${local.rerank_region}::foundation-model/${var.rerank_model_id}",
      ]
    }
  }

  dynamic "statement" {
    for_each = var.rerank_enabled ? [1] : []
    content {
      sid     = "Rerank"
      effect  = "Allow"
      actions = ["bedrock:Rerank"]
      # bedrock:Rerank has no resource type; the model is scoped by RerankInvokeModel.
      resources = ["*"]
    }
  }

  statement {
    sid    = "KnowledgeBase"
    effect = "Allow"
    actions = [
      "bedrock:Retrieve",
      "bedrock:StartIngestionJob",
      "bedrock:GetIngestionJob",
      "bedrock:GetKnowledgeBaseDocuments",
    ]
    resources = [aws_bedrockagent_knowledge_base.manuals.arn]
  }

  statement {
    sid     = "UploadsObjects"
    effect  = "Allow"
    actions = ["s3:PutObject", "s3:GetObject", "s3:DeleteObject"]
    resources = [
      "${aws_s3_bucket.uploads.arn}/manuals/*",
      "${aws_s3_bucket.uploads.arn}/images/*",
    ]
  }
}

resource "aws_iam_policy" "app" {
  name        = "${var.name_prefix}-app"
  description = "CarIQ Lite API: Bedrock models + KB + uploads bucket prefixes"
  policy      = data.aws_iam_policy_document.app.json
}
