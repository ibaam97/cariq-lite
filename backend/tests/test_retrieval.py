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
            "filter": {"equals": {"key": "car_id", "value": str(car_id)}},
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


def _kb_result(document_id, *, text="passage"):
    """The shape Bedrock's managed search returns."""
    return {
        "content": {"text": text},
        "score": 0.8,
        "metadata": {
            "_chunk_id": "kb-chunk",
            "_excerpt_page_number": 4.0,
            "_source_uri": "https://bucket.s3.amazonaws.com/manuals/a.pdf",
            "document_id": str(document_id),
        },
        "location": {
            "s3Location": {"uri": "https://bucket.s3.amazonaws.com/manuals/a.pdf"}
        },
    }


async def _search(monkeypatch, documents, results):
    async def ready_documents(*_args):
        return documents

    client = Mock()
    client.retrieve.return_value = {"retrievalResults": results}
    monkeypatch.setattr(retrieval, "_ready_documents", ready_documents)
    monkeypatch.setattr(retrieval, "bedrock_runtime_client", client)
    monkeypatch.setattr(
        retrieval,
        "settings",
        SimpleNamespace(s3_uploads_bucket="bucket", kb_id="kb", kb_search_type="managed"),
    )
    return await retrieval.search_manual(
        "oil light", car_id=uuid4(), min_score=0.4, user_id=uuid4()
    )


@pytest.mark.asyncio
async def test_managed_search_result_keeps_manual_name_and_page(monkeypatch):
    document = SimpleNamespace(id=uuid4(), s3_key="manuals/a.pdf", filename="Corolla.pdf")

    chunks = await _search(monkeypatch, [document], [_kb_result(document.id)])

    assert [(c.filename, c.page, c.document_id, c.kb_chunk_id) for c in chunks] == [
        ("Corolla.pdf", 4, str(document.id), "kb-chunk")
    ]


@pytest.mark.asyncio
async def test_vector_search_result_still_matches_by_s3_uri(monkeypatch):
    document = SimpleNamespace(id=uuid4(), s3_key="manuals/a.pdf", filename="Corolla.pdf")
    result = {
        "content": {"text": "passage"},
        "score": 0.8,
        "metadata": {
            "x-amz-bedrock-kb-chunk-id": "kb-chunk",
            "x-amz-bedrock-kb-document-page-number": 7.0,
        },
        "location": {"s3Location": {"uri": "s3://bucket/manuals/a.pdf"}},
    }

    chunks = await _search(monkeypatch, [document], [result])

    assert [(c.filename, c.page) for c in chunks] == [("Corolla.pdf", 7)]


@pytest.mark.asyncio
async def test_result_from_a_manual_that_is_not_ready_stays_unnamed(monkeypatch):
    document = SimpleNamespace(id=uuid4(), s3_key="manuals/b.pdf", filename="Corolla.pdf")

    chunks = await _search(monkeypatch, [document], [_kb_result(uuid4())])

    assert [(c.filename, c.document_id) for c in chunks] == [("Unknown manual", "")]
