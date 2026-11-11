from typing import Literal

from botocore.exceptions import ClientError

from app.core.aws import aws_session
from app.core.config import get_settings

bedrock_agent_client = aws_session.client("bedrock-agent")

DocumentStatus = Literal["pending", "ready", "failed"]


def _required_ids() -> tuple[str, str]:
    settings = get_settings()
    if not settings.kb_id or not settings.kb_data_source_id:
        raise RuntimeError("Knowledge Base configuration is incomplete")
    return settings.kb_id, settings.kb_data_source_id


def start_ingestion() -> str | None:
    knowledge_base_id, data_source_id = _required_ids()
    try:
        response = bedrock_agent_client.start_ingestion_job(
            knowledgeBaseId=knowledge_base_id,
            dataSourceId=data_source_id,
        )
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") == "ConflictException":
            return None
        raise
    return response["ingestionJob"]["ingestionJobId"]


def get_document_status(
    s3_uri: str, ingestion_job_id: str | None = None
) -> tuple[DocumentStatus, str | None]:
    knowledge_base_id, data_source_id = _required_ids()
    get_documents = getattr(bedrock_agent_client, "get_knowledge_base_documents", None)
    if get_documents is not None:
        response = get_documents(
            knowledgeBaseId=knowledge_base_id,
            dataSourceId=data_source_id,
            documentIdentifiers=[
                {"dataSourceType": "S3", "s3": {"uri": s3_uri}}
            ],
        )
        details = response.get("documentDetails", [])
        if not details:
            return "pending", None

        detail = details[0]
        status = detail.get("status", "PENDING")
        reason = detail.get("statusReason")
        if status == "INDEXED":
            return "ready", reason
        if status in {
            "FAILED",
            "PARTIALLY_INDEXED",
            "METADATA_PARTIALLY_INDEXED",
            "METADATA_UPDATE_FAILED",
            "IGNORED",
        }:
            return "failed", reason or f"Knowledge Base document status: {status}"
        return "pending", reason

    # Older boto3 releases lack GetKnowledgeBaseDocuments; use the last ingestion job
    # status as a coarse fallback until the document-level operation is available.
    if ingestion_job_id is None:
        return "pending", None
    response = bedrock_agent_client.get_ingestion_job(
        knowledgeBaseId=knowledge_base_id,
        dataSourceId=data_source_id,
        ingestionJobId=ingestion_job_id,
    )
    job = response["ingestionJob"]
    job_status = job.get("status")
    if job_status == "COMPLETE":
        return "ready", None
    if job_status in {"FAILED", "STOPPED"}:
        reasons = job.get("failureReasons") or []
        return "failed", "; ".join(reasons) or "Knowledge Base ingestion failed."
    return "pending", None
