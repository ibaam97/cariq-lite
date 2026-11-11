from botocore.exceptions import ClientError

from app.services import kb


class ConflictClient:
    def start_ingestion_job(self, **kwargs):
        raise ClientError(
            {"Error": {"Code": "ConflictException", "Message": "job in progress"}},
            "StartIngestionJob",
        )


class DocumentStatusClient:
    def __init__(self, status, reason=None):
        self.status = status
        self.reason = reason

    def get_knowledge_base_documents(self, **kwargs):
        return {
            "documentDetails": [
                {"status": self.status, "statusReason": self.reason}
            ]
        }


class LegacyStatusClient:
    def get_ingestion_job(self, **kwargs):
        return {"ingestionJob": {"status": "COMPLETE"}}


def test_conflicting_ingestion_returns_none(monkeypatch):
    monkeypatch.setattr(kb, "bedrock_agent_client", ConflictClient())

    assert kb.start_ingestion() is None


def test_indexed_document_maps_to_ready(monkeypatch):
    monkeypatch.setattr(
        kb, "bedrock_agent_client", DocumentStatusClient("INDEXED")
    )

    assert kb.get_document_status("s3://bucket/manual.pdf", "job-id") == (
        "ready",
        None,
    )


def test_partial_metadata_indexing_fails_closed(monkeypatch):
    monkeypatch.setattr(
        kb,
        "bedrock_agent_client",
        DocumentStatusClient("METADATA_PARTIALLY_INDEXED"),
    )

    status, reason = kb.get_document_status("s3://bucket/manual.pdf", "job-id")

    assert status == "failed"
    assert reason == "Knowledge Base document status: METADATA_PARTIALLY_INDEXED"


def test_legacy_client_uses_ingestion_job_status(monkeypatch):
    monkeypatch.setattr(kb, "bedrock_agent_client", LegacyStatusClient())

    assert kb.get_document_status("s3://bucket/manual.pdf", "job-id") == (
        "ready",
        None,
    )
