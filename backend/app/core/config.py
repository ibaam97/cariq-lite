from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str
    jwt_secret: SecretStr
    aws_region: str = "eu-west-1"
    aws_profile: str | None = None
    s3_uploads_bucket: str | None = None
    kb_id: str | None = None
    kb_data_source_id: str | None = None

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


@lru_cache
def get_settings() -> Settings:
    return Settings()
