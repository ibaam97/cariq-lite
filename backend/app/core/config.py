from functools import lru_cache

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
    bedrock_agent_model_id: str = "eu.anthropic.claude-sonnet-4-5-20250929-v1:0"
    bedrock_judge_model_id: str | None = None
    bedrock_image_model_id: str | None = None
    bedrock_topic_model_id: str | None = None
    diagnosis_prompt_version: str = Field(default="v1", pattern=r"^v[1-9]\d*$")
    retrieval_min_score: float = Field(default=0.4, ge=0, le=1)

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


@lru_cache
def get_settings() -> Settings:
    return Settings()
