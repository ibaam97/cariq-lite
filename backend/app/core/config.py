from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str
    jwt_secret: SecretStr
    aws_region: str = "eu-west-1"
    aws_profile: str | None = None
    s3_uploads_bucket: str | None = None
    kb_id: str | None = None
    kb_data_source_id: str | None = None
    # "vector" for vector-store KBs (Terraform); "managed" for Bedrock-managed KBs.
    kb_search_type: Literal["vector", "managed"] = "vector"
    bedrock_agent_model_id: str = "eu.anthropic.claude-sonnet-4-6"
    bedrock_judge_model_id: str | None = None
    bedrock_image_model_id: str | None = None
    bedrock_topic_model_id: str | None = None
    # Cheap model for compressing older chat turns; falls back to topic, then judge.
    bedrock_summary_model_id: str | None = None
    diagnosis_prompt_version: str = Field(default="v1", pattern=r"^v[1-9]\d*$")
    retrieval_min_score: float = Field(default=0.4, ge=0, le=1)
    # Agent context budget: user/assistant turn pairs kept verbatim; older turns
    # are folded into one stored summary.
    history_keep_turns: int = Field(default=3, ge=1, le=6)
    rerank_enabled: bool = False
    rerank_model_id: str = "cohere.rerank-v3-5:0"
    # Rerank is not offered in every Bedrock region; call it elsewhere if needed.
    rerank_region: str | None = None
    # Stage 9: background reconciliation of pending KB ingestion jobs.
    reconcile_enabled: bool = False
    reconcile_interval_seconds: int = Field(default=60, ge=10, le=3600)

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


@lru_cache
def get_settings() -> Settings:
    return Settings()
