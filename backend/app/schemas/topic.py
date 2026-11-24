from pydantic import BaseModel, ConfigDict, Field


class TopicVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid")

    on_topic: bool = Field(strict=True)
