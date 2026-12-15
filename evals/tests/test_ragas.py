import pytest

pytest.importorskip("ragas")

from langchain_core.language_models.fake_chat_models import FakeListChatModel

from evals import run, run_ragas
from evals.case_models import GraphCase


@pytest.mark.asyncio
async def test_scores_use_bedrock_boundary_and_log_each_judge_call(monkeypatch):
    from app.core import llm_provider

    responses = [
        '{"statements":["The warning is amber."]}',
        '{"statements":[{"statement":"The warning is amber.","reason":"Supported.","verdict":1}]}',
        '{"reason":"Useful.","verdict":1}',
    ]
    model = FakeListChatModel(responses=responses)

    class Provider:
        def create_chat_model(self, **kwargs):
            assert kwargs["model_id"]
            return model

    calls = []

    async def collect(self, **kwargs):
        calls.append(kwargs)
        self.calls.append(kwargs)

    monkeypatch.setattr(llm_provider, "get_llm_provider", lambda: Provider())
    monkeypatch.setattr(run.LLMCollector, "__call__", collect)
    case = GraphCase.model_validate({
        "id": "test-ragas",
        "group": "normal",
        "car": "manual",
        "turns": [{"content": "What is the warning?"}],
        "expect": {"type": "result"},
    })
    result = await run_ragas.score_case(
        case,
        {"result": {"explanation_md": "The warning is amber."}},
        ["The warning is amber."],
        {"user_id": "00000000-0000-0000-0000-000000000001"},
        None,
    )
    assert result["faithfulness"] == pytest.approx(1)
    assert result["context_precision"] == pytest.approx(1)
    assert [call["node"] for call in calls] == [
        "ragas_faithfulness", "ragas_faithfulness", "ragas_context_precision"
    ]
    assert all(len(call["prompt_hash"]) == 64 for call in calls)
    assert "The warning is amber." not in str(result)
