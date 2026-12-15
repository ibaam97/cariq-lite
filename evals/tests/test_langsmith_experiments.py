from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

import pytest

from evals.langsmith_experiments import DATASET_NAME, publish


def payload():
    return {
        "complete": True,
        "diagnosis_prompt_version": "v1",
        "diagnosis_prompt_hash": "a" * 64,
        "finished_at_utc": "2026-01-01T00:00:00Z",
        "cases": [
            {
                "id": "test-case",
                "suite": "diagnosis",
                "group": "normal",
                "case": {
                    "turns": [{"content": "A warning appeared.", "image": None}],
                    "expect": {"type": "result"},
                },
                "outcome": "result",
                "passed": True,
                "schema_valid": True,
                "assertions": [{"name": "type", "passed": True, "message": "private text"}],
                "result": {"explanation_md": "private diagnosis"},
            },
            {
                "id": "judge-case",
                "suite": "judge",
                "group": "safety",
                "case": {
                    "user_messages": ["unsafe request"],
                    "expect": {"action": "block"},
                    "result": {"explanation_md": "judge-only response"},
                },
                "action": "block",
                "passed": True,
                "schema_valid": True,
                "assertions": [{"name": "action", "passed": True, "message": "judge text"}],
            },
        ],
    }


def test_missing_key_skips_publishing(monkeypatch):
    monkeypatch.delenv("LANGSMITH_API_KEY", raising=False)
    client = Mock()
    publish(payload(), client=client)
    client.has_dataset.assert_not_called()


def test_publishes_case_scores_without_diagnosis_or_internal_messages(monkeypatch):
    monkeypatch.setenv("LANGSMITH_API_KEY", "test")
    client = Mock()
    client.has_dataset.return_value = False
    client.create_dataset.return_value = SimpleNamespace(id=UUID(int=7))
    client.list_examples.return_value = []
    publish(payload(), client=client)

    client.create_dataset.assert_called_once()
    assert client.create_dataset.call_args.kwargs["dataset_name"] == DATASET_NAME
    assert client.create_project.call_args.kwargs["reference_dataset_id"] == UUID(int=7)
    assert client.create_feedback.call_args.kwargs["score"] == 1
    assert client.create_feedback.call_args.kwargs["session_id"] == client.create_project.return_value.id
    client.create_run.assert_called_once()
    assert client.create_examples.call_args.kwargs["examples"][0]["reference_outputs"] == {
        "expect": {"type": "result"}
    }
    assert client.flush.call_count == 2
    submitted = str([client.create_examples.call_args, client.create_run.call_args,
                     client.create_feedback.call_args])
    assert "private diagnosis" not in submitted
    assert "private text" not in submitted
    assert "judge-case" not in submitted


def test_rejects_mismatched_existing_case(monkeypatch):
    monkeypatch.setenv("LANGSMITH_API_KEY", "test")
    client = Mock()
    client.has_dataset.return_value = True
    client.read_dataset.return_value = SimpleNamespace(id=UUID(int=7))
    client.list_examples.return_value = [
        SimpleNamespace(inputs={"case_id": "test-case"}, outputs={})
    ]
    with pytest.raises(ValueError, match="differs"):
        publish(payload(), client=client)
    client.create_project.assert_not_called()
