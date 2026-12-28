from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from botocore.exceptions import ClientError

from app.agent import retrieval
from app.agent.retrieval import SourceChunk


def chunk(index: int, score: float) -> SourceChunk:
    return SourceChunk(
        kb_chunk_id=f"chunk-{index}",
        document_id="doc",
        filename="manual.pdf",
        page=index,
        text=f"passage {index}",
        score=score,
    )


def retrieve_response(count: int) -> dict:
    return {
        "retrievalResults": [
            {
                "content": {"text": f"passage {index}"},
                "score": 0.9 - index / 100,
                "metadata": {"x-amz-bedrock-kb-chunk-id": f"chunk-{index}"},
                "location": {"s3Location": {"uri": "s3://bucket/manuals/a.pdf"}},
            }
            for index in range(count)
        ]
    }


def settings(**overrides):
    values = {
        "s3_uploads_bucket": "bucket",
        "kb_id": "kb",
        "kb_search_type": "vector",
        "aws_region": "us-east-1",
        "rerank_enabled": True,
        "rerank_model_id": "cohere.rerank-v3-5:0",
        "rerank_region": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


@pytest.fixture
def ready(monkeypatch):
    async def ready_documents(*_args):
        return [SimpleNamespace(id=uuid4(), s3_key="manuals/a.pdf", filename="a.pdf")]

    monkeypatch.setattr(retrieval, "_ready_documents", ready_documents)


@pytest.mark.asyncio
async def test_rerank_reorders_and_keeps_top_four_with_scores(monkeypatch):
    client = Mock()
    client.rerank.return_value = {
        "results": [
            {"index": 5, "relevanceScore": 0.98},
            {"index": 0, "relevanceScore": 0.7},
            {"index": 7, "relevanceScore": 0.4},
            {"index": 2, "relevanceScore": 0.2},
        ]
    }
    monkeypatch.setattr(retrieval, "_rerank_client", lambda _fail_fast: client)
    monkeypatch.setattr(retrieval, "settings", settings(rerank_region="eu-central-1"))
    logged = []
    candidates = [chunk(index, 0.9 - index / 100) for index in range(10)]

    kept = await retrieval.rerank_chunks(
        "oil light", candidates, user_id=uuid4(),
        llm_logger=lambda **values: logged.append(values),
    )

    assert [item.kb_chunk_id for item in kept] == ["chunk-5", "chunk-0", "chunk-7", "chunk-2"]
    assert kept[0].rerank_score == 0.98
    assert kept[0].score == candidates[5].score
    request = client.rerank.call_args.kwargs
    assert request["queries"] == [{"type": "TEXT", "textQuery": {"text": "oil light"}}]
    assert len(request["sources"]) == 10
    configuration = request["rerankingConfiguration"]["bedrockRerankingConfiguration"]
    assert configuration["numberOfResults"] == 4
    assert configuration["modelConfiguration"]["modelArn"] == (
        "arn:aws:bedrock:eu-central-1::foundation-model/cohere.rerank-v3-5:0"
    )
    assert logged[0]["node"] == "rerank"
    assert logged[0]["status"] == "success"
    assert logged[0]["model"] == "cohere.rerank-v3-5:0"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [
        ClientError({"Error": {"Code": "AccessDeniedException", "Message": "Denied"}}, "Rerank"),
        KeyError("results"),
        {"results": [{"index": 42, "relevanceScore": 0.5}]},
    ],
)
async def test_rerank_errors_fall_back_to_retrieval_order(monkeypatch, caplog, failure):
    client = Mock()
    if isinstance(failure, Exception):
        client.rerank.side_effect = failure
    else:
        client.rerank.return_value = failure
    monkeypatch.setattr(retrieval, "_rerank_client", lambda _fail_fast: client)
    monkeypatch.setattr(retrieval, "settings", settings())
    logged = []
    candidates = [chunk(index, 0.9 - index / 100) for index in range(6)]

    kept = await retrieval.rerank_chunks(
        "oil light", candidates, llm_logger=lambda **values: logged.append(values)
    )

    assert kept == candidates[:4]
    assert all(item.rerank_score is None for item in kept)
    assert logged[0]["status"] == "failed"
    assert "Rerank failed; using retrieval order" in caplog.text


@pytest.mark.asyncio
async def test_eval_rerank_raises_aws_errors_instead_of_hiding_them(monkeypatch):
    client = Mock()
    client.rerank.side_effect = ClientError(
        {"Error": {"Code": "AccessDeniedException", "Message": "Denied"}}, "Rerank"
    )
    monkeypatch.setattr(retrieval, "_rerank_client", lambda _fail_fast: client)
    monkeypatch.setattr(retrieval, "settings", settings())

    with pytest.raises(ClientError):
        await retrieval.rerank_chunks(
            "oil light", [chunk(0, 0.9), chunk(1, 0.8)],
            llm_logger=lambda **_values: None, fail_fast_aws=True,
        )


@pytest.mark.asyncio
async def test_single_candidate_skips_rerank_call(monkeypatch):
    client = Mock()
    monkeypatch.setattr(retrieval, "_rerank_client", lambda _fail_fast: client)

    kept = await retrieval.rerank_chunks("oil light", [chunk(0, 0.9)], llm_logger=lambda **_v: None)

    assert kept == [chunk(0, 0.9)]
    client.rerank.assert_not_called()


@pytest.mark.asyncio
async def test_search_manual_keeps_five_by_score_when_rerank_disabled(monkeypatch, ready):
    client = Mock()
    client.retrieve.return_value = retrieve_response(8)
    rerank = Mock()
    monkeypatch.setattr(retrieval, "bedrock_runtime_client", client)
    monkeypatch.setattr(retrieval, "_rerank_client", lambda _fail_fast: rerank)
    monkeypatch.setattr(retrieval, "settings", settings(rerank_enabled=False))

    chunks = await retrieval.search_manual(
        "oil light", car_id=uuid4(), min_score=0.4, user_id=uuid4()
    )

    assert len(chunks) == 5
    assert [item.kb_chunk_id for item in chunks] == [f"chunk-{index}" for index in range(5)]
    rerank.rerank.assert_not_called()


@pytest.mark.asyncio
async def test_search_manual_reranks_ten_candidates_when_enabled(monkeypatch, ready):
    client = Mock()
    client.retrieve.return_value = retrieve_response(8)
    rerank = Mock()
    rerank.rerank.return_value = {
        "results": [{"index": 6, "relevanceScore": 0.9}, {"index": 1, "relevanceScore": 0.8}]
    }
    monkeypatch.setattr(retrieval, "bedrock_runtime_client", client)
    monkeypatch.setattr(retrieval, "_rerank_client", lambda _fail_fast: rerank)
    monkeypatch.setattr(retrieval, "settings", settings())
    monkeypatch.setattr(retrieval, "log_llm_call", lambda **_values: None)

    chunks = await retrieval.search_manual(
        "oil light", car_id=uuid4(), min_score=0.4, user_id=uuid4()
    )

    assert client.retrieve.call_args.kwargs["retrievalConfiguration"]["vectorSearchConfiguration"][
        "numberOfResults"
    ] == 10
    assert len(rerank.rerank.call_args.kwargs["sources"]) == 8
    assert [item.kb_chunk_id for item in chunks] == ["chunk-6", "chunk-1"]
    assert chunks[0].rerank_score == 0.9


@pytest.mark.asyncio
async def test_search_manual_drops_repeated_passages(monkeypatch, ready):
    response = retrieve_response(8)
    for index, result in enumerate(response["retrievalResults"]):
        result["content"]["text"] = f"passage {index // 2}"
    client = Mock()
    client.retrieve.return_value = response
    monkeypatch.setattr(retrieval, "bedrock_runtime_client", client)
    monkeypatch.setattr(retrieval, "settings", settings(rerank_enabled=False))

    chunks = await retrieval.search_manual(
        "coolant level", car_id=uuid4(), min_score=0.4, user_id=uuid4()
    )

    assert [item.kb_chunk_id for item in chunks] == ["chunk-0", "chunk-2", "chunk-4", "chunk-6"]
