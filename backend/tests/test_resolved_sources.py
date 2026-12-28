from types import SimpleNamespace

from app.agent.retrieval import PASSAGE_CHARS, SourceChunk
from app.services.conversations import _resolved_sources


def test_source_excerpt_shows_the_passage_the_model_read():
    text = "Airbag text. " * 30 + "Malfunction indicator (amber)" + " x" * PASSAGE_CHARS
    chunk = SourceChunk(
        kb_chunk_id="kb-1", document_id="doc", filename="Corolla.pdf", page=4,
        text=text, score=0.8,
    )

    [source] = _resolved_sources(SimpleNamespace(sources=["S1"]), {"S1": chunk})

    assert (source["filename"], source["page"]) == ("Corolla.pdf", 4)
    assert source["excerpt"] == text[:PASSAGE_CHARS]
    assert "Malfunction indicator" in source["excerpt"]
