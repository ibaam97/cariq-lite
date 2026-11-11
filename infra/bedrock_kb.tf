# Managed RAG: S3 (manuals/) -> chunk -> Titan V2 embeddings -> S3 Vectors.
# Retrieval is scoped per car at query time via the car_id metadata attribute
# written in each manual's .metadata.json sidecar.

resource "aws_s3vectors_vector_bucket" "kb" {
  vector_bucket_name = "${var.name_prefix}-vectors-${local.account_id}"
  force_destroy      = true

  encryption_configuration {
    sse_type = "AES256"
  }
}

resource "aws_s3vectors_index" "kb" {
  vector_bucket_name = aws_s3vectors_vector_bucket.kb.vector_bucket_name
  index_name         = "${var.name_prefix}-manuals"
  data_type          = "float32"
  dimension          = var.embedding_dimensions
  distance_metric    = "cosine"

  encryption_configuration {
    sse_type = "AES256"
  }

  # Bedrock stores chunk text + system metadata on each vector. Keep them
  # non-filterable so they don't count against the filterable-metadata size
  # limit; car_id/user_id/document_id stay filterable.
  metadata_configuration {
    non_filterable_metadata_keys = ["AMAZON_BEDROCK_TEXT", "AMAZON_BEDROCK_METADATA"]
  }
}

resource "aws_bedrockagent_knowledge_base" "manuals" {
  name     = "${var.name_prefix}-kb"
  role_arn = aws_iam_role.kb.arn

  knowledge_base_configuration {
    type = "VECTOR"

    vector_knowledge_base_configuration {
      embedding_model_arn = local.embedding_model_arn

      embedding_model_configuration {
        bedrock_embedding_model_configuration {
          dimensions          = var.embedding_dimensions
          embedding_data_type = "FLOAT32"
        }
      }
    }
  }

  storage_configuration {
    type = "S3_VECTORS"

    s3_vectors_configuration {
      index_arn = aws_s3vectors_index.kb.index_arn
    }
  }

  depends_on = [aws_iam_role_policy.kb]
}

resource "aws_bedrockagent_data_source" "manuals" {
  name              = "${var.name_prefix}-manuals"
  knowledge_base_id = aws_bedrockagent_knowledge_base.manuals.id

  # On destroy, don't fail if the vectors are already gone.
  data_deletion_policy = "DELETE"

  data_source_configuration {
    type = "S3"

    s3_configuration {
      bucket_arn         = aws_s3_bucket.uploads.arn
      inclusion_prefixes = ["manuals/"] # never ingest chat images
    }
  }

  vector_ingestion_configuration {
    chunking_configuration {
      chunking_strategy = "FIXED_SIZE"

      fixed_size_chunking_configuration {
        max_tokens         = var.chunk_max_tokens
        overlap_percentage = var.chunk_overlap_pct
      }
    }
  }
}
