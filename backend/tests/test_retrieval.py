from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from app.agent import retrieval


@pytest.mark.asyncio
@pytest.mark.parametrize("search_type", ["vector", "managed"])
async def test_search_manual_uses_configured_kb_search_type(monkeypatch, search_type):
    car_id = uuid4()
    document = SimpleNamespace(id=uuid4(), s3_key="manuals/a.pdf", filename="a.pdf")

    async def ready_documents(*_args):
        return [document]

    client = Mock()
    client.retrieve.return_value = {"retrievalResults": []}
    monkeypatch.setattr(retrieval, "_ready_documents", ready_documents)
    monkeypatch.setattr(retrieval, "bedrock_runtime_client", client)
    monkeypatch.setattr(
        retrieval,
        "settings",
        SimpleNamespace(
            s3_uploads_bucket="bucket", kb_id="kb", kb_search_type=search_type
        ),
    )

    await retrieval.search_manual("oil light", car_id=car_id, min_score=0.4, user_id=uuid4())

    config = client.retrieve.call_args.kwargs["retrievalConfiguration"]
    assert config == {
        f"{search_type}SearchConfiguration": {
            "numberOfResults": 10,
            "filter": {
                "andAll": [
                    {"equals": {"key": "car_id", "value": str(car_id)}},
                    {"in": {"key": "document_id", "value": [str(document.id)]}},
                ]
            },
        }
    }


@pytest.mark.asyncio
async def test_eval_retrieval_disables_aws_sdk_retries(monkeypatch):
    async def ready_documents(*_args):
        return [SimpleNamespace(id=uuid4(), s3_key="manuals/a.pdf", filename="a.pdf")]

    client = Mock()
    client.retrieve.return_value = {"retrievalResults": []}
    session = Mock()
    session.client.return_value = client
    monkeypatch.setattr(retrieval, "_ready_documents", ready_documents)
    monkeypatch.setattr(retrieval, "aws_session", session)
    monkeypatch.setattr(
        retrieval, "settings",
        SimpleNamespace(s3_uploads_bucket="bucket", kb_id="kb", kb_search_type="vector"),
    )

    await retrieval.search_manual(
        "oil light", car_id=uuid4(), min_score=0.4, user_id=uuid4(),
        fail_fast_aws=True,
    )

    assert session.client.call_args.kwargs["config"].retries["total_max_attempts"] == 1
    client.retrieve.assert_called_once()
