from functools import lru_cache
from typing import Protocol

from langchain_aws import ChatBedrockConverse
from langchain_core.language_models.chat_models import BaseChatModel

from app.core.config import get_settings


class LLMProvider(Protocol):
    def create_chat_model(
        self, *, model_id: str, temperature: float, max_tokens: int
    ) -> BaseChatModel: ...


class BedrockLLMProvider:
    def create_chat_model(
        self, *, model_id: str, temperature: float, max_tokens: int
    ) -> BaseChatModel:
        settings = get_settings()
        return ChatBedrockConverse(
            model=model_id,
            region_name=settings.aws_region,
            credentials_profile_name=settings.aws_profile or None,
            temperature=temperature,
            max_tokens=max_tokens,
        )


@lru_cache
def get_llm_provider() -> LLMProvider:
    return BedrockLLMProvider()
