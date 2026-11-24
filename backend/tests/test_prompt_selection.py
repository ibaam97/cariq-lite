import hashlib
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from pydantic import ValidationError

from app.agent import prompts
from app.agent.graph import build_graph
from app.core.config import Settings, get_settings
from app.schemas.judge import JudgeVerdict
from app.schemas.topic import TopicVerdict


def _prompt_copy(tmp_path, monkeypatch):
    template = prompts.DIAGNOSIS_PROMPT.template + "\nTest-only version marker.\n"
    (tmp_path / "diagnosis_v99.md").write_text(template, encoding="utf-8")
    monkeypatch.setattr(prompts, "PROMPT_ROOT", tmp_path)
    return template


def test_prompt_version_is_configurable_and_validated(monkeypatch):
    monkeypatch.setenv("DIAGNOSIS_PROMPT_VERSION", "v99")
    settings = Settings(
        _env_file=None, database_url="sqlite+aiosqlite://", jwt_secret="test"
    )
    assert settings.diagnosis_prompt_version == "v99"
    monkeypatch.setenv("DIAGNOSIS_PROMPT_VERSION", "../diagnosis_v1")
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None, database_url="sqlite+aiosqlite://", jwt_secret="test"
        )


def test_versioned_prompt_reuses_placeholder_contract(tmp_path, monkeypatch):
    template = _prompt_copy(tmp_path, monkeypatch)
    prompt = prompts.load_diagnosis_prompt("v99")

    assert prompt.version == "v99"
    assert prompt.sha256 == hashlib.sha256(template.encode("utf-8")).hexdigest()
    assert prompt.placeholders == prompts.DIAGNOSIS_PROMPT.placeholders
    with pytest.raises(ValueError):
        prompts.load_diagnosis_prompt("../v99")

    (tmp_path / "diagnosis_v99.md").write_text(
        template.replace("{{car}}", ""), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="must contain"):
        prompts.load_diagnosis_prompt("v99")


@pytest.mark.asyncio
async def test_graph_uses_requested_prompt_for_model_and_telemetry(
    tmp_path, monkeypatch
):
    template = _prompt_copy(tmp_path, monkeypatch)
    expected_hash = hashlib.sha256(template.encode("utf-8")).hexdigest()

    class Model:
        def bind_tools(self, *_args, **_kwargs):
            return self

        async def ainvoke(self, messages):
            assert "Test-only version marker." in messages[0].content
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "ask_user",
                        "args": {"question": "When does the warning appear?"},
                        "id": "question",
                        "type": "tool_call",
                    }
                ],
            )

    async def judge(**_kwargs):
        return JudgeVerdict(verdict="pass", reason="No issue.")

    async def topic_checker(**_kwargs):
        return TopicVerdict(on_topic=True)

    logged = []
    graph = build_graph(
        model_factory=Model, safety_judge=judge, topic_checker=topic_checker
    )
    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="A warning appeared.")], "steps": 0},
        config={
            "configurable": {
                "car_id": str(uuid4()),
                "user_id": str(uuid4()),
                "diagnosis_prompt_version": "v99",
                "diagnosis_prompt_hash": expected_hash,
                "llm_logger": lambda **values: logged.append(values),
            }
        },
    )

    assert result["outcome"] == "question"
    assert logged[0]["prompt_version"] == "v99"
    assert logged[0]["prompt_hash"] == expected_hash
    assert get_settings().diagnosis_prompt_version == "v1"


def test_each_stage_uses_its_configured_model_id(monkeypatch):
    from app.agent import graph, image, judge, topic

    settings = get_settings()
    monkeypatch.setattr(settings, "bedrock_agent_model_id", "agent-model")
    monkeypatch.setattr(settings, "bedrock_judge_model_id", "judge-model")
    monkeypatch.setattr(settings, "bedrock_image_model_id", "image-model")
    monkeypatch.setattr(settings, "bedrock_topic_model_id", "topic-model")
    calls = []

    class FakeProvider:
        def create_chat_model(self, **kwargs):
            calls.append(kwargs)
            return object()

    for module in (graph, image, judge, topic):
        monkeypatch.setattr(module, "get_llm_provider", lambda: FakeProvider())
        module._make_model()

    assert [call["model_id"] for call in calls] == [
        "agent-model", "image-model", "judge-model", "topic-model"
    ]

def test_bedrock_provider_uses_configured_aws_profile(monkeypatch):
    from app.core import llm_provider

    settings = get_settings()
    monkeypatch.setattr(settings, "aws_profile", "development-profile")
    monkeypatch.setattr(settings, "aws_region", "us-east-1")
    calls = []
    monkeypatch.setattr(
        llm_provider,
        "ChatBedrockConverse",
        lambda **kwargs: calls.append(kwargs) or object(),
    )

    llm_provider.BedrockLLMProvider().create_chat_model(
        model_id="us.deepseek.r1-v1:0", temperature=0, max_tokens=512
    )

    assert calls == [
        {
            "model": "us.deepseek.r1-v1:0",
            "region_name": "us-east-1",
            "credentials_profile_name": "development-profile",
            "temperature": 0,
            "max_tokens": 512,
        }
    ]
